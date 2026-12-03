"""Splash do bootloader: texto sem acento na imagem, pyi_splash so no .exe."""
from __future__ import annotations

import importlib.util
import io
import json
import re
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from services.boot_splash import (
    SPLASH_TAIL,
    THEME_COLOR_DEFAULTS,
    close_boot_splash,
    splash_caption,
    splash_caption_from_settings,
    splash_rgb,
    splash_theme,
)

PACK_SCRIPT = ROOT / "scripts" / "pack_with_boot_splash.py"
MAKE_SCRIPT = ROOT / "scripts" / "make_boot_splash.py"


def _load_script(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise AssertionError(f"{path.name} nao carregou")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_pack_script():
    return _load_script(PACK_SCRIPT, "pack_with_boot_splash")


def _path_parts(value: str) -> tuple[str, ...]:
    return tuple(part for part in re.split(r"[\\/]", value) if part not in ("", "."))


def _splash_png_from_build_script(script: str, root: Path) -> Path:
    """Caminho do PNG que o build_exe.ps1 grava e passa em --splash."""
    folder_match = re.search(
        r'(?m)^\$SplashDir\s*=\s*Join-Path\s+\$Root\s+"([^"]+)"\s*$',
        script,
    )
    file_match = re.search(
        r'(?m)^\$Splash\s*=\s*Join-Path\s+\$SplashDir\s+"([^"]+)"\s*$',
        script,
    )
    if folder_match is None or file_match is None:
        raise AssertionError("build_exe.ps1 nao monta o caminho do splash")
    folder = _path_parts(folder_match.group(1))
    name = _path_parts(file_match.group(1))
    if not folder or not name:
        raise AssertionError("caminho do splash vazio")
    return root.joinpath(*folder, *name)


def _assert_outside_build_and_dist(path: Path, root: Path) -> None:
    relative = path.relative_to(root)
    blocked = {part.casefold() for part in relative.parts}
    if "build" in blocked or "dist" in blocked:
        raise AssertionError(f"{relative} fica dentro de build ou dist")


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
    def test_caption_is_the_app_name_plus_the_plain_phrase(self) -> None:
        self.assertEqual(SPLASH_TAIL, " esta abrindo.")
        self.assertTrue(SPLASH_TAIL.isascii())
        self.assertEqual(splash_caption("SuiteApps"), "SuiteApps esta abrindo.")
        self.assertEqual(splash_caption("  SuiteApps  "), "SuiteApps esta abrindo.")
        self.assertEqual(splash_caption(""), "SuiteApps esta abrindo.")
        self.assertEqual(splash_caption(None), "SuiteApps esta abrindo.")
        self.assertEqual(
            splash_caption_from_settings({"app": {"name": "SuiteApps"}}),
            "SuiteApps esta abrindo.",
        )

    def test_theme_bg_and_text_come_from_settings(self) -> None:
        colors = splash_theme(
            {
                "theme": {
                    "bg": "#010203",
                    "text": "#aabbcc",
                    "primary": "#ff00ff",
                    "accent": "nao-e-cor",
                }
            }
        )
        self.assertEqual(colors["bg"], "#010203")
        self.assertEqual(colors["text"], "#AABBCC")
        self.assertEqual(colors["primary"], "#FF00FF")
        self.assertEqual(colors["accent"], THEME_COLOR_DEFAULTS["accent"])
        self.assertEqual(splash_rgb("#FF00FF"), (255, 0, 254))
        self.assertEqual(splash_rgb(colors["bg"]), (1, 2, 3))

    def test_missing_theme_uses_the_app_defaults(self) -> None:
        colors = splash_theme({})
        self.assertEqual(colors, THEME_COLOR_DEFAULTS)
        self.assertEqual(colors["bg"], "#0E1512")
        self.assertEqual(colors["text"], "#EAF3EE")

    def test_generated_png_uses_the_settings_name_and_colors(self) -> None:
        import tempfile

        maker = _load_script(MAKE_SCRIPT, "make_boot_splash")
        settings = {
            "app": {"name": "SuiteApps"},
            "theme": {"bg": "#112233", "text": "#EEFFDD", "primary": "#445566"},
        }
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source = folder / "settings.json"
            source.write_text(json.dumps(settings), encoding="utf-8")
            out = folder / "boot_splash.png"
            caption = maker.write_splash(source, out)
            data = out.read_bytes()
        self.assertEqual(caption, "SuiteApps esta abrindo.")
        chunks = list(_png_chunks(data))
        ihdr = next(chunk for kind, chunk in chunks if kind == b"IHDR")
        self.assertEqual(
            (int.from_bytes(ihdr[0:4], "big"), int.from_bytes(ihdr[4:8], "big")),
            (640, 360),
        )
        self.assertEqual(ihdr[9], 2)
        texts = {}
        for kind, chunk in chunks:
            if kind != b"tEXt":
                continue
            key, value = chunk.split(b"\x00", 1)
            texts[key.decode("latin1")] = value.decode("latin1")
        self.assertEqual(texts["SuiteSplash"], "SuiteApps esta abrindo.")
        self.assertEqual(texts["SuiteSplashBg"], "#112233")
        self.assertEqual(texts["SuiteSplashText"], "#EEFFDD")
        from PIL import Image

        image = Image.open(io.BytesIO(data))
        self.assertEqual(image.getpixel((8, 40)), (0x11, 0x22, 0x33))
        self.assertEqual(image.getpixel((4, 4)), (0x44, 0x55, 0x66))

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
        self.assertIn("make_boot_splash.py", text)
        self.assertIn("--pyinstaller-build-args=--splash=$Splash", text)
        self.assertNotIn("& flet @PackArgs", text)
        self.assertNotIn("assets\\branding\\splash.png", text)
        self.assertNotIn("assets/branding/splash.png", text)

    def test_splash_image_is_outside_build_and_dist(self) -> None:
        script = (ROOT / "scripts" / "build_exe.ps1").read_text(encoding="utf-8")
        image = _splash_png_from_build_script(script, ROOT)
        _assert_outside_build_and_dist(image, ROOT)
        self.assertEqual(
            image.relative_to(ROOT).parts,
            ("assets", "branding", "boot_splash.png"),
        )
        self.assertIn("& $Python $MakeSplash $SettingsPath $Splash", script)
        self.assertIn("--pyinstaller-build-args=--splash=$Splash", script)
        self.assertNotRegex(script, r"--splash=(?:build|dist)[\\/]")

        documented = (
            MAKE_SCRIPT,
            ROOT / "README.md",
            ROOT / "assets" / "branding" / "README.md",
            ROOT / "CONFIGURACAO.md",
        )
        for path in documented:
            text = path.read_text(encoding="utf-8")
            mentions = re.findall(r"[A-Za-z0-9_.\\/-]*boot_splash\.png", text)
            self.assertTrue(mentions, path.name)
            for mention in mentions:
                parts = _path_parts(mention)
                folded = {part.casefold() for part in parts}
                self.assertNotIn("build", folded, f"{path.name}: {mention}")
                self.assertNotIn("dist", folded, f"{path.name}: {mention}")
                self.assertEqual(
                    parts[-3:],
                    ("assets", "branding", "boot_splash.png"),
                    f"{path.name}: {mention}",
                )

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
