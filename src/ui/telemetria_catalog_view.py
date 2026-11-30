"""Aba Telemetria: link do arquivo e pasta, no formato das outras abas."""
from __future__ import annotations

from collections.abc import Callable

import flet as ft

import config
from services.telemetria import TelemetriaCatalogState
from ui.progress_util import bar_value, label as progress_label
from ui.publish_view import _remember_scroll, bind_form_section, notice_banner, option7_text


def bind_telemetria_form(
    form: TelemetriaCatalogState,
    *,
    on_save: Callable[[], None],
    on_field: Callable[[str, str], None],
    on_reopen: Callable[[], None],
    holder: ft.Container,
    on_consolidate: Callable[[], None] | None = None,
) -> None:
    done_text = form.notice if form.notice else ("" if form.busy else form.message)
    bind_form_section(
        holder,
        "Selecionar ou adicionar",
        [
            option7_text(
                "Link",
                form.url,
                changed=False,
                on_commit=lambda value: on_field("url", value),
                is_changed=lambda: False,
                multiline=True,
                min_lines=2,
                max_lines=4,
            ),
            option7_text(
                "Pasta destino",
                form.dest_folder,
                changed=False,
                on_commit=lambda value: on_field("dest_folder", value),
                is_changed=lambda: False,
                multiline=True,
                min_lines=2,
                max_lines=4,
            ),
            ft.Text(
                "Cole o link do arquivo e a pasta de destino. Salvar grava o link "
                "no catalogo, como foi colado. Cada lote sobe um arquivo novo na pasta. "
                "Consolidar baixa esses lotes, junta as linhas sem repetir e grava "
                "telemetria.json no link do arquivo.",
                size=12,
                color="#8AA797",
            ),
            ft.Text(
                "O registro esta ativo neste computador.",
                size=14,
                weight=ft.FontWeight.W_600,
                color=config.COLOR_TEXT,
            ),
            ft.Text(
                "Ninguem preenche formulario. A Suite grava abertura, execucao, "
                "saida, download, atualizacao e desinstalacao.",
                size=12,
                color="#8AA797",
            ),
        ],
        on_scroll_offset=lambda value: _remember_scroll(form, "select_scroll", value),
        preserve_inner=form.hold_scroll,
        footer=[
            notice_banner(
                done_text,
                success=form.notice_ok,
                conflict=form.conflict,
                busy=form.busy,
            ),
            ft.ProgressBar(
                value=bar_value(form.progress),
                visible=form.busy,
                color=config.COLOR_ACCENT,
                bgcolor="#0A0F0C",
            ),
            ft.Text(
                progress_label(form.progress, form.message) if form.busy else "",
                size=13,
                color="#B9CEC3",
                visible=form.busy,
            ),
            ft.Row(
                spacing=12,
                controls=[
                    ft.FilledButton(
                        content="Salvar",
                        icon=ft.Icons.SAVE,
                        disabled=form.busy or not (form.url or "").strip(),
                        on_click=lambda e: on_save(),
                    ),
                    ft.OutlinedButton(
                        content="Consolidar",
                        icon=ft.Icons.DOWNLOAD,
                        disabled=(
                            form.busy
                            or not (form.url or "").strip()
                            or not (form.dest_folder or "").strip()
                        ),
                        on_click=lambda e: on_consolidate() if on_consolidate else None,
                    ),
                    ft.TextButton(
                        content="Reabrir catalogo",
                        visible=form.conflict,
                        on_click=lambda e: on_reopen(),
                    ),
                ],
            ),
        ],
    )
