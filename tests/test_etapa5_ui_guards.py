"""Etapa 5: versao numerica, Excel, bandeja, SHA-256 opcional e contraste do menu.

Roda com o flet instalado e tambem sem ele, usando um stub leve.
"""
from __future__ import annotations

import asyncio
import hashlib
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


class _Widget:
    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = dict(kwargs)
        for key, value in kwargs.items():
            setattr(self, key, value)
        if args and not hasattr(self, "value"):
            self.value = args[0]


Text = type("Text", (_Widget,), {})


class _Bag:
    def __getattr__(self, name: str):
        return name


class _Padding:
    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs

    @staticmethod
    def symmetric(*args, **kwargs):
        return ("symmetric", args, kwargs)

    @staticmethod
    def only(*args, **kwargs):
        return ("only", args, kwargs)


class _FletModule(types.ModuleType):
    def __getattr__(self, name: str):
        if name.startswith("__"):
            raise AttributeError(name)
        widget = type(name, (_Widget,), {})
        setattr(self, name, widget)
        return widget


def _install_flet_stub() -> None:
    ft = _FletModule("flet")
    ft.Text = Text
    ft.Icons = _Bag()
    ft.FontWeight = _Bag()
    ft.CrossAxisAlignment = _Bag()
    ft.MainAxisAlignment = _Bag()
    ft.ClipBehavior = _Bag()
    ft.ControlState = _Bag()
    ft.ThemeMode = _Bag()
    ft.Padding = _Padding
    ft.alignment = _Bag()
    sys.modules["flet"] = ft
    controls = types.ModuleType("flet.controls")
    core = types.ModuleType("flet.controls.core")
    canvas = types.ModuleType("flet.controls.core.canvas")
    for name in ("Arc", "Canvas", "Circle", "Line", "Path", "Text"):
        setattr(canvas, name, type(name, (_Widget,), {}))
    sys.modules["flet.controls"] = controls
    sys.modules["flet.controls.core"] = core
    sys.modules["flet.controls.core.canvas"] = canvas


def _install_flet_video_stub() -> None:
    video = _FletModule("flet_video")
    sys.modules["flet_video"] = video


def _ensure_optional_ui() -> None:
    try:
        import flet  # noqa: F401
    except ModuleNotFoundError:
        _install_flet_stub()
    try:
        import flet_video  # noqa: F401
    except ModuleNotFoundError:
        _install_flet_video_stub()


_ensure_optional_ui()

import config
from models import (
    AppInfo,
    AppType,
    CatalogData,
    InstallStatus,
    SuiteUpdateInfo,
    is_newer_version,
    parse_catalog_dict,
)
from services.download_manager import (
    SHA256_MISMATCH_MESSAGE,
    DownloadManager,
    DownloadOutcome,
    download_sharepoint_file,
)
from services.process_guard import EXCEL_UPDATE_BLOCKED, is_spreadsheet_target
from services.sharepoint_manager import SharePointResult
from services.storage import Storage
from ui.components import _nav_item


def _walk(node):
    yield node
    for child in list(getattr(node, "controls", None) or []):
        yield from _walk(child)
    content = getattr(node, "content", None)
    if content is not None and not isinstance(content, (str, bytes, int, float)):
        yield from _walk(content)


def _label_color(control, label: str):
    for node in _walk(control):
        if type(node).__name__ != "Text":
            continue
        value = getattr(node, "value", None)
        if value == label:
            return getattr(node, "color", None)
    raise AssertionError(f"texto {label!r} nao encontrado")


def _app(**kwargs) -> AppInfo:
    base = dict(
        id="planejador",
        nome="Planejador",
        download_url="https://x/Planejador.exe",
        versao="2.4.0",
    )
    base.update(kwargs)
    return AppInfo(**base)


def _fake_download(payload: bytes):
    nomes: list[str] = []

    def fake(link, pasta_destino, nome_arquivo, progress=None):
        nomes.append(nome_arquivo)
        path = Path(pasta_destino) / nome_arquivo
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        return SharePointResult(ok=True, path=path, message="Download concluido.")

    return fake, nomes


class VersionCompareTests(unittest.TestCase):
    def test_numeric_rules(self) -> None:
        self.assertFalse(is_newer_version("1.0", "1.0.0"))
        self.assertFalse(is_newer_version("0.0.9", "0.1.0"))
        self.assertTrue(is_newer_version("1.2.0", "1.1.0"))
        self.assertFalse(is_newer_version("1.0.0", "1.0.0"))
        self.assertFalse(is_newer_version("beta", "1.0.0"))
        self.assertFalse(is_newer_version("1.0.0", "beta"))
        self.assertFalse(is_newer_version("1.2.0-rc1", "1.2.0"))
        self.assertFalse(is_newer_version("", "1.0.0"))
        self.assertFalse(is_newer_version("1.2.0", ""))

    def test_suite_and_detail_use_numeric_compare(self) -> None:
        from main import SuiteApp
        from ui.app_detail_view import AppDetailView

        suite = SuiteApp.__new__(SuiteApp)
        suite.catalog = CatalogData(
            suite=SuiteUpdateInfo(versao="0.0.9", download_url="https://x/suite.exe")
        )
        with patch("main.config.APP_VERSION", "0.1.0"):
            self.assertFalse(SuiteApp._update_available(suite))
        suite.catalog.suite.versao = "1.2.0"
        with patch("main.config.APP_VERSION", "1.1.0"):
            self.assertTrue(SuiteApp._update_available(suite))
        suite.catalog.suite.versao = "1.0"
        with patch("main.config.APP_VERSION", "1.0.0"):
            self.assertFalse(SuiteApp._update_available(suite))

        detail = AppDetailView.__new__(AppDetailView)
        detail.app = AppInfo(id="a", nome="A", versao="0.0.9")
        self.assertFalse(
            AppDetailView._has_version_update(detail, SimpleNamespace(versao="0.1.0"))
        )
        detail.app = AppInfo(id="a", nome="A", versao="1.2.0")
        self.assertTrue(
            AppDetailView._has_version_update(detail, SimpleNamespace(versao="1.1.0"))
        )
        detail.app = AppInfo(id="a", nome="A", versao="1.0")
        self.assertFalse(
            AppDetailView._has_version_update(detail, SimpleNamespace(versao="1.0.0"))
        )
        detail.app = AppInfo(id="a", nome="A", versao="beta")
        self.assertFalse(
            AppDetailView._has_version_update(detail, SimpleNamespace(versao="1.0.0"))
        )


class SpreadsheetUpdateTests(unittest.TestCase):
    def test_helper_recognizes_workbook_extensions(self) -> None:
        self.assertTrue(is_spreadsheet_target("C:/apps/folha.xlsx"))
        self.assertTrue(is_spreadsheet_target("C:/apps/folha.xlsm"))
        self.assertTrue(is_spreadsheet_target("C:/apps/folha.xls"))
        self.assertFalse(is_spreadsheet_target("C:/apps/ferramenta.exe"))
        planilha = AppInfo(id="p", nome="P", tipo=AppType.XLSX)
        self.assertTrue(is_spreadsheet_target(None, planilha))
        exe = AppInfo(id="e", nome="E", tipo=AppType.EXE)
        self.assertFalse(is_spreadsheet_target("C:/apps/ferramenta.exe", exe))

    def _worker(self, info: AppInfo, path: str, pids: list[int]):
        from main import SuiteApp

        app = SuiteApp.__new__(SuiteApp)
        app._running_pids = {info.id: list(pids)}
        app._render = lambda: None
        app._refresh_running = lambda force=False: None
        app.app_job_busy = True
        app.app_job_app_id = info.id
        app.app_job_progress = -1.0
        app.app_job_message = ""
        app.run_error = ""
        app.storage = SimpleNamespace(
            get_state=lambda app_id: SimpleNamespace(local_path=path, versao="1.0.0")
        )
        seen: dict[str, object] = {}

        def download(item, progress=None, expected_sha256=""):
            seen["sha"] = expected_sha256
            seen["download"] = item.id
            return SimpleNamespace(outcome=DownloadOutcome.ERROR, message="parado")

        app.manager = SimpleNamespace(download=download)
        terminated: list[list[int]] = []

        def terminate(targets, timeout_s=8.0):
            terminated.append(list(targets))
            return ""

        with patch("main.terminate_pids", terminate):
            SuiteApp._update_catalog_app_worker(app, info)
        return app, terminated, seen

    def test_open_workbook_does_not_terminate(self) -> None:
        info = AppInfo(
            id="plan",
            nome="Planilha",
            tipo=AppType.XLSX,
            versao="2.0.0",
            sha256="ab" * 32,
        )
        app, terminated, seen = self._worker(info, "C:/apps/plan/folha.xlsx", [4242])
        self.assertEqual(terminated, [])
        self.assertNotIn("download", seen)
        self.assertEqual(app.run_error, EXCEL_UPDATE_BLOCKED)
        self.assertFalse(app.app_job_busy)
        self.assertIn("Feche a planilha no Excel", app.run_error)
        self.assertNotIn("ã", app.run_error)

        for path, tipo in (
            ("C:/apps/plan/folha.xlsm", AppType.XLSM),
            ("C:/apps/plan/folha.xls", AppType.XLSX),
        ):
            other = AppInfo(id="plan", nome="Planilha", tipo=tipo, versao="2.0.0")
            _, calls, _seen = self._worker(other, path, [7])
            self.assertEqual(calls, [])

    def test_open_exe_still_terminates_and_passes_sha256(self) -> None:
        digest = "cd" * 32
        info = AppInfo(
            id="tool",
            nome="Tool",
            tipo=AppType.EXE,
            versao="2.0.0",
            sha256=digest,
            download_url="https://x/tool.exe",
        )
        _app, terminated, seen = self._worker(info, "C:/apps/tool/tool.exe", [7])
        self.assertEqual(terminated, [[7]])
        self.assertEqual(seen.get("sha"), digest)
        self.assertEqual(seen.get("download"), "tool")


class TrayFallbackTests(unittest.TestCase):
    def _window_page(self):
        page = SimpleNamespace(
            window=SimpleNamespace(
                visible=True,
                skip_task_bar=False,
                minimized=False,
                maximized=False,
                prevent_close=True,
                on_event=None,
                width=0,
                height=0,
                min_width=0,
                min_height=0,
                icon=None,
            ),
            updates=0,
            tasks=[],
        )

        def update():
            page.updates += 1

        def run_task(fn):
            page.tasks.append(fn)

        page.update = update
        page.run_task = run_task

        async def ready():
            return None

        async def to_front():
            return None

        page.window.wait_until_ready_to_show = ready
        page.window.to_front = to_front
        return page

    def _bare_app(self, page):
        from main import SuiteApp

        app = SuiteApp.__new__(SuiteApp)
        app.page = page
        app._exiting = False
        app._tray = None
        app._tray_started = None
        return app

    def test_reapply_and_close_follow_start_result(self) -> None:
        from main import SuiteApp, _window_event_name

        class _Type:
            def __init__(self, name: str) -> None:
                self.name = name

        class _Event:
            def __init__(self, name: str) -> None:
                self.type = _Type(name)

        self.assertEqual(_window_event_name(_Event("CLOSE")), "CLOSE")

        for started, hides in ((False, False), (True, True)):
            page = self._window_page()
            app = self._bare_app(page)
            stopped: list[bool] = []
            app._tray = SimpleNamespace(stop=lambda: stopped.append(True), started=False)
            SuiteApp._note_tray_started(app, started)
            page.window.prevent_close = SuiteApp._prevent_close_with_tray(app)
            with patch("main.raise_main_window"):
                asyncio.run(SuiteApp._reapply_prevent_close(app))
            self.assertEqual(page.window.prevent_close, hides)
            SuiteApp._on_window_event(app, _Event("CLOSE"))
            if hides:
                self.assertFalse(page.window.visible)
                self.assertTrue(page.window.skip_task_bar)
                self.assertTrue(page.window.prevent_close)
                self.assertFalse(app._exiting)
                self.assertEqual(stopped, [])
            else:
                self.assertTrue(page.window.visible)
                self.assertTrue(app._exiting)
                self.assertEqual(stopped, [True])
                self.assertTrue(page.tasks)

    def test_none_start_uses_tray_started_flag(self) -> None:
        from main import SuiteApp

        page = self._window_page()
        app = self._bare_app(page)
        app._tray = SimpleNamespace(started=True, stop=lambda: None)
        SuiteApp._note_tray_started(app, None)
        self.assertTrue(app._tray_started)
        self.assertTrue(SuiteApp._prevent_close_with_tray(app))
        app._tray.started = False
        SuiteApp._note_tray_started(app, None)
        self.assertFalse(app._tray_started)
        self.assertFalse(SuiteApp._prevent_close_with_tray(app))

    def test_setup_page_wires_start_return(self) -> None:
        from main import SuiteApp

        for result, started_flag, expected in (
            (False, False, False),
            (True, False, True),
            (None, True, True),
            (None, False, False),
        ):
            page = self._window_page()
            page.add = lambda *args: None
            page.bgcolor = ""
            page.theme_mode = None
            page.theme = None
            page.padding = None
            page.title = ""
            app = self._bare_app(page)
            app.can_publish = False
            app.root_row = object()
            tray = SimpleNamespace(start=lambda: result, started=started_flag, stop=lambda: None)
            with (
                patch("main.sys.platform", "win32"),
                patch("main.TrayController", return_value=tray),
            ):
                SuiteApp._setup_page(app)
            self.assertEqual(page.window.on_event, app._on_window_event)
            self.assertEqual(app._tray_started, expected)
            self.assertEqual(page.window.prevent_close, expected)


class Sha256DownloadTests(unittest.TestCase):
    def _manager(self, tmp: str) -> tuple[DownloadManager, Storage, Path]:
        root = Path(tmp)
        storage = Storage(root / "apps", root / "installed.json")
        return DownloadManager(storage), storage, root

    def test_invalid_app_dir_returns_clean_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manager, storage, _root = self._manager(tmp)

            def reject_app_dir(app_id: str):
                raise ValueError("ID de aplicativo invalido.")

            storage.app_dir = reject_app_dir
            with patch("services.download_manager.baixar_do_sharepoint") as baixar:
                result = manager.download(_app(id="../evil"))
            self.assertFalse(result.ok)
            self.assertEqual(result.outcome, DownloadOutcome.ERROR)
            self.assertEqual(result.message, "ID de aplicativo invalido.")
            baixar.assert_not_called()

    def test_matching_hash_accepts_case_insensitive(self) -> None:
        payload = b"binario qualquer"
        digest = hashlib.sha256(payload).hexdigest().upper()
        fake, nomes = _fake_download(payload)
        with tempfile.TemporaryDirectory() as tmp:
            manager, storage, _root = self._manager(tmp)
            app = _app(sha256=digest)
            with (
                patch("services.download_manager.baixar_do_sharepoint", fake),
                patch("services.download_manager.webbrowser.open") as browser,
            ):
                result = manager.download(app, expected_sha256=digest)
            destino = storage.app_dir(app.id) / "planejador.exe"
            self.assertEqual(result.outcome, DownloadOutcome.SUCCESS)
            self.assertEqual(destino.read_bytes(), payload)
            self.assertFalse((storage.app_dir(app.id) / "planejador.exe.part").exists())
            self.assertTrue(any(name.endswith(".part") for name in nomes))
            state = storage.get_state(app.id)
            self.assertEqual(state.status, InstallStatus.INSTALLED)
            browser.assert_not_called()

    def test_different_hash_rejects_and_deletes_partial(self) -> None:
        payload = b"outro binario"
        fake, _nomes = _fake_download(payload)
        with tempfile.TemporaryDirectory() as tmp:
            manager, storage, _root = self._manager(tmp)
            app = _app()
            with (
                patch("services.download_manager.baixar_do_sharepoint", fake),
                patch("services.download_manager.webbrowser.open") as browser,
            ):
                result = manager.download(app, expected_sha256="ab" * 32)
            pasta = storage.app_dir(app.id)
            self.assertEqual(result.outcome, DownloadOutcome.ERROR)
            self.assertEqual(result.message, SHA256_MISMATCH_MESSAGE)
            self.assertEqual([p for p in pasta.rglob("*") if p.is_file()], [])
            self.assertNotEqual(storage.get_state(app.id).status, InstallStatus.INSTALLED)
            browser.assert_not_called()

    def test_invalid_hex_rejects_and_deletes_partial(self) -> None:
        fake, _nomes = _fake_download(b"abc")
        with tempfile.TemporaryDirectory() as tmp:
            manager, storage, _root = self._manager(tmp)
            with patch("services.download_manager.baixar_do_sharepoint", fake):
                result = manager.download(_app(), expected_sha256="1.2.0-rc1")
            pasta = storage.app_dir("planejador")
            self.assertEqual(result.message, SHA256_MISMATCH_MESSAGE)
            self.assertEqual([p for p in pasta.rglob("*") if p.is_file()], [])

    def test_empty_hash_accepts_bytes_without_mz(self) -> None:
        payload = b"<html><body>sem MZ</body></html>"
        self.assertFalse(payload.startswith(b"MZ"))
        fake, nomes = _fake_download(payload)
        with tempfile.TemporaryDirectory() as tmp:
            manager, storage, _root = self._manager(tmp)
            app = _app()
            with patch("services.download_manager.baixar_do_sharepoint", fake):
                result = manager.download(app, expected_sha256="")
            destino = storage.app_dir(app.id) / "planejador.exe"
            self.assertEqual(result.outcome, DownloadOutcome.SUCCESS)
            self.assertEqual(destino.read_bytes(), payload)
            self.assertEqual(nomes, ["planejador.exe"])
            self.assertEqual(storage.get_state(app.id).status, InstallStatus.INSTALLED)

    def test_catalog_fields_and_suite_worker_pass_hash(self) -> None:
        from main import SuiteApp

        digest = "ef" * 32
        app = AppInfo.from_dict({"id": "a", "nome": "A"})
        self.assertEqual(app.sha256, "")
        self.assertNotIn("sha256", app.to_dict())
        filled = AppInfo.from_dict({"id": "a", "nome": "A", "sha256": f"  {digest.upper()}  "})
        self.assertEqual(filled.sha256, digest.upper())
        self.assertEqual(filled.to_dict()["sha256"], digest.upper())

        catalog = parse_catalog_dict(
            {
                "suite": {
                    "versao": "2.0.0",
                    "download_url": "https://contoso.sharepoint.com/sites/lab/suite.exe",
                    "sha256": digest,
                },
                "apps": [{"id": "a", "nome": "A", "sha256": digest}],
            }
        )
        self.assertEqual(catalog.suite_sha256, digest)
        self.assertEqual(catalog.suite.sha256, digest)
        self.assertEqual(catalog.filter_for_gerencia("").suite_sha256, digest)
        sem_hash = parse_catalog_dict({"suite": {"versao": "1.0.0", "download_url": "https://x/s.exe"}})
        self.assertEqual(sem_hash.suite_sha256, "")

        captured: dict[str, object] = {}

        def fake(**kwargs):
            captured.update(kwargs)
            return SharePointResult(ok=False, message="falhou")

        suite = SuiteApp.__new__(SuiteApp)
        suite.catalog = catalog
        suite._render = lambda: None
        suite.update_busy = True
        suite.update_failed = False
        suite.update_message = ""
        suite.update_progress = None
        with tempfile.TemporaryDirectory() as tmp:
            with (
                patch("main.download_sharepoint_file", fake),
                patch("main.cleanup_update_artifacts"),
                patch("main.updates_dir", return_value=Path(tmp)),
            ):
                SuiteApp._download_suite_worker(suite)
        self.assertEqual(captured.get("expected_sha256"), digest)
        self.assertFalse(suite.update_busy)
        self.assertTrue(suite.update_failed)

    def test_direct_helper_deletes_partial_on_mismatch(self) -> None:
        payload = b"xyz"
        fake, nomes = _fake_download(payload)
        with tempfile.TemporaryDirectory() as tmp:
            pasta = Path(tmp)
            with patch("services.download_manager.baixar_do_sharepoint", fake):
                result = download_sharepoint_file(
                    "https://x/arquivo.bin",
                    pasta_destino=pasta,
                    nome_arquivo="arquivo.bin",
                    expected_sha256="11" * 32,
                )
            self.assertFalse(result.ok)
            self.assertEqual(result.message, SHA256_MISMATCH_MESSAGE)
            self.assertEqual(list(pasta.iterdir()), [])
            self.assertEqual(nomes, ["arquivo.bin.part"])


class MenuContrastTests(unittest.TestCase):
    def test_selected_label_is_white_and_idle_keeps_text_color(self) -> None:
        selected = _nav_item(label="Inicio", icon="HOME", selected=True, on_click=lambda: None)
        idle = _nav_item(label="Inicio", icon="HOME", selected=False, on_click=lambda: None)
        self.assertEqual(_label_color(selected, "Inicio"), "white")
        self.assertEqual(_label_color(idle, "Inicio"), config.COLOR_TEXT)
        self.assertEqual(getattr(selected, "bgcolor", None), config.COLOR_PRIMARY)
        self.assertIsNone(getattr(idle, "bgcolor", None))


if __name__ == "__main__":
    unittest.main()
