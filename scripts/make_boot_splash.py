"""Gera o PNG do splash do bootloader a partir do settings.json do pack.

Uso (na raiz do repo, Pillow instalado):

    python scripts/make_boot_splash.py settings.json assets/branding/boot_splash.png

O ``.\\scripts\\build_exe.ps1`` chama este script com o mesmo settings.json
que embute no .exe. O bootloader mostra o bitmap antes do Python.
Nao use magenta (#ff00ff): o PyInstaller trata esse tom como transparencia.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from services.boot_splash import splash_caption_from_settings, splash_rgb, splash_theme

WIDTH = 640
HEIGHT = 360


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


def _load_settings(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"Nao foi possivel ler {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise SystemExit(f"{path} precisa ser um objeto JSON.")
    return data


def _fit_font(draw, text: str, font_path: Path, max_width: int):
    from PIL import ImageFont

    size = 32
    while size > 16:
        font = ImageFont.truetype(str(font_path), size)
        box = draw.textbbox((0, 0), text, font=font)
        if box[2] - box[0] <= max_width:
            return font
        size -= 2
    return ImageFont.truetype(str(font_path), 16)


def render_splash(settings: dict):
    """Bitmap 640x360. Fundo e texto saem do theme do settings."""
    from PIL import Image, ImageDraw

    caption = splash_caption_from_settings(settings)
    colors = splash_theme(settings)
    bg = splash_rgb(colors["bg"])
    text = splash_rgb(colors["text"])
    primary = splash_rgb(colors["primary"])
    primary_dark = splash_rgb(colors["primary_dark"])
    accent = splash_rgb(colors["accent"])

    image = Image.new("RGB", (WIDTH, HEIGHT), bg)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, WIDTH, 8), fill=primary)
    draw.rectangle((0, HEIGHT - 6, WIDTH, HEIGHT), fill=accent)
    cx, cy = WIDTH // 2, 124
    draw.ellipse((cx - 46, cy - 46, cx + 46, cy + 46), fill=primary)
    draw.ellipse((cx - 20, cy - 20, cx + 20, cy + 20), fill=primary_dark)
    font = _fit_font(draw, caption, _font_path(), WIDTH - 64)
    draw.text((WIDTH // 2, 248), caption, font=font, fill=text, anchor="mm")
    return image, caption, colors


def write_splash(settings_path: Path, out_path: Path) -> str:
    from PIL import PngImagePlugin

    settings = _load_settings(settings_path)
    image, caption, colors = render_splash(settings)
    info = PngImagePlugin.PngInfo()
    info.add_text("SuiteSplash", caption)
    info.add_text("SuiteSplashBg", colors["bg"])
    info.add_text("SuiteSplashText", colors["text"])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(out_path, format="PNG", pnginfo=info)
    return caption


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2:
        print(
            "uso: make_boot_splash.py <settings.json> <saida.png>",
            file=sys.stderr,
        )
        return 2
    settings_path = Path(args[0])
    out_path = Path(args[1])
    caption = write_splash(settings_path, out_path)
    print(f"splash: {out_path} ({WIDTH}x{HEIGHT}) {caption!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
