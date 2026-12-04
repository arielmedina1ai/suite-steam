"""Log local das falhas operacionais.

Grava em ``%LOCALAPPDATA%/<data_dir>/logs/suite.log``.
Duas geracoes, corte por tamanho: ``suite.log`` e ``suite.log.1`` (1 MB).
Nao le senha, cookie nem variavel de ambiente. Falha de disco nao propaga.
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

import config

_MAX_BYTES = 1_048_576
_LOG_NAME = "suite.log"
_SECRET = re.compile(
    r"(?i)\b(password|passwd|pwd|cookie|authorization|fedauth|rtfa)\b\s*[=:]\s*\S+"
)


def log_dir() -> Path:
    return config.USER_DATA_DIR / "logs"


def log_path() -> Path:
    return log_dir() / _LOG_NAME


def record_failure(operation: str, message: str) -> None:
    """Grava hora local, operacao e a mensagem ja mostrada. Nunca levanta."""
    try:
        op = _one_line(operation) or "operacao"
        text = _redact(_one_line(message))
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        line = f"{stamp} {op} {text}\n"
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        _rotate_if_needed(path)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line)
    except Exception:
        return


def _one_line(value: str) -> str:
    return (value or "").replace("\r", " ").replace("\n", " ").strip()


def _redact(value: str) -> str:
    return _SECRET.sub(lambda match: f"{match.group(1)}=<redigido>", value)


def _rotate_if_needed(path: Path) -> None:
    if not path.is_file():
        return
    if path.stat().st_size < _MAX_BYTES:
        return
    backup = path.with_name(path.name + ".1")
    if backup.exists():
        backup.unlink()
    path.replace(backup)
