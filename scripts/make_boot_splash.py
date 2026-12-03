"""Gera assets/branding/splash.png para o splash do bootloader.

Rode na raiz do repo (Pillow ja esta no requirements):

    python scripts/make_boot_splash.py

O .exe usa o PNG gerado. O bootloader mostra esse bitmap antes do Python.
Nao use a cor magenta (#ff00ff): o PyInstaller trata esse tom como transparencia.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from services.boot_splash import BOOT_SPLASH_TEXT

OUT = ROOT / "assets" / "branding" / "splash.png"
WIDTH = 640
HEIGHT = 360

_BG = (14, 21, 18)  # #0E1512
_GREEN = (0, 133, 66)  # #008542
_GREEN_DARK = (0, 82, 42)  # #00522A
_TEXT = (234, 243, 238)  # #EAF3EE
_GOLD = (255, 208, 0)  # #FFD000
_MAGENTA = (255, 0, 255)


def _font_path() -> Path:
    candidates = [
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path(r"C:\Windows\Fonts\segoeui.ttf"),
        Path(r"C:\Windows\Fonts\arial.ttf"),
    ]
    for path in candidates:
        if path.is_file():
            return path
    raise SystemExit("Fonte TrueType nao encontrada para gerar o splash.")


def _assert_no_magenta(image) -> None:
    colors = image.getcolors(maxcolors=WIDTH * HEIGHT)
    if colors is None:
        raise SystemExit("Splash tem cores demais para conferir magenta.")
    for _count, color in colors:
        rgb = color[:3] if isinstance(color, tuple) else None
        if rgb == _MAGENTA:
            raise SystemExit("Splash nao pode usar magenta (#ff00ff).")


def main() -> None:
    if not BOOT_SPLASH_TEXT.isascii():
        raise SystemExit("O texto do splash nao pode ter acento.")
    from PIL import Image, ImageDraw, ImageFont, PngImagePlugin

    image = Image.new("RGB", (WIDTH, HEIGHT), _BG)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, WIDTH, 8), fill=_GREEN)
    draw.rectangle((0, HEIGHT - 6, WIDTH, HEIGHT), fill=_GOLD)
    cx, cy = WIDTH // 2, 124
    draw.ellipse((cx - 46, cy - 46, cx + 46, cy + 46), fill=_GREEN)
    draw.ellipse((cx - 20, cy - 20, cx + 20, cy + 20), fill=_GREEN_DARK)
    font = ImageFont.truetype(str(_font_path()), 32)
    draw.text((WIDTH // 2, 248), BOOT_SPLASH_TEXT, font=font, fill=_TEXT, anchor="mm")
    _assert_no_magenta(image)

    info = PngImagePlugin.PngInfo()
    info.add_text("SuiteSplash", BOOT_SPLASH_TEXT)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    image.save(OUT, format="PNG", pnginfo=info)
    print(f"splash: {OUT} ({WIDTH}x{HEIGHT}) {BOOT_SPLASH_TEXT!r}")


if __name__ == "__main__":
    main()
