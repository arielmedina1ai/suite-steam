"""Escrita atomica de JSON local, com lock reentrante por caminho.

O temporario fica no mesmo diretorio do destino e so substitui o arquivo
com ``os.replace``. Duas threads no mesmo caminho dividem um ``RLock``.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

_GUARD = threading.Lock()
_LOCKS: dict[str, threading.RLock] = {}


def _lock_key(path: Path) -> str:
    return os.path.normcase(os.path.abspath(os.fspath(path)))


def path_lock(path: Path | str) -> threading.RLock:
    """Lock reentrante estavel para o caminho absoluto."""
    key = _lock_key(Path(path))
    with _GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _LOCKS[key] = lock
        return lock


def atomic_write_text(path: Path | str, text: str, *, encoding: str = "utf-8") -> None:
    """Grava ``text`` num temporario do mesmo diretorio e troca com ``os.replace``."""
    dest = Path(path)
    with path_lock(dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{dest.name}.",
            suffix=".tmp",
            dir=dest.parent,
        )
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding=encoding) as fh:
                fh.write(text)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass
            os.replace(tmp, dest)
        except Exception:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise


def atomic_write_json(path: Path | str, data: Any) -> None:
    """JSON com o mesmo formato dos ``write_text`` anteriores (indent 2, UTF-8)."""
    text = json.dumps(data, indent=2, ensure_ascii=False)
    atomic_write_text(path, text)
