"""Etapa 5: citacao do cmd, id de app, JSON atomico, BOM e identidade.

Somente unittest. Nao importa flet.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from catalog.provider import (  # noqa: E402
    SharePointCatalogProvider,
    _load_cached_catalog,
    _save_images_manifest,
)
from services.atomic_json import atomic_write_json, path_lock  # noqa: E402
from services.cmd_quote import quote_cmd_path  # noqa: E402
from services.favorites import FavoritesStore  # noqa: E402
from services.link_favorites import LinkFavoritesStore  # noqa: E402
from services.preferences import PreferencesStore  # noqa: E402
from services.runner import RunError, launch_file  # noqa: E402
from services.self_update import spawn_replace_and_relaunch  # noqa: E402
from services.sharepoint_manager import SharePointResult  # noqa: E402
from services.storage import Storage, validate_app_id  # noqa: E402
from services.windows_identity import login_allowed  # noqa: E402
from services.windows_startup import set_start_with_windows  # noqa: E402


def _quoted_path(path: str) -> str:
    return '"' + path.replace("%", "%%") + '"'


def _popen_text(popen) -> str:
    args = popen.call_args[0][0]
    if isinstance(args, (list, tuple)):
        return subprocess.list2cmdline(list(args))
    return str(args)


class CmdLaunchTests(unittest.TestCase):
    def _launch(self, path: Path):
        proc = type("Proc", (), {"poll": lambda self: None, "wait": lambda self: 0})()
        with (
            patch("services.runner.sys.platform", "win32"),
            patch("services.runner.subprocess.Popen", return_value=proc) as popen,
        ):
            launch_file(path)
        return popen

    def test_list2cmdline_cita_caminho_inteiro(self) -> None:
        prefix = subprocess.list2cmdline(["cmd.exe", "/c", "start", "/wait", ""])
        self.assertEqual(prefix, 'cmd.exe /c start /wait ""')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            names = [
                "relatorio.xlsm",
                "relatorio prod.xlsm",
                "relatorio&prod.xlsm",
                "a%b.xlsm",
                "a)b.xlsm",
                "a&b%c) d.xlsm",
            ]
            for name in names:
                path = root / name
                path.write_bytes(b"x")
                popen = self._launch(path)
                line = _popen_text(popen)
                token = _quoted_path(str(path))
                self.assertTrue(line.startswith(prefix + " "), line)
                self.assertIn(token, line)
                self.assertEqual(line.count(token), 1, line)
                self.assertNotIn('""' + token[1:], line)
                self.assertFalse(popen.call_args.kwargs.get("shell", False))
                naive = subprocess.list2cmdline(
                    ["cmd.exe", "/c", "start", "/wait", "", str(path)]
                )
                if "&" in name and " " not in name and "%" not in name:
                    self.assertNotIn(token, naive)

    def test_recusa_quebra_e_aspas(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ('a"b.xlsm', "a\nb.xlsm", "a\rb.xlsm"):
                path = root / name
                path.write_bytes(b"x")
                with (
                    patch("services.runner.sys.platform", "win32"),
                    patch("services.runner.subprocess.Popen") as popen,
                ):
                    with self.assertRaises(RunError) as caught:
                        launch_file(path)
                popen.assert_not_called()
                self.assertIn("Caminho invalido.", str(caught.exception))
                self.assertNotIn("\u00e1", str(caught.exception))
        with self.assertRaises(ValueError):
            quote_cmd_path('C:\\apps\\a"b.xlsm')
        with self.assertRaises(ValueError):
            quote_cmd_path("C:\\apps\\a\nb.xlsm")


class CmdSelfUpdateTests(unittest.TestCase):
    def _spawn(self, folder: Path):
        exe = folder / "Suite.exe"
        new_exe = folder / "Nova.exe"
        exe.write_bytes(b"MZ")
        new_exe.write_bytes(b"MZ")
        proc = type("Proc", (), {})()
        with (
            patch("services.self_update.sys.platform", "win32"),
            patch("services.self_update.sys.frozen", True, create=True),
            patch("services.self_update.sys.executable", str(exe)),
            patch("services.self_update.config.USER_DATA_DIR", folder),
            patch("services.self_update.subprocess.Popen", return_value=proc) as popen,
        ):
            message = spawn_replace_and_relaunch(new_exe)
        return message, popen, exe.resolve(), new_exe.resolve(), (folder / "updates").resolve()

    def test_list2cmdline_cita_caminhos_do_exe(self) -> None:
        prefix = subprocess.list2cmdline(["cmd.exe", "/d", "/c", "call"])
        self.assertEqual(prefix, "cmd.exe /d /c call")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "a&b%c) d"
            folder.mkdir()
            message, popen, exe, new_exe, updates = self._spawn(folder)
            self.assertEqual(message, "")
            line = _popen_text(popen)
            self.assertTrue(line.startswith(prefix + " "), line)
            for path in (exe, new_exe, updates):
                token = _quoted_path(str(path))
                self.assertIn(token, line)
                self.assertEqual(line.count(token), 1, line)
                self.assertNotIn('""' + token[1:], line)
            self.assertIn(f" {os.getpid()} ", line)
            self.assertFalse(popen.call_args.kwargs.get("shell", False))
            naive = subprocess.list2cmdline(
                ["cmd.exe", "/d", "/c", "helper.cmd", "1", str(new_exe), str(exe), str(updates)]
            )
            self.assertNotIn(_quoted_path(str(new_exe)), naive)

    def test_caminho_simples_tambem_vai_entre_aspas(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "plain"
            folder.mkdir()
            message, popen, exe, _new_exe, _updates = self._spawn(folder)
            self.assertEqual(message, "")
            line = _popen_text(popen)
            self.assertIn(_quoted_path(str(exe)), line)
            self.assertNotIn('""' + str(exe) + '""', line)

    def test_recusa_quebra_de_linha(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "a\nb"
            folder.mkdir()
            exe = folder / "Suite.exe"
            new_exe = folder / "Nova.exe"
            exe.write_bytes(b"MZ")
            new_exe.write_bytes(b"MZ")
            with (
                patch("services.self_update.sys.platform", "win32"),
                patch("services.self_update.sys.frozen", True, create=True),
                patch("services.self_update.sys.executable", str(exe)),
                patch("services.self_update.subprocess.Popen") as popen,
            ):
                message = spawn_replace_and_relaunch(new_exe)
            self.assertEqual(message, "Caminho invalido.")
            popen.assert_not_called()


class AppIdTests(unittest.TestCase):
    def test_recusa_travessia_e_aceita_slug(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            apps = root / "apps"
            marker = root / "marker"
            marker.mkdir()
            storage = Storage(apps, root / "installed.json")
            for bad in [r"..\..\fora", "a/b", "a\\b", ".", "..", "", "a:b", "a\nb"]:
                with self.assertRaises(ValueError) as caught:
                    validate_app_id(bad)
                self.assertEqual(str(caught.exception), "Id de app invalido.")
                with self.assertRaises(ValueError):
                    storage.app_dir(bad)
                with self.assertRaises(ValueError):
                    storage.uninstall(bad)
            self.assertEqual(list(apps.iterdir()), [])
            self.assertTrue(marker.is_dir())
            self.assertFalse((root / "fora").exists())
            for slug in ("relatorio", "app-1", "Planejador_2"):
                self.assertEqual(validate_app_id(slug), slug)
                created = storage.app_dir(slug)
                self.assertEqual(created, apps / slug)
                self.assertTrue(created.is_dir())


class AtomicJsonTests(unittest.TestCase):
    def test_replace_no_mesmo_diretorio_e_tmp_nao_substitui(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "installed.json"
            dest.write_text('{"antes": 1}', encoding="utf-8")
            seen: list[tuple[Path, Path]] = []
            real_replace = os.replace

            def spy(src, dst):
                seen.append((Path(src), Path(dst)))
                return real_replace(src, dst)

            with patch("services.atomic_json.os.replace", spy):
                atomic_write_json(dest, {"antes": 1, "ok": True})
            self.assertEqual(json.loads(dest.read_text(encoding="utf-8")), {"antes": 1, "ok": True})
            self.assertEqual(len(seen), 1)
            src, dst = seen[0]
            self.assertEqual(src.parent, dest.parent)
            self.assertEqual(dst, dest)
            self.assertFalse(src.exists())

            def boom(src, dst):
                raise OSError("disco")

            with patch("services.atomic_json.os.replace", boom):
                with self.assertRaises(OSError):
                    atomic_write_json(dest, {"sumiu": True})
            self.assertEqual(json.loads(dest.read_text(encoding="utf-8")), {"antes": 1, "ok": True})
            leftovers = [p for p in dest.parent.iterdir() if p != dest]
            self.assertEqual(leftovers, [])
            self.assertIs(path_lock(dest), path_lock(dest))

    def test_stores_usam_replace_atomico(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fav = FavoritesStore(root / "favorites.json")
            fav.toggle("alpha")
            links = LinkFavoritesStore(root / "link_favorites.json")
            links.toggle("https://exemplo.test/a")
            prefs = PreferencesStore(root / "preferences.json")
            prefs.set_gerencia_id("geral")
            manifest = root / "images_manifest.json"
            with patch("catalog.provider.config.CATALOG_CACHE_DIR", root), patch(
                "catalog.provider.config.CATALOG_IMAGES_MANIFEST", manifest
            ):
                _save_images_manifest({"app": {"path": "capa.png"}})

            def boom(src, dst):
                raise OSError("disco")

            with patch("services.atomic_json.os.replace", boom):
                with self.assertRaises(OSError):
                    fav.toggle("beta")
                with self.assertRaises(OSError):
                    links.toggle("https://exemplo.test/b")
                with self.assertRaises(OSError):
                    prefs.set_gerencia_id("outra")
                with patch("catalog.provider.config.CATALOG_CACHE_DIR", root), patch(
                    "catalog.provider.config.CATALOG_IMAGES_MANIFEST", manifest
                ):
                    with self.assertRaises(OSError):
                        _save_images_manifest({"app": {"path": "nova.png"}})
            self.assertEqual(
                json.loads((root / "favorites.json").read_text(encoding="utf-8"))["apps"],
                ["alpha"],
            )
            self.assertEqual(
                json.loads((root / "link_favorites.json").read_text(encoding="utf-8"))["urls"],
                ["https://exemplo.test/a"],
            )
            self.assertEqual(
                json.loads((root / "preferences.json").read_text(encoding="utf-8"))["gerencia_id"],
                "geral",
            )
            self.assertEqual(
                json.loads(manifest.read_text(encoding="utf-8"))["app"]["path"],
                "capa.png",
            )

    def test_duas_threads_preservam_os_dois_apps(self) -> None:
        original = Storage._load_manifest

        def slowing(self):
            loaded = original(self)
            if getattr(self, "_race", False):
                import time

                time.sleep(0.08)
            return loaded

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = root / "installed.json"
            apps = root / "apps"
            with patch.object(Storage, "_load_manifest", slowing):
                first = Storage(apps, manifest)
                second = Storage(apps, manifest)
                shared = Storage(apps, manifest)
                for storage in (first, second, shared):
                    storage._race = True
                barrier = threading.Barrier(2)

                def install(storage: Storage, app_id: str) -> None:
                    barrier.wait(timeout=2)
                    target = apps / app_id / "app.exe"
                    storage.set_installed(app_id, target, "1.0.0")

                pair = [
                    threading.Thread(target=install, args=(first, "alpha")),
                    threading.Thread(target=install, args=(second, "beta")),
                ]
                for thread in pair:
                    thread.start()
                for thread in pair:
                    thread.join()
                data = json.loads(manifest.read_text(encoding="utf-8"))
                self.assertEqual(set(data), {"alpha", "beta"})

                barrier = threading.Barrier(2)
                again = [
                    threading.Thread(target=install, args=(shared, "gama")),
                    threading.Thread(target=install, args=(shared, "delta")),
                ]
                for thread in again:
                    thread.start()
                for thread in again:
                    thread.join()
            data = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(set(data), {"alpha", "beta", "gama", "delta"})


class CatalogBomTests(unittest.TestCase):
    def _sync(self, cache: Path, payload: bytes, *, download_ok: bool):
        images = cache / "images"

        def fake_download(link, pasta_destino, nome_arquivo, progress=None):
            if not download_ok:
                return SharePointResult(ok=False, path=None, message="falha")
            dest = Path(pasta_destino) / nome_arquivo
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(payload)
            return SharePointResult(ok=True, path=dest, message="")

        with (
            patch("catalog.provider.config.CATALOG_CACHE_DIR", cache),
            patch("catalog.provider.config.CATALOG_CACHE_FILE", cache / "catalog.json"),
            patch("catalog.provider.config.CATALOG_IMAGES_DIR", images),
            patch("catalog.provider.config.CATALOG_IMAGES_MANIFEST", cache / "images_manifest.json"),
            patch("catalog.provider.baixar_do_sharepoint", fake_download),
            patch("catalog.provider.sync_tips", return_value="skipped"),
            patch("catalog.provider.sync_links", return_value="skipped"),
        ):
            return SharePointCatalogProvider("https://exemplo.test/catalog.json").sync()

    def test_sync_com_e_sem_bom(self) -> None:
        body = json.dumps({"suite": {"versao": "1.2.3"}, "apps": []}).encode("utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with_bom = self._sync(root / "bom", b"\xef\xbb\xbf" + body, download_ok=True)
            plain = self._sync(root / "plain", body, download_ok=True)
        self.assertTrue(with_bom.ok)
        self.assertEqual(with_bom.catalog.suite.versao, "1.2.3")
        self.assertNotIn("UTF-8 BOM", with_bom.message)
        self.assertTrue(plain.ok)
        self.assertEqual(plain.catalog.suite.versao, "1.2.3")

    def test_cache_local_com_bom(self) -> None:
        body = json.dumps({"suite": {"versao": "1.2.3"}, "apps": []}).encode("utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            cache.mkdir(exist_ok=True)
            (cache / "catalog.json").write_bytes(b"\xef\xbb\xbf" + body)
            with (
                patch("catalog.provider.config.CATALOG_CACHE_DIR", cache),
                patch("catalog.provider.config.CATALOG_CACHE_FILE", cache / "catalog.json"),
                patch("catalog.provider.config.CATALOG_IMAGES_DIR", cache / "images"),
                patch(
                    "catalog.provider.config.CATALOG_IMAGES_MANIFEST",
                    cache / "images_manifest.json",
                ),
                patch("catalog.provider.sync_tips", return_value="skipped"),
                patch("catalog.provider.sync_links", return_value="skipped"),
            ):
                cached = _load_cached_catalog()
                result = self._sync(cache, b"", download_ok=False)
            self.assertIsNotNone(cached)
            assert cached is not None
            self.assertEqual(cached.suite.versao, "1.2.3")
            self.assertFalse(result.ok)
            self.assertTrue(result.from_cache)
            self.assertEqual(result.catalog.suite.versao, "1.2.3")


class WindowsIdentityTests(unittest.TestCase):
    def test_login_allowed_com_e_sem_dominio(self) -> None:
        self.assertTrue(login_allowed(r"EMPRESA\ana", r"empresa\ana"))
        self.assertFalse(login_allowed(r"OUTRA\ana", r"EMPRESA\ana"))
        self.assertTrue(login_allowed(r"EMPRESA\ana", "ana"))
        self.assertTrue(login_allowed(r"OUTRA\ana", "Ana"))
        self.assertFalse(login_allowed(r"EMPRESA\ana", "bob"))
        self.assertFalse(login_allowed("", "ana"))
        self.assertFalse(login_allowed(r"EMPRESA\ana", ""))
        self.assertTrue(login_allowed("EMPRESA/ana", r"empresa\ana"))


class WindowsStartupQuoteTests(unittest.TestCase):
    def test_ps_quote_duplica_aspas_simples(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe = root / "Suite O'Brien.exe"
            exe.write_bytes(b"MZ")
            dest = root / "Suite.lnk"
            completed = type(
                "Completed",
                (),
                {"returncode": 0, "stderr": "", "stdout": ""},
            )()
            with (
                patch("services.windows_startup.sys.platform", "win32"),
                patch("services.windows_startup.sys.frozen", True, create=True),
                patch("services.windows_startup.sys.executable", str(exe)),
                patch("services.windows_startup.shortcut_path", return_value=dest),
                patch("services.windows_startup.subprocess.run", return_value=completed) as run,
            ):
                dest.write_bytes(b"")
                message = set_start_with_windows(True)
            self.assertEqual(message, "")
            ps = run.call_args[0][0][-1]
            resolved = str(exe.resolve())
            self.assertIn("'" + resolved.replace("'", "''") + "'", ps)
            self.assertIn("O''Brien", ps)
            self.assertNotIn("O'Brien", ps.replace("O''Brien", ""))


if __name__ == "__main__":
    unittest.main()
