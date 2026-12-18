"""Forcar Encerramento: so o processo que a Suite iniciou, sem varredura de 1 s.

Planilha nao mostra o botao. Atualizar planilha continua pedindo para fechar o Excel.
"""
from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import flet as ft

from main import SuiteApp
from models import AppInfo, AppType
from services.download_manager import DownloadOutcome
from services.process_guard import EXCEL_UPDATE_BLOCKED
from services.runner import RunningApp
from services.storage import Storage
from ui.app_detail_view import AppDetailView


class _Popen:
    def __init__(self, pid: int, alive: bool = True) -> None:
        self.pid = pid
        self.alive = alive

    def poll(self):
        return None if self.alive else 0

    def wait(self) -> int:
        self.alive = False
        return 0


def _running(app_id: str, pid: int, *, alive: bool = True) -> RunningApp:
    return RunningApp(app_id=app_id, app_name=app_id, popen=_Popen(pid, alive))  # type: ignore[arg-type]


def _suite() -> tuple[SuiteApp, SimpleNamespace]:
    app = SuiteApp.__new__(SuiteApp)
    app._launched_handles = {}
    app._launched_lock = threading.Lock()
    app._force_stop_id = None
    app._force_stop_error = ""
    app._force_stop_error_app = None
    app.run_error = ""
    app.detail_notice = ""
    app.detail_notice_app_id = None
    app.app_job_busy = False
    app.update_busy = False
    app.opening_app_id = None
    app.renders = 0
    app._render = lambda: setattr(app, "renders", app.renders + 1)
    app._refresh_running = lambda force=False: None
    app._set_detail_notice = lambda app_id, message: None
    page = SimpleNamespace(threads=[])

    def run_thread(fn) -> None:
        page.threads.append(fn)

    page.run_thread = run_thread
    app.page = page
    return app, page


def _installed(root: Path, app_id: str = "tool") -> Storage:
    storage = Storage(root / "apps", root / "installed.json")
    local = root / f"{app_id}.exe"
    local.write_bytes(b"MZ")
    storage.set_installed(app_id, local, "1.0.0")
    return storage


def _visible_labels(view: AppDetailView) -> list[str]:
    labels = []
    for child in view.actions.controls:
        if getattr(child, "visible", True) is False:
            continue
        content = getattr(child, "content", None)
        if isinstance(content, str):
            labels.append(content)
    return labels


class ForceStopWorkerTests(unittest.TestCase):
    def test_kills_only_the_process_the_suite_started(self) -> None:
        app, _page = _suite()
        info = AppInfo(id="tool", nome="Ferramenta", tipo=AppType.EXE)
        running = _running("tool", 11)
        app._launched_handles["tool"] = running
        app._running_pids = {"tool": [99]}
        app._force_stop_id = "tool"
        terminated: list[list[int]] = []

        def terminate(pids, timeout_s=8.0):
            terminated.append(list(pids))
            running.popen.alive = False
            return ""

        with patch("main.terminate_pids", terminate), patch("main.time.sleep") as slept:
            SuiteApp._force_stop_worker(app, info)

        self.assertEqual(terminated, [[11]])
        self.assertNotIn(99, terminated[0])
        self.assertFalse(slept.called)
        self.assertIsNone(app._force_stop_id)
        self.assertEqual(app.run_error, "")
        self.assertGreaterEqual(app.renders, 1)

    def test_workbook_force_stop_uses_the_launched_pid_not_excel_scan(self) -> None:
        app, _page = _suite()
        info = AppInfo(id="plan", nome="Planilha", tipo=AppType.XLSX)
        running = _running("plan", 11)
        app._launched_handles["plan"] = running
        app._running_pids = {"plan": [4242]}
        terminated: list[list[int]] = []

        def terminate(pids, timeout_s=8.0):
            terminated.append(list(pids))
            running.popen.alive = False
            return ""

        with patch("main.terminate_pids", terminate):
            SuiteApp._force_stop_worker(app, info)

        self.assertEqual(terminated, [[11]])

    def test_without_a_suite_process_does_not_terminate(self) -> None:
        app, _page = _suite()
        info = AppInfo(id="tool", nome="Ferramenta", tipo=AppType.EXE)
        app._running_pids = {"tool": [99]}
        with patch("main.terminate_pids") as terminate, patch("main.time.sleep") as slept:
            SuiteApp._force_stop_worker(app, info)
        self.assertFalse(terminate.called)
        self.assertFalse(slept.called)
        self.assertEqual(app.run_error, "Nao ha processo iniciado pela Suite para encerrar.")
        self.assertNotIn("ã", app.run_error)

    def test_request_queues_one_thread_and_does_not_poll(self) -> None:
        app, page = _suite()
        info = AppInfo(id="tool", nome="Ferramenta", tipo=AppType.EXE)
        app._launched_handles["tool"] = _running("tool", 11)
        with patch("main.terminate_pids") as terminate, patch("main.time.sleep") as slept:
            SuiteApp._request_force_stop(app, info)
            SuiteApp._request_force_stop(app, info)
        self.assertFalse(terminate.called)
        self.assertFalse(slept.called)
        self.assertEqual(len(page.threads), 1)
        self.assertEqual(app._force_stop_id, "tool")

    def test_dead_handle_does_not_queue_a_stop(self) -> None:
        app, page = _suite()
        info = AppInfo(id="tool", nome="Ferramenta")
        app._launched_handles["tool"] = _running("tool", 11, alive=False)
        SuiteApp._request_force_stop(app, info)
        self.assertEqual(page.threads, [])
        self.assertIsNone(app._force_stop_id)

    def test_spreadsheet_request_does_not_stop_and_other_apps_do(self) -> None:
        app, page = _suite()
        dialogs: list = []
        page.show_dialog = lambda dlg: dialogs.append(dlg)
        sheet = AppInfo(id="plan", nome="Planilha", tipo=AppType.XLSX)
        macro = AppInfo(id="macro", nome="Macro", tipo=AppType.XLSM)
        tool = AppInfo(id="tool", nome="Ferramenta", tipo=AppType.EXE)
        app._launched_handles["plan"] = _running("plan", 11)
        app._launched_handles["macro"] = _running("macro", 12)
        app._launched_handles["tool"] = _running("tool", 13)

        with patch("main.terminate_pids") as terminate, patch("main.time.sleep") as slept:
            SuiteApp._request_force_stop(app, sheet)
            SuiteApp._request_force_stop(app, macro)
            self.assertEqual(dialogs, [])
            self.assertEqual(page.threads, [])
            self.assertFalse(terminate.called)
            self.assertFalse(slept.called)
            self.assertIsNone(app._force_stop_id)

            SuiteApp._request_force_stop(app, tool)
        self.assertEqual(dialogs, [])
        self.assertFalse(terminate.called)
        self.assertFalse(slept.called)
        self.assertEqual(len(page.threads), 1)
        self.assertEqual(app._force_stop_id, "tool")


class SpreadsheetUpdateStillBlocksTests(unittest.TestCase):
    def test_update_asks_to_close_excel_and_does_not_kill(self) -> None:
        from main import SuiteApp as App

        info = AppInfo(id="plan", nome="Planilha", tipo=AppType.XLSX, versao="2.0.0")
        app = App.__new__(App)
        app._running_pids = {info.id: [4242]}
        app._render = lambda: None
        app._refresh_running = lambda force=False: None
        app.app_job_busy = True
        app.app_job_app_id = info.id
        app.app_job_progress = -1.0
        app.app_job_message = ""
        app.run_error = ""
        app.storage = SimpleNamespace(
            get_state=lambda app_id: SimpleNamespace(local_path="C:/apps/plan/folha.xlsx", versao="1.0.0")
        )
        app.manager = SimpleNamespace(
            download=lambda *args, **kwargs: SimpleNamespace(
                outcome=DownloadOutcome.SUCCESS, message="nao devia baixar"
            )
        )
        terminated: list[list[int]] = []

        def terminate(pids, timeout_s=8.0):
            terminated.append(list(pids))
            return ""

        with patch("main.terminate_pids", terminate):
            App._update_catalog_app_worker(app, info)

        self.assertEqual(terminated, [])
        self.assertEqual(app.run_error, EXCEL_UPDATE_BLOCKED)
        self.assertIn("Feche a planilha no Excel", app.run_error)
        self.assertNotIn("ã", app.run_error)


class _Page:
    def __init__(self) -> None:
        self.updates = 0

    def update(self) -> None:
        self.updates += 1

    def run_thread(self, fn) -> None:
        return None


class ForceStopButtonTests(unittest.TestCase):
    def test_button_shows_only_for_the_suite_process_and_uses_the_label(self) -> None:
        page = _Page()
        info = AppInfo(id="tool", nome="Ferramenta", versao="1.0.0")
        stopped: list[str] = []
        started: list[str] = []
        with tempfile.TemporaryDirectory() as tmp:
            storage = _installed(Path(tmp))
            hidden = AppDetailView(
                page,
                info,
                storage,
                object(),
                this_app_running=True,
                force_stop=False,
            )
            hidden.build()
            shown = AppDetailView(
                page,
                info,
                storage,
                object(),
                on_run=lambda item: started.append(item.id),
                on_force_stop=lambda item: stopped.append(item.id),
                this_app_running=True,
                force_stop=True,
            )
            shown.build()
            idle = AppDetailView(page, info, storage, object(), this_app_running=False)
            idle.build()
            opening = AppDetailView(
                page,
                info,
                storage,
                object(),
                this_app_running=True,
                force_stop=True,
                opening=True,
                on_force_stop=lambda item: stopped.append("opening"),
            )
            opening.build()
            busy = AppDetailView(
                page,
                info,
                storage,
                object(),
                this_app_running=True,
                force_stop=True,
                force_stop_busy=True,
                on_force_stop=lambda item: stopped.append("busy"),
            )
            busy.build()

        self.assertFalse(hidden.force_stop_button.visible)
        self.assertNotIn("Forcar Encerramento", _visible_labels(hidden))
        self.assertEqual(hidden.action_button.content, "Em execucao")

        self.assertTrue(shown.force_stop_button.visible)
        self.assertFalse(shown.force_stop_button.disabled)
        self.assertEqual(shown.force_stop_button.content, "Forcar Encerramento")
        self.assertNotRegex(shown.force_stop_button.content, r"[áàãâéêíóôõúçÁÀÃÂÉÊÍÓÔÕÚÇ]")
        self.assertEqual(
            _visible_labels(shown),
            ["Em execucao", "Forcar Encerramento", "Desinstalar"],
        )
        shown.force_stop_button.on_click(None)
        shown.action_button.on_click(None)
        self.assertEqual(stopped, ["tool"])
        self.assertEqual(started, [])

        self.assertFalse(idle.force_stop_button.visible)
        self.assertNotIn("Forcar Encerramento", _visible_labels(idle))
        self.assertEqual(idle.action_button.content, "Executar")

        self.assertFalse(opening.force_stop_button.visible)
        self.assertEqual(opening.action_button.content, "Abrindo...")
        opening.force_stop_button.on_click(None)

        self.assertTrue(busy.force_stop_button.visible)
        self.assertTrue(busy.force_stop_button.disabled)
        self.assertEqual(busy.status_text.value, "Encerrando o aplicativo...")
        busy.force_stop_button.on_click(None)
        self.assertEqual(stopped, ["tool"])

    def test_failure_text_stays_on_the_running_screen(self) -> None:
        page = _Page()
        info = AppInfo(id="tool", nome="Ferramenta", versao="1.0.0")
        message = "Nao foi possivel encerrar o aplicativo em execucao."
        with tempfile.TemporaryDirectory() as tmp:
            storage = _installed(Path(tmp))
            view = AppDetailView(
                page,
                info,
                storage,
                object(),
                this_app_running=True,
                force_stop=True,
                force_stop_error=message,
            )
            view.build()
        self.assertEqual(view.status_text.value, message)
        self.assertTrue(view.force_stop_button.visible)

    def test_spreadsheet_screen_hides_the_button_and_other_formats_keep_it(self) -> None:
        page = _Page()
        stopped: list[str] = []
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            views = []
            for tipo in (AppType.XLSX, AppType.XLSM):
                info = AppInfo(id=tipo.value, nome="Planilha", versao="1.0.0", tipo=tipo)
                storage = _installed(root, info.id)
                view = AppDetailView(
                    page,
                    info,
                    storage,
                    object(),
                    this_app_running=True,
                    force_stop=True,
                    force_stop_busy=True,
                    force_stop_error="Nao foi possivel encerrar.",
                    on_force_stop=lambda item: stopped.append(item.id),
                )
                view.build()
                views.append(view)
            exe = AppInfo(id="tool", nome="Ferramenta", versao="1.0.0", tipo=AppType.EXE)
            shown = AppDetailView(
                page,
                exe,
                _installed(root, "tool"),
                object(),
                this_app_running=True,
                force_stop=True,
                on_force_stop=lambda item: stopped.append(item.id),
            )
            shown.build()

        for view in views:
            self.assertFalse(view.force_stop_button.visible)
            self.assertNotIn("Forcar Encerramento", _visible_labels(view))
            self.assertEqual(view.status_text.value, "Planilha ja esta em execucao.")
            view.force_stop_button.on_click(None)
        self.assertEqual(stopped, [])
        self.assertTrue(shown.force_stop_button.visible)
        self.assertEqual(shown.force_stop_button.content, "Forcar Encerramento")
        shown.force_stop_button.on_click(None)
        self.assertEqual(stopped, ["tool"])
