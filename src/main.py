"""SuiteApps - hub de aplicativos internos (frontend em Flet)."""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import config
from services.boot_splash import close_boot_splash
from services.single_instance import HubInstance


def _leave_if_hub_already_running(hub: HubInstance) -> None:
    """Segunda instancia pede a janela da primeira e nao abre outra.

    O splash do bootloader ja esta na tela. Fecha antes de sair, porque
    esta abertura nao chega a criar a janela do Flet.
    """
    if hub.acquire():
        return
    hub.notify_restore()
    close_boot_splash()
    raise SystemExit(0)


_hub_instance: HubInstance | None = None
if __name__ == "__main__":
    _hub_instance = HubInstance()
    _leave_if_hub_already_running(_hub_instance)

import flet as ft
from catalog import SharePointCatalogProvider
from models import AppInfo, CatalogData, InstallStatus, apps_do_setor, is_newer_version, setores_visiveis
from services.catalog_check import (
    WAIT_SLICE_SECONDS,
    auto_check_day_on_open,
    catalog_check_is_due,
    local_day,
    sao_paulo_now,
    seconds_until_auto_check,
    window_shows_catalog_notice,
)
from services.catalog_publish import (
    DraftGerencia,
    DraftSetor,
    DraftSubSetor,
    KEEP_FOLDER,
    NEW_FOLDER,
    PublishFormState,
    ROOT_FOLDER,
    StructureFormState,
    PublishOutcome,
    catalog_json_media_urls,
    catalog_http_url,
    complete_prepared_app_delete,
    abort_prepared_app_delete,
    delete_catalog_app,
    fingerprint_cache_file,
    folder_choice_destination,
    infer_pasta_destino,
    prepare_sharepoint_app_delete,
    move_among,
    publish_app,
    save_catalog_structure,
    save_dicas,
    save_links,
    structure_from_catalog,
)
from services.links import (
    LinksFormState,
    add_group,
    add_item,
    drafts_from_groups,
    links_menu_visible,
    load_local_links,
    move_group,
    move_item,
    read_links_groups,
    relocate_item,
    remove_group,
    remove_item,
    set_group_title,
    set_item_field,
)
from services.feedback import (
    PLATFORM_FEEDBACK_APP_ID,
    FeedbackCatalogState,
    load_local_feedback,
    platform_feedback_app,
    read_feedback_document,
    read_saved_feedback_version,
    save_feedback_pointer,
    should_download_feedback,
    submit_app_feedback,
    sync_feedback,
)
from services.telemetria import (
    TelemetriaCatalogState,
    has_unsent_telemetry,
    note_open_mark,
    record_event,
    send_pending,
    telemetry_folder_url,
)
from services.tips import (
    TIP_ROTATE_SECONDS,
    DicasFormState,
    TipCycle,
    load_local_tips,
    read_tips_pairs,
)
from services.download_manager import DownloadManager, DownloadOutcome, download_sharepoint_file
from services.favorites import FavoritesStore
from services.link_favorites import LinkFavoritesStore, visible_favorite_links
from services.preferences import PreferencesStore
from services.process_guard import (
    EXCEL_UPDATE_BLOCKED,
    is_spreadsheet_target,
    running_catalog_map,
    snapshot_processes,
    terminate_pids,
)
from services.runner import RunError, launch_file
from services.self_update import (
    can_replace_running,
    catalog_remote_filename,
    cleanup_update_artifacts,
    saved_exe_filename,
    spawn_replace_and_relaunch,
    updates_dir,
)
# Os testes de sync substituem este nome. O download conferido usa download_sharepoint_file.
from services.sharepoint_manager import baixar_do_sharepoint
from services.storage import Storage
from services.tutorial import form_videos_from_catalog, video_row, with_video_part
from services.url_launch import open_https_url
from services.tray import TrayController, raise_main_window
from services.windows_identity import current_windows_login, user_can_publish
from services.windows_startup import set_start_with_windows, supported as startup_supported
from ui.app_detail_view import AppDetailView
from ui.components import build_sidebar
from ui.feedback_view import FeedbackView
from ui.tutorial_view import TutorialView
from ui.catalog_view import bind_catalog_view, session_holder
from ui.home_view import (
    apply_tip,
    build_catalog_sync_failure_card,
    build_favoritos_view,
    build_home,
    build_setor_view,
)
from ui.links_view import build_links_view
from ui.progress_util import bar_value, label as progress_label
from ui.publish_view import GERAL_KEY, NEW_APP_KEY

EXCEL_FORCE_STOP_TITLE = "Encerrar Excel?"


def excel_force_stop_body() -> str:
    """Aviso da planilha. O nome e settings.json > app.name; o resto nao leva acento."""
    return (
        "Encerrar o Excel fecha todas as janelas do Excel, "
        f"inclusive planilhas que a {config.APP_NAME} nao abriu. Sim encerra. Nao cancela."
    )


def _remap_setor_sel(sel: str, old_to_new: dict[int, int]) -> str:
    """Acompanha o setor (e seus sub-setores) depois de uma troca de indice."""
    if sel.startswith("s:"):
        try:
            si = int(sel.split(":")[1])
        except ValueError:
            return sel
        return f"s:{old_to_new.get(si, si)}"
    if sel.startswith("sub:"):
        parts = sel.split(":")
        if len(parts) != 3:
            return sel
        try:
            si, subi = int(parts[1]), int(parts[2])
        except ValueError:
            return sel
        return f"sub:{old_to_new.get(si, si)}:{subi}"
    return sel


def _remap_sub_sel(sel: str, setor_index: int, old_to_new: dict[int, int]) -> str:
    if not sel.startswith("sub:"):
        return sel
    parts = sel.split(":")
    if len(parts) != 3:
        return sel
    try:
        si, subi = int(parts[1]), int(parts[2])
    except ValueError:
        return sel
    if si != setor_index:
        return sel
    return f"sub:{si}:{old_to_new.get(subi, subi)}"


class SuiteApp:
    def __init__(self, page: ft.Page) -> None:
        self.page = page
        self.storage = Storage()
        self.favorites = FavoritesStore()
        self.link_favorites = LinkFavoritesStore()
        self.preferences = PreferencesStore()
        self.manager = DownloadManager(self.storage)
        self.catalog = CatalogData()
        self.view_catalog = CatalogData()
        self.apps: list[AppInfo] = []
        self.apps_by_id: dict[str, AppInfo] = {}
        self.selected_gerencia_id = self.preferences.get_gerencia_id()
        self.selected_id: str | None = None
        self.show_tutorial = False
        self.show_feedback = False
        self._feedback_subject_id = ""
        self.selected_setor: str | None = None
        self.show_favorites = False
        self.show_links = False
        self.show_publish = False
        self.catalog_tab = "publish"
        self.can_publish = user_can_publish(current_windows_login(), config.PUBLISH_USERS)
        self.publish_form = PublishFormState()
        self.structure = StructureFormState()
        self._publish_pick_kind = ""
        self._file_picker = None
        self._catalog_shell: ft.Column | None = None
        self._catalog_tabs = ft.Row(spacing=8)
        self._session_host = ft.Container(expand=True)
        self._catalog_session_box = ft.Container(
            expand=True,
            bgcolor=config.COLOR_SURFACE,
            border_radius=10,
            padding=12,
            clip_behavior=ft.ClipBehavior.HARD_EDGE,
            content=self._session_host,
        )
        self._publish_layout = ft.Column(expand=True, spacing=12)
        self._estrutura_layout = ft.Row(
            expand=True,
            spacing=12,
            vertical_alignment=ft.CrossAxisAlignment.STRETCH,
        )
        self._sess_pub_sel = session_holder()
        self._sess_pub_edit = session_holder()
        self._sess_str_sel = session_holder()
        self._sess_str_edit = session_holder()
        self.dicas = DicasFormState()
        self._dicas_layout = ft.Column(expand=True, spacing=12)
        self._sess_dicas_sel = session_holder()
        self._sess_dicas_edit = session_holder()
        self.links_form = LinksFormState()
        self._links_layout = ft.Column(expand=True, spacing=12)
        self._sess_links_sel = session_holder()
        self._sess_links_edit = session_holder()
        self.feedback_form = FeedbackCatalogState()
        self._feedback_screen = None
        self._feedback_layout = ft.Column(expand=True, spacing=12)
        self._sess_feedback_sel = session_holder()
        self._sess_feedback_edit = session_holder()
        self.telemetria_form = TelemetriaCatalogState()
        self._telemetria_layout = ft.Column(expand=True, spacing=12)
        self._sess_telemetria = session_holder()
        self._sess_telemetria_panel = session_holder()
        self._telemetry_prefix = b""
        self._telemetry_open_flushed = False
        self._tip_cycle: TipCycle | None = None
        self._tips_signature: tuple[tuple[str, str], ...] | None = None
        self._current_tip = None
        self._home_tip_balloon: ft.Control | None = None
        self._confirm_open = False
        self.sync_message = ""
        self.sync_from_cache = False
        self.sync_catalog_failure = False
        self.sync_detail_open = False
        self.sync_notice = ""
        self._sync_notice_gen = 0
        self._catalog_sync_lock = threading.Lock()
        self._sync_screen_visible = False
        self._auto_check_day = ""
        # A carga inicial trava o sync, mas nao e o botao Buscar atualizacoes.
        self.check_updates_busy = False
        self.sync_busy = True
        self.sync_progress: float | None = -1.0
        self.sync_status = "Sincronizando catalogo com SharePoint..."
        self.update_busy = False
        self.update_message = ""
        self.update_progress: float | None = None
        self.update_path: str | None = None
        self.update_failed = False
        self.update_done = False
        self._running_pids: dict[str, list[int]] = {}
        self._running_cache_at = 0.0
        # Processo devolvido pelo clique em Executar (ou pelo reabrir da atualizacao).
        self._launched_handles: dict[str, object] = {}
        self._launched_lock = threading.Lock()
        self._force_stop_id: str | None = None
        self._force_stop_error = ""
        self._force_stop_error_app: str | None = None
        self.app_job_busy = False
        self.app_job_app_id: str | None = None
        self.app_job_progress: float | None = None
        self.app_job_message = ""
        self.detail_notice = ""
        self.detail_notice_app_id: str | None = None
        self._exiting = False
        self._tray: TrayController | None = None
        # None ate a bandeja responder. False: as duas falharam e o X encerra.
        self._tray_started: bool | None = None
        self.run_error = ""
        self.opening_app_id: str | None = None

        self.sidebar_holder = ft.Container()
        self.content_holder = ft.Container(
            expand=True,
            padding=28,
            clip_behavior=ft.ClipBehavior.HARD_EDGE,
        )
        self.root_row = ft.Row(
            expand=True,
            spacing=0,
            controls=[
                self.sidebar_holder,
                ft.Container(width=1, bgcolor="#22332B"),
                self.content_holder,
            ],
        )

        self._setup_page()
        self._apply_startup_preference()
        self._show_sync_screen()
        # Antes das threads: abrir as 10:00 ou depois grava o dia e o loop
        # nao pode disparar o botao quando a carga inicial soltar o sync.
        self._record_auto_check_on_open(sao_paulo_now())
        self._record_suite_open()
        self.page.run_thread(lambda: self._sync_catalog_worker(True))
        self.page.run_thread(self._auto_catalog_check_loop)
        self.page.run_thread(self._tip_loop)

    # ------------------------------------------------------------------
    def _setup_page(self) -> None:
        self.page.title = config.APP_NAME
        self.page.window.width = 1180
        self.page.window.height = 760
        self.page.window.min_width = 900
        self.page.window.min_height = 600
        self.page.window.maximized = True
        self.page.bgcolor = config.COLOR_BG
        self.page.theme_mode = ft.ThemeMode.DARK
        self.page.theme = ft.Theme(color_scheme_seed=config.COLOR_PRIMARY)
        self.page.padding = 0
        icon_path = config.resolve_window_icon()
        if icon_path is not None:
            self.page.window.icon = str(icon_path)
        if sys.platform.startswith("win"):
            self.page.window.on_event = self._on_window_event
            self._tray = TrayController(on_show=self._show_from_tray, on_quit=self._quit_app)
            self._note_tray_started(self._tray.start())
            # Com bandeja, o X esconde. Sem bandeja nao ha menu Sair: o X encerra.
            self.page.window.prevent_close = self._prevent_close_with_tray()
        self.page.add(self.root_row)
        if self.can_publish and hasattr(ft, "FilePicker"):
            picker = ft.FilePicker()
            self._file_picker = picker
            services = getattr(self.page, "services", None)
            if services is not None:
                try:
                    services.append(picker)
                except Exception:
                    pass
            else:
                overlay = getattr(self.page, "overlay", None)
                if overlay is not None:
                    overlay.append(picker)
        if sys.platform.startswith("win"):
            try:
                self.page.update()
            except Exception:
                pass
            try:
                self.page.run_task(self._reapply_prevent_close)
            except Exception:
                close_boot_splash()

    async def _reapply_prevent_close(self) -> None:
        try:
            try:
                await self.page.window.wait_until_ready_to_show()
            except Exception:
                pass
            self.page.window.prevent_close = self._prevent_close_with_tray()
            self.page.window.on_event = self._on_window_event
            await self._present_maximized_in_front()
        finally:
            # A janela ja foi pedida. O splash do bootloader fica por cima
            # ate aqui, e some quando o Flet esta pronto para aparecer.
            close_boot_splash()

    async def _present_maximized_in_front(self) -> None:
        """Maximiza e traz para a frente. Usado na abertura e ao voltar da bandeja."""
        try:
            self._apply_shown_maximized()
            self.page.update()
            await self.page.window.to_front()
        except Exception:
            pass
        self._raise_shown_window()
        try:
            # O update do Flet aplica o show depois; a segunda subida cobre essa corrida.
            self.page.run_task(self._raise_shown_window_later)
        except Exception:
            pass

    def _on_window_event(self, e) -> None:
        if self._exiting:
            return
        kind = _window_event_name(e)
        if kind == "MAXIMIZE":
            self.page.window.maximized = True
            return
        if kind == "UNMAXIMIZE":
            # O proximo update reenvia maximized. Sem isso, restaurar maximiza de novo.
            self.page.window.maximized = False
            return
        if kind == "CLOSE":
            if self._prevent_close_with_tray():
                self._hide_to_tray()
            else:
                self._quit_app()
        elif kind == "MINIMIZE":
            # Janela minimizada nao esta maximizada. Limpar evita um maximize no update.
            self.page.window.maximized = False
            self._minimize_window()
        elif kind == "FOCUS":
            self._recheck_running_on_focus()

    def _minimize_window(self) -> None:
        """Minimiza de verdade e permanece na barra de tarefas.

        Nao esconde a janela e nao manda para a bandeja. O X continua em
        ``_hide_to_tray``.
        """
        try:
            self.page.window.skip_task_bar = False
            self.page.window.minimized = True
            self.page.update()
        except Exception:
            pass

    def _hide_to_tray(self) -> None:
        try:
            self.page.window.prevent_close = True
            self.page.window.visible = False
            self.page.window.skip_task_bar = True
            self.page.window.minimized = True
            self.page.update()
        except Exception:
            pass

    def _apply_shown_maximized(self) -> None:
        """Mostra a janela maximizada. Minimizar segue na barra. O X segue a bandeja, se ela subiu."""
        window = self.page.window
        reveal = (not window.visible) or bool(window.minimized)
        window.visible = True
        window.skip_task_bar = False
        window.prevent_close = self._prevent_close_with_tray()
        window.minimized = False
        # Flag preso em True nao gera diff: o Flet nao chama maximize. Solta e reaplica.
        if reveal and getattr(window, "maximized", False):
            window.maximized = False
            self.page.update()
        window.maximized = True

    def _show_from_tray(self) -> None:
        try:
            self.page.run_task(self._show_from_tray_async)
        except Exception:
            try:
                self._apply_shown_maximized()
                self.page.update()
            except Exception:
                pass
            self._raise_shown_window()
            self._recheck_running_on_focus()

    async def _show_from_tray_async(self) -> None:
        await self._present_maximized_in_front()
        self._recheck_running_on_focus()

    def _raise_shown_window(self) -> None:
        """Depois de maximizar, coloca a janela na frente das outras."""
        try:
            raise_main_window(config.APP_NAME)
        except Exception:
            pass

    async def _raise_shown_window_later(self) -> None:
        await asyncio.sleep(0.2)
        window = self.page.window
        if self._exiting or not window.visible or window.minimized:
            return
        self._raise_shown_window()

    def _record_suite_open(self) -> None:
        """Grava abriu_suite. O envio das linhas antigas espera o catalogo."""
        try:
            self._telemetry_prefix = note_open_mark()
            record_event(acao="abriu_suite", app="suite", versao=config.APP_VERSION)
        except Exception:
            pass

    def _telemetry_folder_url(self) -> str:
        info = getattr(self.catalog, "telemetria", None)
        return telemetry_folder_url(info)

    def _flush_telemetry_on_open(self) -> None:
        if getattr(self, "_telemetry_open_flushed", False):
            return
        self._telemetry_open_flushed = True
        try:
            send_pending(
                self._telemetry_folder_url(),
                only_prefix=getattr(self, "_telemetry_prefix", b"") or b"",
            )
        except Exception:
            pass

    def _flush_telemetry(self) -> None:
        try:
            send_pending(self._telemetry_folder_url())
        except Exception:
            pass

    def _flush_telemetry_after_auto_check(self) -> None:
        """Depois da checagem das 10:00. Sem linhas locais, nao chama a rede."""
        try:
            if not has_unsent_telemetry():
                return
            send_pending(self._telemetry_folder_url())
        except Exception:
            pass

    def _note_tray_started(self, started: object) -> None:
        """Guarda o retorno de ``TrayController.start``.

        True/False valem como vieram. None e o retorno atual da bandeja:
        o sucesso real fica em ``started`` (Win32 ou pystray).
        """
        if isinstance(started, bool):
            self._tray_started = started
            return
        tray = self._tray
        self._tray_started = bool(getattr(tray, "started", False))

    def _prevent_close_with_tray(self) -> bool:
        """True: o X esconde na bandeja. False: a bandeja nao subiu e o X encerra."""
        flag = getattr(self, "_tray_started", None)
        if flag is None:
            return True
        return bool(flag)

    def _quit_app(self) -> None:
        self._exiting = True
        if self._tray is not None:
            self._tray.stop()
        try:
            self.page.run_task(self._destroy_window)
        except Exception:
            os._exit(0)

    async def _destroy_window(self) -> None:
        try:
            self.page.window.prevent_close = False
            self.page.update()
            await self.page.window.destroy()
        except Exception:
            os._exit(0)

    def _apply_startup_preference(self) -> None:
        if startup_supported():
            set_start_with_windows(self.preferences.get_start_with_windows())

    def _toggle_startup(self, enabled: bool) -> None:
        self.preferences.set_start_with_windows(enabled)
        err = set_start_with_windows(enabled) if startup_supported() else ""
        if err:
            self.sync_message = err
            self.sync_catalog_failure = False
            self.sync_from_cache = False
            self.sync_detail_open = False
        self._render()

    def _show_sync_screen(self) -> None:
        self._sync_screen_visible = True
        self.sidebar_holder.content = ft.Container(
            width=260,
            bgcolor=config.COLOR_SURFACE,
            padding=12,
            content=ft.Column(
                controls=[
                    ft.Text(config.APP_NAME, weight=ft.FontWeight.BOLD, color=config.COLOR_TEXT),
                    ft.Text("Sincronizando...", size=12, color="#8AA797"),
                ]
            ),
        )
        self.content_holder.content = ft.Column(
            expand=True,
            alignment=ft.MainAxisAlignment.CENTER,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            spacing=16,
            controls=[
                ft.ProgressBar(
                    value=bar_value(self.sync_progress),
                    width=320,
                    color=config.COLOR_ACCENT,
                    bgcolor="#0A0F0C",
                ),
                ft.Text(
                    "Sincronizando catalogo com SharePoint...",
                    size=18,
                    weight=ft.FontWeight.BOLD,
                    color=config.COLOR_TEXT,
                ),
                ft.Text(
                    progress_label(self.sync_progress, self.sync_status)
                    or "Pode abrir uma janela de login (WebLogin).",
                    size=13,
                    color="#8AA797",
                ),
            ],
        )
        self.page.update()

    def _reset_catalog_sync_banner(self) -> None:
        self.sync_message = ""
        self.sync_from_cache = False
        self.sync_catalog_failure = False
        self.sync_detail_open = False

    def _remember_catalog_sync_failure(self, message: str, *, from_cache: bool) -> None:
        """Guarda o texto longo. A home mostra a frase curta com o detalhe fechado."""
        self.sync_message = message
        self.sync_from_cache = bool(from_cache)
        self.sync_catalog_failure = True
        self.sync_detail_open = False

    def _toggle_sync_detail(self, _e=None) -> None:
        self.sync_detail_open = not bool(getattr(self, "sync_detail_open", False))
        self._render()

    def _sync_catalog_worker(self, initial: bool = False, *, automatic: bool = False) -> None:
        self.sync_busy = True
        if automatic:
            # Dia em que a checagem comecou, mesmo se o SharePoint passar da meia-noite.
            self._auto_check_day = local_day(sao_paulo_now())
        try:
            provider = SharePointCatalogProvider()
            try:
                result = provider.sync(progress=self._on_sync_progress)
            except Exception:
                result = None
            if result is None:
                # Excecao: nao troca o catalogo. A checagem automatica conta o dia
                # para nao repetir em loop.
                self._remember_catalog_sync_failure(
                    "Falha ao buscar atualizacoes.",
                    from_cache=False,
                )
                self._finish_catalog_sync(show_notice=False, automatic=automatic)
                if initial:
                    self._flush_telemetry_on_open()
                return
            # Abertura sempre aplica o resultado. Fora dela, aplica se deu certo
            # ou se ainda nao ha apps; falha com catalogo carregado mantem o atual.
            if result.ok or initial or not self.catalog.apps:
                self.catalog = result.catalog
                self._apply_gerencia_filter()
            if result.ok:
                self._reset_catalog_sync_banner()
            elif automatic:
                self._remember_catalog_sync_failure(
                    "Falha ao buscar atualizacoes.",
                    from_cache=result.from_cache,
                )
            else:
                self._remember_catalog_sync_failure(
                    result.message or "Falha ao buscar atualizacoes.",
                    from_cache=result.from_cache,
                )
            if initial:
                self.selected_id = None
                self.selected_setor = None
                self.show_favorites = False
                self.show_links = False
            show_notice = (not initial) and result.ok
            if show_notice and automatic and not self._window_shows_sync_notice():
                show_notice = False
            self._reload_tips()
            self._finish_catalog_sync(show_notice=show_notice, automatic=automatic)
            if initial:
                self._flush_telemetry_on_open()
        except Exception:
            was_button = self.check_updates_busy
            self.check_updates_busy = False
            if was_button:
                try:
                    self._render()
                except Exception:
                    pass
            self._release_catalog_sync()
            if initial:
                self._flush_telemetry_on_open()
            raise
        finally:
            if automatic:
                self._flush_telemetry_after_auto_check()

    def _finish_catalog_sync(self, *, show_notice: bool, automatic: bool) -> None:
        if automatic and self._auto_check_day:
            self.preferences.set_last_auto_catalog_check(self._auto_check_day)
        self.sync_progress = None
        self.sync_status = ""
        # A carga inicial nao anima o botao. O sync das 10:00 solta a
        # animacao nesta pintura, ainda com o lock, para nao repetir.
        self.check_updates_busy = False
        try:
            if show_notice:
                # So na sidebar, debaixo do botao. Nao entra em Publicar nem Estrutura.
                self._sync_notice_gen += 1
                token = self._sync_notice_gen
                self.sync_notice = progress_label(1.0, "Catalogo sincronizado.")
                self._render()
                self.page.run_thread(lambda: self._clear_sync_notice(token))
            else:
                self.sync_notice = ""
                self._render()
        finally:
            # Solta so depois da UI, para a checagem das 10:00 nao entrar no meio.
            self._release_catalog_sync()

    def _release_catalog_sync(self) -> None:
        lock = getattr(self, "_catalog_sync_lock", None)
        if lock is None:
            self.sync_busy = False
            return
        with lock:
            self.sync_busy = False

    def _window_shows_sync_notice(self) -> bool:
        return window_shows_catalog_notice(getattr(self.page, "window", None))

    def _on_sync_progress(self, pct: float, msg: str) -> None:
        self.sync_progress = pct
        self.sync_status = msg
        # So a tela cheia da abertura. Publicar/Estrutura e o restante nao recebem a frase.
        if not getattr(self, "_sync_screen_visible", False):
            return
        try:
            content = self.content_holder.content
            if content is self._catalog_shell:
                return
            if not isinstance(content, ft.Column) or len(content.controls) < 3:
                return
            bar = content.controls[0]
            if not isinstance(bar, ft.ProgressBar):
                return
            bar.value = bar_value(pct)
            content.controls[2] = ft.Text(
                progress_label(pct, msg),
                size=13,
                color="#8AA797",
            )
            self.page.update()
        except Exception:
            pass

    def _clear_sync_notice(self, token: int) -> None:
        time.sleep(2.5)
        if token != self._sync_notice_gen or self.sync_busy or self._exiting:
            return
        self.sync_notice = ""
        try:
            self._render()
        except Exception:
            pass

    def _reload_tips(self) -> None:
        """Recarrega o ciclo se o arquivo local mudou. Falha nao vira banner."""
        try:
            tips = load_local_tips()
        except Exception:
            return
        signature = tuple((item.titulo, item.texto) for item in tips)
        if signature == getattr(self, "_tips_signature", None) and getattr(self, "_tip_cycle", None) is not None:
            return
        self._tips_signature = signature
        if not tips:
            self._tip_cycle = None
            self._current_tip = None
            return
        self._tip_cycle = TipCycle(tips)
        self._current_tip = self._tip_cycle.current()

    def _tip_loop(self) -> None:
        """Um minuto por dica, enquanto o processo estiver aberto."""
        while not self._exiting:
            if not self._interruptible_sleep(TIP_ROTATE_SECONDS):
                return
            cycle = getattr(self, "_tip_cycle", None)
            if cycle is None:
                continue
            try:
                self._current_tip = cycle.advance()
            except Exception:
                continue
            self._schedule_tip_refresh()

    def _schedule_tip_refresh(self) -> None:
        """Pinta a dica nova na hora, no loop da pagina.

        No Flet 0.85, update chamado da thread do timer so aparece no proximo clique.
        """
        if self._exiting:
            return
        if not self._home_is_current() or getattr(self, "_sync_screen_visible", False):
            return
        page = getattr(self, "page", None)
        run_task = getattr(page, "run_task", None) if page is not None else None
        if callable(run_task):
            try:
                run_task(self._refresh_tip_on_page)
                return
            except Exception:
                pass
        self._paint_current_tip()

    async def _refresh_tip_on_page(self) -> None:
        self._paint_current_tip()

    def _paint_current_tip(self) -> None:
        """Atualiza so o balao. Nao remonta a janela."""
        if self._exiting:
            return
        if not self._home_is_current() or getattr(self, "_sync_screen_visible", False):
            return
        balloon = getattr(self, "_home_tip_balloon", None)
        tip = getattr(self, "_current_tip", None)
        if balloon is None or tip is None:
            return
        try:
            apply_tip(balloon, tip, self._open_tip_link)
        except Exception:
            return
        try:
            balloon.update()
            return
        except Exception:
            pass
        update = getattr(getattr(self, "page", None), "update", None)
        if not callable(update):
            return
        try:
            update()
        except Exception:
            pass

    def _home_is_current(self) -> bool:
        return (
            self.selected_id is None
            and self.selected_setor is None
            and not self.show_favorites
            and not self.show_publish
            and not getattr(self, "show_links", False)
        )

    def _open_tip_link(self, url: str) -> None:
        """Igual ao tutorial: so https, UrlLauncher awaited, falha nao quebra."""
        open_https_url(self.page, url)

    def _check_updates(self) -> None:
        self._start_catalog_sync(automatic=False)

    def _start_catalog_sync(self, *, automatic: bool) -> bool:
        """Mesmo sync do botao Buscar atualizacoes. Nao baixa o instalador do Suite."""
        lock = getattr(self, "_catalog_sync_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._catalog_sync_lock = lock
        with lock:
            if self.sync_busy or self._exiting:
                return False
            self.sync_busy = True
            self.check_updates_busy = True
            self._reset_catalog_sync_banner()
            self.sync_notice = ""
            self._sync_notice_gen += 1
        self._render()
        self.page.run_thread(
            lambda: self._sync_catalog_worker(False, automatic=automatic)
        )
        return True

    def _record_auto_check_on_open(self, now: datetime) -> None:
        """Abertura as 10:00 ou depois marca o dia e nao sincroniza.

        A abertura ja baixou o catalog.json. Antes das 10:00 o dia fica
        em branco para a passagem do relogio sincronizar uma vez.
        """
        day = auto_check_day_on_open(now)
        if not day:
            return
        self.preferences.set_last_auto_catalog_check(day)

    def _auto_catalog_check_loop(self) -> None:
        """10:00 em America/Sao_Paulo, so se o processo ja estava aberto antes.

        O dia da abertura ja foi gravado em ``__init__``, antes desta thread.
        Abrir as 10:00:00 ou depois nao busca de novo e nao anima o botao.
        """
        while not self._exiting:
            action = self._consider_auto_catalog_check(sao_paulo_now())
            if action == "stop":
                return
            if action in {"started", "busy"}:
                if not self._interruptible_sleep(0.25):
                    return
                continue
            last = self.preferences.get_last_auto_catalog_check()
            wait = seconds_until_auto_check(last, sao_paulo_now())
            slice_s = wait if wait < WAIT_SLICE_SECONDS else WAIT_SLICE_SECONDS
            if slice_s <= 0:
                slice_s = 0.25
            if not self._interruptible_sleep(slice_s):
                return

    def _consider_auto_catalog_check(self, now: datetime) -> str:
        if self._exiting:
            return "stop"
        if self.sync_busy:
            return "busy"
        last = self.preferences.get_last_auto_catalog_check()
        if not catalog_check_is_due(last, now):
            return "wait"
        if self._start_catalog_sync(automatic=True):
            return "started"
        return "busy"

    def _interruptible_sleep(self, seconds: float) -> bool:
        end = time.monotonic() + max(0.0, seconds)
        while time.monotonic() < end:
            if self._exiting:
                return False
            time.sleep(min(0.25, max(0.0, end - time.monotonic())))
        return not self._exiting

    # ------------------------------------------------------------------
    def _apply_gerencia_filter(self) -> None:
        gid = self.selected_gerencia_id
        if gid and self.catalog.gerencia_by_id(gid) is None:
            gid = ""
            self.selected_gerencia_id = ""
            self.preferences.set_gerencia_id("")
        self.view_catalog = self.catalog.filter_for_gerencia(gid)
        self.apps = self.view_catalog.apps
        self.apps_by_id = {app.id: app for app in self.apps}

    def _favorite_ids(self) -> set[str]:
        return set(self.favorites.list_ids())

    def _visible_favorite_apps(self) -> list[AppInfo]:
        """Apps favoritos visiveis, na ordem gravada em favorites.json."""
        by_id = {app.id: app for app in self.apps}
        store = getattr(self, "favorites", None)
        if store is None:
            return []
        try:
            ids = store.list_ids()
        except Exception:
            return []
        return [by_id[aid] for aid in ids if aid in by_id]

    def _has_visible_favorites(self) -> bool:
        return bool(self._visible_favorite_apps())

    def _visible_favorite_links(self):
        """Links marcados que ainda estao no links.json valido."""
        try:
            groups = load_local_links()
        except Exception:
            return []
        try:
            return visible_favorite_links(groups, self._link_favorite_urls())
        except Exception:
            return []

    def _favorites_menu_visible(self) -> bool:
        """Item Favoritos: aplicativo visivel no filtro ou link marcado ainda no arquivo."""
        if self._has_visible_favorites():
            return True
        return bool(self._visible_favorite_links())

    def _gerencia_atual(self):
        if not self.selected_gerencia_id:
            return None
        return self.catalog.gerencia_by_id(self.selected_gerencia_id)

    def _update_available(self) -> bool:
        suite = self.catalog.suite
        if not suite.available:
            return False
        return is_newer_version(suite.versao, config.APP_VERSION)

    def _installed_paths(self) -> dict[str, str]:
        paths: dict[str, str] = {}
        for app in self.apps:
            state = self.storage.get_state(app.id)
            if state.local_path:
                paths[app.id] = state.local_path
        return paths

    def _refresh_running(self, *, force: bool = False) -> None:
        now = time.monotonic()
        if not force and (now - self._running_cache_at) < 2.5:
            return
        paths = self._installed_paths()
        if not paths:
            self._running_pids = {}
            self._running_cache_at = now
            return
        snapshot = snapshot_processes()
        self._running_pids = running_catalog_map(paths, snapshot)
        self._running_cache_at = now

    def _this_app_running(self, app_id: str) -> bool:
        self._refresh_running()
        return bool(self._running_pids.get(app_id))

    def _running_app_ids(self) -> set[str]:
        pids = getattr(self, "_running_pids", None) or {}
        return {app_id for app_id, rows in pids.items() if rows}

    def _recheck_running_on_focus(self) -> None:
        """A janela ganhou foco. Reconfere o que a tela ainda trata como em execucao.

        Sem timer. Se o processo sumiu, a proxima pintura tira o texto e
        libera Executar e os outros botoes travados so por isso.
        """
        if getattr(self, "_exiting", False):
            return
        shown = self._running_app_ids()
        if not shown and not self._running_text_is_stale():
            return
        self._refresh_running(force=True)
        self._publish_running_recheck(shown)

    def _running_text_is_stale(self) -> bool:
        if getattr(self, "run_error", "") != _ALREADY_RUNNING_ERROR:
            return False
        selected = getattr(self, "selected_id", None)
        pids = getattr(self, "_running_pids", None) or {}
        return not (selected and pids.get(selected))

    def _clear_stale_running_text(self) -> bool:
        if not self._running_text_is_stale():
            return False
        self.run_error = ""
        return True

    def _publish_running_recheck(self, shown: set[str]) -> None:
        cleared = self._clear_stale_running_text()
        if shown != self._running_app_ids() or cleared:
            self._render()

    def _remember_launched(self, running) -> None:
        """Guarda o processo que o Suite abriu e solta a trava quando ele sair."""
        app_id = str(getattr(running, "app_id", "") or "")
        if not app_id or not _launched_can_wait(running):
            return
        handles, lock = self._launched_state()
        with lock:
            handles[app_id] = running
        self.page.run_thread(lambda: self._on_launched_process_exit(running))

    def _launched_state(self) -> tuple[dict[str, object], threading.Lock]:
        handles = getattr(self, "_launched_handles", None)
        lock = getattr(self, "_launched_lock", None)
        if not isinstance(handles, dict):
            handles = {}
            self._launched_handles = handles
        if lock is None:
            lock = threading.Lock()
            self._launched_lock = lock
        return handles, lock

    def _suite_started(self, app_id: str):
        """Processo que o Executar desta Suite ainda mantem vivo. Sem varredura."""
        handles, lock = self._launched_state()
        with lock:
            running = handles.get(app_id)
        if not _launched_alive(running):
            return None
        return running

    def _force_stop_ready(self, app: AppInfo) -> bool:
        if self.app_job_busy or self.update_busy or self.opening_app_id:
            return False
        if getattr(self, "_force_stop_id", None):
            return False
        if self._suite_started(app.id) is None:
            return False
        return True

    def _request_force_stop(self, app: AppInfo) -> None:
        """Acao explicita. Nao varre a cada segundo e nao entra no fluxo de atualizar.

        Planilha pede confirmacao: encerrar o Excel fecha todas as janelas.
        Os outros apps seguem direto. Atualizar planilha nao passa por aqui.
        """
        if not self._force_stop_ready(app):
            return
        if is_spreadsheet_target(app=app):
            self._confirm_dialog(
                EXCEL_FORCE_STOP_TITLE,
                excel_force_stop_body(),
                lambda: self._begin_force_stop(app),
            )
            return
        self._begin_force_stop(app)

    def _begin_force_stop(self, app: AppInfo) -> None:
        if not self._force_stop_ready(app):
            return
        self._force_stop_id = app.id
        self._clear_force_stop_error(app.id)
        self.run_error = ""
        if self.detail_notice_app_id == app.id:
            self.detail_notice = ""
            self.detail_notice_app_id = None
        self._render()
        self.page.run_thread(lambda: self._force_stop_worker(app))

    def _note_force_stop_error(self, app: AppInfo, message: str) -> None:
        self._force_stop_error = message
        self._force_stop_error_app = app.id
        self.run_error = message
        self._set_detail_notice(app.id, message)

    def _clear_force_stop_error(self, app_id: str | None = None) -> None:
        if app_id is not None and getattr(self, "_force_stop_error_app", None) not in {None, app_id}:
            return
        self._force_stop_error = ""
        self._force_stop_error_app = None

    def _force_stop_worker(self, app: AppInfo) -> None:
        try:
            running = self._suite_started(app.id)
            pid = _launched_pid(running)
            if running is None or not pid:
                self._note_force_stop_error(
                    app, "Nao ha processo iniciado pela Suite para encerrar."
                )
                return
            err = terminate_pids([pid])
            if err:
                self._note_force_stop_error(app, err)
                return
            self._clear_force_stop_error(app.id)
            self.run_error = ""
            try:
                self._refresh_running(force=True)
            except Exception:
                pass
        except Exception as exc:
            self._note_force_stop_error(app, f"Nao foi possivel encerrar o processo: {exc}")
        finally:
            if getattr(self, "_force_stop_id", None) == app.id:
                self._force_stop_id = None
            self._render()

    def _forget_launched_if_current(self, app_id: str, running) -> bool:
        handles, lock = self._launched_state()
        with lock:
            if handles.get(app_id) is not running:
                return False
            del handles[app_id]
            return True

    def _on_launched_process_exit(self, running) -> None:
        """O processo que o Executar abriu terminou.

        Vale so para o handle que o Suite mesmo iniciou. Se a varredura
        ainda ve o app, a saida de um launcher curto nao libera a trava.
        O foco da janela segue como respaldo.
        """
        try:
            _wait_launched(running)
        except Exception:
            return
        try:
            started = float(getattr(running, "started_at", 0) or 0)
            duracao = max(0, int(round(time.monotonic() - started))) if started else 0
            record_event(
                acao="encerrou",
                app=str(getattr(running, "app_id", "") or ""),
                versao=str(getattr(running, "versao", "") or ""),
                duracao_s=duracao,
            )
        except Exception:
            pass
        if getattr(self, "_exiting", False):
            return
        app_id = str(getattr(running, "app_id", "") or "")
        if not self._forget_launched_if_current(app_id, running):
            return
        self._clear_force_stop_error(app_id)
        shown = self._running_app_ids()
        self._refresh_running(force=True)
        # Launcher curto pode morrer e deixar o app filho. Se a varredura
        # ainda ve este id, o conjunto nao perde o app e a trava continua.
        self._publish_running_recheck(shown)

    def _running_app_names(self) -> str:
        self._refresh_running()
        names: list[str] = []
        for app_id, pids in self._running_pids.items():
            if not pids:
                continue
            app = self.apps_by_id.get(app_id)
            names.append(app.nome if app is not None else app_id)
        return ", ".join(names)

    # ------------------------------------------------------------------
    def _leave_app_screen(self) -> None:
        self.show_tutorial = False
        self.show_feedback = False
        self._feedback_screen = None
        self._feedback_subject_id = ""
        self.run_error = ""
        self.detail_notice = ""
        self.detail_notice_app_id = None
        if not self.app_job_busy:
            self.app_job_message = ""
            self.app_job_progress = None
            self.app_job_app_id = None

    def _set_detail_notice(self, app_id: str, message: str) -> None:
        if self.selected_id != app_id:
            return
        self.detail_notice_app_id = app_id
        self.detail_notice = (message or "").strip()

    def _detail_work_message(self, app_id: str) -> str:
        if self.app_job_app_id == app_id and (self.app_job_busy or (self.app_job_message or "").strip()):
            return self.app_job_message
        if self.detail_notice_app_id == app_id:
            return self.detail_notice
        if self.selected_id == app_id:
            return self.run_error
        return ""

    def _go_home(self) -> None:
        self._leave_app_screen()
        self.selected_id = None
        self.selected_setor = None
        self.show_favorites = False
        self.show_links = False
        self.show_publish = False
        self._render()

    def _go_favorites(self) -> None:
        self._leave_app_screen()
        self.selected_id = None
        self.selected_setor = None
        self.show_favorites = True
        self.show_links = False
        self.show_publish = False
        self._render()

    def _go_links(self) -> None:
        if not self._links_menu_visible():
            self.show_links = False
            self._render()
            return
        self._leave_app_screen()
        self.selected_id = None
        self.selected_setor = None
        self.show_favorites = False
        self.show_links = True
        self.show_publish = False
        self._render()

    def _links_menu_visible(self) -> bool:
        try:
            return links_menu_visible(self.catalog)
        except Exception:
            return False

    def _go_publish(self) -> None:
        if not self.can_publish:
            return
        self._leave_app_screen()
        self.selected_id = None
        self.selected_setor = None
        self.show_favorites = False
        self.show_links = False
        self.show_publish = True
        fp = fingerprint_cache_file()
        if not self.publish_form.fingerprint:
            self.publish_form.fingerprint = fp
        if not self.structure.fingerprint or not self.structure.dirty:
            self.structure = structure_from_catalog(self.catalog, fp or self.publish_form.fingerprint)
        self._refresh_publish_folders()
        self._render()

    def _catalog_tab(self, tab: str) -> None:
        if not self.can_publish:
            return
        if tab == "estrutura":
            self.catalog_tab = "estrutura"
        elif tab == "links":
            self.catalog_tab = "links"
            self._ensure_links_form()
        elif tab == "dicas":
            self.catalog_tab = "dicas"
            self._ensure_dicas_form()
        elif tab == "feedback":
            self.catalog_tab = "feedback"
            self._ensure_feedback_form()
        elif tab == "telemetria":
            self.catalog_tab = "telemetria"
            self._ensure_telemetria_form()
        else:
            self.catalog_tab = "publish"
        self._render()

    def _ensure_dicas_form(self) -> None:
        form = getattr(self, "dicas", None)
        if form is None or form.fingerprint or form.busy:
            return
        self._fill_dicas_from_catalog()

    def _fill_dicas_from_catalog(self) -> None:
        form = self.dicas
        info = self.catalog.dicas
        form.url = info.url
        form.versao = info.versao
        form.dest_folder = config.PUBLISH_FOLDER_URL
        form.local_path = ""
        form.local_name = ""
        form.pairs = [(item.titulo, item.texto) for item in load_local_tips()] if info.url else []
        form.fingerprint = self.publish_form.fingerprint or fingerprint_cache_file()
        form.busy = False
        form.conflict = False
        form.notice = ""
        form.notice_ok = False
        form.progress = None
        form.hold_scroll = False
        if not form.message:
            form.message = ""

    def _dicas_field(self, key: str, value: str) -> None:
        form = self.dicas
        if key == "url":
            had_file = form.has_file
            form.url = value or ""
            form.notice = ""
            form.notice_ok = False
            if had_file != form.has_file:
                self._render()
            return
        if key == "dest_folder":
            form.dest_folder = value or ""
            return
        if key == "adicionar":
            form.pairs.append(("", ""))
            self._render()
            return
        if key.startswith("remover:"):
            try:
                idx = int(key.split(":", 1)[1])
            except ValueError:
                return
            if 0 <= idx < len(form.pairs):
                del form.pairs[idx]
            self._render()
            return
        if key.startswith("titulo:") or key.startswith("texto:"):
            try:
                idx = int(key.split(":", 1)[1])
            except ValueError:
                return
            if idx < 0 or idx >= len(form.pairs):
                return
            titulo, texto = form.pairs[idx]
            if key.startswith("titulo:"):
                form.pairs[idx] = (value or "", texto)
            else:
                form.pairs[idx] = (titulo, value or "")
            return

    def _catalog_forms_busy(self) -> bool:
        dicas = getattr(self, "dicas", None)
        links = getattr(self, "links_form", None)
        feedback = getattr(self, "feedback_form", None)
        telemetria = getattr(self, "telemetria_form", None)
        return bool(
            getattr(self.publish_form, "busy", False)
            or getattr(self.structure, "busy", False)
            or (dicas is not None and getattr(dicas, "busy", False))
            or (links is not None and getattr(links, "busy", False))
            or (feedback is not None and getattr(feedback, "busy", False))
            or (telemetria is not None and getattr(telemetria, "busy", False))
        )

    def _ensure_links_form(self) -> None:
        form = getattr(self, "links_form", None)
        if form is None or form.fingerprint or form.busy:
            return
        self._fill_links_from_catalog()

    def _fill_links_from_catalog(self) -> None:
        form = self.links_form
        info = self.catalog.links
        form.url = info.url
        form.versao = info.versao
        form.dest_folder = config.PUBLISH_FOLDER_URL
        form.local_path = ""
        form.local_name = ""
        form.groups = drafts_from_groups(load_local_links()) if info.url else []
        form.fingerprint = self.publish_form.fingerprint or fingerprint_cache_file()
        form.busy = False
        form.conflict = False
        form.notice = ""
        form.notice_ok = False
        form.progress = None
        form.hold_scroll = False
        if not form.message:
            form.message = ""

    def _links_index(self, token: str) -> int | None:
        try:
            return int(token)
        except ValueError:
            return None

    def _links_pair(self, token: str) -> tuple[int, int] | None:
        left, sep, right = token.partition(":")
        if not sep:
            return None
        gi = self._links_index(left)
        ii = self._links_index(right)
        if gi is None or ii is None:
            return None
        return gi, ii

    def _links_field(self, key: str, value: str) -> None:
        form = self.links_form
        groups = form.groups
        if key == "url":
            had_file = form.has_file
            form.url = value or ""
            form.notice = ""
            form.notice_ok = False
            if had_file != form.has_file:
                self._render()
            return
        if key == "dest_folder":
            form.dest_folder = value or ""
            return
        if key == "adicionar_grupo":
            add_group(groups)
            self._render()
            return
        if key.startswith("subir_grupo:"):
            gi = self._links_index(key.split(":", 1)[1])
            if gi is not None and move_group(groups, gi, -1):
                self._render()
            return
        if key.startswith("descer_grupo:"):
            gi = self._links_index(key.split(":", 1)[1])
            if gi is not None and move_group(groups, gi, 1):
                self._render()
            return
        if key.startswith("remover_grupo:"):
            gi = self._links_index(key.split(":", 1)[1])
            if gi is not None:
                remove_group(groups, gi)
                self._render()
            return
        if key.startswith("grupo_item:"):
            pair = self._links_pair(key.split(":", 1)[1])
            if pair is not None and relocate_item(groups, pair[0], pair[1], value or ""):
                self._render()
            return
        if key.startswith("grupo:"):
            gi = self._links_index(key.split(":", 1)[1])
            if gi is not None:
                set_group_title(groups, gi, value or "")
            return
        if key.startswith("adicionar:"):
            gi = self._links_index(key.split(":", 1)[1])
            if gi is not None:
                add_item(groups, gi)
                self._render()
            return
        if key.startswith("subir:"):
            pair = self._links_pair(key.split(":", 1)[1])
            if pair is not None and move_item(groups, pair[0], pair[1], -1):
                self._render()
            return
        if key.startswith("descer:"):
            pair = self._links_pair(key.split(":", 1)[1])
            if pair is not None and move_item(groups, pair[0], pair[1], 1):
                self._render()
            return
        if key.startswith("remover:"):
            pair = self._links_pair(key.split(":", 1)[1])
            if pair is not None:
                remove_item(groups, pair[0], pair[1])
                self._render()
            return
        if key.startswith("titulo:") or key.startswith("descricao:") or key.startswith("link:"):
            field_name, _, rest = key.partition(":")
            pair = self._links_pair(rest)
            if pair is None:
                return
            item_field = {"titulo": "titulo", "descricao": "descricao", "link": "url"}[field_name]
            set_item_field(groups, pair[0], pair[1], item_field, value or "")
            return

    def _links_save(self) -> None:
        if not self.can_publish or self._catalog_forms_busy():
            return
        if not self.links_form.has_file:
            self.links_form.message = "Selecione ou adicione o links.json."
            self.links_form.notice = ""
            self.links_form.notice_ok = False
            self._render()
            return
        self.links_form.busy = True
        self.links_form.conflict = False
        self.links_form.hold_scroll = True
        self.links_form.notice = ""
        self.links_form.notice_ok = False
        self.links_form.message = "Salvando links..."
        self.links_form.progress = -1.0
        self._render()
        self.page.run_thread(self._links_save_worker)

    def _on_links_progress(self, pct: float, msg: str) -> None:
        self.links_form.hold_scroll = True
        self.links_form.progress = pct
        self.links_form.message = msg
        if self._confirm_open:
            return
        try:
            self._render()
        except Exception:
            pass

    def _links_save_worker(self) -> None:
        result = save_links(
            self.links_form,
            expected_fingerprint=self.links_form.fingerprint or self.publish_form.fingerprint,
            progress=self._on_links_progress,
        )
        self.links_form.busy = False
        self.links_form.progress = None
        self.links_form.hold_scroll = True
        if result.conflict:
            self.links_form.conflict = True
            self.links_form.message = result.message
            self._render()
            self.links_form.hold_scroll = False
            return
        if not result.ok:
            self.links_form.message = result.message
            self._render()
            self.links_form.hold_scroll = False
            return
        if result.catalog is not None:
            self.catalog = result.catalog
            self._apply_gerencia_filter()
        fp = result.fingerprint or fingerprint_cache_file()
        self.links_form.fingerprint = fp
        self.publish_form.fingerprint = fp
        self.structure = structure_from_catalog(self.catalog, fp)
        self.links_form.versao = self.catalog.links.versao
        self.links_form.url = self.catalog.links.url or self.links_form.url
        self.links_form.local_path = ""
        self.links_form.local_name = ""
        self.links_form.notice = "Links salvos."
        self.links_form.notice_ok = True
        self.links_form.message = ""
        self.links_form.conflict = False
        self.links_form.hold_scroll = False
        self._render()

    def _dicas_save(self) -> None:
        if not self.can_publish or self._catalog_forms_busy():
            return
        if not self.dicas.has_file:
            self.dicas.message = "Selecione ou adicione o tips.json."
            self.dicas.notice = ""
            self.dicas.notice_ok = False
            self._render()
            return
        self.dicas.busy = True
        self.dicas.conflict = False
        self.dicas.hold_scroll = True
        self.dicas.notice = ""
        self.dicas.notice_ok = False
        self.dicas.message = "Salvando dicas..."
        self.dicas.progress = -1.0
        self._render()
        self.page.run_thread(self._dicas_save_worker)

    def _on_dicas_progress(self, pct: float, msg: str) -> None:
        self.dicas.hold_scroll = True
        self.dicas.progress = pct
        self.dicas.message = msg
        if self._confirm_open:
            return
        try:
            self._render()
        except Exception:
            pass

    def _dicas_save_worker(self) -> None:
        result = save_dicas(
            self.dicas,
            expected_fingerprint=self.dicas.fingerprint or self.publish_form.fingerprint,
            progress=self._on_dicas_progress,
        )
        self.dicas.busy = False
        self.dicas.progress = None
        self.dicas.hold_scroll = True
        if result.conflict:
            self.dicas.conflict = True
            self.dicas.message = result.message
            self._render()
            self.dicas.hold_scroll = False
            return
        if not result.ok:
            self.dicas.message = result.message
            self._render()
            self.dicas.hold_scroll = False
            return
        if result.catalog is not None:
            self.catalog = result.catalog
            self._apply_gerencia_filter()
        fp = result.fingerprint or fingerprint_cache_file()
        self.dicas.fingerprint = fp
        self.publish_form.fingerprint = fp
        self.structure = structure_from_catalog(self.catalog, fp)
        self.dicas.versao = self.catalog.dicas.versao
        self.dicas.url = self.catalog.dicas.url or self.dicas.url
        self.dicas.local_path = ""
        self.dicas.local_name = ""
        self.dicas.notice = "Dicas salvas."
        self.dicas.notice_ok = True
        self.dicas.message = ""
        self.dicas.conflict = False
        self._reload_tips()
        self.dicas.hold_scroll = False
        self._render()

    def _ensure_feedback_form(self) -> None:
        form = getattr(self, "feedback_form", None)
        if form is None or form.busy:
            return
        if not form.fingerprint:
            self._fill_feedback_from_catalog()
        self._feedback_load_remote()

    def _fill_feedback_from_catalog(self) -> None:
        form = self.feedback_form
        info = self.catalog.feedback
        form.url = info.url
        form.versao = info.versao
        form.dest_folder = config.PUBLISH_FOLDER_URL
        form.local_path = ""
        form.local_name = ""
        form.introducao = info.introducao
        form.confirmacao = info.confirmacao
        form.entries = []
        form.loaded_url = ""
        form.fingerprint = self.publish_form.fingerprint or fingerprint_cache_file()
        form.busy = False
        form.conflict = False
        form.notice = ""
        form.notice_ok = False
        form.progress = None
        form.hold_scroll = False
        if not form.message:
            form.message = ""

    def _feedback_load_remote(self) -> None:
        """Compara a versao local com a do catalogo. Igual: mostra a copia. Diferente: baixa."""
        form = self.feedback_form
        if form.busy or (form.local_path or "").strip():
            return
        info = self.catalog.feedback
        if not should_download_feedback(
            url=info.url,
            versao=info.versao,
            saved_versao=read_saved_feedback_version(),
            local_exists=config.FEEDBACK_FILE.is_file(),
        ):
            form.entries = load_local_feedback()
            form.progress = None
            return
        form.entries = load_local_feedback()
        form.busy = True
        form.notice = ""
        form.notice_ok = False
        form.message = "Lendo feedback.json..."
        form.progress = -1.0
        self._render()
        self.page.run_thread(self._feedback_sync_worker)

    def _feedback_sync_worker(self) -> None:
        status = sync_feedback(self.catalog)
        form = self.feedback_form
        form.busy = False
        form.progress = None
        if (form.local_path or "").strip():
            self._render()
            return
        form.entries = load_local_feedback()
        if status == "failed":
            form.message = "Nao foi possivel ler o feedback."
        else:
            form.message = ""
        self._render()

    def _feedback_field(self, key: str, value: str) -> None:
        form = self.feedback_form
        if key == "url":
            had_file = form.has_file
            form.url = value or ""
            form.notice = ""
            form.notice_ok = False
            if had_file != form.has_file:
                self._render()
            return
        if key == "dest_folder":
            form.dest_folder = value or ""
            return
        if key == "introducao":
            form.introducao = value or ""
            return
        if key == "confirmacao":
            form.confirmacao = value or ""

    def _feedback_save(self) -> None:
        if not self.can_publish or self._catalog_forms_busy():
            return
        if not (self.feedback_form.url or "").strip():
            self.feedback_form.message = "Cole o link do feedback.json."
            self.feedback_form.notice = ""
            self.feedback_form.notice_ok = False
            self._render()
            return
        self.feedback_form.busy = True
        self.feedback_form.conflict = False
        self.feedback_form.hold_scroll = True
        self.feedback_form.notice = ""
        self.feedback_form.notice_ok = False
        self.feedback_form.message = "Salvando feedback..."
        self.feedback_form.progress = -1.0
        self._render()
        self.page.run_thread(self._feedback_save_worker)

    def _on_feedback_progress(self, pct: float, msg: str) -> None:
        self.feedback_form.hold_scroll = True
        self.feedback_form.progress = pct
        self.feedback_form.message = msg
        if self._confirm_open:
            return
        try:
            self._render()
        except Exception:
            pass

    def _feedback_save_worker(self) -> None:
        result = save_feedback_pointer(
            self.feedback_form,
            expected_fingerprint=self.feedback_form.fingerprint or self.publish_form.fingerprint,
            progress=self._on_feedback_progress,
        )
        self.feedback_form.busy = False
        self.feedback_form.progress = None
        self.feedback_form.hold_scroll = True
        if result.conflict:
            self.feedback_form.conflict = True
            self.feedback_form.message = result.message
            self._render()
            self.feedback_form.hold_scroll = False
            return
        if not result.ok:
            self.feedback_form.message = result.message
            self._render()
            self.feedback_form.hold_scroll = False
            return
        if result.catalog is not None:
            self.catalog = result.catalog
            self._apply_gerencia_filter()
        fp = result.fingerprint or fingerprint_cache_file()
        self.feedback_form.fingerprint = fp
        self.publish_form.fingerprint = fp
        self.structure = structure_from_catalog(self.catalog, fp)
        self.feedback_form.versao = self.catalog.feedback.versao
        self.feedback_form.url = self.catalog.feedback.url or self.feedback_form.url
        self.feedback_form.local_path = ""
        self.feedback_form.local_name = ""
        self.feedback_form.notice = "Feedback salvo."
        self.feedback_form.notice_ok = True
        self.feedback_form.message = ""
        self.feedback_form.conflict = False
        self.feedback_form.hold_scroll = False
        self._render()

    def _ensure_telemetria_form(self) -> None:
        form = getattr(self, "telemetria_form", None)
        if form is None or form.busy:
            return
        if not form.fingerprint:
            self._fill_telemetria_from_catalog()
        self._arm_telemetria_panel()

    def _arm_telemetria_panel(self) -> None:
        from services.telemetria import (
            load_consolidated_copy,
            read_consolidated_version,
            should_download_consolidated,
        )

        form = self.telemetria_form
        form.events = load_consolidated_copy()
        info = getattr(self.catalog, "telemetria", None)
        if form.panel_busy:
            return
        if not should_download_consolidated(
            url=str(getattr(info, "url", "") or ""),
            versao=str(getattr(info, "versao", "") or ""),
            saved_versao=read_consolidated_version(),
            local_exists=config.TELEMETRIA_CONSOLIDADO_FILE.is_file(),
        ):
            return
        form.panel_busy = True
        self.page.run_thread(self._telemetria_panel_worker)

    def _telemetria_panel_worker(self) -> None:
        from services.telemetria import load_consolidated_copy, sync_consolidated

        try:
            sync_consolidated(self.catalog)
        except Exception:
            pass
        form = self.telemetria_form
        form.panel_busy = False
        form.events = load_consolidated_copy()
        if self.catalog_tab != "telemetria" or self._confirm_open:
            return
        try:
            self._render()
        except Exception:
            pass

    def _fill_telemetria_from_catalog(self) -> None:
        form = self.telemetria_form
        info = getattr(self.catalog, "telemetria", None)
        form.url = str(getattr(info, "url", "") or "")
        form.versao = str(getattr(info, "versao", "") or "")
        pasta = str(getattr(info, "pasta", "") or "")
        form.dest_folder = pasta or config.PUBLISH_FOLDER_URL
        form.fingerprint = self.publish_form.fingerprint or fingerprint_cache_file()
        form.busy = False
        form.conflict = False
        form.notice = ""
        form.notice_ok = False
        form.progress = None
        form.hold_scroll = False
        if not form.message:
            form.message = ""

    def _telemetria_field(self, key: str, value: str) -> None:
        if key == "url":
            self.telemetria_form.url = value or ""
        elif key == "dest_folder":
            self.telemetria_form.dest_folder = value or ""
        elif key in {
            "filtro_usuario",
            "filtro_app",
            "filtro_acao",
            "filtro_de",
            "filtro_ate",
            "visualizacao",
        }:
            setattr(self.telemetria_form, key, value or "")
            if self.catalog_tab == "telemetria":
                self._render()
            return
        else:
            return
        self.telemetria_form.notice = ""
        self.telemetria_form.notice_ok = False

    def _telemetria_save(self) -> None:
        if not self.can_publish or self._catalog_forms_busy():
            return
        self.telemetria_form.busy = True
        self.telemetria_form.conflict = False
        self.telemetria_form.hold_scroll = True
        self.telemetria_form.notice = ""
        self.telemetria_form.notice_ok = False
        self.telemetria_form.message = "Salvando telemetria..."
        self.telemetria_form.progress = -1.0
        self._render()
        self.page.run_thread(self._telemetria_save_worker)

    def _on_telemetria_progress(self, pct: float, msg: str) -> None:
        self.telemetria_form.hold_scroll = True
        self.telemetria_form.progress = pct
        self.telemetria_form.message = msg
        if self._confirm_open:
            return
        try:
            self._render()
        except Exception:
            pass

    def _telemetria_save_worker(self) -> None:
        from services.telemetria import save_telemetria_pointer

        result = save_telemetria_pointer(
            self.telemetria_form,
            expected_fingerprint=self.telemetria_form.fingerprint or self.publish_form.fingerprint,
            progress=self._on_telemetria_progress,
        )
        self.telemetria_form.busy = False
        self.telemetria_form.progress = None
        self.telemetria_form.hold_scroll = True
        if result.conflict:
            self.telemetria_form.conflict = True
            self.telemetria_form.message = result.message
            self._render()
            self.telemetria_form.hold_scroll = False
            return
        if not result.ok:
            self.telemetria_form.message = result.message
            self._render()
            self.telemetria_form.hold_scroll = False
            return
        if result.catalog is not None:
            self.catalog = result.catalog
            self._apply_gerencia_filter()
            self.telemetria_form.url = self.catalog.telemetria.url
            self.telemetria_form.versao = self.catalog.telemetria.versao
            self.telemetria_form.dest_folder = self.catalog.telemetria.pasta
        fp = result.fingerprint or fingerprint_cache_file()
        self.telemetria_form.fingerprint = fp
        self.publish_form.fingerprint = fp
        self.structure = structure_from_catalog(self.catalog, fp)
        self.telemetria_form.notice = "Telemetria salva."
        self.telemetria_form.notice_ok = True
        self.telemetria_form.message = ""
        self.telemetria_form.conflict = False
        self.telemetria_form.hold_scroll = False
        self._render()

    def _telemetria_consolidate(self) -> None:
        if not self.can_publish or self._catalog_forms_busy():
            return
        self.telemetria_form.busy = True
        self.telemetria_form.conflict = False
        self.telemetria_form.hold_scroll = True
        self.telemetria_form.notice = ""
        self.telemetria_form.notice_ok = False
        self.telemetria_form.message = "Baixando lotes..."
        self.telemetria_form.progress = -1.0
        self._render()
        self.page.run_thread(self._telemetria_consolidate_worker)

    def _telemetria_consolidate_worker(self) -> None:
        from services.telemetria import ConsolidateResult, consolidate_telemetria

        try:
            result = consolidate_telemetria(
                folder_url=self.catalog.telemetria.pasta,
                file_url=self.catalog.telemetria.url,
                progress=self._on_telemetria_progress,
            )
        except Exception:
            result = ConsolidateResult(ok=False, message="Nao foi possivel consolidar.")
        self.telemetria_form.busy = False
        self.telemetria_form.progress = None
        self.telemetria_form.hold_scroll = True
        if not result.ok:
            self.telemetria_form.message = result.message
            self._render()
            self.telemetria_form.hold_scroll = False
            return
        if result.catalog is not None:
            self.catalog = result.catalog
            self._apply_gerencia_filter()
            self.telemetria_form.url = self.catalog.telemetria.url
            self.telemetria_form.versao = self.catalog.telemetria.versao
            self.telemetria_form.dest_folder = self.catalog.telemetria.pasta
        elif result.versao:
            self.telemetria_form.versao = result.versao
        if result.document:
            from services.telemetria import parse_consolidated_events, save_consolidated_copy

            try:
                save_consolidated_copy(result.document, result.versao or self.telemetria_form.versao)
                self.telemetria_form.events = parse_consolidated_events(result.document)
            except Exception:
                pass
        fp = result.fingerprint or fingerprint_cache_file()
        self.telemetria_form.fingerprint = fp
        self.publish_form.fingerprint = fp
        if result.catalog is not None:
            self.structure = structure_from_catalog(self.catalog, fp)
        self.telemetria_form.notice = "Telemetria consolidada."
        self.telemetria_form.notice_ok = True
        self.telemetria_form.message = ""
        self.telemetria_form.conflict = False
        self.telemetria_form.hold_scroll = False
        self._render()

    def _select_setor(self, setor_id: str) -> None:
        self._leave_app_screen()
        self.selected_setor = setor_id
        self.selected_id = None
        self.show_favorites = False
        self.show_links = False
        self.show_publish = False
        self._render()

    def _open_tutorial(self, app: AppInfo | None = None) -> None:
        target = app
        if target is None and self.selected_id:
            target = self.apps_by_id.get(self.selected_id)
        if target is None or not target.has_tutorial:
            return
        if self.storage.get_state(target.id).status != InstallStatus.INSTALLED:
            return
        self.show_feedback = False
        self.show_tutorial = True
        self._render()

    def _close_tutorial(self) -> None:
        self.show_tutorial = False
        self._render()

    def _open_feedback(self, app: AppInfo | None = None) -> None:
        if not self.catalog.feedback.configured:
            return
        target = app
        if target is None and self.selected_id:
            target = self.apps_by_id.get(self.selected_id)
        if target is None:
            return
        self._feedback_subject_id = target.id
        self.show_tutorial = False
        self.show_feedback = True
        self._feedback_screen = None
        self._render()

    def _open_platform_feedback(self) -> None:
        if not self.catalog.feedback.configured:
            return
        self.show_tutorial = False
        self.show_feedback = True
        self._feedback_subject_id = PLATFORM_FEEDBACK_APP_ID
        self._feedback_screen = None
        self._render()

    def _close_feedback(self) -> None:
        self.show_feedback = False
        self._feedback_screen = None
        self._feedback_subject_id = ""
        self._render()

    def _feedback_content(self, app: AppInfo) -> ft.Control:
        screen = getattr(self, "_feedback_screen", None)
        intro = self.catalog.feedback.introducao
        confirmacao = self.catalog.feedback.confirmacao
        if screen is None or getattr(screen.app, "id", None) != app.id:
            screen = FeedbackView(
                self.page,
                app,
                self._close_feedback,
                self._submit_feedback,
                introducao=intro,
                confirmacao=confirmacao,
            )
            self._feedback_screen = screen
        else:
            screen.set_introducao(intro, refresh=False)
            screen.set_confirmacao(confirmacao, refresh=False)
        return screen.build()

    def _submit_feedback(self, texto: str) -> str:
        subject = (getattr(self, "_feedback_subject_id", "") or "").strip()
        if not subject:
            subject = self.selected_id or ""
        result = submit_app_feedback(
            app_id=subject,
            texto=texto,
            feedback_url=self.catalog.feedback.url,
        )
        if result.ok and result.catalog is not None:
            self.catalog = result.catalog
            self._apply_gerencia_filter()
        if result.ok:
            return ""
        return result.message or "Nao foi possivel enviar."

    def _select_app(self, app_id: str) -> None:
        if self.selected_id != app_id:
            self._leave_app_screen()
        self.show_tutorial = False
        self.show_feedback = False
        self.selected_id = app_id
        app = self.apps_by_id.get(app_id)
        if app is not None and app.setor:
            self.selected_setor = app.setor
        self.show_favorites = False
        self.show_links = False
        self.show_publish = False
        self._render()

    def _select_gerencia(self, gerencia_id: str) -> None:
        gid = (gerencia_id or "").strip()
        self._leave_app_screen()
        self.selected_gerencia_id = gid
        self.preferences.set_gerencia_id(gid)
        self._apply_gerencia_filter()
        self.selected_id = None
        self.selected_setor = None
        self.show_favorites = False
        self.show_links = False
        self.show_publish = False
        self._render()

    def _toggle_favorite(self, app_id: str) -> None:
        self.favorites.toggle(app_id)
        if self.show_favorites and not self._favorites_menu_visible():
            self.show_favorites = False
        self._render()

    def _link_favorite_urls(self) -> list[str]:
        store = getattr(self, "link_favorites", None)
        if store is None:
            return []
        try:
            return list(store.list_urls())
        except Exception:
            return []

    def _toggle_link_favorite(self, url: str) -> None:
        store = getattr(self, "link_favorites", None)
        if store is None:
            return
        store.toggle(url)
        if getattr(self, "show_favorites", False) and not self._favorites_menu_visible():
            self.show_favorites = False
        self._render()

    def _reorder_favorite_app_to(self, src: str, index: int) -> None:
        store = getattr(self, "favorites", None)
        move = getattr(store, "move_to_index", None)
        if not callable(move):
            return
        visible = [app.id for app in self._visible_favorite_apps()]
        if not move(src, index, visible):
            return
        self._render()

    def _reorder_favorite_link_to(self, src: str, index: int) -> None:
        store = getattr(self, "link_favorites", None)
        move = getattr(store, "move_to_index", None)
        if not callable(move):
            return
        visible = [item.url for item in self._visible_favorite_links()]
        if not move(src, index, visible):
            return
        self._render()

    def _publish_select(self, app_id: str) -> None:
        if not self.can_publish:
            return
        if not app_id or app_id == NEW_APP_KEY:
            self._publish_new()
            return
        self._publish_edit(app_id)

    def _fresh_publish_form(self, **kwargs) -> PublishFormState:
        folders = list(self.publish_form.folders)
        ferr = self.publish_form.folders_error
        fp = kwargs.pop("fingerprint", None) or self.publish_form.fingerprint or fingerprint_cache_file()
        form = PublishFormState(
            fingerprint=fp,
            folders=folders,
            folders_error=ferr,
            **kwargs,
        )
        if form.editing_id and form.current_download:
            form.folder_choice = KEEP_FOLDER
            form.move_files = False
        else:
            form.folder_choice = ROOT_FOLDER
        if not form.editing_id and not (form.upload_url or "").strip():
            form.upload_url = infer_pasta_destino()
        form.capture_baseline()
        return form

    def _refresh_publish_folders(self, force: bool = False) -> None:
        if not self.can_publish:
            return
        if self.publish_form.folders_busy:
            return
        if self.publish_form.folders and not force:
            return
        self.publish_form.folders_busy = True
        self.publish_form.folders_error = ""
        self._render()
        self.page.run_thread(self._list_folders_worker)

    def _list_folders_worker(self) -> None:
        from services.sharepoint_manager import listar_pastas_sharepoint

        names, err = listar_pastas_sharepoint(config.PUBLISH_FOLDER_URL)
        self.publish_form.folders_busy = False
        if err:
            self.publish_form.folders_error = err
        else:
            self.publish_form.folders = names
            self.publish_form.folders_error = ""
        try:
            self._render()
        except Exception:
            pass

    def _publish_new(self) -> None:
        if not self.can_publish:
            return
        self.publish_form = self._fresh_publish_form(show_form=True)
        self._refresh_publish_folders()
        self._render()

    def _publish_edit(self, app_id: str) -> None:
        if not self.can_publish:
            return
        app = next((a for a in self.catalog.apps if a.id == app_id), None)
        if app is None:
            return
        gid = ""
        for g in self.catalog.gerencias:
            if app.id in g.apps:
                gid = g.id
                break
        file_capa, file_icone = catalog_json_media_urls(app.id)
        self.publish_form = self._fresh_publish_form(
            editing_id=app.id,
            nome=app.nome,
            descricao=app.descricao,
            versao=app.versao,
            tipo=app.tipo.value,
            gerencia_id=gid,
            setor_id=app.setor,
            sub_setor_id=app.sub_setor,
            upload_url=app.upload_url,
            current_download=app.download_url,
            current_capa=file_capa or catalog_http_url(app.catalog_imagem),
            current_icone=file_icone or catalog_http_url(app.catalog_icone),
            tutorial_markdown_url=app.tutorial_markdown_url,
            tutorial_markdown_versao=app.tutorial_markdown_versao,
            tutorial_videos=form_videos_from_catalog(app.tutorial_videos),
            preview_capa=str(app.imagem or "") if app.imagem and not str(app.imagem).lower().startswith(("http://", "https://")) else "",
            preview_icone=str(app.icone or "") if app.icone and not str(app.icone).lower().startswith(("http://", "https://")) else "",
            original_gerencia_id=gid,
            show_form=True,
        )
        self._refresh_publish_folders()
        self._render()

    def _publish_field(self, key: str, value: str) -> None:
        if key == "setor_id":
            self.publish_form.setor_id = "" if value in {"", GERAL_KEY} else value
            setor = self.catalog.setor_by_id(value)
            known = {s.id for s in setor.sub_setores} if setor is not None else set()
            if self.publish_form.sub_setor_id not in known:
                self.publish_form.sub_setor_id = ""
            self._render()
            return
        if key == "folder_choice":
            self.publish_form.folder_choice = value or ROOT_FOLDER
            self.publish_form.move_files = self.publish_form.folder_choice != KEEP_FOLDER
            dest, _err = folder_choice_destination(
                self.publish_form, self.publish_form.current_download
            )
            if dest:
                self.publish_form.upload_url = dest
            self._render()
            return
        if key == "new_folder_name":
            self.publish_form.new_folder_name = value
            if self.publish_form.folder_choice == NEW_FOLDER:
                dest, _err = folder_choice_destination(
                    self.publish_form, self.publish_form.current_download
                )
                if dest:
                    self.publish_form.upload_url = dest
            return
        if key == "move_files":
            self.publish_form.move_files = (value or "").strip().lower() in {
                "1",
                "true",
                "on",
                "yes",
            }
            return
        if key == "tutorial_video_add":
            self.publish_form.tutorial_videos.append(("", "", ""))
            self._render()
            return
        if key.startswith("tutorial_video_remove:"):
            try:
                idx = int(key.split(":", 1)[1])
            except ValueError:
                return
            videos = self.publish_form.tutorial_videos
            if 0 <= idx < len(videos):
                del videos[idx]
            self._render()
            return
        if key.startswith("tutorial_video_title:") or key.startswith("tutorial_video_url:"):
            try:
                idx = int(key.split(":", 1)[1])
            except ValueError:
                return
            videos = self.publish_form.tutorial_videos
            if idx < 0 or idx >= len(videos):
                return
            part = "titulo" if key.startswith("tutorial_video_title:") else "url"
            videos[idx] = with_video_part(videos[idx], part, value)
            return
        if hasattr(self.publish_form, key):
            setattr(self.publish_form, key, "" if value in {"", GERAL_KEY} else value)
            if key in {
                "nome",
                "descricao",
                "versao",
                "upload_url",
                "current_download",
                "current_capa",
                "current_icone",
                "tutorial_markdown_url",
            }:
                return
            self._render()

    def _publish_cancel(self) -> None:
        self.publish_form = self._fresh_publish_form()
        self._render()

    def _publish_reopen(self) -> None:
        dicas = getattr(self, "dicas", None)
        links = getattr(self, "links_form", None)
        feedback = getattr(self, "feedback_form", None)
        telemetria = getattr(self, "telemetria_form", None)
        if (
            self.publish_form.busy
            or self.structure.busy
            or (dicas is not None and dicas.busy)
            or (links is not None and links.busy)
            or (feedback is not None and feedback.busy)
            or (telemetria is not None and telemetria.busy)
        ):
            return
        self.publish_form.busy = True
        self.structure.busy = True
        self.publish_form.message = "Relendo catalogo remoto..."
        self.structure.message = "Relendo catalogo remoto..."
        if dicas is not None:
            dicas.busy = True
            dicas.message = "Relendo catalogo remoto..."
        if links is not None:
            links.busy = True
            links.message = "Relendo catalogo remoto..."
        if feedback is not None:
            feedback.busy = True
            feedback.message = "Relendo catalogo remoto..."
        if telemetria is not None:
            telemetria.busy = True
            telemetria.message = "Relendo catalogo remoto..."
        self._render()
        self.page.run_thread(self._publish_reopen_worker)

    def _publish_reopen_worker(self) -> None:
        provider = SharePointCatalogProvider()
        result = provider.sync(progress=self._on_publish_progress)
        self.publish_form.busy = False
        if result.ok:
            self.catalog = result.catalog
            self._apply_gerencia_filter()
            self.publish_form = self._fresh_publish_form(
                message="Catalogo recarregado. Escolha o aplicativo no menu acima para editar.",
            )
            self.structure = structure_from_catalog(self.catalog, self.publish_form.fingerprint)
            self.structure.message = "Catalogo recarregado."
            if getattr(self, "dicas", None) is not None:
                self.dicas.fingerprint = ""
                self.dicas.message = ""
                self._fill_dicas_from_catalog()
                self.dicas.message = "Catalogo recarregado."
            if getattr(self, "links_form", None) is not None:
                self.links_form.fingerprint = ""
                self.links_form.message = ""
                self._fill_links_from_catalog()
                self.links_form.message = "Catalogo recarregado."
            if getattr(self, "feedback_form", None) is not None:
                self.feedback_form.fingerprint = ""
                self.feedback_form.message = ""
                self._fill_feedback_from_catalog()
                self.feedback_form.message = "Catalogo recarregado."
                if getattr(self, "catalog_tab", "") == "feedback":
                    self._feedback_load_remote()
            if getattr(self, "telemetria_form", None) is not None:
                self.telemetria_form.fingerprint = ""
                self.telemetria_form.message = ""
                self._fill_telemetria_from_catalog()
                self.telemetria_form.message = "Catalogo recarregado."
            self._reload_tips()
        else:
            self.publish_form.conflict = True
            self.publish_form.message = result.message or "Falha ao reler o catalogo."
            self.structure.busy = False
            self.structure.conflict = True
            self.structure.message = result.message or "Falha ao reler o catalogo."
            if getattr(self, "dicas", None) is not None:
                self.dicas.busy = False
                self.dicas.conflict = True
                self.dicas.message = result.message or "Falha ao reler o catalogo."
            if getattr(self, "links_form", None) is not None:
                self.links_form.busy = False
                self.links_form.conflict = True
                self.links_form.message = result.message or "Falha ao reler o catalogo."
            if getattr(self, "feedback_form", None) is not None:
                self.feedback_form.busy = False
                self.feedback_form.conflict = True
                self.feedback_form.message = result.message or "Falha ao reler o catalogo."
            if getattr(self, "telemetria_form", None) is not None:
                self.telemetria_form.busy = False
                self.telemetria_form.conflict = True
                self.telemetria_form.message = result.message or "Falha ao reler o catalogo."
        self._render()

    def _on_publish_progress(self, pct: float, msg: str) -> None:
        links = getattr(self, "links_form", None)
        if (
            links is not None
            and links.busy
            and getattr(self, "catalog_tab", "") == "links"
        ):
            links.hold_scroll = True
            links.progress = pct
            links.message = msg
            if self._confirm_open:
                return
            try:
                self._render()
            except Exception:
                pass
            return
        feedback = getattr(self, "feedback_form", None)
        if (
            feedback is not None
            and feedback.busy
            and getattr(self, "catalog_tab", "") == "feedback"
        ):
            feedback.hold_scroll = True
            feedback.progress = pct
            feedback.message = msg
            if self._confirm_open:
                return
            try:
                self._render()
            except Exception:
                pass
            return
        dicas = getattr(self, "dicas", None)
        if (
            dicas is not None
            and dicas.busy
            and getattr(self, "catalog_tab", "") == "dicas"
        ):
            dicas.hold_scroll = True
            dicas.progress = pct
            dicas.message = msg
            if self._confirm_open:
                return
            try:
                self._render()
            except Exception:
                pass
            return
        if self.structure.busy:
            self.structure.hold_scroll = True
            self.structure.progress = pct
            self.structure.message = msg
        else:
            self.publish_form.hold_scroll = True
            self.publish_form.progress = pct
            self.publish_form.message = msg
        if self._confirm_open:
            return
        try:
            self._render()
        except Exception:
            pass

    def _picked_form(self, kind: str):
        if kind == "dicas" and getattr(self, "dicas", None) is not None:
            return self.dicas
        if kind == "links" and getattr(self, "links_form", None) is not None:
            return self.links_form
        if kind == "feedback" and getattr(self, "feedback_form", None) is not None:
            return self.feedback_form
        return self.publish_form

    def _publish_pick(self, kind: str) -> None:
        self._publish_pick_kind = kind
        if not hasattr(ft, "FilePicker"):
            target = self._picked_form(kind)
            target.message = "Seletor de arquivo indisponivel neste ambiente."
            self._render()
            return
        try:
            self.page.run_task(self._publish_pick_async)
        except Exception as exc:
            self.publish_form.message = f"Nao foi possivel abrir o seletor: {exc}"
            self._render()

    async def _publish_pick_async(self) -> None:
        kind = self._publish_pick_kind
        allowed = {
            "app": ["exe", "xlsx", "xlsm"],
            "capa": ["png", "jpg", "jpeg", "webp"],
            "icone": ["png", "jpg", "jpeg", "webp", "ico"],
        }.get(kind)
        if kind == "tutorial_markdown_path":
            allowed = ["md"]
        elif kind == "dicas":
            allowed = ["json"]
        elif kind == "links":
            allowed = ["json"]
        elif kind == "feedback":
            allowed = ["json"]
        elif (kind or "").startswith("tutorial_video:"):
            allowed = ["mp4"]
        picker = self._file_picker
        if picker is None:
            picker = ft.FilePicker()
            self._file_picker = picker
            services = getattr(self.page, "services", None)
            if services is not None:
                try:
                    services.append(picker)
                    self.page.update()
                except Exception:
                    pass
        kwargs: dict = {"allow_multiple": False}
        file_type = getattr(ft, "FilePickerFileType", None)
        if allowed and file_type is not None:
            kwargs["file_type"] = file_type.CUSTOM
            kwargs["allowed_extensions"] = allowed
        elif allowed:
            kwargs["allowed_extensions"] = allowed
        try:
            files = await picker.pick_files(**kwargs)
        except TypeError:
            files = await picker.pick_files(allow_multiple=False)
        if not files:
            return
        selected = files[0]
        path = getattr(selected, "path", None) or ""
        if not path:
            target = self._picked_form(kind)
            target.message = "O seletor nao devolveu o caminho do arquivo. Tente de novo."
            self._render()
            return
        picked_name = str(getattr(selected, "name", "") or "").strip() or Path(path).name
        if kind == "links":
            try:
                self.links_form.groups = read_links_groups(Path(path))
            except (OSError, ValueError, UnicodeDecodeError):
                self.links_form.message = "O arquivo nao e um links.json valido."
                self._render()
                return
            self.links_form.local_path = path
            self.links_form.local_name = picked_name or Path(path).name
            self.links_form.message = ""
            self.links_form.notice = ""
            self.links_form.notice_ok = False
            self._render()
            return
        if kind == "dicas":
            try:
                self.dicas.pairs = read_tips_pairs(Path(path))
            except (OSError, ValueError, UnicodeDecodeError):
                self.dicas.message = "O arquivo nao e um tips.json valido."
                self._render()
                return
            self.dicas.local_path = path
            self.dicas.local_name = picked_name or Path(path).name
            self.dicas.message = ""
            self.dicas.notice = ""
            self.dicas.notice_ok = False
            self._render()
            return
        if kind == "feedback":
            try:
                entries = read_feedback_document(Path(path))
            except (OSError, ValueError, UnicodeDecodeError):
                self.feedback_form.message = "O arquivo nao e um feedback.json valido."
                self._render()
                return
            self.feedback_form.entries = entries
            self.feedback_form.local_path = path
            self.feedback_form.local_name = picked_name or Path(path).name
            self.feedback_form.message = ""
            self.feedback_form.notice = ""
            self.feedback_form.notice_ok = False
            self._render()
            return
        if kind == "app":
            self.publish_form.app_path = path
        elif kind == "capa":
            self.publish_form.capa_path = path
        elif kind == "icone":
            self.publish_form.icone_path = path
        elif kind == "tutorial_markdown_path":
            if Path(picked_name).suffix.lower() != ".md":
                self.publish_form.message = "Somente .md."
                self._render()
                return
            self.publish_form.tutorial_markdown_path = path
            self.publish_form.tutorial_markdown_upload_name = picked_name
            self.publish_form.message = ""
        elif (kind or "").startswith("tutorial_video:"):
            if Path(picked_name).suffix.lower() != ".mp4":
                self.publish_form.message = "Somente .mp4."
                self._render()
                return
            try:
                idx = int(kind.split(":", 1)[1])
            except ValueError:
                return
            videos = self.publish_form.tutorial_videos
            if idx < 0 or idx >= len(videos):
                return
            videos[idx] = with_video_part(videos[idx], "local", path)
            videos[idx] = with_video_part(videos[idx], "nome", picked_name)
            self.publish_form.message = ""
        self._render()

    def _publish_save(self) -> None:
        if not self.can_publish or self._catalog_forms_busy():
            return
        self.publish_form.busy = True
        self.publish_form.conflict = False
        self.publish_form.hold_scroll = True
        self.publish_form.notice = ""
        self.publish_form.notice_ok = False
        self.publish_form.message = "Publicando..."
        self.publish_form.progress = -1.0
        self._render()
        form = self.publish_form
        self.page.run_thread(lambda: self._publish_save_worker(form))

    def _gerencia_id_for_app(self, app_id: str) -> str:
        for g in self.catalog.gerencias:
            if app_id in g.apps:
                return g.id
        return ""

    def _apply_saved_app_to_form(self, app: AppInfo, *, notice: str) -> None:
        gid = self._gerencia_id_for_app(app.id)
        file_capa, file_icone = catalog_json_media_urls(app.id)
        form = self.publish_form
        form.editing_id = app.id
        form.nome = app.nome
        form.descricao = app.descricao
        form.versao = app.versao
        form.tipo = app.tipo.value
        form.gerencia_id = gid
        form.setor_id = app.setor
        form.sub_setor_id = app.sub_setor
        form.upload_url = app.upload_url
        form.current_download = app.download_url
        form.current_capa = file_capa or catalog_http_url(app.catalog_imagem)
        form.current_icone = file_icone or catalog_http_url(app.catalog_icone)
        form.tutorial_markdown_url = app.tutorial_markdown_url
        form.tutorial_markdown_versao = app.tutorial_markdown_versao
        form.tutorial_videos = form_videos_from_catalog(app.tutorial_videos)
        form.preview_capa = (
            str(app.imagem or "")
            if app.imagem and not str(app.imagem).lower().startswith(("http://", "https://"))
            else ""
        )
        form.preview_icone = (
            str(app.icone or "")
            if app.icone and not str(app.icone).lower().startswith(("http://", "https://"))
            else ""
        )
        form.original_gerencia_id = gid
        form.app_path = ""
        form.capa_path = ""
        form.icone_path = ""
        form.tutorial_markdown_path = ""
        form.tutorial_markdown_upload_name = ""
        form.folder_choice = KEEP_FOLDER
        form.new_folder_name = ""
        form.move_files = False
        form.busy = False
        form.conflict = False
        form.message = ""
        form.progress = None
        form.notice = notice
        form.notice_ok = True
        form.show_form = True
        form.capture_baseline()

    def _publish_save_worker(self, form: PublishFormState) -> None:
        result = publish_app(
            form,
            expected_fingerprint=form.fingerprint,
            progress=self._on_publish_progress,
        )
        if result.conflict:
            self.publish_form.busy = False
            self.publish_form.conflict = True
            self.publish_form.hold_scroll = True
            self.publish_form.message = result.message
            self._render()
            self.publish_form.hold_scroll = False
            return
        if not result.ok:
            self.publish_form.busy = False
            self.publish_form.hold_scroll = True
            self.publish_form.message = result.message
            self._render()
            self.publish_form.hold_scroll = False
            return
        if result.catalog is not None:
            self.catalog = result.catalog
        else:
            provider = SharePointCatalogProvider()
            synced = provider.sync(progress=self._on_publish_progress)
            if synced.ok:
                self.catalog = synced.catalog
        self._apply_gerencia_filter()
        fp = result.fingerprint or fingerprint_cache_file()
        was_edit = bool(form.editing_id)
        app_id = (result.app_id or form.editing_id or "").strip()
        notice = "Item atualizado." if was_edit else "Catalogo salvo."
        self.publish_form.fingerprint = fp
        app = next((a for a in self.catalog.apps if a.id == app_id), None)
        if app is not None:
            self._apply_saved_app_to_form(app, notice=notice)
        else:
            self.publish_form.busy = False
            self.publish_form.app_path = ""
            self.publish_form.capa_path = ""
            self.publish_form.icone_path = ""
            self.publish_form.tutorial_markdown_path = ""
            self.publish_form.tutorial_markdown_upload_name = ""
            self.publish_form.tutorial_videos = [
                (titulo, url, "", "", versao)
                for titulo, url, _local, _nome, versao in (
                    video_row(item) for item in self.publish_form.tutorial_videos
                )
            ]
            self.publish_form.notice = notice
            self.publish_form.notice_ok = True
            self.publish_form.message = ""
            self.publish_form.progress = None
            self.publish_form.capture_baseline()
        self.structure = structure_from_catalog(self.catalog, fp)
        self.publish_form.hold_scroll = False
        self._render()

    def _present_dialog(self, dlg: ft.AlertDialog) -> bool:
        shown = False
        show = getattr(self.page, "show_dialog", None)
        if callable(show):
            show(dlg)
            shown = True
        else:
            open_fn = getattr(self.page, "open", None)
            if callable(open_fn):
                open_fn(dlg)
                shown = True
            else:
                try:
                    self.page.overlay.append(dlg)
                    shown = True
                except Exception:
                    return False
        try:
            dlg.open = True
        except Exception:
            pass
        try:
            self.page.update()
        except Exception:
            if not shown:
                return False
        return shown

    def _dismiss_dialog(self, dlg: ft.AlertDialog | None) -> None:
        pop = getattr(self.page, "pop_dialog", None)
        if callable(pop):
            try:
                pop()
                return
            except Exception:
                pass
        if dlg is not None:
            try:
                dlg.open = False
                self.page.update()
            except Exception:
                pass

    def _publish_delete(self) -> None:
        if not self.can_publish or self.publish_form.busy or self.structure.busy or self._confirm_open:
            return
        app_id = (self.publish_form.editing_id or "").strip()
        if not app_id:
            return
        nome = self.publish_form.nome or app_id
        self._confirm_open = True
        dlg_holder: dict = {"done": False, "dlg": None}

        def _close(_e=None) -> None:
            self._confirm_open = False
            self._dismiss_dialog(dlg_holder.get("dlg"))

        def _pick(delete_files: bool):
            def _run(_e=None, files=delete_files) -> None:
                if dlg_holder["done"]:
                    return
                dlg_holder["done"] = True
                if files:
                    self._dismiss_dialog(dlg_holder.get("dlg"))
                    self._open_pasta_destino_dialog(app_id)
                else:
                    _close()
                    self._publish_delete_confirmed(app_id)

            return _run

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text("Excluir?"),
            content=ft.Text(
                f'Excluir "{nome}"? '
                "So do catalogo remove o app do catalog.json. "
                "Tambem os arquivos apaga o aplicativo, a capa e o icone no SharePoint."
            ),
            actions=[
                ft.TextButton(content="Cancelar", on_click=_close),
                ft.OutlinedButton(content="Excluir so do catalogo", on_click=_pick(False)),
                ft.FilledButton(
                    content="Excluir tambem os arquivos no SharePoint",
                    on_click=_pick(True),
                ),
            ],
        )
        dlg_holder["dlg"] = dlg
        if not self._present_dialog(dlg):
            self._confirm_open = False

    def _publish_delete_confirmed(self, app_id: str) -> None:
        if not self.can_publish or self.publish_form.busy or self.structure.busy:
            return
        self.publish_form.busy = True
        self.publish_form.conflict = False
        self.publish_form.hold_scroll = True
        self.publish_form.notice = ""
        self.publish_form.notice_ok = False
        self.publish_form.message = "Excluindo..."
        self.publish_form.progress = -1.0
        self._render()
        self.page.run_thread(lambda: self._publish_delete_worker(app_id))

    def _pasta_destino_list_controls(self, names: list[str]) -> list[ft.Control]:
        shown = names[:80]
        extra = len(names) - len(shown)
        if names:
            controls: list[ft.Control] = [
                ft.Text(
                    "Outros arquivos na Pasta Destino (serao apagados se Sim):",
                    size=13,
                    color=config.COLOR_TEXT,
                ),
                ft.Column(
                    spacing=2,
                    tight=True,
                    height=min(220, 20 * max(len(shown), 1) + 8),
                    scroll=ft.ScrollMode.AUTO,
                    controls=[
                        ft.Text(item, size=12, color=config.COLOR_TEXT) for item in shown
                    ],
                ),
            ]
            if extra > 0:
                controls.append(
                    ft.Text(f"... e mais {extra} arquivo(s).", size=12, color="#8AA797")
                )
            return controls
        return [
            ft.Text("A pasta está vazia.", size=13, color=config.COLOR_TEXT),
        ]

    def _refresh_pasta_dialog(self, *controls: ft.Control) -> None:
        try:
            for item in controls:
                if item is not None:
                    item.update()
        except Exception:
            pass
        try:
            self.page.update()
        except Exception:
            pass

    def _open_pasta_destino_dialog(self, app_id: str) -> None:
        state: dict = {
            "answered": False,
            "choice": None,
            "prep": None,
            "prep_err": None,
            "list_ready": False,
            "list_done": threading.Event(),
        }
        list_host = ft.Column(
            spacing=4,
            tight=True,
            controls=[
                ft.Text(
                    "Consultando o conteúdo da pasta...",
                    size=13,
                    color="#8AA797",
                )
            ],
        )
        dlg_holder: dict = {"dlg": None}
        sim_btn = ft.FilledButton(content="Sim", disabled=True)
        nao_btn = ft.OutlinedButton(content="Não", disabled=True)

        def _finish(val: bool | None):
            def _run(_e=None, picked=val) -> None:
                if state["answered"]:
                    return
                if picked is not None and not state["list_ready"]:
                    return
                state["answered"] = True
                state["choice"] = picked
                self._confirm_open = False
                self._dismiss_dialog(dlg_holder.get("dlg"))
                try:
                    self.page.update()
                except Exception:
                    pass
                if picked is None:
                    self.page.run_thread(lambda: self._abort_pasta_destino_delete(state))
                    return
                self._start_sharepoint_delete(app_id, bool(picked), state)

            return _run

        sim_btn.on_click = _finish(True)
        nao_btn.on_click = _finish(False)
        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text("Excluir Pasta Destino?"),
            content=ft.Column(
                spacing=8,
                tight=True,
                width=420,
                controls=[
                    list_host,
                    ft.Text(
                        "Excluir tambem a Pasta Destino? "
                        "Sim apaga os arquivos listados e a pasta. "
                        "Nao deixa a pasta e qualquer outro arquivo.",
                        size=13,
                        color=config.COLOR_TEXT,
                    ),
                ],
            ),
            actions=[
                ft.TextButton(content="Cancelar", on_click=_finish(None)),
                nao_btn,
                sim_btn,
            ],
        )
        dlg_holder["dlg"] = dlg
        self._confirm_open = True
        if not self._present_dialog(dlg):
            self._confirm_open = False
            return
        self.page.run_thread(
            lambda: self._load_pasta_destino_list(app_id, list_host, sim_btn, nao_btn, state)
        )

    def _load_pasta_destino_list(
        self,
        app_id: str,
        list_host: ft.Column,
        sim_btn: ft.Control,
        nao_btn: ft.Control,
        state: dict,
    ) -> None:
        def _silent(_pct: float, _msg: str) -> None:
            return

        pending, early = prepare_sharepoint_app_delete(
            app_id,
            expected_fingerprint=self.publish_form.fingerprint,
            progress=_silent,
        )
        state["prep"] = pending
        state["prep_err"] = early
        state["list_done"].set()
        if state["answered"]:
            if state["choice"] is None:
                abort_prepared_app_delete(pending)
            return
        if early is not None:
            list_host.controls = [
                ft.Text(
                    early.message or "Falha ao listar a Pasta Destino.",
                    size=13,
                    color="#8AA797",
                )
            ]
            self._refresh_pasta_dialog(list_host)
            return
        if pending is None:
            list_host.controls = [
                ft.Text("Falha ao preparar exclusao.", size=13, color="#8AA797")
            ]
            self._refresh_pasta_dialog(list_host)
            return
        state["list_ready"] = True
        list_host.controls = self._pasta_destino_list_controls(pending.folder_files)
        sim_btn.disabled = False
        nao_btn.disabled = False
        self._refresh_pasta_dialog(list_host, sim_btn, nao_btn)

    def _abort_pasta_destino_delete(self, state: dict) -> None:
        state["list_done"].wait()
        abort_prepared_app_delete(state.get("prep"))

    def _start_sharepoint_delete(self, app_id: str, delete_folder: bool, state: dict) -> None:
        if not self.can_publish or self.publish_form.busy or self.structure.busy:
            self.page.run_thread(lambda: self._abort_pasta_destino_delete(state))
            return
        self.publish_form.busy = True
        self.publish_form.conflict = False
        self.publish_form.hold_scroll = True
        self.publish_form.notice = ""
        self.publish_form.notice_ok = False
        self.publish_form.message = "Excluindo..."
        self.publish_form.progress = -1.0
        self._render()
        self.page.run_thread(
            lambda: self._sharepoint_delete_after_answers(app_id, delete_folder, state)
        )

    def _sharepoint_delete_after_answers(
        self, app_id: str, delete_folder: bool, state: dict
    ) -> None:
        state["list_done"].wait()
        early = state.get("prep_err")
        pending = state.get("prep")
        if early is not None:
            abort_prepared_app_delete(pending)
            self._apply_publish_delete_result(early)
            return
        if pending is None:
            self._apply_publish_delete_result(
                PublishOutcome(ok=False, message="Falha ao preparar exclusao.")
            )
            return
        result = complete_prepared_app_delete(
            pending,
            delete_folder=delete_folder,
            progress=self._on_publish_progress,
        )
        self._apply_publish_delete_result(result)

    def _apply_publish_delete_result(self, result) -> None:
        if result.conflict:
            self.publish_form.busy = False
            self.publish_form.conflict = True
            self.publish_form.hold_scroll = True
            self.publish_form.message = result.message
            self._render()
            self.publish_form.hold_scroll = False
            return
        if not result.ok:
            self.publish_form.busy = False
            self.publish_form.hold_scroll = True
            self.publish_form.message = result.message
            self._render()
            self.publish_form.hold_scroll = False
            return
        if result.catalog is not None:
            self.catalog = result.catalog
        self._apply_gerencia_filter()
        fp = result.fingerprint or fingerprint_cache_file()
        self.publish_form = self._fresh_publish_form(
            fingerprint=fp,
            notice="Item excluido.",
            notice_ok=True,
        )
        self.structure = structure_from_catalog(self.catalog, fp)
        self.publish_form.hold_scroll = False
        self._render()

    def _publish_delete_worker(self, app_id: str) -> None:
        result = delete_catalog_app(
            app_id,
            expected_fingerprint=self.publish_form.fingerprint,
            delete_sharepoint_files=False,
            progress=self._on_publish_progress,
        )
        self._apply_publish_delete_result(result)

    def _structure_select(self, sel: str) -> None:
        if not self.can_publish:
            return
        self.structure.sel = sel
        self.structure.notice = ""
        self.structure.notice_ok = False
        self._render()

    def _structure_target(self):
        sel = self.structure.sel or ""
        try:
            if sel.startswith("g:"):
                return self.structure.gerencias[int(sel.split(":")[1])]
            if sel.startswith("s:"):
                return self.structure.setores[int(sel.split(":")[1])]
            if sel.startswith("sub:"):
                _, si, subi = sel.split(":")
                return self.structure.setores[int(si)].sub_setores[int(subi)]
        except (IndexError, ValueError):
            return None
        return None

    def _structure_field(self, key: str, value: str) -> None:
        if not self.can_publish:
            return
        self.structure.dirty = True
        if self.structure.sel == "geral" or key == "gerencia_geral":
            if key == "gerencia_geral":
                self.structure.gerencia_geral = value
            return
        target = self._structure_target()
        if target is not None and hasattr(target, key):
            setattr(target, key, value)

    def _structure_toggle_app(self, app_id: str, checked: bool) -> None:
        if not self.can_publish:
            return
        sel = self.structure.sel or ""
        if not sel.startswith("g:"):
            return
        g = self.structure.gerencias[int(sel.split(":")[1])]
        self.structure.dirty = True
        if checked and app_id not in g.apps:
            g.apps.append(app_id)
        elif not checked:
            g.apps = [x for x in g.apps if x != app_id]
        self._render()

    def _structure_move_app(self, scope: str, app_id: str, delta: int) -> None:
        if not self.can_publish or self.structure.busy or self.publish_form.busy:
            return
        scope = scope or ""
        if scope == "setor" or scope.startswith("sub:"):
            self._structure_move_tree(scope, app_id, delta)
            return
        allowed = {app.id for app in self.catalog.apps}
        if scope == "geral":
            current = list(self.structure.app_order) or [app.id for app in self.catalog.apps]
            updated = move_among(current, app_id, delta, allowed=allowed)
            if updated is None:
                return
            self.structure.app_order = updated
            self.structure.dirty = True
            self._render()
            return
        if not scope.startswith("g:"):
            return
        try:
            gerencia = self.structure.gerencias[int(scope.split(":")[1])]
        except (IndexError, ValueError):
            return
        updated = move_among(list(gerencia.apps), app_id, delta, allowed=allowed)
        if updated is None:
            return
        gerencia.apps = updated
        self.structure.dirty = True
        self._render()

    def _structure_move_tree(self, scope: str, item_id: str, delta: int) -> None:
        """Sobe ou desce um setor, ou um sub-setor dentro do setor."""
        if scope == "setor":
            try:
                index = int(item_id)
            except ValueError:
                return
            setores = list(self.structure.setores)
            updated = move_among([str(i) for i in range(len(setores))], str(index), delta)
            if updated is None:
                return
            self.structure.setores = [setores[int(old)] for old in updated]
            old_to_new = {int(old): new for new, old in enumerate(updated)}
            self.structure.sel = _remap_setor_sel(self.structure.sel or "", old_to_new)
            self.structure.dirty = True
            self._render()
            return
        try:
            si = int(scope.split(":", 1)[1])
            sub_index = int(item_id)
            setor = self.structure.setores[si]
        except (IndexError, ValueError):
            return
        subs = list(setor.sub_setores)
        updated = move_among([str(i) for i in range(len(subs))], str(sub_index), delta)
        if updated is None:
            return
        setor.sub_setores = [subs[int(old)] for old in updated]
        old_to_new = {int(old): new for new, old in enumerate(updated)}
        self.structure.sel = _remap_sub_sel(self.structure.sel or "", si, old_to_new)
        self.structure.dirty = True
        self._render()

    def _structure_new(self, kind: str) -> None:
        self._structure_new_at(kind, None)

    def _structure_new_subsetor(self, setor_index: int) -> None:
        self._structure_new_at("subsetor", setor_index)

    def _structure_new_at(self, kind: str, setor_index: int | None) -> None:
        if not self.can_publish:
            return
        self.structure.dirty = True
        if kind == "gerencia":
            self.structure.gerencias.append(DraftGerencia(nome="Nova gerencia"))
            self.structure.sel = f"g:{len(self.structure.gerencias) - 1}"
        elif kind == "setor":
            self.structure.setores.append(DraftSetor(nome="Novo setor"))
            self.structure.sel = f"s:{len(self.structure.setores) - 1}"
        elif kind == "subsetor":
            si = setor_index
            sel = self.structure.sel or ""
            if si is None:
                if sel.startswith("s:"):
                    si = int(sel.split(":")[1])
                elif sel.startswith("sub:"):
                    si = int(sel.split(":")[1])
                elif self.structure.setores:
                    si = len(self.structure.setores) - 1
            if si is None:
                self.structure.message = "Crie um setor antes do sub-setor."
                self._render()
                return
            if si < 0 or si >= len(self.structure.setores):
                return
            setor = self.structure.setores[si]
            setor.sub_setores.append(DraftSubSetor(nome="Novo sub-setor"))
            self.structure.sel = f"sub:{si}:{len(setor.sub_setores) - 1}"
        self._render()

    def _structure_delete(self, sel: str) -> None:
        if not self.can_publish or self.structure.busy or self.publish_form.busy or self._confirm_open:
            return
        label = "este item"
        if sel.startswith("g:"):
            try:
                g = self.structure.gerencias[int(sel.split(":")[1])]
                label = f"a gerencia \"{g.nome or g.id or 'Gerencia'}\""
            except (IndexError, ValueError):
                return
        elif sel.startswith("s:"):
            try:
                s = self.structure.setores[int(sel.split(":")[1])]
                label = f"o setor \"{s.nome or s.id or 'Setor'}\""
            except (IndexError, ValueError):
                return
        elif sel.startswith("sub:"):
            try:
                _, si, subi = sel.split(":")
                sub = self.structure.setores[int(si)].sub_setores[int(subi)]
                label = f"o sub-setor \"{sub.nome or sub.id or 'Sub-setor'}\""
            except (IndexError, ValueError):
                return
        else:
            return
        self._confirm_dialog(
            "Excluir?",
            f"Excluir {label}? Sim atualiza o catalog.json agora. Nao cancela.",
            lambda: self._structure_delete_confirmed(sel),
        )

    def _structure_delete_confirmed(self, sel: str) -> None:
        if not self.can_publish or self.structure.busy or self.publish_form.busy:
            return
        remote = False
        try:
            if sel.startswith("g:"):
                i = int(sel.split(":")[1])
                g = self.structure.gerencias[i]
                remote = bool(g.orig_id)
                del self.structure.gerencias[i]
                self.structure.sel = ""
            elif sel.startswith("s:"):
                i = int(sel.split(":")[1])
                setor = self.structure.setores[i]
                remote = bool(setor.orig_id)
                del self.structure.setores[i]
                self.structure.sel = ""
            elif sel.startswith("sub:"):
                _, si, subi = sel.split(":")
                si_i, sub_i = int(si), int(subi)
                sub = self.structure.setores[si_i].sub_setores[sub_i]
                remote = bool(sub.orig_id)
                del self.structure.setores[si_i].sub_setores[sub_i]
                self.structure.sel = f"s:{si_i}"
            else:
                return
        except (IndexError, ValueError):
            return
        self.structure.dirty = True
        if remote:
            self._structure_save()
        else:
            self._render()

    def _confirm_dialog(self, title: str, body: str, on_yes) -> None:
        if self._confirm_open or self.structure.busy or self.publish_form.busy:
            return
        self._confirm_open = True
        dlg_holder: dict = {"done": False}

        def _close(_e=None) -> None:
            self._confirm_open = False
            dlg = dlg_holder.get("dlg")
            pop = getattr(self.page, "pop_dialog", None)
            if callable(pop):
                try:
                    pop()
                    return
                except Exception:
                    pass
            if dlg is not None:
                try:
                    dlg.open = False
                    self.page.update()
                except Exception:
                    pass

        def _yes(e) -> None:
            if dlg_holder["done"]:
                return
            dlg_holder["done"] = True
            _close()
            on_yes()

        dlg = ft.AlertDialog(
            modal=True,
            title=ft.Text(title),
            content=ft.Text(body),
            actions=[
                ft.TextButton(content="Nao", on_click=_close),
                ft.FilledButton(content="Sim", on_click=_yes),
            ],
        )
        dlg_holder["dlg"] = dlg
        show = getattr(self.page, "show_dialog", None)
        if callable(show):
            show(dlg)
            return
        open_fn = getattr(self.page, "open", None)
        if callable(open_fn):
            open_fn(dlg)
            return
        try:
            self.page.overlay.append(dlg)
            dlg.open = True
            self.page.update()
        except Exception:
            self._confirm_open = False

    def _structure_save(self) -> None:
        if not self.can_publish or self._catalog_forms_busy():
            return
        self.structure.busy = True
        self.structure.conflict = False
        self.structure.hold_scroll = True
        self.structure.notice = ""
        self.structure.notice_ok = False
        self.structure.message = "Publicando estrutura..."
        self.structure.progress = -1.0
        self._render()
        form = self.structure
        self.page.run_thread(lambda: self._structure_save_worker(form))

    def _structure_save_worker(self, form: StructureFormState) -> None:
        result = save_catalog_structure(
            form,
            expected_fingerprint=form.fingerprint,
            progress=self._on_publish_progress,
        )
        if result.conflict:
            self.structure.busy = False
            self.structure.conflict = True
            self.structure.hold_scroll = True
            self.structure.message = result.message
            self._render()
            self.structure.hold_scroll = False
            return
        if not result.ok:
            self.structure.busy = False
            self.structure.hold_scroll = True
            self.structure.message = result.message
            self._render()
            self.structure.hold_scroll = False
            return
        if result.catalog is not None:
            self.catalog = result.catalog
        else:
            provider = SharePointCatalogProvider()
            synced = provider.sync(progress=self._on_publish_progress)
            if synced.ok:
                self.catalog = synced.catalog
        self._apply_gerencia_filter()
        fp = result.fingerprint or fingerprint_cache_file()
        self.publish_form.fingerprint = fp
        sel = form.sel
        self.structure = structure_from_catalog(self.catalog, fp)
        self.structure.sel = sel
        self.structure.notice = "Catalogo salvo."
        self.structure.notice_ok = True
        self.structure.hold_scroll = False
        self.catalog_tab = "estrutura"
        self._render()

    def _run_catalog_app(self, app: AppInfo) -> None:
        if self.opening_app_id:
            return
        if self.app_job_busy and self.app_job_app_id == app.id:
            return
        self.opening_app_id = app.id
        self.run_error = ""
        if self.detail_notice_app_id == app.id:
            self.detail_notice = ""
            self.detail_notice_app_id = None
        self._render()
        self.page.run_thread(lambda: self._open_catalog_app_worker(app))

    def _open_still_pending(self, app: AppInfo) -> bool:
        return self.opening_app_id == app.id and not self.app_job_busy

    def _open_catalog_app_worker(self, app: AppInfo) -> None:
        launched = False
        try:
            if not self._open_still_pending(app):
                return
            self._refresh_running(force=True)
            if not self._open_still_pending(app):
                return
            if self._this_app_running(app.id):
                self.run_error = _ALREADY_RUNNING_ERROR
                return
            state = self.storage.get_state(app.id)
            if not state.local_path:
                self.run_error = "Arquivo nao encontrado. Use Baixar / Instalar."
                return
            if not self._open_still_pending(app):
                return
            try:
                launched_proc = launch_file(
                    state.local_path,
                    app_id=app.id,
                    app_name=app.nome,
                    versao=app.versao,
                )
            except RunError as exc:
                self.run_error = str(exc)
                return
            self.run_error = ""
            launched = True
            try:
                record_event(acao="executou", app=app.id, versao=app.versao)
            except Exception:
                pass
            self._remember_launched(launched_proc)
            self._clear_force_stop_error(app.id)
            self._refresh_running(force=True)
        finally:
            if self.opening_app_id == app.id:
                self.opening_app_id = None
            self._render()
            if launched:
                def _nudge() -> None:
                    time.sleep(0.5)
                    self._refresh_running(force=True)
                    self._render()

                self.page.run_thread(_nudge)

    def _request_app_update(self, app: AppInfo) -> None:
        if self.app_job_busy or self.update_busy or getattr(self, "_force_stop_id", None):
            return
        if self.opening_app_id and self.opening_app_id != app.id:
            return
        self.opening_app_id = None
        self._refresh_running(force=True)
        self.app_job_busy = True
        self.app_job_app_id = app.id
        self.app_job_progress = -1.0
        self.app_job_message = "Preparando atualizacao..."
        self.run_error = ""
        self._render()
        self.page.run_thread(lambda: self._update_catalog_app_worker(app))

    def _request_uninstall(self, app: AppInfo) -> None:
        if (
            self.opening_app_id
            or self.app_job_busy
            or self.update_busy
            or self._confirm_open
            or getattr(self, "_force_stop_id", None)
        ):
            return
        self._refresh_running(force=True)
        if self._this_app_running(app.id):
            self.run_error = "Feche o aplicativo antes de desinstalar."
            self._set_detail_notice(app.id, self.run_error)
            self._render()
            return
        nome = app.nome or app.id
        self._confirm_dialog(
            "Desinstalar?",
            f'Desinstalar "{nome}"? Sim remove os arquivos locais. Nao cancela.',
            lambda: self._uninstall_confirmed(app),
        )

    def _uninstall_confirmed(self, app: AppInfo) -> None:
        if self.opening_app_id or self.app_job_busy or self.update_busy:
            return
        self.app_job_busy = True
        self.app_job_app_id = app.id
        self.app_job_progress = -1.0
        self.app_job_message = "Desinstalando..."
        self.run_error = ""
        self.detail_notice = ""
        self.detail_notice_app_id = None
        self._render()
        self.page.run_thread(lambda: self._uninstall_worker(app))

    def _uninstall_worker(self, app: AppInfo) -> None:
        try:
            self.storage.uninstall(app.id)
            try:
                record_event(acao="desinstalou", app=app.id, versao=app.versao)
            except Exception:
                pass
            msg = "Desinstalação concluída."
        except Exception as exc:
            msg = f"Erro ao desinstalar: {exc}"
        self.app_job_busy = False
        self.app_job_app_id = None
        self.app_job_progress = None
        self.app_job_message = msg
        self._set_detail_notice(app.id, msg)
        self._render()

    def _update_catalog_app_worker(self, app: AppInfo) -> None:
        reopen = False
        state = self.storage.get_state(app.id)
        pids = list(self._running_pids.get(app.id) or [])
        if not pids and state.local_path:
            pids = running_catalog_map({app.id: state.local_path}).get(app.id, [])
        if pids:
            if is_spreadsheet_target(state.local_path, app):
                self.app_job_busy = False
                self.app_job_app_id = None
                self.app_job_progress = None
                self.app_job_message = EXCEL_UPDATE_BLOCKED
                self.run_error = EXCEL_UPDATE_BLOCKED
                self._render()
                return
            self.app_job_message = "Encerrando o aplicativo em execucao..."
            self.app_job_progress = -1.0
            self._render()
            err = terminate_pids(pids)
            if err:
                self.app_job_busy = False
                self.app_job_app_id = None
                self.run_error = err
                self._refresh_running(force=True)
                self._render()
                return
            reopen = True
            self._refresh_running(force=True)

        def on_progress(pct: float, msg: str) -> None:
            self.app_job_progress = pct
            self.app_job_message = msg
            try:
                self._render()
            except Exception:
                pass

        result = self.manager.download(
            app,
            progress=on_progress,
            expected_sha256=app.sha256,
        )
        if result.outcome != DownloadOutcome.SUCCESS:
            self.app_job_busy = False
            self.app_job_app_id = None
            self.app_job_progress = None
            self.run_error = result.message or "Falha ao atualizar o aplicativo."
            self._render()
            return

        self.app_job_progress = 1.0
        self.app_job_message = result.message or "Atualizacao concluida."
        if reopen:
            new_state = self.storage.get_state(app.id)
            if new_state.local_path:
                self.app_job_message = "Reabrindo o aplicativo..."
                self._render()
                try:
                    launched_proc = launch_file(
                        new_state.local_path,
                        app_id=app.id,
                        app_name=app.nome,
                        versao=app.versao,
                    )
                    self._remember_launched(launched_proc)
                    self._clear_force_stop_error(app.id)
                    time.sleep(0.4)
                except RunError as exc:
                    self.run_error = str(exc)
        self.app_job_busy = False
        self.app_job_app_id = None
        self._set_detail_notice(app.id, self.app_job_message)
        self._refresh_running(force=True)
        self._render()

    def _download_suite_update(self) -> None:
        if self.update_busy:
            return
        suite = self.catalog.suite
        if not suite.available:
            return
        self.update_busy = True
        self.update_failed = False
        self.update_done = False
        self.update_path = None
        self.update_progress = -1.0
        self.update_message = "Baixando atualizacao..."
        self._render()
        self.page.run_thread(self._download_suite_worker)

    def _download_suite_worker(self) -> None:
        suite = self.catalog.suite
        cleanup_update_artifacts()
        dest_dir = updates_dir()
        dest_dir.mkdir(parents=True, exist_ok=True)
        # Nome remoto = URL/catalogo. Nao copia *.new.exe ao lado do hub.
        nome_remoto = catalog_remote_filename(suite.download_url)

        def on_progress(pct: float, msg: str) -> None:
            self.update_progress = pct
            self.update_message = msg
            try:
                self._render()
            except Exception:
                pass

        result = download_sharepoint_file(
            link=suite.download_url,
            pasta_destino=dest_dir,
            nome_arquivo=nome_remoto,
            progress=on_progress,
            expected_sha256=self.catalog.suite_sha256,
        )
        if not (result.ok and result.path and result.path.exists()):
            cleanup_update_artifacts()
            self.update_busy = False
            self.update_failed = True
            self.update_progress = None
            self.update_message = result.message or "Falha no download da atualizacao."
            self._render()
            return

        new_exe = result.path
        if can_replace_running():
            self.update_message = "Substituindo o executavel e reiniciando..."
            self.update_progress = 0.95
            self._render()
            err = spawn_replace_and_relaunch(new_exe)
            if err:
                cleanup_update_artifacts()
                self.update_busy = False
                self.update_failed = True
                self.update_message = err
                self.update_path = None
                self._render()
                return
            self.update_done = True
            self.update_busy = False
            self._exiting = True
            try:
                record_event(
                    acao="atualizou",
                    app="suite",
                    versao=str(suite.versao or ""),
                )
                self._flush_telemetry()
            except Exception:
                pass
            if self._tray is not None:
                self._tray.stop()
            # Saida normal: o bootloader pode limpar o _MEI. O .cmd so inicia
            # o exe novo depois que este PID acabar, e apaga updates/ e extras.
            try:
                self.page.window.prevent_close = False
                self.page.update()
                self.page.run_task(self.page.window.destroy)
            except Exception:
                os._exit(0)
            return

        # Sem troca in-place (dev / nao Windows): fallback no Downloads + Explorer
        downloads = config.user_downloads_dir()
        downloads.mkdir(parents=True, exist_ok=True)
        fallback = downloads / saved_exe_filename()
        try:
            if new_exe.resolve() != fallback.resolve():
                if fallback.exists():
                    fallback.unlink()
                fallback.write_bytes(new_exe.read_bytes())
            path_show = fallback if fallback.exists() else new_exe
        except OSError:
            path_show = new_exe
        cleanup_update_artifacts()
        if not Path(path_show).exists() and fallback.exists():
            path_show = fallback
        self.update_path = str(path_show)
        self.update_done = False
        self.update_busy = False
        self.update_failed = True
        self.update_progress = 1.0
        self.update_message = (
            f'Download ok, mas a troca automatica so roda no .exe Windows. '
            f'Arquivo: "{path_show.name}".'
        )
        self._reveal_in_explorer(path_show)
        self._render()

    def _reveal_in_explorer(self, path: Path) -> None:
        try:
            if not path.exists():
                return
            if sys.platform.startswith("win"):
                subprocess.Popen(["explorer", "/select,", str(path.resolve())])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-R", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path.parent)])
        except Exception:
            pass

    # ------------------------------------------------------------------
    def _ensure_catalog_shell(self) -> ft.Column:
        self._publish_layout.controls = [self._sess_pub_sel, self._sess_pub_edit]
        self._estrutura_layout.controls = [self._sess_str_sel, self._sess_str_edit]
        if getattr(self, "_dicas_layout", None) is not None:
            self._dicas_layout.controls = [self._sess_dicas_sel, self._sess_dicas_edit]
        if getattr(self, "_links_layout", None) is not None:
            self._links_layout.controls = [self._sess_links_sel, self._sess_links_edit]
        self._catalog_session_box.content = self._session_host
        if self._catalog_shell is None:
            self._session_host.content = self._publish_layout
            self._catalog_shell = ft.Column(
                expand=True,
                spacing=12,
                controls=[
                    ft.Text("Catalogo", size=22, weight=ft.FontWeight.BOLD, color=config.COLOR_TEXT),
                    self._catalog_tabs,
                    self._catalog_session_box,
                ],
            )
        else:
            title = self._catalog_shell.controls[0] if self._catalog_shell.controls else None
            if not isinstance(title, ft.Text):
                title = ft.Text("Catalogo", size=22, weight=ft.FontWeight.BOLD, color=config.COLOR_TEXT)
            self._catalog_shell.controls = [title, self._catalog_tabs, self._catalog_session_box]
        return self._catalog_shell

    def _render(self) -> None:
        self._sync_screen_visible = False
        fav_ids = self._favorite_ids()
        installed_ids = {
            app.id
            for app in self.apps
            if self.storage.get_state(app.id).status == InstallStatus.INSTALLED
        }
        favorite_links = self._visible_favorite_links()
        has_favs = self._has_visible_favorites() or bool(favorite_links)
        if self.show_favorites and not has_favs:
            self.show_favorites = False
        if getattr(self, "show_links", False) and not self._links_menu_visible():
            self.show_links = False

        if self.selected_setor is not None:
            visible_ids = {s.id for s in setores_visiveis(self.view_catalog)}
            if self.selected_setor not in visible_ids:
                self.selected_setor = None

        if self.selected_id is not None and self.selected_id not in self.apps_by_id:
            self.selected_id = None

        links_on = getattr(self, "show_links", False)
        home_selected = (
            self.selected_id is None
            and self.selected_setor is None
            and not self.show_favorites
            and not self.show_publish
            and not links_on
        )
        favorites_selected = self.show_favorites and self.selected_id is None
        links_selected = links_on and self.selected_id is None and not self.show_publish
        running_name = self._running_app_names()
        self._home_tip_balloon = None

        self.sidebar_holder.content = build_sidebar(
            self.view_catalog,
            gerencias=self.catalog.gerencias,
            home_selected=home_selected,
            favorites_selected=favorites_selected,
            selected_setor_id=self.selected_setor,
            selected_gerencia_id=self.selected_gerencia_id,
            show_favorites=has_favs,
            show_links=self._links_menu_visible(),
            links_selected=links_selected,
            on_links=self._go_links,
            suite_update=self.catalog.suite,
            update_available=self._update_available() or self.update_busy or self.update_failed,
            update_busy=self.update_busy,
            update_message=self.update_message,
            update_progress=self.update_progress,
            update_done=self.update_done,
            update_failed=self.update_failed,
            on_home=self._go_home,
            on_favorites=self._go_favorites,
            on_select_setor=self._select_setor,
            on_select_gerencia=self._select_gerencia,
            on_download_update=self._download_suite_update,
            on_check_updates=self._check_updates,
            check_updates_busy=self.check_updates_busy,
            check_updates_notice=self.sync_notice,
            start_with_windows=self.preferences.get_start_with_windows(),
            on_toggle_startup=self._toggle_startup,
            show_startup_toggle=sys.platform.startswith("win"),
            running_app_name=running_name,
            show_publish=self.can_publish,
            publish_selected=self.show_publish,
            on_publish=self._go_publish if self.can_publish else None,
        )

        if self.show_publish and self.can_publish:
            shell = self._ensure_catalog_shell()
            bind_catalog_view(
                self.catalog,
                self.publish_form,
                self.structure,
                self.catalog_tab,
                on_tab=self._catalog_tab,
                on_select_app=self._publish_select,
                on_save=self._publish_save,
                on_cancel=self._publish_cancel,
                on_pick=self._publish_pick,
                on_field=self._publish_field,
                on_reopen=self._publish_reopen,
                on_refresh_folders=lambda: self._refresh_publish_folders(True),
                on_delete_app=self._publish_delete,
                on_structure_select=self._structure_select,
                on_structure_field=self._structure_field,
                on_structure_toggle_app=self._structure_toggle_app,
                on_structure_move_app=self._structure_move_app,
                on_structure_new=self._structure_new,
                on_structure_new_subsetor=self._structure_new_subsetor,
                on_structure_delete=self._structure_delete,
                on_structure_save=self._structure_save,
                on_structure_reopen=self._publish_reopen,
                tab_row=self._catalog_tabs,
                session_host=self._session_host,
                publish_layout=self._publish_layout,
                estrutura_layout=self._estrutura_layout,
                publish_select=self._sess_pub_sel,
                publish_edit=self._sess_pub_edit,
                structure_select=self._sess_str_sel,
                structure_edit=self._sess_str_edit,
                dicas=self.dicas,
                on_dicas_save=self._dicas_save,
                on_dicas_pick=lambda: self._publish_pick("dicas"),
                on_dicas_field=self._dicas_field,
                dicas_layout=self._dicas_layout,
                dicas_select=self._sess_dicas_sel,
                dicas_edit=self._sess_dicas_edit,
                links=self.links_form,
                on_links_save=self._links_save,
                on_links_pick=lambda: self._publish_pick("links"),
                on_links_field=self._links_field,
                links_layout=self._links_layout,
                links_select=self._sess_links_sel,
                links_edit=self._sess_links_edit,
                feedback=self.feedback_form,
                feedback_app_names={app.id: app.nome for app in self.catalog.apps},
                on_feedback_save=self._feedback_save,
                on_feedback_pick=lambda: self._publish_pick("feedback"),
                on_feedback_field=self._feedback_field,
                feedback_layout=self._feedback_layout,
                feedback_select=self._sess_feedback_sel,
                feedback_edit=self._sess_feedback_edit,
                telemetria=self.telemetria_form,
                on_telemetria_save=self._telemetria_save,
                on_telemetria_field=self._telemetria_field,
                on_telemetria_consolidate=self._telemetria_consolidate,
                telemetria_layout=self._telemetria_layout,
                telemetria_body=self._sess_telemetria,
                telemetria_panel=self._sess_telemetria_panel,
            )
            self.content_holder.content = shell
        elif self.selected_id is not None:
            app = self.apps_by_id.get(self.selected_id)
            if app is None:
                self.content_holder.content = ft.Text(
                    "Aplicativo nao encontrado.", color=config.COLOR_TEXT
                )
            elif self.show_feedback and self.catalog.feedback.configured:
                self.content_holder.content = self._feedback_content(app)
            elif (
                self.show_tutorial
                and app.has_tutorial
                and self.storage.get_state(app.id).status == InstallStatus.INSTALLED
            ):
                self.content_holder.content = TutorialView(
                    self.page,
                    app,
                    self._close_tutorial,
                ).build()
            else:
                if self.show_feedback and not self.catalog.feedback.configured:
                    self.show_feedback = False
                if self.show_tutorial and (
                    not app.has_tutorial
                    or self.storage.get_state(app.id).status != InstallStatus.INSTALLED
                ):
                    self.show_tutorial = False
                self.content_holder.content = AppDetailView(
                    self.page,
                    app,
                    self.storage,
                    self.manager,
                    is_favorite=app.id in fav_ids,
                    on_toggle_favorite=self._toggle_favorite,
                    on_run=self._run_catalog_app,
                    on_force_stop=self._request_force_stop,
                    on_update_app=self._request_app_update,
                    on_uninstall=self._request_uninstall,
                    on_tutorial=self._open_tutorial,
                    on_feedback=self._open_feedback,
                    feedback_enabled=self.catalog.feedback.configured,
                    on_status=self._set_detail_notice,
                    this_app_running=self._this_app_running(app.id),
                    force_stop=self._suite_started(app.id) is not None,
                    force_stop_busy=getattr(self, "_force_stop_id", None) == app.id,
                    force_stop_error=(
                        getattr(self, "_force_stop_error", "")
                        if getattr(self, "_force_stop_error_app", None) == app.id
                        else ""
                    ),
                    work_busy=self.app_job_busy and self.app_job_app_id == app.id,
                    work_progress=self.app_job_progress if self.app_job_app_id == app.id else None,
                    work_message=self._detail_work_message(app.id),
                    opening=self.opening_app_id == app.id,
                ).build()
        elif getattr(self, "show_links", False):
            try:
                groups = load_local_links()
            except Exception:
                groups = []
            self.content_holder.content = build_links_view(
                groups,
                self.page,
                favorite_urls=self._link_favorite_urls(),
                on_toggle_favorite=self._toggle_link_favorite,
            )
        elif self.show_favorites:
            self.content_holder.content = build_favoritos_view(
                self._visible_favorite_apps(),
                self._select_app,
                favorite_ids=fav_ids,
                on_toggle_favorite=self._toggle_favorite,
                installed_ids=installed_ids,
                link_items=favorite_links,
                page=self.page,
                on_toggle_link=self._toggle_link_favorite,
                on_reorder_app=self._reorder_favorite_app_to,
                on_reorder_link=self._reorder_favorite_link_to,
            )
        elif self.selected_setor is not None:
            filtrados = apps_do_setor(self.apps, self.selected_setor)
            setor_info = self.catalog.setor_by_id(self.selected_setor)
            if setor_info is None:
                from models import SetorInfo

                setor_info = SetorInfo(
                    id=self.selected_setor,
                    nome=self.selected_setor,
                    descricao="",
                )
            self.content_holder.content = build_setor_view(
                setor_info,
                filtrados,
                self._select_app,
                favorite_ids=fav_ids,
                on_toggle_favorite=self._toggle_favorite,
                installed_ids=installed_ids,
            )
        else:
            if getattr(self, "show_feedback", False) and self.catalog.feedback.configured:
                self._home_tip_balloon = None
                self.content_holder.content = self._feedback_content(platform_feedback_app())
                try:
                    self.page.update()
                except Exception:
                    pass
                return
            if getattr(self, "show_feedback", False) and not self.catalog.feedback.configured:
                self.show_feedback = False
            tip = getattr(self, "_current_tip", None) if self._home_is_current() else None
            home = build_home(
                self.apps,
                self._select_app,
                gerencia=self._gerencia_atual(),
                favorite_ids=fav_ids,
                on_toggle_favorite=self._toggle_favorite,
                installed_ids=installed_ids,
                tip=tip,
                on_open_url=self._open_tip_link,
                on_feedback=self._open_platform_feedback,
                feedback_enabled=self.catalog.feedback.configured,
            )
            self._home_tip_balloon = getattr(home, "_suite_tip", None)
            extras: list[ft.Control] = []
            if self.sync_message and getattr(self, "sync_catalog_failure", False):
                extras.append(
                    build_catalog_sync_failure_card(
                        self.sync_message,
                        from_cache=bool(getattr(self, "sync_from_cache", False)),
                        expanded=bool(getattr(self, "sync_detail_open", False)),
                        on_toggle=self._toggle_sync_detail,
                    )
                )
            elif self.sync_message:
                extras.append(
                    ft.Container(
                        bgcolor=config.COLOR_SURFACE,
                        border_radius=8,
                        padding=12,
                        content=ft.Text(self.sync_message, size=12, color="#B9CEC3"),
                    )
                )
            if self.update_busy:
                extras.append(
                    ft.Container(
                        bgcolor=config.COLOR_SURFACE,
                        border_radius=8,
                        padding=12,
                        content=ft.Column(
                            spacing=8,
                            tight=True,
                            controls=[
                                ft.Text(
                                    progress_label(self.update_progress, self.update_message)
                                    or "Atualizando...",
                                    size=12,
                                    color="#B9CEC3",
                                ),
                                ft.ProgressBar(
                                    value=bar_value(self.update_progress),
                                    color=config.COLOR_ACCENT,
                                    bgcolor="#0A0F0C",
                                ),
                            ],
                        ),
                    )
                )
            if extras and tip is None:
                self.content_holder.content = ft.Column(
                    expand=True,
                    scroll=ft.ScrollMode.AUTO,
                    spacing=16,
                    controls=[*extras, home],
                )
            elif extras:
                self.content_holder.content = ft.Column(
                    expand=True,
                    spacing=16,
                    controls=[*extras, ft.Container(expand=True, content=home)],
                )
            else:
                self.content_holder.content = home

        try:
            self.page.update()
        except Exception:
            pass


_ALREADY_RUNNING_ERROR = "Este aplicativo ja esta em execucao."


def _launched_alive(running) -> bool:
    if running is None:
        return False
    is_running = getattr(running, "is_running", None)
    if callable(is_running):
        try:
            return bool(is_running())
        except Exception:
            return False
    popen = getattr(running, "popen", None)
    poll = getattr(popen, "poll", None)
    if not callable(poll):
        return False
    try:
        return poll() is None
    except Exception:
        return False


def _launched_pid(running) -> int:
    popen = getattr(running, "popen", None)
    try:
        pid = int(getattr(popen, "pid", 0) or 0)
    except (TypeError, ValueError):
        return 0
    if pid <= 0 or pid == os.getpid():
        return 0
    return pid


def _launched_can_wait(running) -> bool:
    if running is None:
        return False
    if callable(getattr(running, "wait", None)):
        return True
    popen = getattr(running, "popen", None)
    return callable(getattr(popen, "wait", None))


def _wait_launched(running) -> None:
    wait = getattr(running, "wait", None)
    if callable(wait):
        wait()
        return
    popen = getattr(running, "popen", None)
    popen_wait = getattr(popen, "wait", None)
    if callable(popen_wait):
        popen_wait()
        return
    raise RuntimeError("processo sem espera")


def _window_event_name(e) -> str:
    t = getattr(e, "type", None)
    if t is None:
        return ""
    name = getattr(t, "name", None)
    if isinstance(name, str):
        return name.upper()
    text = str(t)
    if "." in text:
        text = text.split(".")[-1]
    return text.upper()


def main(page: ft.Page) -> None:
    app = SuiteApp(page)
    if _hub_instance is not None:
        _hub_instance.watch_restore(app._show_from_tray)


if __name__ == "__main__":
    try:
        ft.run(main, assets_dir=str(config.ASSETS_DIR))
    finally:
        if _hub_instance is not None:
            _hub_instance.release()
