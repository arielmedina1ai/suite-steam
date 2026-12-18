"""Aba Telemetria: campos em cima e o painel do consolidado embaixo."""
from __future__ import annotations

from collections.abc import Callable

import math

import flet as ft
from flet.controls.core.canvas import Arc, Canvas, Circle, Line, Path, Text as CanvasText

import config
from services.telemetria import (
    ACAO_ROTULO,
    VISUALIZACAO_PADRAO,
    VISUALIZACOES,
    TelemetriaCatalogState,
    dados_visualizacao,
    filtrar_telemetria,
    opcoes_filtro,
    resumir_telemetria,
    sem_usuarios_de_publicacao,
    texto_filtro,
    valores_filtro,
)
from ui.progress_util import bar_value, label as progress_label
from ui.publish_view import _remember_scroll, bind_form_section, notice_banner, option7_text

# O frame Selecionar ou adicionar da aba Dicas mede 280.
_SELECT_HEIGHT = 240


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


def _caixa(rotulo: str, marcado: bool, ao_mudar: Callable, *, data: str) -> ft.Checkbox:
    return ft.Checkbox(
        label=rotulo,
        value=marcado,
        data=data,
        label_style=ft.TextStyle(size=13, color=config.COLOR_TEXT),
        fill_color=config.COLOR_ACCENT,
        check_color=config.COLOR_BG,
        on_change=ao_mudar,
    )


def _so_opcoes(atual: str, opcoes: list[str]) -> str:
    return texto_filtro([valor for valor in valores_filtro(atual) if valor in opcoes])


def _lista(chave: str, atual: str, itens: list[tuple[str, str]], on_field: Callable[[str, str], None]) -> ft.Column:
    campo = _CAMPO[chave]
    selecionados = valores_filtro(atual)
    escolhidos = set(selecionados)
    opcoes = [(valor, rotulo) for valor, rotulo in itens if valor and valor != "todos"]

    def _gravar(novos: list[str]) -> None:
        on_field(campo, texto_filtro(novos))

    def _marcar_item(e: object, valor: str) -> None:
        marcado = bool(getattr(getattr(e, "control", None), "value", False))
        novos = [item for item in selecionados if item != valor]
        if marcado:
            novos.append(valor)
        _gravar(novos)

    checks = [
        _caixa("Todos", not escolhidos, lambda _e: _gravar([]), data=f"{campo}:todos"),
    ]
    for valor, rotulo in opcoes:
        checks.append(
            _caixa(
                rotulo,
                valor in escolhidos,
                lambda e, item=valor: _marcar_item(e, item),
                data=f"{campo}:{valor}",
            )
        )
    return ft.Column(
        expand=True,
        spacing=4,
        controls=[
            ft.Text(chave, size=12, color="#8AA797"),
            ft.Container(
                height=min(200, 40 * len(checks)),
                border=ft.Border.all(1, "#2C4036"),
                border_radius=8,
                bgcolor=config.COLOR_SURFACE,
                padding=8,
                content=ft.Column(spacing=0, scroll=ft.ScrollMode.AUTO, controls=checks),
            ),
        ],
    )


_CAMPO = {
    "Usuario": "filtro_usuario",
    "App": "filtro_app",
    "Acao": "filtro_acao",
    "De": "filtro_de",
    "Ate": "filtro_ate",
}


_COR_ACAO = {
    "abriu_suite": "#FFD000",
    "executou": "#008542",
    "encerrou": "#7DCEA0",
    "baixou": "#5DADE2",
    "atualizou": "#F5B041",
    "desinstalou": "#E59866",
}
_COR_EXTRA = ("#C7B3E5", "#F1948A", "#85C1E9", "#F7DC6F")

_LARGURA = 640
_ALTURA = 220
_ESQ = 40
_DIR = 16
_TOPO = 16
_BASE = 36


def _cor_da_acao(chave: str, indice: int) -> str:
    if chave in _COR_ACAO:
        return _COR_ACAO[chave]
    return _COR_EXTRA[indice % len(_COR_EXTRA)]


def _dia_curto(dia: str, anos: set[str]) -> str:
    if len(dia) >= 10 and dia[4] == "-" and dia[7] == "-":
        if len(anos) > 1:
            return f"{dia[8:10]}/{dia[5:7]}/{dia[2:4]}"
        return f"{dia[8:10]}/{dia[5:7]}"
    return dia


def _percentual(parte: int, total: int) -> str:
    if total <= 0:
        return "0%"
    texto = f"{100.0 * parte / total:.1f}"
    if texto.endswith(".0"):
        texto = texto[:-2]
    return texto.replace(".", ",") + "%"


def _quadro(titulo: str, nota: str, corpo: list[ft.Control]) -> ft.Container:
    return ft.Container(
        bgcolor=config.COLOR_SURFACE,
        border_radius=12,
        border=ft.Border.all(1, "#2C4036"),
        padding=12,
        content=ft.Column(
            spacing=10,
            controls=[
                ft.Text(titulo, size=14, weight=ft.FontWeight.BOLD, color=config.COLOR_ACCENT),
                ft.Text(nota, size=12, color="#8AA797"),
                *corpo,
            ],
        ),
    )


def _seletor(atual: str, on_field: Callable[[str, str], None]) -> ft.Column:
    botoes: list[ft.Control] = []
    for item in VISUALIZACOES:
        chave = item["chave"]
        comum = {
            "content": item["titulo"],
            "on_click": lambda e, valor=chave: on_field("visualizacao", valor),
        }
        if chave == atual:
            botoes.append(ft.FilledButton(**comum))
        else:
            botoes.append(ft.OutlinedButton(**comum))
    return ft.Column(
        spacing=6,
        controls=[
            ft.Text("Visualizacao", size=12, color="#8AA797"),
            ft.Row(wrap=True, spacing=8, run_spacing=8, controls=botoes),
        ],
    )


def _indices_rotulo(quantidade: int, limite: int = 8) -> list[int]:
    if quantidade <= limite:
        return list(range(quantidade))
    passo = (quantidade - 1) / (limite - 1)
    vistos: list[int] = []
    for indice in range(limite):
        escolhido = round(indice * passo)
        if not vistos or vistos[-1] != escolhido:
            vistos.append(escolhido)
    return vistos


def _formas_tempo(serie: list[tuple[str, int]], *, area: bool) -> list:
    maior = max((qtd for _nome, qtd in serie), default=1) or 1
    n = len(serie)
    plot_w = _LARGURA - _ESQ - _DIR
    plot_h = _ALTURA - _TOPO - _BASE
    pontos: list[tuple[float, float]] = []
    for indice, (_nome, qtd) in enumerate(serie):
        x = _ESQ + plot_w / 2 if n == 1 else _ESQ + plot_w * indice / (n - 1)
        y = _TOPO + plot_h * (1 - qtd / maior)
        pontos.append((x, y))
    anos = {nome[:4] for nome, _qtd in serie if len(nome) >= 4}
    formas: list = []
    for frac, rotulo in ((1.0, str(maior)), (0.5, str(round(maior / 2))), (0.0, "0")):
        y = _TOPO + plot_h * (1 - frac)
        formas.append(
            Line(
                _ESQ,
                y,
                _LARGURA - _DIR,
                y,
                paint=ft.Paint(color="#2C4036", stroke_width=1),
            )
        )
        if rotulo:
            formas.append(
                CanvasText(
                    34,
                    y,
                    rotulo,
                    style=ft.TextStyle(size=11, color="#8AA797"),
                    alignment=ft.Alignment.CENTER_RIGHT,
                )
            )
    if area and pontos:
        elementos: list = [Path.MoveTo(pontos[0][0], _TOPO + plot_h)]
        elementos.append(Path.LineTo(pontos[0][0], pontos[0][1]))
        for x, y in pontos[1:]:
            elementos.append(Path.LineTo(x, y))
        elementos.append(Path.LineTo(pontos[-1][0], _TOPO + plot_h))
        elementos.append(Path.Close())
        formas.append(
            Path(
                elements=elementos,
                paint=ft.Paint(color="#66FFD000", style=ft.PaintingStyle.FILL),
            )
        )
    traco = ft.Paint(
        color=config.COLOR_ACCENT,
        stroke_width=2.5,
        stroke_cap=ft.StrokeCap.ROUND,
        style=ft.PaintingStyle.STROKE,
    )
    for (x1, y1), (x2, y2) in zip(pontos, pontos[1:]):
        formas.append(Line(x1, y1, x2, y2, paint=traco))
    for x, y in pontos:
        formas.append(
            Circle(
                x,
                y,
                3.5,
                paint=ft.Paint(color=config.COLOR_ACCENT, style=ft.PaintingStyle.FILL),
            )
        )
    for indice in _indices_rotulo(n):
        x, _y = pontos[indice]
        formas.append(
            CanvasText(
                x,
                _ALTURA - _BASE + 8,
                _dia_curto(serie[indice][0], anos),
                style=ft.TextStyle(size=11, color="#8AA797"),
                alignment=ft.Alignment.TOP_CENTER,
            )
        )
    return formas


def _grafico_tempo(
    serie: list[tuple[str, int]],
    *,
    area: bool,
    unidade: str = "",
) -> list[ft.Control]:
    pico_dia, pico = max(serie, key=lambda par: par[1])
    anos = {nome[:4] for nome, _qtd in serie if len(nome) >= 4}
    return [
        ft.Text(
            f"Pico: {pico}{unidade} em {_dia_curto(pico_dia, anos)}",
            size=12,
            color=config.COLOR_TEXT,
        ),
        ft.Row(
            scroll=ft.ScrollMode.AUTO,
            controls=[
                Canvas(
                    width=_LARGURA,
                    height=_ALTURA,
                    shapes=_formas_tempo(serie, area=area),
                )
            ],
        ),
    ]


def _barras_verticais(serie: list[tuple[str, int]]) -> ft.Control:
    maior = max((qtd for _nome, qtd in serie), default=1) or 1
    colunas: list[ft.Control] = []
    for nome, qtd in serie:
        altura = max(6, int(140 * qtd / maior))
        colunas.append(
            ft.Column(
                width=96,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=6,
                controls=[
                    ft.Column(
                        height=168,
                        alignment=ft.MainAxisAlignment.END,
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        spacing=4,
                        controls=[
                            ft.Text(
                                str(qtd),
                                size=12,
                                weight=ft.FontWeight.W_600,
                                color=config.COLOR_ACCENT,
                            ),
                            ft.Container(
                                width=28,
                                height=altura,
                                border_radius=6,
                                bgcolor=config.COLOR_ACCENT,
                            ),
                        ],
                    ),
                    ft.Text(
                        nome,
                        size=11,
                        color=config.COLOR_TEXT,
                        text_align=ft.TextAlign.CENTER,
                        width=96,
                    ),
                ],
            )
        )
    return ft.Row(
        scroll=ft.ScrollMode.AUTO,
        spacing=8,
        vertical_alignment=ft.CrossAxisAlignment.START,
        controls=colunas,
    )


def _barras_horizontais(serie: list[tuple[str, int]]) -> ft.Control:
    maior = max((qtd for _nome, qtd in serie), default=1) or 1
    linhas: list[ft.Control] = []
    for nome, qtd in serie:
        resto = max(maior - qtd, 0)
        trilha: list[ft.Control] = [
            ft.Container(expand=qtd, height=10, border_radius=5, bgcolor=config.COLOR_ACCENT)
        ]
        if resto:
            trilha.append(ft.Container(expand=resto, height=10))
        linhas.append(
            ft.Column(
                spacing=4,
                controls=[
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        controls=[
                            ft.Text(nome, size=12, color=config.COLOR_TEXT, expand=True),
                            ft.Text(
                                str(qtd),
                                size=12,
                                weight=ft.FontWeight.W_600,
                                color=config.COLOR_ACCENT,
                            ),
                        ],
                    ),
                    ft.Row(spacing=0, controls=trilha),
                ],
            )
        )
    return ft.Column(
        spacing=8,
        scroll=ft.ScrollMode.AUTO if len(serie) > 8 else None,
        height=320 if len(serie) > 8 else None,
        controls=linhas,
    )


def _legenda(itens: list[tuple[str, str]]) -> ft.Row:
    marcas: list[ft.Control] = []
    for indice, (chave, rotulo) in enumerate(itens):
        marcas.append(
            ft.Row(
                spacing=6,
                controls=[
                    ft.Container(
                        width=10,
                        height=10,
                        border_radius=2,
                        bgcolor=_cor_da_acao(chave, indice),
                    ),
                    ft.Text(rotulo, size=12, color=config.COLOR_TEXT),
                ],
            )
        )
    return ft.Row(wrap=True, spacing=12, run_spacing=6, controls=marcas)


def _barras_empilhadas(
    acoes: list[tuple[str, str]],
    linhas: list[tuple[str, list[int]]],
) -> ft.Control:
    blocos: list[ft.Control] = [_legenda(acoes)]
    for app, contas in linhas:
        segmentos: list[ft.Control] = []
        partes: list[ft.Control] = []
        for indice, ((_chave, rotulo), qtd) in enumerate(zip(acoes, contas)):
            if not qtd:
                continue
            segmentos.append(
                ft.Container(
                    expand=qtd,
                    height=14,
                    bgcolor=_cor_da_acao(acoes[indice][0], indice),
                )
            )
            partes.append(
                ft.Text(
                    f"{rotulo} {qtd}",
                    size=11,
                    color=_cor_da_acao(acoes[indice][0], indice),
                )
            )
        blocos.append(
            ft.Column(
                spacing=4,
                controls=[
                    ft.Row(
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        controls=[
                            ft.Text(app, size=12, color=config.COLOR_TEXT, expand=True),
                            ft.Text(
                                str(sum(contas)),
                                size=12,
                                weight=ft.FontWeight.W_600,
                                color=config.COLOR_ACCENT,
                            ),
                        ],
                    ),
                    ft.Row(spacing=2, controls=segmentos),
                    ft.Row(wrap=True, spacing=10, run_spacing=2, controls=partes),
                ],
            )
        )
    return ft.Column(
        spacing=12,
        scroll=ft.ScrollMode.AUTO if len(linhas) > 6 else None,
        height=360 if len(linhas) > 6 else None,
        controls=blocos,
    )


def _rosca(fatias: list[tuple[str, str, int]]) -> ft.Control:
    total = sum(qtd for _chave, _rotulo, qtd in fatias) or 1
    formas: list = []
    angulo = -math.pi / 2
    for indice, (chave, _rotulo, qtd) in enumerate(fatias):
        varredura = 2 * math.pi * qtd / total
        formas.append(
            Arc(
                20,
                20,
                160,
                160,
                angulo,
                varredura,
                use_center=True,
                paint=ft.Paint(
                    color=_cor_da_acao(chave, indice),
                    style=ft.PaintingStyle.FILL,
                ),
            )
        )
        angulo += varredura
    formas.append(
        Circle(
            100,
            100,
            52,
            paint=ft.Paint(color=config.COLOR_SURFACE, style=ft.PaintingStyle.FILL),
        )
    )
    legenda: list[ft.Control] = []
    for indice, (chave, rotulo, qtd) in enumerate(fatias):
        legenda.append(
            ft.Row(
                spacing=8,
                controls=[
                    ft.Container(
                        width=10,
                        height=10,
                        border_radius=5,
                        bgcolor=_cor_da_acao(chave, indice),
                    ),
                    ft.Text(rotulo, size=13, color=config.COLOR_TEXT, expand=True),
                    ft.Text(
                        f"{qtd}  {_percentual(qtd, total)}",
                        size=13,
                        weight=ft.FontWeight.W_600,
                        color=config.COLOR_ACCENT,
                    ),
                ],
            )
        )
    return ft.Row(
        spacing=20,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
        controls=[
            ft.Stack(
                width=200,
                height=200,
                controls=[
                    Canvas(width=200, height=200, shapes=formas),
                    ft.Container(
                        width=200,
                        height=200,
                        alignment=ft.Alignment.CENTER,
                        content=ft.Text(
                            str(total),
                            size=22,
                            weight=ft.FontWeight.BOLD,
                            color=config.COLOR_TEXT,
                        ),
                    ),
                ],
            ),
            ft.Column(expand=True, spacing=8, controls=legenda),
        ],
    )


def _grafico_ativo(dados: dict) -> ft.Container:
    if dados["vazio"]:
        corpo = [ft.Text(dados["mensagem"], size=14, color=config.COLOR_TEXT)]
    elif dados["tipo"] == "linha":
        corpo = _grafico_tempo(
            dados["serie"],
            area=False,
            unidade=str(dados.get("unidade") or ""),
        )
    elif dados["tipo"] == "barras":
        corpo = [_barras_verticais(dados["serie"])]
    elif dados["tipo"] == "barras_h":
        corpo = [_barras_horizontais(dados["serie"])]
    elif dados["tipo"] == "empilhadas":
        corpo = [_barras_empilhadas(dados["acoes"], dados["linhas"])]
    elif dados["tipo"] == "rosca":
        corpo = [_rosca(dados["fatias"])]
    else:
        corpo = _grafico_tempo(dados["serie"], area=True)
    return _quadro(dados["titulo"], dados["nota"], corpo)


def _painel_controles(
    form: TelemetriaCatalogState,
    on_field: Callable[[str, str], None],
) -> list[ft.Control]:
    brutos = list(form.events or [])
    if not brutos:
        return [
            ft.Text(
                "Ainda nao ha consolidado.",
                size=14,
                color=config.COLOR_TEXT,
            )
        ]
    eventos = brutos
    if form.excluir_publicadores:
        eventos = sem_usuarios_de_publicacao(eventos, config.PUBLISH_USERS)
    opcoes = opcoes_filtro(eventos)
    form.filtro_usuario = _so_opcoes(form.filtro_usuario, opcoes["usuarios"])
    form.filtro_app = _so_opcoes(form.filtro_app, opcoes["apps"])
    form.filtro_acao = _so_opcoes(form.filtro_acao, opcoes["acoes"])
    form.filtro_de = _so_opcoes(form.filtro_de, opcoes["dias"])
    form.filtro_ate = _so_opcoes(form.filtro_ate, opcoes["dias"])
    chaves = {item["chave"] for item in VISUALIZACOES}
    if form.visualizacao not in chaves:
        form.visualizacao = VISUALIZACAO_PADRAO
    filtrados = filtrar_telemetria(
        eventos,
        usuario=form.filtro_usuario,
        app=form.filtro_app,
        acao=form.filtro_acao,
        de=form.filtro_de,
        ate=form.filtro_ate,
    )
    filtros = ft.Row(
        spacing=8,
        controls=[
            _lista("Usuario", form.filtro_usuario, [(nome, nome) for nome in opcoes["usuarios"]], on_field),
            _lista("App", form.filtro_app, [(nome, nome) for nome in opcoes["apps"]], on_field),
            _lista(
                "Acao",
                form.filtro_acao,
                [(acao, ACAO_ROTULO.get(acao, acao)) for acao in opcoes["acoes"]],
                on_field,
            ),
            _lista("De", form.filtro_de, [(dia, dia) for dia in opcoes["dias"]], on_field),
            _lista("Ate", form.filtro_ate, [(dia, dia) for dia in opcoes["dias"]], on_field),
        ],
    )
    caixa = _caixa(
        "Remover usuarios de publicacao",
        bool(form.excluir_publicadores),
        lambda e: on_field(
            "excluir_publicadores",
            "1" if bool(getattr(getattr(e, "control", None), "value", False)) else "0",
        ),
        data="excluir_publicadores",
    )
    aviso = ft.Text(
        "Varios valores valem juntos. Varios dias contam esses dias; um em De e um em Ate contam o periodo.",
        size=12,
        color="#8AA797",
    )
    if not filtrados:
        return [
            caixa,
            filtros,
            aviso,
            _seletor(form.visualizacao, on_field),
            ft.Text("Nenhum evento neste filtro.", size=14, color=config.COLOR_TEXT),
        ]
    resumo = resumir_telemetria(filtrados)
    dados = dados_visualizacao(filtrados, form.visualizacao)
    return [
        caixa,
        filtros,
        aviso,
        ft.Text(
            f"Total: {resumo['total']}",
            size=13,
            weight=ft.FontWeight.W_600,
            color=config.COLOR_ACCENT,
        ),
        _seletor(form.visualizacao, on_field),
        _grafico_ativo(dados),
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
        ],
        on_scroll_offset=lambda value: _remember_scroll(form, "select_scroll", value),
        preserve_inner=form.hold_scroll,
        expand=False,
        height=_SELECT_HEIGHT,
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
        _painel_controles(form, on_field),
        expand=True,
    )
