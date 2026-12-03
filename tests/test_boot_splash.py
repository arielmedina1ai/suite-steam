"""Splash do bootloader: texto sem acento na imagem, pyi_splash so no .exe."""
from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from services.boot_splash import BOOT_SPLASH_TEXT, close_boot_splash

SPLASH_PNG = ROOT / "assets" / "branding" / "splash.png"
PACK_SCRIPT = ROOT / "scripts" / "pack_with_boot_splash.py"


def _load_pack_script():
    spec = importlib.util.spec_from_file_location("pack_with_boot_splash", PACK_SCRIPT)
    if spec is None or spec.loader is None:
        raise AssertionError("pack_with_boot_splash.py nao carregou")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _png_chunks(data: bytes):
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise AssertionError("nao e PNG")
    index = 8
    while index + 8 <= len(data):
        length = int.from_bytes(data[index : index + 4], "big")
        kind = data[index + 4 : index + 8]
        chunk = data[index + 8 : index + 8 + length]
        yield kind, chunk
        index += 12 + length
        if kind == b"IEND":
            break


class BootSplashTests(unittest.TestCase):
    def test_text_is_short_ascii_and_says_the_suite_is_opening(self) -> None:
        self.assertEqual(BOOT_SPLASH_TEXT, "A Suite esta abrindo")
        self.assertTrue(BOOT_SPLASH_TEXT.isascii())
        self.assertLessEqual(len(BOOT_SPLASH_TEXT), 32)

    def test_png_carries_that_text_for_the_bootloader(self) -> None:
        data = SPLASH_PNG.read_bytes()
        chunks = list(_png_chunks(data))
        ihdr = next(chunk for kind, chunk in chunks if kind == b"IHDR")
        width = int.from_bytes(ihdr[0:4], "big")
        height = int.from_bytes(ihdr[4:8], "big")
        self.assertEqual((width, height), (640, 360))
        self.assertEqual(ihdr[8], 8)  # bit depth
        self.assertEqual(ihdr[9], 2)  # RGB, sem alfa
        texts = []
        for kind, chunk in chunks:
            if kind != b"tEXt":
                continue
            key, value = chunk.split(b"\x00", 1)
            texts.append((key.decode("latin1"), value.decode("latin1")))
        self.assertIn(("SuiteSplash", BOOT_SPLASH_TEXT), texts)

    def test_development_does_not_import_pyi_splash(self) -> None:
        imported: list[str] = []
        real_import = __import__

        def tracking(name, globals=None, locals=None, fromlist=(), level=0):
            if name == "pyi_splash" or name.startswith("pyi_splash."):
                imported.append(name)
            return real_import(name, globals, locals, fromlist, level)

        with patch("builtins.__import__", tracking):
            close_boot_splash()
        self.assertEqual(imported, [])

    def test_frozen_closes_a_live_splash(self) -> None:
        splash = Mock()
        splash.is_alive.return_value = True
        with patch.object(sys, "frozen", True, create=True), patch.dict(
            sys.modules, {"pyi_splash": splash}
        ):
            close_boot_splash()
        splash.close.assert_called_once_with()

    def test_frozen_ignores_a_splash_already_closed(self) -> None:
        splash = Mock()
        splash.is_alive.return_value = False
        with patch.object(sys, "frozen", True, create=True), patch.dict(
            sys.modules, {"pyi_splash": splash}
        ):
            close_boot_splash()
        splash.close.assert_not_called()

    def test_frozen_without_the_module_does_not_raise(self) -> None:
        with patch.object(sys, "frozen", True, create=True), patch.dict(sys.modules):
            sys.modules.pop("pyi_splash", None)
            close_boot_splash()

    def test_build_script_packs_through_the_splash_wrapper(self) -> None:
        text = (ROOT / "scripts" / "build_exe.ps1").read_text(encoding="utf-8")
        self.assertIn("pack_with_boot_splash.py", text)
        self.assertIn("--pyinstaller-build-args=--splash=$Splash", text)
        self.assertNotIn("& flet @PackArgs", text)

    def test_pack_turns_off_always_on_top_and_keeps_the_rest(self) -> None:
        captured: dict = {}

        class Splash:
            def __init__(self, image_file, binaries, datas, **kwargs):
                captured["image"] = image_file
                captured["kwargs"] = dict(kwargs)

        splash_mod = types.ModuleType("PyInstaller.building.splash")
        splash_mod.Splash = Splash
        modules = {
            "PyInstaller": types.ModuleType("PyInstaller"),
            "PyInstaller.building": types.ModuleType("PyInstaller.building"),
            "PyInstaller.building.splash": splash_mod,
        }
        pack = _load_pack_script()
        with patch.dict(sys.modules, modules):
            pack.install_splash_not_always_on_top()
            patched = splash_mod.Splash.__init__
            pack.install_splash_not_always_on_top()
            self.assertIs(splash_mod.Splash.__init__, patched)
            splash_mod.Splash(
                "assets/branding/splash.png",
                [],
                [],
                always_on_top=True,
                text_pos=None,
                text_size=12,
            )
        self.assertEqual(captured["image"], "assets/branding/splash.png")
        self.assertFalse(captured["kwargs"]["always_on_top"])
        self.assertIsNone(captured["kwargs"]["text_pos"])
        self.assertEqual(captured["kwargs"]["text_size"], 12)

    def test_frozen_swallows_a_close_error(self) -> None:
        splash = Mock()
        splash.is_alive.return_value = True
        splash.close.side_effect = OSError("ipc")
        with patch.object(sys, "frozen", True, create=True), patch.dict(
            sys.modules, {"pyi_splash": splash}
        ):
            close_boot_splash()
