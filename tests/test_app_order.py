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
    PublishOutcome,
    catalog_fingerprint,
    move_among,
    order_catalog_apps,
    save_catalog_structure,
    structure_from_catalog,
)
from ui.home_view import build_home, build_setor_view
from ui.structure_view import bind_structure_form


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
