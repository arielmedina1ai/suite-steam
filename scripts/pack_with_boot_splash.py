"""Roda o flet pack com o splash do bootloader sem ficar sempre por cima.

O ``--splash`` gera um spec com ``always_on_top=True``. O flet pack chama o
PyInstaller no mesmo processo. Este wrapper troca isso para False antes do
spec rodar.

O script Tcl do bootloader ainda faz ``raise .`` na hora em que a janela
aparece, entao ela abre na frente. Sem topmost, um clique em outra janela
deixa essa janela na frente. O splash nao fecha aqui: o .exe so chama
``pyi_splash.close()`` quando a janela do Flet fica pronta.
"""
from __future__ import annotations

import sys


def install_splash_not_always_on_top() -> None:
    """Faz o Splash do PyInstaller gravar always_on_top=False."""
    try:
        import PyInstaller.building.splash as splash_mod
    except ImportError as exc:
        raise SystemExit(
            "PyInstaller nao encontrado. Ative o venv antes de empacotar."
        ) from exc

    original = splash_mod.Splash.__init__
    if getattr(original, "_suite_splash_not_topmost", False):
        return

    def wrapped(self, image_file, binaries, datas, **kwargs):
        kwargs["always_on_top"] = False
        return original(self, image_file, binaries, datas, **kwargs)

    wrapped._suite_splash_not_topmost = True  # type: ignore[attr-defined]
    splash_mod.Splash.__init__ = wrapped


def main() -> None:
    install_splash_not_always_on_top()
    sys.argv = ["flet", *sys.argv[1:]]
    from flet.cli import main as flet_main

    flet_main()


if __name__ == "__main__":
    main()
