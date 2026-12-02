"""Checagem automatica do catalogo: 10:00 em America/Sao_Paulo, uma vez por dia."""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import flet as ft

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import config
from catalog.provider import CatalogSyncResult
from main import SuiteApp
from models import AppInfo, CatalogData, SuiteUpdateInfo
from ui.home_view import catalog_sync_failure_phrase
from services import catalog_check
from services.catalog_check import (
    ZONE_NAME,
    ZoneUnavailable,
    already_checked_today,
    auto_check_day_on_open,
    catalog_check_is_due,
    local_day,
    next_auto_check_at,
    sao_paulo_zone,
    seconds_until_auto_check,
    window_shows_catalog_notice,
    zone_source,
)
from services.preferences import PreferencesStore
from ui.progress_util import label as progress_label


def _at(hour: int, minute: int = 0, second: int = 0, day: int = 13) -> datetime:
    """Relogio de parede em America/Sao_Paulo (sem fuso: o modulo aplica a zona)."""
    return datetime(2026, 10, day, hour, minute, second)


def _sp(hour: int, minute: int = 0, second: int = 0, day: int = 13) -> datetime:
    return datetime(2026, 10, day, hour, minute, second, tzinfo=sao_paulo_zone())


class ScheduleTests(unittest.TestCase):
    def test_before_ten_waits_until_today(self) -> None:
        now = _at(9, 59, 59)
        self.assertFalse(catalog_check_is_due("", now))
        self.assertEqual(seconds_until_auto_check("", now), 1.0)
        self.assertEqual(next_auto_check_at("", now), _sp(10, 0, 0))

    def test_exactly_ten_is_due_for_a_process_already_open(self) -> None:
        now = _at(10, 0, 0)
        self.assertTrue(catalog_check_is_due("", now))
        self.assertEqual(seconds_until_auto_check("", now), 0.0)
        self.assertEqual(auto_check_day_on_open(now), "2026-10-13")

    def test_open_after_ten_marks_the_day_instead_of_catching_up(self) -> None:
        now = _at(15, 30)
        marked = auto_check_day_on_open(now)
        self.assertEqual(marked, "2026-10-13")
        self.assertEqual(auto_check_day_on_open(_at(9, 59, 59)), "")
        self.assertFalse(catalog_check_is_due(marked, now))
        self.assertEqual(next_auto_check_at(marked, now), _sp(10, day=14))
        # Dia em branco depois das 10:00 so vale para quem ja estava aberto.
        self.assertTrue(catalog_check_is_due("", now))
        self.assertTrue(catalog_check_is_due("2026-10-12", now))

    def test_same_local_day_does_not_run_again(self) -> None:
        now = _at(15, 30)
        last = local_day(now)
        self.assertTrue(already_checked_today(last, now))
        self.assertFalse(catalog_check_is_due(last, now))
        self.assertEqual(next_auto_check_at(last, now), _sp(10, day=14))

    def test_morning_after_yesterday_waits_for_today_at_ten(self) -> None:
        now = _at(9, 0)
        self.assertFalse(catalog_check_is_due("2026-10-12", now))
        self.assertEqual(next_auto_check_at("2026-10-12", now), _sp(10, 0, 0))

    def test_utc_and_other_zones_use_the_sao_paulo_day(self) -> None:
        # 10:00 UTC e 07:00 em Sao Paulo: ainda nao chegou a hora.
        utc_ten = datetime(2026, 10, 13, 10, 0, tzinfo=timezone.utc)
        self.assertEqual(local_day(utc_ten), "2026-10-13")
        self.assertFalse(catalog_check_is_due("", utc_ten))
        # 13:00 UTC e 10:00 em Sao Paulo (UTC-3, sem horario de verao).
        utc_thirteen = datetime(2026, 10, 13, 13, 0, tzinfo=timezone.utc)
        self.assertTrue(catalog_check_is_due("", utc_thirteen))
        self.assertEqual(seconds_until_auto_check("", utc_thirteen), 0.0)
        self.assertEqual(auto_check_day_on_open(utc_thirteen), "2026-10-13")
        # 10:00 no Japao (UTC+9) ainda e 22:00 do dia anterior em Sao Paulo.
        japan = timezone(timedelta(hours=9))
        morning_japan = datetime(2026, 10, 13, 10, 0, tzinfo=japan)
        self.assertEqual(local_day(morning_japan), "2026-10-12")
        self.assertEqual(auto_check_day_on_open(morning_japan), "2026-10-12")
        self.assertTrue(catalog_check_is_due("", morning_japan))
        self.assertFalse(catalog_check_is_due("2026-10-12", morning_japan))


class ZoneResolutionTests(unittest.TestCase):
    def test_zone_name_is_america_sao_paulo(self) -> None:
        zone = sao_paulo_zone()
        source = zone_source()
        self.assertIn(source, {"system", "tzdata"})
        self.assertEqual(getattr(zone, "key", None), ZONE_NAME)
        sample = datetime(2026, 10, 13, 12, 0, tzinfo=zone)
        self.assertEqual(sample.utcoffset(), timedelta(hours=-3))

    def test_fixed_brt_only_when_both_databases_are_missing(self) -> None:
        catalog_check.reset_zone_cache()
        try:
            with (
                patch.object(catalog_check, "_system_has_zone", return_value=False),
                patch.object(catalog_check, "_tzdata_package_available", return_value=False),
            ):
                zone, source = catalog_check._load_zone()
            self.assertEqual(source, "fixed-brt")
            self.assertIsNone(getattr(zone, "key", None))
            self.assertEqual(
                zone.utcoffset(datetime(2026, 6, 1, 12, 0)),
                timedelta(hours=-3),
            )
            wall = datetime(2026, 10, 13, 9, 30)
            with patch.object(catalog_check, "_resolved", (zone, source)):
                self.assertFalse(catalog_check_is_due("", wall))
                self.assertEqual(next_auto_check_at("", wall).hour, 10)
                self.assertEqual(local_day(wall), "2026-10-13")
        finally:
            catalog_check.reset_zone_cache()

    def test_tzdata_package_is_used_when_the_os_has_no_zone_file(self) -> None:
        catalog_check.reset_zone_cache()
        try:
            with (
                patch.object(catalog_check, "_system_has_zone", return_value=False),
                patch.object(catalog_check, "_tzdata_package_available", return_value=True),
                patch.object(catalog_check, "_zone_from_zoneinfo", return_value=timezone(timedelta(hours=-3))),
            ):
                _zone, source = catalog_check._load_zone()
            self.assertEqual(source, "tzdata")
        finally:
            catalog_check.reset_zone_cache()

    def test_broken_zoneinfo_falls_through_to_fixed_brt(self) -> None:
        catalog_check.reset_zone_cache()
        try:
            with (
                patch.object(catalog_check, "_system_has_zone", return_value=True),
                patch.object(catalog_check, "_tzdata_package_available", return_value=True),
                patch.object(
                    catalog_check,
                    "_zone_from_zoneinfo",
                    side_effect=ZoneUnavailable("missing"),
                ),
            ):
                _zone, source = catalog_check._load_zone()
            self.assertEqual(source, "fixed-brt")
        finally:
            catalog_check.reset_zone_cache()


class WindowNoticeTests(unittest.TestCase):
    def test_on_screen_shows_the_line(self) -> None:
        self.assertTrue(window_shows_catalog_notice(None))

        class Window:
            visible = True
            minimized = False

        self.assertTrue(window_shows_catalog_notice(Window()))

    def test_taskbar_and_tray_skip_the_line(self) -> None:
        class Minimized:
            visible = True
            minimized = True

        class Tray:
            visible = False
            minimized = True

        self.assertFalse(window_shows_catalog_notice(Minimized()))
        self.assertFalse(window_shows_catalog_notice(Tray()))


class PreferencesDateTests(unittest.TestCase):
    def test_date_roundtrip_keeps_other_prefs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "preferences.json"
            store = PreferencesStore(path)
            store.set_gerencia_id("ops")
            store.set_last_auto_catalog_check("2026-10-13")
            raw = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(raw["gerencia_id"], "ops")
            self.assertEqual(raw["last_auto_catalog_check"], "2026-10-13")
            again = PreferencesStore(path)
            self.assertEqual(again.get_last_auto_catalog_check(), "2026-10-13")
            self.assertEqual(again.get_gerencia_id(), "ops")
            fresh = PreferencesStore(Path(tmp) / "empty.json")
            self.assertEqual(fresh.get_last_auto_catalog_check(), "")


class _Window:
    def __init__(self) -> None:
        self.visible = True
        self.minimized = False


class _Page:
    def __init__(self) -> None:
        self.window = _Window()
        self.threads: list = []

    def update(self) -> None:
        pass

    def run_thread(self, fn) -> None:
        self.threads.append(fn)


class _Holder:
    def __init__(self) -> None:
        self.content = None


class _Form:
    def __init__(self, message: str) -> None:
        self.message = message
        self.notice = ""


def _app(prefs: PreferencesStore) -> SuiteApp:
    app = SuiteApp.__new__(SuiteApp)
    app.page = _Page()
    app.preferences = prefs
    app.catalog = CatalogData(
        apps=[AppInfo(id="atual", nome="Atual")],
        suite=SuiteUpdateInfo(versao="9.0.0", download_url="https://sharepoint.example/suite.exe"),
    )
    app.selected_gerencia_id = ""
    app.sync_message = ""
    app.sync_notice = ""
    app._sync_notice_gen = 0
    app.sync_busy = False
    app.check_updates_busy = False
    app.sync_progress = None
    app.sync_status = ""
    app._catalog_sync_lock = threading.Lock()
    app._sync_screen_visible = False
    app._auto_check_day = ""
    app._exiting = False
    app._catalog_shell = None
    app.content_holder = _Holder()
    app.publish_form = _Form("publico")
    app.structure = _Form("estrutura")
    app.selected_id = "atual"
    app.selected_setor = None
    app.show_favorites = False
    app.downloads: list[str] = []
    app.renders = 0
    app._render = lambda: setattr(app, "renders", app.renders + 1)
    app._download_suite_update = lambda: app.downloads.append("suite")
    return app


class _Provider:
    def __init__(self, result: CatalogSyncResult) -> None:
        self.result = result

    def sync(self, progress=None):
        if progress is not None:
            progress(1.0, "Catalogo sincronizado.")
        return self.result


class AutomaticSyncTests(unittest.TestCase):
    def _prefs(self, tmp: str) -> PreferencesStore:
        return PreferencesStore(Path(tmp) / "preferences.json")

    def test_success_shows_the_sidebar_line_and_does_not_download_suite(self) -> None:
        incoming = CatalogData(
            apps=[AppInfo(id="novo", nome="Novo", versao="2")],
            suite=SuiteUpdateInfo(versao="9.9.9", download_url="https://sharepoint.example/suite.exe"),
        )
        result = CatalogSyncResult(catalog=incoming, message="", ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            app = _app(self._prefs(tmp))
            provider = _Provider(result)
            with (
                patch("main.SharePointCatalogProvider", return_value=provider),
                patch("main.sao_paulo_now", return_value=_at(10, 5)),
                patch("main.baixar_do_sharepoint") as download,
            ):
                SuiteApp._sync_catalog_worker(app, False, automatic=True)
            self.assertIs(app.catalog, incoming)
            self.assertEqual(
                app.sync_notice,
                progress_label(1.0, "Catalogo sincronizado."),
            )
            self.assertEqual(app.preferences.get_last_auto_catalog_check(), "2026-10-13")
            self.assertEqual(app.publish_form.message, "publico")
            self.assertEqual(app.structure.message, "estrutura")
            self.assertEqual(app.downloads, [])
            download.assert_not_called()
            self.assertEqual(len(app.page.threads), 1)

    def test_hidden_window_still_syncs_without_the_line(self) -> None:
        incoming = CatalogData(apps=[AppInfo(id="novo", nome="Novo")])
        result = CatalogSyncResult(catalog=incoming, ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            app = _app(self._prefs(tmp))
            app.page.window.visible = False
            with (
                patch("main.SharePointCatalogProvider", return_value=_Provider(result)),
                patch("main.sao_paulo_now", return_value=_at(10, 5)),
            ):
                SuiteApp._sync_catalog_worker(app, False, automatic=True)
            self.assertIs(app.catalog, incoming)
            self.assertEqual(app.sync_notice, "")
            self.assertEqual(app.preferences.get_last_auto_catalog_check(), "2026-10-13")
            self.assertEqual(app.page.threads, [])

    def test_failure_keeps_the_catalog_and_a_short_message(self) -> None:
        current_apps = [AppInfo(id="atual", nome="Atual")]
        incoming = CatalogData(apps=[AppInfo(id="remoto", nome="Remoto")])
        result = CatalogSyncResult(
            catalog=incoming,
            message="Falha ao sincronizar catalogo (powershell dump enorme). Usando cache.",
            ok=False,
            from_cache=True,
        )
        with tempfile.TemporaryDirectory() as tmp:
            app = _app(self._prefs(tmp))
            kept = app.catalog
            kept.apps = current_apps
            with (
                patch("main.SharePointCatalogProvider", return_value=_Provider(result)),
                patch("main.sao_paulo_now", return_value=_at(11, 0)),
                patch("main.baixar_do_sharepoint") as download,
            ):
                SuiteApp._sync_catalog_worker(app, False, automatic=True)
            self.assertIs(app.catalog, kept)
            self.assertEqual(app.catalog.apps[0].id, "atual")
            self.assertEqual(app.sync_message, "Falha ao buscar atualizacoes.")
            self.assertNotIn("powershell", app.sync_message.lower())
            self.assertTrue(app.sync_catalog_failure)
            self.assertTrue(app.sync_from_cache)
            self.assertFalse(app.sync_detail_open)
            self.assertEqual(app.sync_notice, "")
            self.assertEqual(app.publish_form.message, "publico")
            self.assertEqual(app.structure.message, "estrutura")
            self.assertEqual(app.preferences.get_last_auto_catalog_check(), "2026-10-13")
            self.assertEqual(app.downloads, [])
            download.assert_not_called()

    def test_exception_keeps_the_catalog_and_marks_the_day(self) -> None:
        class Boom:
            def sync(self, progress=None):
                raise RuntimeError("powershell traceback enorme")

        with tempfile.TemporaryDirectory() as tmp:
            app = _app(self._prefs(tmp))
            kept = app.catalog
            with (
                patch("main.SharePointCatalogProvider", return_value=Boom()),
                patch("main.sao_paulo_now", return_value=_at(10, 5)),
                patch("main.baixar_do_sharepoint") as download,
            ):
                SuiteApp._sync_catalog_worker(app, False, automatic=True)
            self.assertIs(app.catalog, kept)
            self.assertEqual(app.sync_message, "Falha ao buscar atualizacoes.")
            self.assertNotIn("powershell", app.sync_message.lower())
            self.assertTrue(app.sync_catalog_failure)
            self.assertFalse(app.sync_from_cache)
            self.assertFalse(app.sync_detail_open)
            self.assertEqual(app.sync_notice, "")
            self.assertEqual(app.publish_form.message, "publico")
            self.assertEqual(app.structure.message, "estrutura")
            self.assertEqual(app.preferences.get_last_auto_catalog_check(), "2026-10-13")
            self.assertFalse(app.sync_busy)
            self.assertEqual(app.downloads, [])
            download.assert_not_called()

    def test_manual_failure_is_unchanged_and_does_not_mark_the_day(self) -> None:
        incoming = CatalogData(apps=[AppInfo(id="remoto", nome="Remoto")])
        result = CatalogSyncResult(
            catalog=incoming,
            message="Falha ao sincronizar catalogo (detalhe). Usando cache.",
            ok=False,
        )
        with tempfile.TemporaryDirectory() as tmp:
            app = _app(self._prefs(tmp))
            kept = app.catalog
            with patch("main.SharePointCatalogProvider", return_value=_Provider(result)):
                SuiteApp._sync_catalog_worker(app, False, automatic=False)
            self.assertIs(app.catalog, kept)
            self.assertIn("detalhe", app.sync_message)
            self.assertTrue(app.sync_catalog_failure)
            self.assertFalse(app.sync_from_cache)
            self.assertFalse(app.sync_detail_open)
            self.assertEqual(app.preferences.get_last_auto_catalog_check(), "")

    def test_depois_das_10_envia_o_lote_se_houver_linha(self) -> None:
        result = CatalogSyncResult(catalog=CatalogData(apps=[AppInfo(id="novo", nome="Novo")]), ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            app = _app(self._prefs(tmp))
            enviados: list[str] = []
            with (
                patch("main.SharePointCatalogProvider", return_value=_Provider(result)),
                patch("main.sao_paulo_now", return_value=_at(10, 5)),
                patch("main.has_unsent_telemetry", return_value=True),
                patch("main.send_pending", side_effect=lambda url, **_kwargs: enviados.append(url) or "sent"),
            ):
                SuiteApp._sync_catalog_worker(app, False, automatic=True)
            self.assertEqual(enviados, [""])
            self.assertEqual(app.preferences.get_last_auto_catalog_check(), "2026-10-13")

    def test_depois_das_10_sem_linha_nao_envia(self) -> None:
        result = CatalogSyncResult(catalog=CatalogData(apps=[AppInfo(id="novo", nome="Novo")]), ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            app = _app(self._prefs(tmp))
            with (
                patch("main.SharePointCatalogProvider", return_value=_Provider(result)),
                patch("main.sao_paulo_now", return_value=_at(10, 5)),
                patch("main.has_unsent_telemetry", return_value=False),
                patch("main.send_pending") as send,
            ):
                SuiteApp._sync_catalog_worker(app, False, automatic=True)
            send.assert_not_called()

    def test_busca_manual_nao_envia_telemetria(self) -> None:
        result = CatalogSyncResult(catalog=CatalogData(apps=[AppInfo(id="novo", nome="Novo")]), ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            app = _app(self._prefs(tmp))
            with (
                patch("main.SharePointCatalogProvider", return_value=_Provider(result)),
                patch("main.has_unsent_telemetry", return_value=True),
                patch("main.send_pending") as send,
            ):
                SuiteApp._sync_catalog_worker(app, False, automatic=False)
            send.assert_not_called()

    def test_sair_nao_envia_telemetria(self) -> None:
        app = SuiteApp.__new__(SuiteApp)
        app._exiting = False
        app._tray = None
        app.page = type("Pagina", (), {"run_task": lambda self, fn: None})()
        with (
            patch("main.send_pending") as send,
            patch("main.has_unsent_telemetry") as pending,
        ):
            SuiteApp._quit_app(app)
        send.assert_not_called()
        pending.assert_not_called()
        self.assertTrue(app._exiting)

    def test_progress_does_not_write_the_line_onto_the_catalog_shell(self) -> None:
        import flet as ft

        shell = ft.Column(
            controls=[ft.Text("Catalogo"), ft.Text("abas"), ft.Text("corpo")],
        )
        other = ft.Column(
            controls=[
                ft.ProgressBar(),
                ft.Text("meio"),
                ft.Text("antes"),
            ],
        )
        with tempfile.TemporaryDirectory() as tmp:
            app = _app(self._prefs(tmp))
            app._catalog_shell = shell
            app.content_holder.content = shell
            body = shell.controls[2]
            app._sync_screen_visible = True
            SuiteApp._on_sync_progress(app, 1.0, "Catalogo sincronizado.")
            self.assertIs(shell.controls[2], body)
            self.assertEqual(body.value, "corpo")
            app.content_holder.content = other
            app._sync_screen_visible = False
            SuiteApp._on_sync_progress(app, 1.0, "Catalogo sincronizado.")
            self.assertEqual(other.controls[2].value, "antes")
            self.assertEqual(app.publish_form.message, "publico")
            self.assertEqual(app.structure.message, "estrutura")


def _run_auto_loop(app: SuiteApp, moments: list[datetime]):
    """Roda o loop. Cada espera avanca o relogio e executa sync ja enfileirado."""
    index = {"i": 0, "ran": 0}

    def now() -> datetime:
        return moments[min(index["i"], len(moments) - 1)]

    def sleep(_seconds: float) -> bool:
        while index["ran"] < len(app.page.threads):
            fn = app.page.threads[index["ran"]]
            index["ran"] += 1
            fn()
        index["i"] += 1
        if index["i"] >= len(moments):
            app._exiting = True
            return False
        return True

    app._interruptible_sleep = sleep  # type: ignore[method-assign]
    # O processo grava o dia na abertura, antes do loop.
    SuiteApp._record_auto_check_on_open(app, moments[0])
    with (
        patch("main.sao_paulo_now", side_effect=now),
        patch("main.baixar_do_sharepoint") as download,
    ):
        SuiteApp._auto_catalog_check_loop(app)
    return download


def _watch_button(app: SuiteApp) -> list[bool]:
    seen: list[bool] = []
    previous = app._render

    def render() -> None:
        seen.append(bool(app.check_updates_busy))
        previous()

    app._render = render  # type: ignore[method-assign]
    return seen


class _Favorites:
    def list_ids(self) -> list[str]:
        return []


class _InstallState:
    status = "ausente"
    local_path = ""


class _Storage:
    def get_state(self, _app_id: str) -> _InstallState:
        return _InstallState()


def _walk(control):
    yield control
    content = getattr(control, "content", None)
    if content is not None and not isinstance(content, str):
        yield from _walk(content)
    controls = getattr(control, "controls", None)
    if isinstance(controls, (list, tuple)):
        for child in controls:
            yield from _walk(child)


def _buscar_button(sidebar):
    import flet as ft

    button = None
    bar = None
    for node in _walk(sidebar):
        if isinstance(node, ft.FilledButton) and node.content in {
            "Buscar atualizacoes",
            "Buscando...",
        }:
            button = node
        if isinstance(node, ft.ProgressBar) and button is not None and bar is None:
            bar = node
    return button, bar


class OpenAutoCheckTests(unittest.TestCase):
    def test_open_after_ten_marks_the_day_and_does_not_sync(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = _app(PreferencesStore(Path(tmp) / "preferences.json"))
            app.preferences.set_last_auto_catalog_check("2026-10-12")
            clicks: list[str] = []
            app._check_updates = lambda: clicks.append("button")  # type: ignore[method-assign]
            painted = _watch_button(app)
            download = _run_auto_loop(app, [_at(10, 0, 0), _at(15, 30)])
            self.assertEqual(app.preferences.get_last_auto_catalog_check(), "2026-10-13")
            self.assertEqual(app.page.threads, [])
            self.assertEqual(clicks, [])
            self.assertEqual(painted, [])
            self.assertFalse(app.check_updates_busy)
            self.assertEqual(app.downloads, [])
            download.assert_not_called()

    def test_open_before_ten_does_not_mark_or_sync_yet(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = _app(PreferencesStore(Path(tmp) / "preferences.json"))
            app.preferences.set_last_auto_catalog_check("2026-10-12")
            download = _run_auto_loop(app, [_at(9, 59, 59)])
            self.assertEqual(app.preferences.get_last_auto_catalog_check(), "2026-10-12")
            self.assertEqual(app.page.threads, [])
            self.assertEqual(app.downloads, [])
            download.assert_not_called()

    def test_crossing_ten_while_open_syncs_once_and_a_later_tick_waits(self) -> None:
        incoming = CatalogData(apps=[AppInfo(id="novo", nome="Novo", versao="2")])
        result = CatalogSyncResult(catalog=incoming, message="", ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            app = _app(PreferencesStore(Path(tmp) / "preferences.json"))
            app.page.window.minimized = True
            painted = _watch_button(app)
            with patch("main.SharePointCatalogProvider", return_value=_Provider(result)):
                download = _run_auto_loop(app, [_at(9, 0), _at(10, 0), _at(10, 1), _at(18, 0)])
            self.assertEqual(app.preferences.get_last_auto_catalog_check(), "2026-10-13")
            self.assertEqual(len(app.page.threads), 1)
            self.assertEqual(painted, [True, False])
            self.assertFalse(app.check_updates_busy)
            self.assertFalse(app.sync_busy)
            self.assertIs(app.catalog, incoming)
            self.assertEqual(app.downloads, [])
            download.assert_not_called()

    def test_open_after_ten_and_staying_open_does_not_sync_again(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = _app(PreferencesStore(Path(tmp) / "preferences.json"))
            clicks: list[str] = []
            app._check_updates = lambda: clicks.append("button")  # type: ignore[method-assign]
            painted = _watch_button(app)
            download = _run_auto_loop(app, [_at(11, 0), _at(16, 0), _at(23, 59)])
            self.assertEqual(app.preferences.get_last_auto_catalog_check(), "2026-10-13")
            self.assertEqual(app.page.threads, [])
            self.assertEqual(clicks, [])
            self.assertEqual(painted, [])
            self.assertFalse(app.check_updates_busy)
            self.assertEqual(app.downloads, [])
            download.assert_not_called()

    def test_next_day_syncs_only_when_ten_passes_while_open(self) -> None:
        incoming = CatalogData(apps=[AppInfo(id="novo", nome="Novo")])
        result = CatalogSyncResult(catalog=incoming, ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            app = _app(PreferencesStore(Path(tmp) / "preferences.json"))
            app.page.window.minimized = True
            with patch("main.SharePointCatalogProvider", return_value=_Provider(result)):
                download = _run_auto_loop(
                    app,
                    [_at(15, 0, day=13), _at(9, 0, day=14), _at(10, 0, day=14), _at(11, 0, day=14)],
                )
            self.assertEqual(app.preferences.get_last_auto_catalog_check(), "2026-10-14")
            self.assertEqual(len(app.page.threads), 1)
            self.assertIs(app.catalog, incoming)
            self.assertEqual(app.downloads, [])
            download.assert_not_called()

    def test_initial_load_after_ten_paints_the_button_idle(self) -> None:
        """Marcar o dia e soltar a carga inicial nao deixa Buscar atualizacoes rodando."""
        incoming = CatalogData(apps=[AppInfo(id="novo", nome="Novo")])
        result = CatalogSyncResult(catalog=incoming, ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            app = self._opening_app(tmp)
            clicks: list[str] = []
            app._check_updates = lambda: clicks.append("button")  # type: ignore[method-assign]
            during: dict[str, bool] = {}
            real_render = SuiteApp._render

            def render() -> None:
                during["sync_busy"] = app.sync_busy
                during["button"] = app.check_updates_busy
                real_render(app)

            app._render = render  # type: ignore[method-assign]
            app.sync_busy = True
            SuiteApp._record_auto_check_on_open(app, _at(15, 30))
            self.assertEqual(app.preferences.get_last_auto_catalog_check(), "2026-10-13")
            self.assertEqual(SuiteApp._consider_auto_catalog_check(app, _at(15, 30)), "busy")
            self.assertEqual(clicks, [])
            self.assertEqual(app.page.threads, [])
            self.assertFalse(app.check_updates_busy)
            with (
                patch("main.SharePointCatalogProvider", return_value=_Provider(result)),
                patch("main.baixar_do_sharepoint") as download,
            ):
                SuiteApp._sync_catalog_worker(app, True)
            self.assertTrue(during["sync_busy"])
            self.assertFalse(during["button"])
            button, bar = _buscar_button(app.sidebar_holder.content)
            self.assertEqual(button.content, "Buscar atualizacoes")
            self.assertFalse(button.disabled)
            self.assertFalse(bar.visible)
            self.assertFalse(app.sync_busy)
            self.assertFalse(app.check_updates_busy)
            self.assertEqual(SuiteApp._consider_auto_catalog_check(app, _at(18, 0)), "wait")
            self.assertEqual(clicks, [])
            self.assertEqual(app.page.threads, [])
            self.assertEqual(app.downloads, [])
            download.assert_not_called()

    def test_initial_load_before_ten_does_not_paint_or_start_the_button(self) -> None:
        result = CatalogSyncResult(catalog=CatalogData(apps=[AppInfo(id="novo", nome="Novo")]), ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            app = self._opening_app(tmp)
            app.preferences.set_last_auto_catalog_check("2026-10-12")
            clicks: list[str] = []
            app._check_updates = lambda: clicks.append("button")  # type: ignore[method-assign]
            app._render = lambda: SuiteApp._render(app)  # type: ignore[method-assign]
            app.sync_busy = True
            SuiteApp._record_auto_check_on_open(app, _at(9, 0))
            self.assertEqual(app.preferences.get_last_auto_catalog_check(), "2026-10-12")
            self.assertEqual(SuiteApp._consider_auto_catalog_check(app, _at(9, 0)), "busy")
            with patch("main.SharePointCatalogProvider", return_value=_Provider(result)):
                SuiteApp._sync_catalog_worker(app, True)
            button, bar = _buscar_button(app.sidebar_holder.content)
            self.assertEqual(button.content, "Buscar atualizacoes")
            self.assertFalse(button.disabled)
            self.assertFalse(bar.visible)
            self.assertEqual(SuiteApp._consider_auto_catalog_check(app, _at(9, 30)), "wait")
            self.assertEqual(clicks, [])
            self.assertEqual(app.page.threads, [])
            self.assertFalse(app.check_updates_busy)

    def _opening_app(self, tmp: str) -> SuiteApp:
        app = _app(PreferencesStore(Path(tmp) / "preferences.json"))
        app.sidebar_holder = _Holder()
        app.favorites = _Favorites()
        app.storage = _Storage()
        app.can_publish = False
        app.show_publish = False
        app.show_favorites = False
        app.show_tutorial = False
        app.update_busy = False
        app.update_message = ""
        app.update_progress = None
        app.update_failed = False
        app.update_done = False
        app._running_pids = {}
        app._running_cache_at = 0.0
        app._current_tip = None
        return app


class ConsiderTests(unittest.TestCase):
    def test_due_starts_the_button_sync_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = _app(PreferencesStore(Path(tmp) / "preferences.json"))
            calls: list[bool] = []

            def start(*, automatic: bool) -> bool:
                calls.append(automatic)
                app.sync_busy = True
                return True

            app._start_catalog_sync = start  # type: ignore[method-assign]
            self.assertEqual(SuiteApp._consider_auto_catalog_check(app, _at(9, 0)), "wait")
            self.assertEqual(calls, [])
            self.assertEqual(SuiteApp._consider_auto_catalog_check(app, _at(10, 0)), "started")
            self.assertEqual(calls, [True])
            app.sync_busy = True
            self.assertEqual(SuiteApp._consider_auto_catalog_check(app, _at(10, 1)), "busy")
            app.sync_busy = False
            app.preferences.set_last_auto_catalog_check("2026-10-13")
            self.assertEqual(SuiteApp._consider_auto_catalog_check(app, _at(18, 0)), "wait")
            self.assertEqual(calls, [True])

    def test_start_refuses_a_second_sync_and_never_downloads_the_suite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app = _app(PreferencesStore(Path(tmp) / "preferences.json"))
            self.assertTrue(SuiteApp._start_catalog_sync(app, automatic=True))
            self.assertTrue(app.sync_busy)
            self.assertTrue(app.check_updates_busy)
            self.assertFalse(SuiteApp._start_catalog_sync(app, automatic=True))
            self.assertEqual(len(app.page.threads), 1)
            self.assertEqual(app.downloads, [])


class _IdList:
    def __init__(self, ids: list[str]) -> None:
        self._ids = list(ids)

    def list_ids(self) -> list[str]:
        return list(self._ids)


def _text_values(control) -> list[str]:
    found = []
    for node in _walk(control):
        value = getattr(node, "value", None)
        if isinstance(value, str) and value:
            found.append(value)
    return found


def _sync_toggle(app: SuiteApp):
    for node in _walk(app.content_holder.content):
        if isinstance(node, ft.TextButton) and node.content in {"Saiba mais", "Ocultar"}:
            return node
    return None


_DENIED = "O login nao tem permissao para ler o catalog.json."
_GENERIC = "Nao foi possivel sincronizar o catalogo."
_CACHE = " A copia salva nesta maquina continua em uso."


class CatalogSyncPhraseTests(unittest.TestCase):
    def test_short_phrase_follows_the_log_and_the_cache(self) -> None:
        for marker in ("Access is denied", "E_ACCESSDENIED", "0x80070005"):
            log = f"Falha ao sincronizar catalogo: {marker} UniqueId C:\\Users\\alguem\\x.ps1"
            self.assertEqual(catalog_sync_failure_phrase(log), _DENIED)
            self.assertEqual(catalog_sync_failure_phrase(log + " Usando cache."), _DENIED + _CACHE)
        self.assertEqual(
            catalog_sync_failure_phrase("Falha ao sincronizar catalogo: timeout", from_cache=True),
            _GENERIC + _CACHE,
        )
        self.assertEqual(
            catalog_sync_failure_phrase("catalog.remote_url nao configurado. Usando cache local."),
            _GENERIC + _CACHE,
        )
        self.assertEqual(
            catalog_sync_failure_phrase("Usando cache", from_cache=True),
            _GENERIC + _CACHE,
        )
        self.assertEqual(catalog_sync_failure_phrase("Falha ao sincronizar catalogo: timeout"), _GENERIC)
        self.assertEqual(catalog_sync_failure_phrase("access is denied"), _GENERIC)


class HomeSyncFailureTests(unittest.TestCase):
    def _home(self, tmp: str) -> SuiteApp:
        app = _app(PreferencesStore(Path(tmp) / "preferences.json"))
        app.sidebar_holder = _Holder()
        app.favorites = _Favorites()
        app.storage = _Storage()
        app.can_publish = False
        app.show_publish = False
        app.show_favorites = False
        app.show_links = False
        app.show_tutorial = False
        app.show_feedback = False
        app.update_busy = False
        app.update_message = ""
        app.update_progress = None
        app.update_failed = False
        app.update_done = False
        app._running_pids = {}
        app._running_cache_at = 0.0
        app._current_tip = None
        app.selected_id = None
        SuiteApp._apply_gerencia_filter(app)
        app._render = lambda: SuiteApp._render(app)  # type: ignore[method-assign]
        return app

    def test_home_expands_the_log_and_a_new_search_starts_closed(self) -> None:
        log = (
            "Falha ao sincronizar catalogo (Access is denied. "
            "(Exception from HRESULT: 0x80070005 (E_ACCESSDENIED)) "
            "Invoke-PnPSPRestMethod UniqueId C:\\Users\\alguem\\script.ps1). Usando cache."
        )
        phrase = _DENIED + _CACHE
        result = CatalogSyncResult(
            catalog=CatalogData(apps=[AppInfo(id="remoto", nome="Remoto")]),
            message=log,
            ok=False,
            from_cache=True,
        )
        with tempfile.TemporaryDirectory() as tmp:
            app = self._home(tmp)
            with (
                patch("main.SharePointCatalogProvider", return_value=_Provider(result)),
                patch("main.baixar_do_sharepoint") as download,
            ):
                SuiteApp._sync_catalog_worker(app, False, automatic=False)
            self.assertEqual(app.sync_message, log)
            self.assertFalse(app.sync_detail_open)
            download.assert_not_called()

            values = _text_values(app.content_holder.content)
            self.assertIn(phrase, values)
            self.assertNotIn(log, values)
            card = _sync_toggle(app)
            self.assertIsNotNone(card)
            self.assertEqual(card.content, "Saiba mais")
            self.assertEqual(_sync_card(app).bgcolor, config.COLOR_SURFACE)
            self.assertFalse(any(isinstance(node, ft.AlertDialog) for node in _walk(app.content_holder.content)))

            card.on_click(None)
            self.assertIn(log, _text_values(app.content_holder.content))
            self.assertEqual(_sync_toggle(app).content, "Ocultar")

            app.favorites = _IdList(["atual"])
            app.show_favorites = True
            SuiteApp._render(app)
            self.assertNotIn(phrase, _text_values(app.content_holder.content))
            self.assertNotIn(log, _text_values(app.content_holder.content))
            self.assertIsNone(_sync_toggle(app))

            app.show_favorites = False
            app.catalog.apps[0].setor = "financeiro"
            app.selected_setor = "financeiro"
            SuiteApp._render(app)
            self.assertNotIn(phrase, _text_values(app.content_holder.content))
            self.assertNotIn(log, _text_values(app.content_holder.content))
            self.assertIsNone(_sync_toggle(app))

            app.selected_setor = None
            SuiteApp._render(app)
            self.assertEqual(_sync_toggle(app).content, "Ocultar")
            self.assertIn(log, _text_values(app.content_holder.content))

            _sync_toggle(app).on_click(None)
            self.assertEqual(_sync_toggle(app).content, "Saiba mais")
            self.assertNotIn(log, _text_values(app.content_holder.content))

            _sync_toggle(app).on_click(None)
            later = "Falha ao sincronizar catalogo: timeout no SharePoint."
            later_result = CatalogSyncResult(
                catalog=CatalogData(apps=[AppInfo(id="remoto", nome="Remoto")]),
                message=later,
                ok=False,
            )
            with patch("main.SharePointCatalogProvider", return_value=_Provider(later_result)):
                self.assertTrue(SuiteApp._start_catalog_sync(app, automatic=False))
                self.assertEqual(app.sync_message, "")
                self.assertFalse(app.sync_detail_open)
                self.assertIsNone(_sync_toggle(app))
                app.page.threads[-1]()
            self.assertEqual(app.sync_message, later)
            self.assertFalse(app.sync_detail_open)
            shown = _text_values(app.content_holder.content)
            self.assertIn(_GENERIC, shown)
            self.assertFalse(any(_CACHE.strip() in value for value in shown))
            self.assertNotIn(later, shown)
            self.assertEqual(_sync_toggle(app).content, "Saiba mais")

    def test_startup_error_keeps_its_own_text(self) -> None:
        message = "Nao foi possivel ligar o inicio automatico: Access is denied"
        with tempfile.TemporaryDirectory() as tmp:
            app = self._home(tmp)
            app.sync_message = message
            app.sync_catalog_failure = False
            SuiteApp._render(app)
            values = _text_values(app.content_holder.content)
            self.assertIn(message, values)
            self.assertNotIn(_DENIED, values)
            self.assertIsNone(_sync_toggle(app))


def _sync_card(app: SuiteApp):
    for node in _walk(app.content_holder.content):
        if not isinstance(node, ft.Container):
            continue
        if any(value.startswith(_DENIED) or value.startswith(_GENERIC) for value in _text_values(node)):
            return node
    return None


if __name__ == "__main__":
    unittest.main()
