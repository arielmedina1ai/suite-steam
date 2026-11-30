"""Aba Telemetria: campos em cima e o painel do consolidado embaixo."""
from __future__ import annotations

from collections.abc import Callable

import flet as ft

import config
from services.telemetria import TelemetriaCatalogState, resumir_telemetria
from ui.progress_util import bar_value, label as progress_label
from ui.publish_view import _remember_scroll, bind_form_section, notice_banner, option7_text


def _contagem(nome: str, quantidade: int) -> ft.Row:
    return ft.Row(
        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        controls=[
            ft.Text(nome, size=13, color=config.COLOR_TEXT, expand=True),
            ft.Text(str(quantidade), size=13, weight=ft.FontWeight.W_600, color=config.COLOR_ACCENT),
        ],
    )


def _cartao(titulo: str, linhas: list[tuple[str, int]]) -> ft.Container:
    corpo: list[ft.Control] = [
        ft.Text(titulo, size=14, weight=ft.FontWeight.BOLD, color=config.COLOR_ACCENT),
    ]
    corpo.extend(_contagem(nome, quantidade) for nome, quantidade in linhas)
    return ft.Container(
        expand=True,
        bgcolor=config.COLOR_SURFACE,
        border_radius=12,
        border=ft.Border.all(1, "#2C4036"),
        padding=12,
        content=ft.Column(spacing=8, scroll=ft.ScrollMode.AUTO, controls=corpo),
    )


def _painel_controles(form: TelemetriaCatalogState) -> list[ft.Control]:
    eventos = list(form.events or [])
    if not eventos:
        return [
            ft.Text(
                "Ainda nao ha consolidado.",
                size=14,
                color=config.COLOR_TEXT,
            )
        ]
    resumo = resumir_telemetria(eventos)
    return [
        ft.Text(
            f"Total: {resumo['total']}",
            size=13,
            weight=ft.FontWeight.W_600,
            color=config.COLOR_ACCENT,
        ),
        ft.Row(
            spacing=12,
            vertical_alignment=ft.CrossAxisAlignment.START,
            controls=[
                _cartao("Por acao", resumo["por_acao"]),
                _cartao("Por app", resumo["por_app"]),
                _cartao("Por usuario", resumo["por_usuario"]),
            ],
        ),
    ]


def bind_telemetria_form(
    form: TelemetriaCatalogState,
    *,
    on_save: Callable[[], None],
    on_field: Callable[[str, str], None],
    on_reopen: Callable[[], None],
    holder: ft.Container,
    on_consolidate: Callable[[], None] | None = None,
    panel: ft.Container | None = None,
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
        expand=True,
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
    quadro = panel if panel is not None else ft.Container()
    bind_form_section(
        quadro,
        "Consolidado",
        _painel_controles(form),
        expand=True,
    )
