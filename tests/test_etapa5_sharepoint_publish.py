"""Etapa 5: UniqueId, escape PowerShell, concorrencia e diagnostico.

So a biblioteca padrao. Nao importa flet.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from services.catalog_publish import (
    PublishFormState,
    _relocate_catalog_file,
    _upload_catalog_text,
    _upload_links_document,
    _upload_tips_document,
    catalog_fingerprint,
    download_aspx_file_url,
    fetch_remote_catalog_text,
    fingerprint_cache_file,
    publish_app,
    publish_app_id_rejected,
    read_catalog_text,
)
from services.diagnostic_log import log_path, record_failure
from services.feedback import (
    _CONFLICT_ERROR,
    _call_upload_catalog_text,
    _store_feedback_item,
    feedback_item,
    submit_app_feedback,
)
from services.links import LinksFormState
from services.sharepoint_manager import (
    PnPWebLoginSession,
    SharePointResult,
    _run_templated_ps1,
    enviar_para_sharepoint,
)
from services.telemetria import consolidate_telemetria
from services.tips import DicasFormState

PASTA = (
    "https://empresa.sharepoint.com/sites/seu-site/Documentos/Forms/AllItems.aspx"
    "?id=%2Fsites%2Fseu-site%2FDocumentos%2Ftelemetria"
)
GUID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
OTHER = "bbbbbbbb-cccc-dddd-eeee-ffffffffffff"
PASTED = (
    "https://empresa.sharepoint.com/sites/seu-site/_layouts/15/"
    f"download.aspx?UniqueId={GUID}"
)
SHARING = (
    "https://empresa.sharepoint.com/:u:/r/sites/seu-site/"
    "Documentos%20Compartilhados/guia.pdf"
)


def _script(name: str) -> str:
    return (ROOT / "scripts" / name).read_text(encoding="utf-8")


def _function_body(text: str, name: str) -> str:
    marker = f"function {name}"
    start = text.index(marker)
    rest = text[start:]
    nxt = re.search(r"\nfunction ", rest[1:])
    if not nxt:
        return rest
    return rest[: nxt.start() + 1]


def _normalize_folder(name: str) -> str:
    return re.sub(r"[^a-zA-Z0-9\s\-_]", "", name).strip()


def _pick_folder(segment: str, names: list[str]) -> str:
    alvo = _normalize_folder(segment)
    if not alvo:
        return segment
    for name in names:
        nome = _normalize_folder(name)
        if nome and nome.casefold() == alvo.casefold():
            return name
    return segment


class EscapePowerShellTests(unittest.TestCase):
    def test_quotes_dollar_and_backtick_stay_inside_one_string(self) -> None:
        site = 'https://contoso.sharepoint.com/sites/lab`$(7)"x'
        captured: list[str] = []

        def fake_run(cmd, **_kwargs):
            captured.append(Path(cmd[-1]).read_text(encoding="utf-8-sig"))
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as tmp:
            template = Path(tmp) / "modelo.ps1"
            template.write_text(
                '$siteUrl = "{{SITE_URL}}"\n$pasta = "{{PASTA_DESTINO}}"\n',
                encoding="utf-8",
            )
            with patch("services.sharepoint_manager.subprocess.run", side_effect=fake_run):
                code, _out, _err = _run_templated_ps1(
                    template,
                    {
                        "{{SITE_URL}}": site,
                        "{{PASTA_DESTINO}}": r"C:\pasta\com$nome",
                    },
                )
        self.assertEqual(code, 0)
        script = captured[0]
        self.assertIn('lab```$(7)`"x', script)
        self.assertIn(r"com`$nome", script)
        self.assertTrue(script.splitlines()[0].startswith('$siteUrl = "'))
        self.assertTrue(script.splitlines()[0].endswith('"'))

    def test_newline_is_refused_before_the_script_is_written(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            template = Path(tmp) / "modelo.ps1"
            template.write_text('$siteUrl = "{{SITE_URL}}"\n', encoding="utf-8")
            with patch("services.sharepoint_manager.subprocess.run") as run:
                with self.assertRaises(ValueError) as caught:
                    _run_templated_ps1(template, {"{{SITE_URL}}": "https://x\nquebra"})
                with self.assertRaises(ValueError):
                    _run_templated_ps1(template, {"{{SITE_URL}}": "https://x\rquebra"})
        self.assertIn("quebra de linha", str(caught.exception))
        run.assert_not_called()

    def test_session_start_rejects_newline_without_opening_powershell(self) -> None:
        session = PnPWebLoginSession("https://contoso.sharepoint.com/sites/lab\nquebra")
        with (
            patch("services.sharepoint_manager.subprocess.Popen") as popen,
            patch("services.sharepoint_manager.record_failure"),
        ):
            err = session.start()
        popen.assert_not_called()
        self.assertIn("quebra de linha", err)
        session.close()

    def test_session_start_escapes_the_site_inside_the_hidden_script(self) -> None:
        site = 'https://contoso.sharepoint.com/sites/lab`$(7)"x'
        captured: list[str] = []
        commands: list[list[str]] = []

        def fake_popen(cmd, **kwargs):
            commands.append(list(cmd))
            captured.append(Path(cmd[-1]).read_text(encoding="utf-8-sig"))
            self.assertIs(kwargs["stdout"], subprocess.DEVNULL)
            self.assertIs(kwargs["stderr"], subprocess.DEVNULL)
            self.assertIs(kwargs["stdin"], subprocess.DEVNULL)
            raise OSError("sem powershell")

        session = PnPWebLoginSession(site)
        with (
            patch("services.sharepoint_manager.subprocess.Popen", side_effect=fake_popen),
            patch("services.sharepoint_manager.record_failure"),
        ):
            err = session.start()
        self.assertIn("PowerShell", err)
        self.assertIn('lab```$(7)`"x', captured[0])
        self.assertIn("-WindowStyle", commands[0])
        self.assertIn("Hidden", commands[0])
        session.close()


class UniqueIdPublishTests(unittest.TestCase):
    def test_standalone_upload_propagates_unique_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp) / "guia.pdf"
            local.write_bytes(b"pdf")
            with patch(
                "services.sharepoint_manager._run_templated_ps1",
                return_value=(0, f"UNIQUEID: {GUID}\n", ""),
            ):
                result = enviar_para_sharepoint(local, PASTA, nome_arquivo="guia.pdf")
        self.assertTrue(result.ok)
        self.assertEqual(result.unique_id, GUID)

    def test_new_tips_and_links_use_download_aspx(self) -> None:
        guid = "11111111-2222-3333-4444-555555555555"

        def upload(*_args, **_kwargs):
            return SharePointResult(ok=True, unique_id=guid)

        tips = DicasFormState(local_path="tips.json", local_name="tips.json", dest_folder=PASTA, pairs=[("A", "B")])
        links = LinksFormState(local_path="links.json", local_name="links.json", dest_folder=PASTA)
        with (
            patch("services.catalog_publish.enviar_para_sharepoint", side_effect=upload),
            patch("services.catalog_publish.sharing_url") as sharing,
        ):
            ok_t, _msg_t, url_t = _upload_tips_document(object(), tips, "{}", None)
            ok_l, _msg_l, url_l = _upload_links_document(object(), links, "{}", None)
        self.assertTrue(ok_t)
        self.assertTrue(ok_l)
        expected = download_aspx_file_url(
            "https://empresa.sharepoint.com/sites/seu-site",
            guid,
        )
        self.assertEqual(url_t, expected)
        self.assertEqual(url_l, expected)
        self.assertNotIn(":u:", url_t)
        self.assertNotIn(":x:", url_l)
        self.assertNotIn(":i:", url_t)
        sharing.assert_not_called()

    def test_missing_unique_id_does_not_fall_back_to_sharing_link(self) -> None:
        tips = DicasFormState(local_path="tips.json", dest_folder=PASTA, pairs=[("A", "B")])
        with (
            patch(
                "services.catalog_publish.enviar_para_sharepoint",
                return_value=SharePointResult(ok=True, unique_id=""),
            ),
            patch("services.catalog_publish.sharing_url") as sharing,
        ):
            ok, message, url = _upload_tips_document(object(), tips, "{}", None)
        self.assertFalse(ok)
        self.assertIn("UniqueId", message)
        self.assertEqual(url, "")
        self.assertNotIn(":u:", message)
        sharing.assert_not_called()

    def test_pasted_unique_id_stays_verbatim(self) -> None:
        form = DicasFormState(url=PASTED, local_path="tips.json", dest_folder=PASTA, pairs=[("A", "B")])
        with (
            patch(
                "services.catalog_publish.enviar_por_unique_id",
                return_value=SharePointResult(ok=True, unique_id=OTHER),
            ) as upload,
            patch("services.catalog_publish.sharing_url") as sharing,
        ):
            ok, _message, url = _upload_tips_document(object(), form, "{}", None)
        self.assertTrue(ok)
        self.assertEqual(url, PASTED)
        sharing.assert_not_called()
        upload.assert_called_once()

    def test_relocate_builds_download_aspx_from_the_returned_id(self) -> None:
        class Sess:
            def move_remote(self, file_url, dest):
                self.seen = (file_url, dest)
                return SharePointResult(ok=True, remote_name="guia.pdf", unique_id=OTHER)

        session = Sess()
        url, err = _relocate_catalog_file(SHARING, PASTA, "file", session)
        self.assertEqual(err, "")
        self.assertEqual(
            url,
            download_aspx_file_url("https://empresa.sharepoint.com/sites/seu-site", OTHER),
        )
        self.assertNotIn(":u:", url or "")
        self.assertNotIn(":x:", url or "")
        self.assertNotIn(":i:", url or "")

    def test_relocate_keeps_a_pasted_unique_id_when_the_move_omits_one(self) -> None:
        class Sess:
            def move_remote(self, _file_url, _dest):
                return SharePointResult(ok=True, remote_name="guia.pdf", unique_id="")

        url, err = _relocate_catalog_file(PASTED, PASTA, "file", Sess())
        self.assertEqual(err, "")
        self.assertEqual(url, PASTED)

    def test_relocate_without_any_unique_id_does_not_invent_a_sharing_link(self) -> None:
        class Sess:
            def move_remote(self, _file_url, _dest):
                return SharePointResult(ok=True, remote_name="guia.pdf")

        url, err = _relocate_catalog_file(SHARING, PASTA, "image", Sess())
        self.assertIsNone(url)
        self.assertIn("UniqueId", err)
        self.assertNotIn(":u:", err)

    def test_app_id_rejects_dot_and_slashes_before_any_session(self) -> None:
        self.assertFalse(publish_app_id_rejected("relatorio"))
        self.assertFalse(publish_app_id_rejected("foo..bar"))
        for bad in (".", "..", "a/b", "a\\b", ""):
            self.assertTrue(publish_app_id_rejected(bad), bad)
        form = PublishFormState(nome="Relatorio", editing_id=r"..\..\fora")
        with patch("services.catalog_publish.PnPWebLoginSession") as sess:
            outcome = publish_app(form, expected_fingerprint="abc")
        self.assertFalse(outcome.ok)
        self.assertIn("invalido", outcome.message)
        sess.assert_not_called()

    def test_put_to_stores_download_aspx(self) -> None:
        text = (ROOT / "src/services/catalog_publish.py").read_text(encoding="utf-8")
        body = text.split("def _put_to", 1)[1].split("\n        def ", 1)[0]
        self.assertIn("_stored_file_url", body)
        self.assertNotIn("sharing_url", body)


class CatalogFingerprintTests(unittest.TestCase):
    def _open(self, tmp: str, stack: ExitStack):
        root = Path(tmp)
        fetch = stack.enter_context(patch("services.catalog_publish.fetch_remote_catalog_text"))
        upload = stack.enter_context(patch("services.catalog_publish.upload_catalog_json"))
        stack.enter_context(patch("config.CATALOG_CACHE_DIR", root))
        stack.enter_context(patch("config.CATALOG_CACHE_FILE", root / "catalog.json"))
        stack.enter_context(patch("config.CATALOG_IMAGES_DIR", root / "images"))
        upload.return_value = SharePointResult(ok=True)
        return fetch, upload

    def test_mismatch_refuses_the_overwrite(self) -> None:
        remote = '{"apps":[{"id":"publicado-no-meio"}]}\n'
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            fetch, upload = self._open(tmp, stack)
            fetch.return_value = (remote, "")
            outcome = _upload_catalog_text(
                {"apps": []},
                None,
                expected_fingerprint="0" * 64,
            )
        self.assertFalse(outcome.ok)
        self.assertTrue(outcome.conflict)
        self.assertIn("mudou", outcome.message)
        upload.assert_not_called()

    def test_matching_fingerprint_still_writes(self) -> None:
        remote = '{"apps": []}\n'
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            fetch, upload = self._open(tmp, stack)
            fetch.return_value = (remote, "")
            outcome = _upload_catalog_text(
                {"apps": []},
                None,
                expected_fingerprint=catalog_fingerprint(remote),
            )
        self.assertTrue(outcome.ok)
        upload.assert_called_once()

    def test_omitted_fingerprint_keeps_the_old_call(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            fetch, upload = self._open(tmp, stack)
            outcome = _upload_catalog_text({"apps": []}, None)
        self.assertTrue(outcome.ok)
        fetch.assert_not_called()
        upload.assert_called_once()


def _catalog_body(sha256: str | None = "ab" * 32, download_url: str = PASTED) -> str:
    app = {
        "id": "relatorio",
        "nome": "Relatorio",
        "tipo": "exe",
        "versao": "1.0.0",
        "download_url": download_url,
    }
    if sha256 is not None:
        app["sha256"] = sha256
    return json.dumps({"apps": [app]}, ensure_ascii=False) + "\n"


class _QuietSession:
    def start(self) -> str:
        return ""

    def close(self) -> None:
        return None


class PublishSaveTests(unittest.TestCase):
    def _publish(self, form: PublishFormState, texts: list[str], tmp: str, **extra: object):
        root = Path(tmp)
        written: dict[str, str] = {}
        pending = list(texts)

        def fake_upload(path, **_kwargs):
            written["text"] = Path(path).read_text(encoding="utf-8")
            return SharePointResult(ok=True)

        def fake_fetch(*_args, **_kwargs):
            if not pending:
                return texts[-1], ""
            return pending.pop(0), ""

        stack = ExitStack()
        stack.enter_context(patch("config.REMOTE_CATALOG_URL", PASTED))
        stack.enter_context(patch("config.CATALOG_CACHE_DIR", root))
        stack.enter_context(patch("config.CATALOG_CACHE_FILE", root / "catalog.json"))
        stack.enter_context(patch("config.CATALOG_IMAGES_DIR", root / "images"))
        stack.enter_context(
            patch("services.catalog_publish.PnPWebLoginSession", return_value=_QuietSession())
        )
        fetch = stack.enter_context(
            patch("services.catalog_publish.fetch_remote_catalog_text", side_effect=fake_fetch)
        )
        upload = stack.enter_context(
            patch("services.catalog_publish.upload_catalog_json", side_effect=fake_upload)
        )
        for target, value in extra.items():
            stack.enter_context(patch(target, value))
        with stack:
            outcome = publish_app(
                form,
                expected_fingerprint=catalog_fingerprint(texts[0]),
            )
        return outcome, written, fetch, upload

    def test_renaming_keeps_the_hash_of_the_same_file(self) -> None:
        body = _catalog_body()
        form = PublishFormState(
            editing_id="relatorio",
            nome="Relatorio novo",
            versao="1.0.0",
            tipo="exe",
        )
        with tempfile.TemporaryDirectory() as tmp:
            outcome, written, fetch, upload = self._publish(form, [body, body], tmp)
        self.assertTrue(outcome.ok, outcome.message)
        saved = json.loads(written["text"])["apps"][0]
        self.assertEqual(saved["nome"], "Relatorio novo")
        self.assertEqual(saved["download_url"], PASTED)
        self.assertEqual(saved["sha256"], "ab" * 32)
        self.assertEqual(fetch.call_count, 2)
        upload.assert_called_once()

    def test_new_url_without_a_file_drops_sha256(self) -> None:
        body = _catalog_body()
        new_url = download_aspx_file_url(
            "https://empresa.sharepoint.com/sites/seu-site",
            OTHER,
        )
        form = PublishFormState(
            editing_id="relatorio",
            nome="Relatorio",
            versao="1.0.0",
            tipo="exe",
            current_download=new_url,
        )
        with tempfile.TemporaryDirectory() as tmp:
            outcome, written, _fetch, upload = self._publish(form, [body, body], tmp)
        self.assertTrue(outcome.ok, outcome.message)
        saved = json.loads(written["text"])["apps"][0]
        self.assertEqual(saved["download_url"], new_url)
        self.assertNotIn("sha256", saved)
        upload.assert_called_once()

    def test_uploaded_bytes_replace_the_previous_hash(self) -> None:
        payload = b"novo-binario"
        digest = hashlib.sha256(payload).hexdigest()
        body = _catalog_body()

        def fake_send(*_args, **_kwargs):
            return SharePointResult(ok=True, unique_id=OTHER)

        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp) / "app.exe"
            local.write_bytes(payload)
            form = PublishFormState(
                editing_id="relatorio",
                nome="Relatorio",
                versao="1.1.0",
                tipo="exe",
                upload_url=PASTA,
                app_path=str(local),
            )
            outcome, written, _fetch, upload = self._publish(
                form,
                [body, body],
                tmp,
                **{"services.catalog_publish.enviar_para_sharepoint": fake_send},
            )
        self.assertTrue(outcome.ok, outcome.message)
        saved = json.loads(written["text"])["apps"][0]
        self.assertIn(OTHER, saved["download_url"])
        self.assertEqual(saved["sha256"], digest)
        self.assertNotEqual(digest, "ab" * 32)
        upload.assert_called_once()

    def test_empty_hash_stays_empty_when_a_file_is_sent(self) -> None:
        body = _catalog_body(sha256=None)

        def fake_send(*_args, **_kwargs):
            return SharePointResult(ok=True, unique_id=OTHER)

        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp) / "app.exe"
            local.write_bytes(b"sem-hash")
            form = PublishFormState(
                editing_id="relatorio",
                nome="Relatorio",
                versao="1.1.0",
                tipo="exe",
                upload_url=PASTA,
                app_path=str(local),
            )
            outcome, written, _fetch, _upload = self._publish(
                form,
                [body, body],
                tmp,
                **{"services.catalog_publish.enviar_para_sharepoint": fake_send},
            )
        self.assertTrue(outcome.ok, outcome.message)
        saved = json.loads(written["text"])["apps"][0]
        self.assertNotIn("sha256", saved)

    def test_fingerprint_is_checked_again_immediately_before_the_write(self) -> None:
        first = _catalog_body()
        second = json.dumps({"apps": [{"id": "publicado-no-meio"}]}, ensure_ascii=False) + "\n"
        form = PublishFormState(
            editing_id="relatorio",
            nome="Relatorio novo",
            versao="1.0.0",
            tipo="exe",
        )
        with tempfile.TemporaryDirectory() as tmp:
            outcome, written, fetch, upload = self._publish(form, [first, second], tmp)
        self.assertFalse(outcome.ok)
        self.assertTrue(outcome.conflict)
        self.assertIn("mudou", outcome.message)
        self.assertEqual(fetch.call_count, 2)
        upload.assert_not_called()
        self.assertNotIn("text", written)

    def test_cache_and_remote_reads_drop_the_bom(self) -> None:
        body = '{"apps": [{"id": "a"}]}\n'
        raw = b"\xef\xbb\xbf" + body.encode("utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / "catalog.json"
            cache.write_bytes(raw)
            self.assertEqual(read_catalog_text(cache), body)
            json.loads(read_catalog_text(cache))
            with patch("config.CATALOG_CACHE_FILE", cache):
                cached = fingerprint_cache_file()

            def fake_baixar(**kwargs):
                path = Path(kwargs["pasta_destino"]) / kwargs["nome_arquivo"]
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(raw)
                return SharePointResult(ok=True, path=path)

            with (
                patch("config.REMOTE_CATALOG_URL", PASTED),
                patch("config.CATALOG_CACHE_DIR", root / "down"),
                patch("services.catalog_publish.baixar_do_sharepoint", side_effect=fake_baixar),
            ):
                text, err = fetch_remote_catalog_text()
        self.assertEqual(err, "")
        self.assertEqual(text, body)
        self.assertFalse(text.startswith("\ufeff"))
        self.assertEqual(catalog_fingerprint(text), cached)
        self.assertEqual(cached, catalog_fingerprint(body))


class FeedbackConcurrencyTests(unittest.TestCase):
    def test_one_retry_keeps_the_item_written_in_between(self) -> None:
        primeiro = json.dumps(
            [{"usuario": "a", "quando": "2026-11-01 09:00:00", "app_id": "x", "texto": "um"}]
        )
        bodies = iter(["[]", primeiro, primeiro])
        saved: list[str] = []

        def read():
            return next(bodies), ""

        def upload(body: str):
            saved.append(body)
            return True, ""

        item = feedback_item(usuario="b", quando="2026-11-01 09:01:00", app_id="x", texto="dois")
        err = _store_feedback_item(item, read, upload, mask_read_error=True)
        self.assertEqual(err, "")
        payload = json.loads(saved[0])
        self.assertEqual([row["texto"] for row in payload], ["um", "dois"])

    def test_a_second_conflict_does_not_overwrite(self) -> None:
        um = json.dumps(
            [{"usuario": "a", "quando": "2026-11-01 09:00:00", "app_id": "x", "texto": "um"}]
        )
        dois = json.dumps(
            [
                {"usuario": "a", "quando": "2026-11-01 09:00:00", "app_id": "x", "texto": "um"},
                {"usuario": "c", "quando": "2026-11-01 09:00:30", "app_id": "x", "texto": "meio"},
            ]
        )
        bodies = iter(["[]", um, dois])
        saved: list[str] = []

        def read():
            return next(bodies), ""

        def upload(body: str):
            saved.append(body)
            return True, ""

        item = feedback_item(usuario="b", quando="2026-11-01 09:01:00", app_id="x", texto="dois")
        err = _store_feedback_item(item, read, upload, mask_read_error=True)
        self.assertEqual(err, _CONFLICT_ERROR)
        self.assertEqual(saved, [])

    def test_hook_without_fingerprint_still_appends(self) -> None:
        catalog = json.dumps({"feedback": {"url": PASTED, "versao": "3"}})
        bodies: list[str] = []

        def upload_catalog(data):
            self.assertEqual(data["feedback"]["versao"], "4")
            return True, ""

        result = submit_app_feedback(
            app_id="relatorio",
            texto="novo",
            feedback_url=PASTED,
            usuario="ana",
            now=datetime(2026, 12, 4, 11, 0, 0, tzinfo=timezone.utc),
            read_feedback=lambda: ("[]", ""),
            upload_feedback=lambda body: bodies.append(body) or (True, ""),
            fetch_catalog=lambda: (catalog, ""),
            upload_catalog=upload_catalog,
        )
        self.assertTrue(result.ok)
        self.assertEqual(json.loads(bodies[0])[0]["texto"], "novo")

    def test_hook_that_accepts_fingerprint_receives_the_catalog_hash(self) -> None:
        catalog = json.dumps({"feedback": {"url": PASTED, "versao": "3"}})
        seen: dict[str, str] = {}

        def upload_catalog(data, expected_fingerprint=None):
            seen["fp"] = expected_fingerprint or ""
            return True, ""

        result = submit_app_feedback(
            app_id="relatorio",
            texto="novo",
            feedback_url=PASTED,
            usuario="ana",
            now=datetime(2026, 12, 4, 11, 0, 0, tzinfo=timezone.utc),
            read_feedback=lambda: ("[]", ""),
            upload_feedback=lambda _body: (True, ""),
            fetch_catalog=lambda: (catalog, ""),
            upload_catalog=upload_catalog,
        )
        self.assertTrue(result.ok)
        self.assertEqual(seen["fp"], catalog_fingerprint(catalog))

    def test_patched_uploader_without_the_keyword_is_still_called(self) -> None:
        seen: dict[str, object] = {}

        def upload_catalog(data, progress, session=None):
            seen["session"] = session
            from services.catalog_publish import PublishOutcome

            return PublishOutcome(ok=True, message="ok")

        with patch("services.feedback._upload_catalog_text", side_effect=upload_catalog):
            outcome = _call_upload_catalog_text(
                {"feedback": {}},
                None,
                session="sessao",
                expected_fingerprint="abc",
            )
        self.assertTrue(outcome.ok)
        self.assertEqual(seen["session"], "sessao")


class ConsolidateDeleteTests(unittest.TestCase):
    def test_a_failed_batch_delete_is_retried_and_named(self) -> None:
        linha = (
            '{"usuario":"maria","quando":"2026-11-03 15:04:05",'
            '"acao":"abriu_suite","app":"suite","versao":"0.2.0"}\n'
        )
        catalogo = {"telemetria": {"url": PASTED, "versao": "2", "pasta": PASTA}}
        text = json.dumps(catalogo)
        gravados: list[str] = []
        apagados: list[list[str]] = []
        catalogs: list[dict] = []

        def upload_file(body: str):
            gravados.append(body)
            return True, ""

        def upload_catalog(data, expected_fingerprint=None):
            catalogs.append({"data": data, "fp": expected_fingerprint})
            return True, "", None

        def delete_names(names):
            apagados.append(list(names))
            return False, "Nao foi possivel apagar os lotes."

        result = consolidate_telemetria(
            folder_url=PASTA,
            file_url=PASTED,
            list_names=lambda: (["lote.jsonl"], ""),
            download_name=lambda _name: (linha.encode("utf-8"), ""),
            upload_file=upload_file,
            fetch_catalog=lambda: (text, ""),
            upload_catalog=upload_catalog,
            read_remote=lambda: (gravados[0], ""),
            delete_names=delete_names,
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.versao, "3")
        self.assertIn("lote.jsonl", result.message)
        self.assertIn("Lotes remanescentes", result.message)
        self.assertEqual(len(gravados), 1)
        self.assertEqual(len(catalogs), 1)
        self.assertEqual(catalogs[0]["fp"], catalog_fingerprint(text))
        self.assertEqual(catalogs[0]["data"]["telemetria"]["versao"], "3")
        self.assertEqual(apagados, [["lote.jsonl"], ["lote.jsonl"]])
        self.assertIn("abriu_suite", result.document)

    def test_uploader_without_fingerprint_still_consolidates(self) -> None:
        linha = (
            '{"usuario":"maria","quando":"2026-11-03 15:04:05",'
            '"acao":"abriu_suite","app":"suite","versao":"0.2.0"}\n'
        )
        catalogo = {"telemetria": {"url": PASTED, "versao": "2", "pasta": PASTA}}
        gravados: list[str] = []

        def upload_catalog(data):
            self.assertEqual(data["telemetria"]["versao"], "3")
            return True, "", None

        result = consolidate_telemetria(
            folder_url=PASTA,
            file_url=PASTED,
            list_names=lambda: (["lote.jsonl"], ""),
            download_name=lambda _name: (linha.encode("utf-8"), ""),
            upload_file=lambda body: gravados.append(body) or (True, ""),
            fetch_catalog=lambda: (json.dumps(catalogo), ""),
            upload_catalog=upload_catalog,
            read_remote=lambda: (gravados[0], ""),
            delete_names=lambda names: (True, ""),
        )
        self.assertTrue(result.ok)
        self.assertEqual(result.versao, "3")


class DiagnosticScriptTests(unittest.TestCase):
    def test_unique_id_lookups_keep_the_exception_message(self) -> None:
        session = _function_body(_script("template_sp_session.ps1"), "Get-FileByUniqueId")
        batch = _function_body(_script("template_sp_download_batch.ps1"), "Get-FileByUniqueId")
        for body in (session, batch):
            self.assertIn("$_.Exception.Message", body)
            self.assertNotRegex(body, r"catch\s*\{\s*\}")
            self.assertIn("UniqueId sem ServerRelativeUrl", _script("template_sp_session.ps1"))
        by_id = _script("template_sp_download_by_id.ps1")
        self.assertIn("CSOM GetFileById falhou: $($_.Exception.Message)", by_id)
        self.assertIn("REST GetFileById falhou: $($_.Exception.Message)", by_id)
        upload = _script("template_sp_upload_by_id.ps1")
        self.assertIn("GetFileById: $($_.Exception.Message)", upload)
        batch_text = _script("template_sp_download_batch.ps1")
        self.assertIn("UniqueId sem ServerRelativeUrl. ", batch_text)

    def test_session_stays_hidden(self) -> None:
        source = (ROOT / "src/services/sharepoint_manager.py").read_text(encoding="utf-8")
        self.assertIn('"-WindowStyle"', source)
        self.assertIn('"Hidden"', source)
        self.assertIn("subprocess.DEVNULL", source)
        self.assertIn('"-ExecutionPolicy"', source)
        self.assertIn('"Bypass"', source)

    def test_install_module_line_stays_as_the_maintainer_left_it(self) -> None:
        for name in (
            "template_sp_session.ps1",
            "template_sp_upload.ps1",
            "template_sp_download.ps1",
            "template_sp_download_by_id.ps1",
            "template_sp_download_batch.ps1",
            "template_sp_upload_by_id.ps1",
        ):
            text = _script(name)
            self.assertIn(
                "Install-Module SharePointPnPPowerShellOnline -Scope CurrentUser -Force -AllowClobber",
                text,
            )
            self.assertNotIn("-RequiredVersion", text)
            self.assertNotIn("-Repository", text)


class DiagnosticLogTests(unittest.TestCase):
    def test_writes_rotates_and_never_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch("services.diagnostic_log.config.USER_DATA_DIR", Path(tmp)):
                record_failure("download", "Access is denied. 0x80070005")
                text = log_path().read_text(encoding="utf-8")
                self.assertIn("download", text)
                self.assertIn("0x80070005", text)
                os.environ["SUITE_SECRET_TEST"] = "senha-super-secreta"
                self.assertNotIn("senha-super-secreta", text)
                record_failure("op", "cookie=abc123")
                redacted = log_path().read_text(encoding="utf-8")
                self.assertNotIn("abc123", redacted)
                self.assertIn("cookie=<redigido>", redacted)
                log_path().write_bytes(b"x" * 1_048_576)
                record_failure("upload", "segunda")
                backup = log_path().with_name("suite.log.1")
                self.assertTrue(backup.is_file())
                self.assertEqual(backup.read_bytes()[:1], b"x")
                self.assertIn("segunda", log_path().read_text(encoding="utf-8"))
                with patch.object(Path, "mkdir", side_effect=OSError("disco")):
                    record_failure("upload", "disco cheio")


class FolderMatchTests(unittest.TestCase):
    def test_normalized_names_match_by_equality(self) -> None:
        self.assertEqual(_pick_folder("Producao", ["Producao Nova", "Producao"]), "Producao")
        self.assertEqual(_pick_folder("producao", ["Producao"]), "Producao")
        self.assertEqual(_pick_folder("Sem-Match", ["Outra"]), "Sem-Match")
        for name in (
            "template_sp_download.ps1",
            "template_sp_upload.ps1",
            "template_sp_session.ps1",
            "template_sp_download_batch.ps1",
        ):
            text = _script(name)
            self.assertIn("OrdinalIgnoreCase", text)
            self.assertNotIn("-like", text)


class DocsAndExampleTests(unittest.TestCase):
    def test_download_by_id_no_longer_suggests_a_sharing_link(self) -> None:
        text = _script("template_sp_download_by_id.ps1")
        self.assertNotIn("/:u:/r/", text)
        self.assertIn("download.aspx?UniqueId=", text)
        self.assertIn("Confira a permissao", text)

    def test_example_file_urls_are_unique_id_and_folders_stay_folders(self) -> None:
        raw = (ROOT / "catalog.example.json").read_text(encoding="utf-8")
        data = json.loads(raw)
        file_urls = [data["suite"]["download_url"]]
        for app in data["apps"]:
            file_urls.extend([app["imagem"], app["icone"], app["download_url"]])
            tutorial = app.get("tutorial") or {}
            if tutorial.get("markdown_url"):
                file_urls.append(tutorial["markdown_url"])
            for video in tutorial.get("videos") or []:
                file_urls.append(video["url"])
        for url in file_urls:
            self.assertIn("download.aspx?UniqueId=", url)
            self.assertNotIn("/:u:/r/", url)
            self.assertNotIn("/:x:/r/", url)
            self.assertNotIn("/:i:/r/", url)
        folders = [data["telemetria"]["pasta"]]
        folders.extend(app["upload_url"] for app in data["apps"] if app.get("upload_url"))
        self.assertGreaterEqual(len(folders), 2)
        for url in folders:
            self.assertIn("AllItems.aspx", url)
            self.assertNotIn("UniqueId=", url)

    def test_configuration_notes(self) -> None:
        text = (ROOT / "CONFIGURACAO.md").read_text(encoding="utf-8")
        self.assertNotIn("Enviar para SharePoint", text)
        self.assertIn("pasta de destino na aba Publicar do Catalogo", text)
        self.assertIn("build_date.txt", text)
        self.assertIn("rotulo", text)
        self.assertIn("casa qualquer dominio", text)


if __name__ == "__main__":
    unittest.main()
