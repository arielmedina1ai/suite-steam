"""Citacao de caminhos para a linha que o cmd.exe le.

``subprocess.list2cmdline`` (o citador do CreateProcess) so coloca aspas
quando ha espaco, tab ou string vazia. Um ``&`` sem espaco sai cru, e o
``cmd.exe`` trata ``& | < > ^ )`` como metacaractere. ``%`` ainda expande
dentro de aspas.

O prefixo (``cmd.exe``, ``/c``, ``start``, ``/wait``, titulo vazio) continua
em ``list2cmdline``. O caminho entra depois, ja entre um unico par de aspas,
sem passar de novo por ``list2cmdline`` — isso duplicaria ``""caminho""``.
"""
from __future__ import annotations

import subprocess


class CmdPathError(ValueError):
    """Caminho que nao pode ir para a linha do cmd."""


def quote_cmd_path(path: str) -> str:
    """Devolve ``"caminho"`` com ``%`` dobrado. Um par de aspas so.

    Recusa CR, LF, NUL e aspas duplas (invalidas num caminho Windows).
    Dentro das aspas, ``& | < > ^ )`` ficam literais; ``%%`` vira ``%``.
    """
    text = path if isinstance(path, str) else str(path)
    if text == "" or "\r" in text or "\n" in text or "\x00" in text or '"' in text:
        raise CmdPathError("Caminho invalido.")
    return '"' + text.replace("%", "%%") + '"'


def cmd_prefix_line(argv: list[str]) -> str:
    """Tokens seguros (sem caminho de arquivo) via ``list2cmdline``."""
    return subprocess.list2cmdline(argv)
