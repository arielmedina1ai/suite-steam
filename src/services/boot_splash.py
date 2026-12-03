"""Splash do bootloader PyInstaller, so no .exe empacotado.

A imagem e gerada no pack a partir do settings.json que entra no .exe.
O texto e ``app.name`` seguido de ``" esta abrindo."``. Fundo e texto saem
de ``theme`` (as mesmas chaves e os mesmos defaults de ``config.py``).
O bootloader pinta esse bitmap antes do Python. ``text_pos`` fica desligado:
no onefile o status vira o nome de cada arquivo extraido.

``pyi_splash`` so existe nesse pacote. Importar no desenvolvimento quebra
a execucao, entao o import fica atras de ``sys.frozen``.
"""
from __future__ import annotations

import sys

DEFAULT_APP_NAME = "SuiteApps"
SPLASH_TAIL = " esta abrindo."

# Defaults iguais aos de config.py (settings.json > theme).
THEME_COLOR_DEFAULTS = {
    "primary": "#008542",
    "primary_dark": "#00522A",
    "accent": "#FFD000",
    "bg": "#0E1512",
    "surface": "#16211C",
    "text": "#EAF3EE",
}


def splash_caption(app_name: object) -> str:
    """Nome do app, como a janela, mais a frase sem acento."""
    name = app_name.strip() if isinstance(app_name, str) else ""
    if not name:
        name = DEFAULT_APP_NAME
    return f"{name}{SPLASH_TAIL}"


def splash_caption_from_settings(data: object) -> str:
    app = data.get("app") if isinstance(data, dict) else None
    name = app.get("name") if isinstance(app, dict) else None
    return splash_caption(name)


def _hex_color(raw: object, default: str) -> str:
    if not isinstance(raw, str):
        return default
    text = raw.strip()
    if not text.startswith("#"):
        return default
    body = text[1:]
    hexdigits = "0123456789abcdefABCDEF"
    if len(body) == 3 and all(char in hexdigits for char in body):
        body = "".join(char * 2 for char in body)
    if len(body) != 6 or any(char not in hexdigits for char in body):
        return default
    return f"#{body.upper()}"


def splash_theme(data: object) -> dict[str, str]:
    """Cores do tema. Chave ausente ou invalida usa o default do app."""
    theme = data.get("theme") if isinstance(data, dict) else None
    if not isinstance(theme, dict):
        theme = {}
    return {
        key: _hex_color(theme.get(key), default)
        for key, default in THEME_COLOR_DEFAULTS.items()
    }


def splash_rgb(hex_color: str) -> tuple[int, int, int]:
    """RGB para o bitmap. Magenta puro vira transparencia no bootloader."""
    body = hex_color[1:]
    rgb = (int(body[0:2], 16), int(body[2:4], 16), int(body[4:6], 16))
    if rgb == (255, 0, 255):
        return (255, 0, 254)
    return rgb


def close_boot_splash() -> None:
    """Fecha o splash do bootloader. Nao faz nada fora do .exe."""
    if not getattr(sys, "frozen", False):
        return
    try:
        import pyi_splash
    except ImportError:
        return
    try:
        if not pyi_splash.is_alive():
            return
        pyi_splash.close()
    except Exception:
        return
