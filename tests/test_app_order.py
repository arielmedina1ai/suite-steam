"""Ordem dos aplicativos na aba Estrutura: Geral, gerencia, listas e publicacao."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import flet as ft

import config
from main import SuiteApp
from models import (
    apps_do_setor,
    group_apps_by_sub_setor,
    parse_catalog_dict,
)
from services.catalog_publish import (
    DraftSetor,
    PublishFormState,
    PublishOutcome,
    catalog_fingerprint,
    move_among,
    order_catalog_apps,
    save_catalog_structure,
    structure_from_catalog,
)
from ui.components import build_sidebar
from ui.home_view import build_home, build_setor_view
from ui.publish_view import GERAL_KEY, bind_publish_form
from ui.structure_view import bind_structure_form


def _setor_payload() -> dict:
    return {
        "gerencia_geral": "Geral",
        "gerencias": [],
        "setores": [
            {
                "id": "s1",
                "nome": "Um",
                "descricao": "primeiro",
                "sub_setores": [
                    {"id": "u1", "nome": "Um-A", "descricao": "a"},
                    {"id": "u2", "nome": "Um-B", "descricao": "b"},
                ],
            },
            {
                "id": "s2",
                "nome": "Dois",
                "descricao": "segundo",
                "sub_setores": [{"id": "d1", "nome": "Dois-A", "descricao": ""}],
            },
        ],
        "apps": [
            {"id": "a", "nome": "Alpha", "setor": "s1", "sub_setor": "u1"},
            {"id": "b", "nome": "Beta", "setor": "s1", "sub_setor": "u2"},
            {"id": "c", "nome": "Certo", "setor": "s2", "sub_setor": "d1"},
        ],
    }


def _catalog_payload() -> dict:
    return {
        "gerencia_geral": "Geral",
        "gerencias": [
            {
                "id": "ops",
                "nome": "Operacao",
                "descricao": "",
                "apps": ["c", "a"],
            }
        ],
        "setores": [
            {
                "id": "s",
                "nome": "Setor",
                "descricao": "",
                "sub_setores": [{"id": "sub", "nome": "Sub", "descricao": ""}],
            }
        ],
        "apps": [
            {"id": "a", "nome": "Alpha", "setor": "s", "sub_setor": "sub", "sha256": "aa"},
            {"id": "b", "nome": "Beta", "setor": "s", "sha256": "bb"},
            {"id": "c", "nome": "Certo", "setor": "s", "sub_setor": "sub", "sha256": "cc"},
            {"id": "d", "nome": "Delta", "setor": "s", "sha256": "dd"},
        ],
    }


def _walk(node):
    yield node
    for child in list(getattr(node, "controls", None) or []):
        yield from _walk(child)
    content = getattr(node, "content", None)
    if content is not None:
        yield from _walk(content)


def _card_names(root) -> list[str]:
    return [
        node.value
        for node in _walk(root)
        if getattr(node, "size", None) == 16 and isinstance(getattr(node, "value", None), str)
    ]


def _move_ids(root, scope: str) -> list[str]:
    prefix = f"subir:{scope}:"
    found = []
    for node in _walk(root):
        data = getattr(node, "data", None)
        if isinstance(data, str) and data.startswith(prefix):
            found.append(data[len(prefix) :])
    return found


def _buttons(root) -> list[tuple[str, str, bool]]:
    rows = []
    for node in _walk(root):
        content = getattr(node, "content", None)
        data = getattr(node, "data", None)
        if content in {"Subir", "Descer"} and isinstance(data, str):
            rows.append((content, data, bool(getattr(node, "disabled", False))))
    return rows


class OrderHelperTests(unittest.TestCase):
    def test_move_stops_at_the_ends_and_keeps_hidden_ids(self) -> None:
        self.assertIsNone(move_among(["a", "b"], "a", -1))
        self.assertIsNone(move_among(["a", "b"], "b", 1))
        self.assertIsNone(move_among(["a", "b"], "z", 1))
        self.assertEqual(move_among(["a", "b", "c"], "a", 1), ["b", "a", "c"])
        self.assertEqual(move_among(["a", "b", "c"], "c", -1), ["a", "c", "b"])
        self.assertEqual(
            move_among(["ghost", "a", "b"], "a", 1, allowed={"a", "b"}),
            ["ghost", "b", "a"],
        )

    def test_catalog_array_follows_the_order_and_keeps_the_rest(self) -> None:
        apps = [
            {"id": "a", "nome": "Alpha", "sha256": "aa"},
            {"id": "b", "nome": "Beta"},
            "solto",
            {"id": "d", "nome": "Delta"},
        ]
        ordered = order_catalog_apps(apps, ["ghost", "d", "a"])
        self.assertEqual([item.get("id") if isinstance(item, dict) else item for item in ordered], ["d", "a", "b", "solto"])
        self.assertEqual(ordered[1]["sha256"], "aa")
        self.assertIs(order_catalog_apps(apps, []), apps)


class ListOrderTests(unittest.TestCase):
    def test_geral_keeps_catalog_order_and_gerencia_uses_its_list(self) -> None:
        catalog = parse_catalog_dict(_catalog_payload())
        geral = catalog.filter_for_gerencia("")
        self.assertEqual([app.id for app in geral.apps], ["a", "b", "c", "d"])
        managed = catalog.filter_for_gerencia("ops")
        self.assertEqual([app.id for app in managed.apps], ["c", "a"])
        setor_apps = apps_do_setor(managed.apps, "s")
        self.assertEqual([app.id for app in setor_apps], ["c", "a"])
        groups = group_apps_by_sub_setor(setor_apps, catalog.setor_by_id("s"))
        self.assertEqual([app.id for app in groups[0][1]], ["c", "a"])

        home = build_home(
            managed.apps,
            lambda _app_id: None,
            gerencia=catalog.gerencia_by_id("ops"),
            favorite_ids=set(),
            on_toggle_favorite=lambda _app_id: None,
        )
        self.assertEqual(_card_names(home), ["Certo", "Alpha"])
        setor = build_setor_view(
            catalog.setor_by_id("s"),
            setor_apps,
            lambda _app_id: None,
            favorite_ids=set(),
            on_toggle_favorite=lambda _app_id: None,
        )
        self.assertEqual(_card_names(setor), ["Certo", "Alpha"])


class _Session:
    def __init__(self, site, progress=None) -> None:
        self.site = site
        self.closed = False

    def start(self) -> str:
        return ""

    def close(self) -> None:
        self.closed = True


def _publish(form, text: str):
    uploaded: dict = {}

    def upload(data, report, session=None, expected_fingerprint=None):
        uploaded["data"] = json.loads(json.dumps(data))
        uploaded["fingerprint"] = expected_fingerprint
        uploaded["closed_during_upload"] = bool(getattr(session, "closed", False))
        return PublishOutcome(ok=True, message="Catalogo publicado.", catalog=parse_catalog_dict(data))

    with (
        patch.object(config, "REMOTE_CATALOG_URL", "https://empresa.sharepoint.com/sites/s/catalog.json"),
        patch(
            "services.catalog_publish.parsear_link_sharepoint",
            return_value={"site_url": "https://empresa.sharepoint.com/sites/s"},
        ),
        patch("services.catalog_publish.PnPWebLoginSession", _Session),
        patch(
            "services.catalog_publish.fetch_remote_catalog_text",
            return_value=(text, ""),
        ),
        patch("services.catalog_publish._upload_catalog_text", upload),
    ):
        outcome = save_catalog_structure(form, expected_fingerprint=catalog_fingerprint(text))
    return outcome, uploaded


class PublishOrderTests(unittest.TestCase):
    def test_save_publishes_geral_and_gerencia_order_on_the_structure_path(self) -> None:
        payload = _catalog_payload()
        text = json.dumps(payload)
        catalog = parse_catalog_dict(payload)
        form = structure_from_catalog(catalog, catalog_fingerprint(text))
        form.app_order = ["c", "a", "b"]
        form.gerencias[0].apps = ["a", "c"]

        outcome, uploaded = _publish(form, text)

        self.assertTrue(outcome.ok)
        apps = uploaded["data"]["apps"]
        self.assertEqual([item["id"] for item in apps], ["c", "a", "b", "d"])
        self.assertEqual(apps[0]["sha256"], "cc")
        self.assertEqual(apps[0]["setor"], "s")
        self.assertEqual(uploaded["data"]["gerencias"][0]["apps"], ["a", "c"])
        self.assertEqual(uploaded["data"]["setores"][0]["id"], "s")
        published = outcome.catalog
        self.assertIsNotNone(published)
        self.assertEqual([app.id for app in published.filter_for_gerencia("").apps], ["c", "a", "b", "d"])
        self.assertEqual([app.id for app in published.filter_for_gerencia("ops").apps], ["a", "c"])

    def test_empty_draft_order_does_not_reorder_the_remote_array(self) -> None:
        payload = _catalog_payload()
        text = json.dumps(payload)
        form = structure_from_catalog(parse_catalog_dict(payload), catalog_fingerprint(text))
        form.app_order = []
        form.gerencias[0].apps = ["a", "c"]

        outcome, uploaded = _publish(form, text)

        self.assertTrue(outcome.ok)
        self.assertEqual([item["id"] for item in uploaded["data"]["apps"]], ["a", "b", "c", "d"])
        self.assertEqual(uploaded["data"]["gerencias"][0]["apps"], ["a", "c"])


class StructureScreenTests(unittest.TestCase):
    def _app(self):
        payload = _catalog_payload()
        catalog = parse_catalog_dict(payload)
        app = SuiteApp.__new__(SuiteApp)
        app.can_publish = True
        app.catalog = catalog
        app.structure = structure_from_catalog(catalog)
        app.publish_form = SimpleNamespace(busy=False)
        app.renders = 0
        app._render = lambda: setattr(app, "renders", app.renders + 1)
        return app

    def _bind(self, app, select, edit) -> None:
        bind_structure_form(
            app.catalog,
            app.structure,
            on_select=lambda _sel: None,
            on_field=lambda _key, _value: None,
            on_toggle_app=lambda _app_id, _checked: None,
            on_new=lambda _kind: None,
            on_new_subsetor=lambda _index: None,
            on_delete=lambda _sel: None,
            on_save=lambda: None,
            on_reopen=lambda: None,
            select_holder=select,
            edit_holder=edit,
            on_move_app=lambda scope, app_id, delta: SuiteApp._structure_move_app(
                app, scope, app_id, delta
            ),
        )

    def test_geral_and_gerencia_reorder_with_subir_descer(self) -> None:
        app = self._app()
        select = ft.Container()
        edit = ft.Container()
        app.structure.sel = "geral"
        self._bind(app, select, edit)

        texts = [getattr(node, "value", None) or "" for node in _walk(edit)]
        self.assertIn("Ordem dos aplicativos", texts)
        self.assertTrue(any("Salvar estrutura grava e publica essa ordem." in text for text in texts))
        self.assertEqual(_move_ids(edit, "geral"), ["a", "b", "c", "d"])
        buttons = _buttons(edit)
        self.assertEqual(buttons[0], ("Subir", "subir:geral:a", True))
        self.assertEqual(buttons[1], ("Descer", "descer:geral:a", False))
        self.assertEqual(buttons[-1], ("Descer", "descer:geral:d", True))
        box = next(
            node
            for node in _walk(edit)
            if any(
                getattr(child, "value", None) == "Ordem dos aplicativos"
                for child in (getattr(getattr(node, "content", None), "controls", None) or [])
            )
        )
        self.assertIsNone(box.border)

        descer_a = next(node for node in _walk(edit) if getattr(node, "data", None) == "descer:geral:a")
        descer_a.on_click(None)
        self.assertEqual(app.structure.app_order, ["b", "a", "c", "d"])
        self.assertTrue(app.structure.dirty)
        self.assertGreater(app.renders, 0)

        self._bind(app, select, edit)
        self.assertEqual(_move_ids(edit, "geral"), ["b", "a", "c", "d"])
        subir_b = next(node for node in _walk(edit) if getattr(node, "data", None) == "subir:geral:b")
        self.assertTrue(subir_b.disabled)
        subir_b.on_click(None)
        self.assertEqual(app.structure.app_order, ["b", "a", "c", "d"])
        box = next(
            node
            for node in _walk(edit)
            if any(
                getattr(child, "value", None) == "Ordem dos aplicativos"
                for child in (getattr(getattr(node, "content", None), "controls", None) or [])
            )
        )
        self.assertIsNotNone(box.border)

        chip_names = [
            node.value
            for node in _walk(select)
            if getattr(node, "size", None) == 11 and getattr(node, "value", None) in {"Alpha", "Beta", "Certo", "Delta"}
        ]
        self.assertEqual(chip_names[:4], ["Beta", "Alpha", "Certo", "Delta"])

        app.structure.sel = "g:0"
        self._bind(app, select, edit)
        self.assertEqual(_move_ids(edit, "g:0"), ["c", "a"])
        labels = [
            node.label
            for node in _walk(edit)
            if isinstance(node, ft.Checkbox)
        ]
        self.assertEqual(labels, ["Certo", "Alpha", "Beta", "Delta"])
        self.assertEqual(_buttons(edit)[0], ("Subir", "subir:g:0:c", True))
        self.assertEqual(_buttons(edit)[1], ("Descer", "descer:g:0:c", False))
        self.assertFalse(any(getattr(node, "data", None) == "subir:g:0:b" for node in _walk(edit)))

        descer_c = next(node for node in _walk(edit) if getattr(node, "data", None) == "descer:g:0:c")
        descer_c.on_click(None)
        self.assertEqual(app.structure.gerencias[0].apps, ["a", "c"])
        self._bind(app, select, edit)
        self.assertEqual(_move_ids(edit, "g:0"), ["a", "c"])
        self.assertEqual(
            [node.label for node in _walk(edit) if isinstance(node, ft.Checkbox)],
            ["Alpha", "Certo", "Beta", "Delta"],
        )


def _marked(root, title: str) -> bool:
    for node in _walk(root):
        if getattr(node, "border", None) is None:
            continue
        if title in [getattr(child, "value", None) for child in _walk(node)]:
            return True
    return False


def _dropdown_texts(root, first_key: str, keys: set[str]) -> list[str] | None:
    for node in _walk(root):
        options = list(getattr(node, "options", None) or [])
        got = [getattr(option, "key", None) for option in options]
        if got and got[0] == first_key and keys <= set(got):
            return [getattr(option, "text", None) for option in options]
    return None


def _assert_setor_lists(test: unittest.TestCase, catalog) -> None:
    test.assertEqual([setor.id for setor in catalog.setores], ["s2", "s1"])
    test.assertEqual([sub.id for sub in catalog.setor_by_id("s1").sub_setores], ["u2", "u1"])
    sidebar = build_sidebar(
        catalog,
        home_selected=True,
        favorites_selected=False,
        selected_setor_id=None,
        selected_gerencia_id="",
        show_favorites=False,
        suite_update=None,
        update_available=False,
        update_busy=False,
        update_message="",
        update_progress=None,
        update_done=False,
        update_failed=False,
        on_home=lambda: None,
        on_favorites=lambda: None,
        on_select_setor=lambda _setor: None,
        on_select_gerencia=lambda _gerencia: None,
        on_download_update=lambda: None,
        on_check_updates=lambda: None,
        check_updates_busy=False,
        start_with_windows=False,
        on_toggle_startup=lambda _value: None,
        show_startup_toggle=False,
    )
    names = [
        node.value
        for node in _walk(sidebar)
        if getattr(node, "value", None) in {"Um", "Dois"}
    ]
    test.assertEqual(names, ["Dois", "Um"])
    view = build_setor_view(
        catalog.setor_by_id("s1"),
        apps_do_setor(catalog.apps, "s1"),
        lambda _app_id: None,
        favorite_ids=set(),
        on_toggle_favorite=lambda _app_id: None,
    )
    titles = [node.value for node in _walk(view) if getattr(node, "size", None) == 18]
    test.assertEqual(titles, ["Um-B", "Um-A"])
    test.assertEqual(_card_names(view), ["Beta", "Alpha"])
    groups = group_apps_by_sub_setor(apps_do_setor(catalog.apps, "s1"), catalog.setor_by_id("s1"))
    test.assertEqual([group[0].id for group in groups], ["u2", "u1"])

    form = PublishFormState(setor_id="s1")
    select = ft.Container()
    edit = ft.Container()
    bind_publish_form(
        catalog,
        form,
        on_select_app=lambda _app_id: None,
        on_save=lambda: None,
        on_cancel=lambda: None,
        on_pick=lambda _kind: None,
        on_field=lambda _key, _value: None,
        on_reopen=lambda: None,
        select_holder=select,
        edit_holder=edit,
    )
    test.assertEqual(_dropdown_texts(edit, GERAL_KEY, {"s1", "s2"}), ["(nenhum)", "Dois", "Um"])
    test.assertEqual(_dropdown_texts(edit, GERAL_KEY, {"u1", "u2"}), ["(nenhum)", "Um-B", "Um-A"])


class SetorOrderTests(unittest.TestCase):
    def test_save_publishes_setor_and_subsetor_order_on_the_structure_path(self) -> None:
        payload = _setor_payload()
        text = json.dumps(payload)
        form = structure_from_catalog(parse_catalog_dict(payload), catalog_fingerprint(text))
        form.setores = [form.setores[1], form.setores[0]]
        um = form.setores[1]
        um.sub_setores = [um.sub_setores[1], um.sub_setores[0]]

        outcome, uploaded = _publish(form, text)

        self.assertTrue(outcome.ok)
        setores = uploaded["data"]["setores"]
        self.assertEqual([item["id"] for item in setores], ["s2", "s1"])
        self.assertEqual(setores[0]["descricao"], "segundo")
        self.assertEqual([item["id"] for item in setores[1]["sub_setores"]], ["u2", "u1"])
        self.assertEqual(setores[1]["sub_setores"][0]["descricao"], "b")
        apps = {item["id"]: item for item in uploaded["data"]["apps"]}
        self.assertEqual(apps["a"]["setor"], "s1")
        self.assertEqual(apps["a"]["sub_setor"], "u1")
        self.assertEqual(apps["c"]["setor"], "s2")
        self.assertIsNotNone(outcome.catalog)
        _assert_setor_lists(self, outcome.catalog)

    def test_setores_and_subsetores_reorder_with_subir_descer(self) -> None:
        payload = _setor_payload()
        catalog = parse_catalog_dict(payload)
        app = SuiteApp.__new__(SuiteApp)
        app.can_publish = True
        app.catalog = catalog
        app.structure = structure_from_catalog(catalog)
        app.publish_form = SimpleNamespace(busy=False)
        app.renders = 0
        app._render = lambda: setattr(app, "renders", app.renders + 1)
        select = ft.Container()
        edit = ft.Container()

        def bind() -> None:
            bind_structure_form(
                app.catalog,
                app.structure,
                on_select=lambda _sel: None,
                on_field=lambda _key, _value: None,
                on_toggle_app=lambda _app_id, _checked: None,
                on_new=lambda _kind: None,
                on_new_subsetor=lambda _index: None,
                on_delete=lambda _sel: None,
                on_save=lambda: None,
                on_reopen=lambda: None,
                select_holder=select,
                edit_holder=edit,
                on_move_app=lambda scope, item_id, delta: SuiteApp._structure_move_app(
                    app, scope, item_id, delta
                ),
            )

        app.structure.sel = "s:0"
        bind()
        texts = [getattr(node, "value", None) or "" for node in _walk(select)]
        self.assertTrue(
            any("Salvar estrutura grava e publica essa ordem." in text for text in texts)
        )
        self.assertEqual(_move_ids(select, "setor"), ["0", "1"])
        self.assertEqual(_move_ids(select, "sub:0"), ["0", "1"])
        self.assertEqual(_move_ids(select, "sub:1"), ["0"])
        buttons = _buttons(select)
        self.assertEqual(buttons[0], ("Subir", "subir:setor:0", True))
        self.assertEqual(buttons[1], ("Descer", "descer:setor:0", False))
        self.assertEqual(buttons[2], ("Subir", "subir:sub:0:0", True))
        self.assertEqual(buttons[3], ("Descer", "descer:sub:0:0", False))
        self.assertIn(("Descer", "descer:setor:1", True), buttons)
        self.assertIn(("Descer", "descer:sub:1:0", True), buttons)
        self.assertFalse(_marked(select, "Um"))

        next(node for node in _walk(select) if getattr(node, "data", None) == "subir:setor:0").on_click(None)
        self.assertEqual([setor.id for setor in app.structure.setores], ["s1", "s2"])
        self.assertEqual(app.structure.sel, "s:0")

        next(node for node in _walk(select) if getattr(node, "data", None) == "descer:setor:0").on_click(None)
        self.assertEqual([setor.id for setor in app.structure.setores], ["s2", "s1"])
        self.assertEqual(app.structure.sel, "s:1")
        self.assertTrue(app.structure.dirty)
        self.assertEqual([sub.id for sub in app.structure.setores[0].sub_setores], ["d1"])

        bind()
        self.assertEqual(_move_ids(select, "setor"), ["0", "1"])
        self.assertTrue(_marked(select, "Um"))
        self.assertTrue(_marked(select, "Dois"))
        self.assertFalse(_marked(select, "Um-A"))

        app.structure.sel = "sub:1:0"
        next(node for node in _walk(select) if getattr(node, "data", None) == "descer:sub:1:0").on_click(None)
        self.assertEqual([sub.id for sub in app.structure.setores[1].sub_setores], ["u2", "u1"])
        self.assertEqual([sub.id for sub in app.structure.setores[0].sub_setores], ["d1"])
        self.assertEqual(app.structure.sel, "sub:1:1")

        bind()
        self.assertTrue(_marked(select, "Um-A"))
        self.assertTrue(_marked(select, "Um-B"))
        subir_first_sub = next(
            node for node in _walk(select) if getattr(node, "data", None) == "subir:sub:1:0"
        )
        self.assertTrue(subir_first_sub.disabled)
        subir_first_sub.on_click(None)
        self.assertEqual([sub.id for sub in app.structure.setores[1].sub_setores], ["u2", "u1"])

        app.structure.setores.append(DraftSetor(nome="Novo setor"))
        bind()
        next(node for node in _walk(select) if getattr(node, "data", None) == "subir:setor:2").on_click(None)
        self.assertEqual(
            [setor.nome for setor in app.structure.setores],
            ["Dois", "Novo setor", "Um"],
        )
        self.assertEqual(app.structure.sel, "sub:2:1")
