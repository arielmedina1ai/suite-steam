"""Aba Estrutura: gerencias, setores, sub-setores e onde os apps ficam."""
from __future__ import annotations

from collections.abc import Callable

import flet as ft

import config
from models import CatalogData
from services.catalog_publish import StructureFormState
from ui.progress_util import bar_value, label as progress_label
from ui.publish_view import _remember_scroll, bind_form_section, notice_banner, option7_text

_DEL_ICON = getattr(ft.Icons, "DELETE", None) or getattr(ft.Icons, "DELETE_FOREVER", ft.Icons.CLOSE)


def _section_divider() -> ft.Control:
    return ft.Container(
        height=1,
        bgcolor="#2A3A33",
        margin=ft.Margin.symmetric(vertical=10),
    )


def _node(
    title: str,
    subtitle: str,
    *,
    selected: bool,
    on_click: Callable[[], None],
) -> ft.Control:
    return ft.Container(
        bgcolor=config.COLOR_PRIMARY_DARK if selected else config.COLOR_BG,
        border_radius=8,
        padding=ft.Padding.symmetric(horizontal=10, vertical=8),
        ink=True,
        on_click=lambda e: on_click(),
        content=ft.Column(
            spacing=2,
            tight=True,
            controls=[
                ft.Text(title, size=13, weight=ft.FontWeight.W_600, color=config.COLOR_TEXT),
                ft.Text(subtitle, size=11, color="#8AA797") if subtitle else ft.Container(),
            ],
        ),
    )


def _app_chip(nome: str) -> ft.Control:
    return ft.Container(
        bgcolor="#1C2A24",
        border_radius=6,
        padding=ft.Padding.symmetric(horizontal=8, vertical=3),
        content=ft.Text(nome, size=11, color="#B9CEC3"),
    )


def _apps_side(catalog: CatalogData, app_ids: list[str]) -> ft.Control:
    by_id = {a.id: a for a in catalog.apps}
    chips: list[ft.Control] = []
    for aid in app_ids:
        app = by_id.get(aid)
        chips.append(_app_chip(app.nome if app is not None else aid))
    if not chips:
        chips.append(ft.Text("nenhum app", size=11, color="#8AA797"))
    return ft.Row(wrap=True, spacing=6, run_spacing=6, controls=chips)


def _icon_btn(icon, tooltip: str, on_click: Callable[[], None]) -> ft.Control:
    attempts = [
        {
            "icon": icon,
            "icon_size": 18,
            "icon_color": config.COLOR_ACCENT,
            "tooltip": tooltip,
            "on_click": lambda e: on_click(),
        },
        {
            "icon": icon,
            "icon_color": config.COLOR_ACCENT,
            "on_click": lambda e: on_click(),
        },
    ]
    for kwargs in attempts:
        try:
            return ft.IconButton(**kwargs)
        except TypeError:
            continue
    return ft.OutlinedButton(content=tooltip, on_click=lambda e: on_click())


def _tree_row(
    node: ft.Control,
    catalog: CatalogData,
    app_ids: list[str],
    *,
    indent: int = 0,
    actions: list[ft.Control] | None = None,
    changed: bool = False,
) -> ft.Control:
    row_controls: list[ft.Control] = [
        ft.Container(width=240, content=node),
    ]
    if actions:
        row_controls.append(ft.Row(spacing=2, controls=actions))
    row_controls.append(ft.Container(expand=True, content=_apps_side(catalog, app_ids)))
    return ft.Container(
        margin=ft.Margin.only(left=indent),
        bgcolor="#2A3820" if changed else None,
        border_radius=8,
        padding=4 if changed else 0,
        border=ft.Border(left=ft.BorderSide(3, config.COLOR_ACCENT)) if changed else None,
        content=ft.Row(
            spacing=8,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            controls=row_controls,
        ),
    )


def _id_index(items, item_id: str) -> int | None:
    key = (item_id or "").strip()
    if not key:
        return None
    for index, item in enumerate(items):
        if item.id == key:
            return index
    return None


def _setor_order_changed(catalog: CatalogData, index: int, setor) -> bool:
    key = (getattr(setor, "orig_id", "") or getattr(setor, "id", "") or "").strip()
    orig = _id_index(catalog.setores, key)
    return orig is not None and orig != index


def _sub_order_changed(catalog: CatalogData, setor, index: int, sub) -> bool:
    parent_key = (getattr(setor, "orig_id", "") or getattr(setor, "id", "") or "").strip()
    key = (getattr(sub, "orig_id", "") or getattr(sub, "id", "") or "").strip()
    parent = catalog.setor_by_id(parent_key) if parent_key else None
    if parent is None:
        return False
    orig = _id_index(parent.sub_setores, key)
    return orig is not None and orig != index


def _setor_apps(catalog: CatalogData, setor_id: str, sub_id: str = "") -> list[str]:
    out: list[str] = []
    for app in catalog.apps:
        if (app.setor or "").strip() != setor_id:
            continue
        if sub_id:
            if (app.sub_setor or "").strip() == sub_id:
                out.append(app.id)
        elif not (app.sub_setor or "").strip():
            out.append(app.id)
    return out


def _ordered_ids(catalog: CatalogData, order: list[str]) -> list[str]:
    """Ids do catalogo na ordem editada. Ids novos, fora da ordem, ficam no fim."""
    ids = [app.id for app in catalog.apps]
    if not order:
        return ids
    known = set(ids)
    ordered = [aid for aid in order if aid in known]
    seen = set(ordered)
    ordered.extend(aid for aid in ids if aid not in seen)
    return ordered


def _changed_box(changed: bool, controls: list[ft.Control]) -> ft.Control:
    return ft.Container(
        bgcolor="#2A3820" if changed else None,
        border_radius=8,
        padding=8 if changed else 0,
        border=ft.Border(left=ft.BorderSide(3, config.COLOR_ACCENT)) if changed else None,
        content=ft.Column(spacing=6, tight=True, controls=controls),
    )


def _move_buttons(
    scope: str,
    app_id: str,
    *,
    can_up: bool,
    can_down: bool,
    busy: bool,
    on_move: Callable[[str, str, int], None] | None,
) -> list[ft.Control]:
    """Subir e Descer, o mesmo par de botoes da ordenacao no catalogo."""

    def _click(delta: int, enabled: bool):
        def _fire(_e: ft.ControlEvent) -> None:
            if not enabled or on_move is None:
                return
            on_move(scope, app_id, delta)

        return _fire

    up = not busy and can_up
    down = not busy and can_down
    return [
        ft.TextButton(
            content="Subir",
            data=f"subir:{scope}:{app_id}",
            disabled=not up,
            on_click=_click(-1, up),
        ),
        ft.TextButton(
            content="Descer",
            data=f"descer:{scope}:{app_id}",
            disabled=not down,
            on_click=_click(1, down),
        ),
    ]


def _app_line(leading: ft.Control, buttons: list[ft.Control]) -> ft.Control:
    return ft.Row(
        spacing=8,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
        controls=[ft.Container(expand=True, content=leading), *buttons],
    )


def bind_structure_form(
    catalog: CatalogData,
    form: StructureFormState,
    *,
    on_select: Callable[[str], None],
    on_field: Callable[[str, str], None],
    on_toggle_app: Callable[[str, bool], None],
    on_new: Callable[[str], None],
    on_new_subsetor: Callable[[int], None],
    on_delete: Callable[[str], None],
    on_save: Callable[[], None],
    on_reopen: Callable[[], None],
    select_holder: ft.Container,
    edit_holder: ft.Container,
    on_move_app: Callable[[str, str, int], None] | None = None,
) -> None:
    tree: list[ft.Control] = [
        _section_divider(),
        ft.Text("Gerencias", size=14, weight=ft.FontWeight.BOLD, color=config.COLOR_TEXT),
        ft.Row(
            spacing=8,
            controls=[
                ft.OutlinedButton(content="Nova gerencia", icon=ft.Icons.ADD, on_click=lambda e: on_new("gerencia")),
            ],
        ),
        _tree_row(
            _node(
                f"(Geral) — {form.gerencia_geral or 'Geral'}",
                "lista completa do catalogo",
                selected=form.sel == "geral",
                on_click=lambda: on_select("geral"),
            ),
            catalog,
            _ordered_ids(catalog, form.app_order),
        ),
    ]
    for i, g in enumerate(form.gerencias):
        key = f"g:{i}"
        tree.append(
            _tree_row(
                _node(
                    g.nome or g.id or "Gerencia",
                    g.id,
                    selected=form.sel == key,
                    on_click=lambda k=key: on_select(k),
                ),
                catalog,
                g.apps,
                actions=[
                    _icon_btn(_DEL_ICON, "Excluir gerencia", lambda k=key: on_delete(k)),
                ],
            )
        )

    tree.extend(
        [
            _section_divider(),
            ft.Text("Setores", size=14, weight=ft.FontWeight.BOLD, color=config.COLOR_TEXT),
            ft.Text(
                "Subir e Descer mudam a ordem dos setores e dos sub-setores. "
                "Salvar estrutura grava e publica essa ordem.",
                size=12,
                color="#8AA797",
            ),
            ft.Row(
                spacing=8,
                controls=[
                    ft.OutlinedButton(content="Novo setor", icon=ft.Icons.ADD, on_click=lambda e: on_new("setor")),
                ],
            ),
        ]
    )
    last_setor = len(form.setores) - 1
    for si, s in enumerate(form.setores):
        skey = f"s:{si}"
        tree.append(
            _tree_row(
                _node(
                    s.nome or s.id or "Setor",
                    s.id,
                    selected=form.sel == skey,
                    on_click=lambda k=skey: on_select(k),
                ),
                catalog,
                _setor_apps(catalog, s.orig_id or s.id),
                changed=_setor_order_changed(catalog, si, s),
                actions=[
                    *_move_buttons(
                        "setor",
                        str(si),
                        can_up=si > 0,
                        can_down=si < last_setor,
                        busy=form.busy,
                        on_move=on_move_app,
                    ),
                    _icon_btn(ft.Icons.ADD, "Novo sub-setor", lambda i=si: on_new_subsetor(i)),
                    _icon_btn(_DEL_ICON, "Excluir setor", lambda k=skey: on_delete(k)),
                ],
            )
        )
        last_sub = len(s.sub_setores) - 1
        for subi, sub in enumerate(s.sub_setores):
            subkey = f"sub:{si}:{subi}"
            tree.append(
                _tree_row(
                    _node(
                        sub.nome or sub.id or "Sub-setor",
                        sub.id,
                        selected=form.sel == subkey,
                        on_click=lambda k=subkey: on_select(k),
                    ),
                    catalog,
                    _setor_apps(catalog, s.orig_id or s.id, sub.orig_id or sub.id),
                    indent=20,
                    changed=_sub_order_changed(catalog, s, subi, sub),
                    actions=[
                        *_move_buttons(
                            f"sub:{si}",
                            str(subi),
                            can_up=subi > 0,
                            can_down=subi < last_sub,
                            busy=form.busy,
                            on_move=on_move_app,
                        ),
                        _icon_btn(_DEL_ICON, "Excluir sub-setor", lambda k=subkey: on_delete(k)),
                    ],
                )
            )

    bind_form_section(
        select_holder,
        "Selecionar ou adicionar",
        [
            ft.Text(
                "Arvore do catalog.json. Apps de cada no aparecem a direita. (Geral) mostra todos.",
                size=13,
                color="#8AA797",
            ),
            *tree,
        ],
        on_scroll_offset=lambda v: _remember_scroll(form, "select_scroll", v),
    )
    editor = _editor(
        catalog,
        form,
        on_field=on_field,
        on_toggle_app=on_toggle_app,
        on_move_app=on_move_app,
    )
    done_text = form.notice if form.notice else ("" if form.busy else form.message)
    bind_form_section(
        edit_holder,
        "Editar",
        [editor],
        on_scroll_offset=lambda v: _remember_scroll(form, "edit_scroll", v),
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
                        content="Salvar estrutura",
                        icon=ft.Icons.SAVE,
                        disabled=form.busy,
                        on_click=lambda e: on_save(),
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


def _geral_order(
    catalog: CatalogData,
    form: StructureFormState,
    *,
    on_move_app: Callable[[str, str, int], None] | None,
) -> ft.Control:
    ids = _ordered_ids(catalog, form.app_order)
    by_id = {app.id: app for app in catalog.apps}
    last = len(ids) - 1
    rows: list[ft.Control] = []
    for index, aid in enumerate(ids):
        app = by_id.get(aid)
        rows.append(
            _app_line(
                ft.Text(
                    app.nome if app is not None else aid,
                    size=14,
                    color=config.COLOR_TEXT,
                ),
                _move_buttons(
                    "geral",
                    aid,
                    can_up=index > 0,
                    can_down=index < last,
                    busy=form.busy,
                    on_move=on_move_app,
                ),
            )
        )
    if not rows:
        rows.append(ft.Text("Nenhum aplicativo no catalogo.", size=12, color="#8AA797"))
    changed = list(form.app_order) != list(form.orig_app_order)
    return _changed_box(
        changed,
        [
            ft.Text(
                "Ordem dos aplicativos",
                size=13,
                weight=ft.FontWeight.W_600,
                color=config.COLOR_TEXT,
            ),
            ft.Text(
                "Subir e Descer mudam a ordem nas listas da Suite. "
                "Salvar estrutura grava e publica essa ordem.",
                size=12,
                color="#8AA797",
            ),
            *rows,
        ],
    )


def _gerencia_app_rows(
    catalog: CatalogData,
    form: StructureFormState,
    index: int,
    gerencia,
    *,
    on_toggle_app: Callable[[str, bool], None],
    on_move_app: Callable[[str, str, int], None] | None,
) -> list[ft.Control]:
    by_id = {app.id: app for app in catalog.apps}
    catalog_ids = _ordered_ids(catalog, form.app_order)
    known = set(catalog_ids)
    members = [aid for aid in gerencia.apps if aid in known]
    member_set = set(members)
    others = [aid for aid in catalog_ids if aid not in member_set]
    scope = f"g:{index}"
    last = len(members) - 1
    rows: list[ft.Control] = []
    for pos, aid in enumerate(members):
        app = by_id.get(aid)
        rows.append(
            _app_line(
                ft.Checkbox(
                    label=app.nome if app is not None else aid,
                    value=True,
                    on_change=lambda e, app_id=aid: on_toggle_app(app_id, bool(e.control.value)),
                ),
                _move_buttons(
                    scope,
                    aid,
                    can_up=pos > 0,
                    can_down=pos < last,
                    busy=form.busy,
                    on_move=on_move_app,
                ),
            )
        )
    for aid in others:
        app = by_id.get(aid)
        rows.append(
            ft.Checkbox(
                label=app.nome if app is not None else aid,
                value=False,
                on_change=lambda e, app_id=aid: on_toggle_app(app_id, bool(e.control.value)),
            )
        )
    if not rows:
        rows.append(ft.Text("Nenhum aplicativo no catalogo.", size=12, color="#8AA797"))
    return rows


def _editor(
    catalog: CatalogData,
    form: StructureFormState,
    *,
    on_field: Callable[[str, str], None],
    on_toggle_app: Callable[[str, bool], None],
    on_move_app: Callable[[str, str, int], None] | None = None,
) -> ft.Control:
    def _draft_text(obj, label: str, key: str, *, multiline: bool = False) -> ft.Control:
        return option7_text(
            label,
            getattr(obj, key),
            changed=obj.is_changed(key),
            on_commit=lambda v, k=key: on_field(k, v),
            is_changed=lambda k=key: obj.is_changed(k),
            multiline=multiline,
            min_lines=2 if multiline else 1,
            max_lines=5 if multiline else 1,
        )

    sel = form.sel or ""
    if sel == "geral" or not sel:
        return ft.Column(
            spacing=10,
            tight=True,
            controls=[
                ft.Text("Geral", size=16, weight=ft.FontWeight.W_600, color=config.COLOR_TEXT),
                option7_text(
                    "Rotulo Geral",
                    form.gerencia_geral,
                    changed=form.gerencia_geral != form.orig_gerencia_geral,
                    on_commit=lambda v: on_field("gerencia_geral", v),
                    is_changed=lambda: form.gerencia_geral != form.orig_gerencia_geral,
                ),
                ft.Text(
                    "Opcao vazia do filtro de gerencia (gerencia_geral). "
                    "A direita desta sessao, (Geral) lista todos os apps do catalogo — "
                    "atribuir a uma gerencia nao remove daqui.",
                    size=12,
                    color="#8AA797",
                ),
                _geral_order(catalog, form, on_move_app=on_move_app),
            ],
        )

    if sel.startswith("g:"):
        idx = int(sel.split(":")[1])
        g = form.gerencias[idx]
        apps_changed = g.is_changed("apps")
        return ft.Column(
            spacing=10,
            tight=True,
            controls=[
                ft.Text("Gerencia", size=16, weight=ft.FontWeight.W_600, color=config.COLOR_TEXT),
                _draft_text(g, "id", "id"),
                _draft_text(g, "Nome", "nome"),
                _draft_text(g, "Descricao", "descricao", multiline=True),
                _changed_box(
                    apps_changed,
                    [
                        ft.Text(
                            "Apps nesta gerencia",
                            size=13,
                            weight=ft.FontWeight.W_600,
                            color=config.COLOR_TEXT,
                        ),
                        *_gerencia_app_rows(
                            catalog,
                            form,
                            idx,
                            g,
                            on_toggle_app=on_toggle_app,
                            on_move_app=on_move_app,
                        ),
                    ],
                ),
            ],
        )

    if sel.startswith("sub:"):
        _, s_raw, sub_raw = sel.split(":")
        s = form.setores[int(s_raw)]
        sub = s.sub_setores[int(sub_raw)]
        return ft.Column(
            spacing=10,
            tight=True,
            controls=[
                ft.Text(f"Sub-setor de {s.nome or s.id}", size=16, weight=ft.FontWeight.W_600, color=config.COLOR_TEXT),
                _draft_text(sub, "id", "id"),
                _draft_text(sub, "Nome", "nome"),
                _draft_text(sub, "Descricao", "descricao", multiline=True),
            ],
        )

    if sel.startswith("s:"):
        s = form.setores[int(sel.split(":")[1])]
        return ft.Column(
            spacing=10,
            tight=True,
            controls=[
                ft.Text("Setor", size=16, weight=ft.FontWeight.W_600, color=config.COLOR_TEXT),
                _draft_text(s, "id", "id"),
                _draft_text(s, "Nome", "nome"),
                _draft_text(s, "Descricao", "descricao", multiline=True),
            ],
        )

    return ft.Container()
