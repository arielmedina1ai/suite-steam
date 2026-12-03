"""Splash do bootloader PyInstaller, so no .exe empacotado.

A imagem ``assets/branding/splash.png`` e pintada pelo bootloader assim que
o .exe abre, antes do Python. A frase curta esta na propria imagem: o texto
opcional do Splash (``text_pos``) e substituido pelo nome de cada arquivo
extraido no onefile e apagaria a mensagem no meio da espera.

``pyi_splash`` so existe nesse pacote. Importar no desenvolvimento quebra
a execucao, entao o import fica atras de ``sys.frozen``.
"""
from __future__ import annotations

import sys

# Sem acento: a frase vai para a imagem que o bootloader mostra.
BOOT_SPLASH_TEXT = "A Suite esta abrindo"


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
