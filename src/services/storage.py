"""Gerenciamento de pastas locais e do manifesto de aplicativos instalados."""
from __future__ import annotations

import json
import ntpath
import shutil
from pathlib import Path, PureWindowsPath

import config
from models import InstallState, InstallStatus
from services.atomic_json import atomic_write_json, path_lock

# Ancora so para a semantica Windows de "..", barra e unidade.
# O produto cria a pasta no Windows; o Path POSIX desta maquina nao enxerga "\".
_APP_ID_ANCHOR = PureWindowsPath(r"C:\apps")


def validate_app_id(app_id: str) -> str:
    """Recusa id vazio, ".", ".." , separador, unidade ou caractere de controle.

    Confere com PureWindowsPath e ntpath.normpath que o destino continua
    filho direto de apps. Levanta ValueError antes de criar pasta.
    """
    if not isinstance(app_id, str) or app_id == "" or app_id in {".", ".."}:
        raise ValueError("Id de app invalido.")
    if "/" in app_id or "\\" in app_id or ":" in app_id:
        raise ValueError("Id de app invalido.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in app_id):
        raise ValueError("Id de app invalido.")
    candidate = _APP_ID_ANCHOR / app_id
    normalized = ntpath.normpath(str(candidate))
    parent = ntpath.normpath(str(_APP_ID_ANCHOR))
    if ntpath.dirname(normalized) != parent or ntpath.basename(normalized) != app_id:
        raise ValueError("Id de app invalido.")
    return app_id


class Storage:
    """Persiste o estado de instalacao dos apps em ``installed.json``."""

    def __init__(
        self,
        downloads_dir: Path | None = None,
        manifest_path: Path | None = None,
    ) -> None:
        self.downloads_dir = downloads_dir or config.DOWNLOADS_DIR
        self.manifest_path = manifest_path or config.INSTALLED_MANIFEST
        self._ensure_dirs()
        self._states: dict[str, InstallState] = self._load_manifest()

    # ------------------------------------------------------------------
    def _ensure_dirs(self) -> None:
        self.downloads_dir.mkdir(parents=True, exist_ok=True)
        self.manifest_path.parent.mkdir(parents=True, exist_ok=True)

    def app_dir(self, app_id: str) -> Path:
        app_id = validate_app_id(app_id)
        path = self.downloads_dir / app_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    # ------------------------------------------------------------------
    def _load_manifest(self) -> dict[str, InstallState]:
        if not self.manifest_path.exists():
            return {}
        try:
            raw = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}
        states: dict[str, InstallState] = {}
        for app_id, data in raw.items():
            try:
                states[app_id] = InstallState.from_dict(app_id, data)
            except (ValueError, TypeError):
                continue
        return states

    def _save_manifest(self) -> None:
        data = {app_id: st.to_dict() for app_id, st in self._states.items()}
        atomic_write_json(self.manifest_path, data)

    def _replace_states(self, states: dict[str, InstallState]) -> None:
        """Grava o dict ja relido, sob o mesmo lock do arquivo."""
        with path_lock(self.manifest_path):
            self._states = states
            self._save_manifest()

    # ------------------------------------------------------------------
    def get_state(self, app_id: str) -> InstallState:
        state = self._states.get(app_id)
        if state is None:
            return InstallState(app_id=app_id, status=InstallStatus.NOT_INSTALLED)
        # valida se o arquivo ainda existe
        if state.status == InstallStatus.INSTALLED and (
            not state.local_path or not Path(state.local_path).exists()
        ):
            return InstallState(app_id=app_id, status=InstallStatus.NOT_INSTALLED)
        return state

    def set_installed(self, app_id: str, local_path: Path, versao: str | None) -> InstallState:
        state = InstallState(
            app_id=app_id,
            status=InstallStatus.INSTALLED,
            local_path=str(local_path),
            versao=versao,
        )
        with path_lock(self.manifest_path):
            states = self._load_manifest()
            states[app_id] = state
            self._replace_states(states)
        return state

    def clear(self, app_id: str) -> None:
        with path_lock(self.manifest_path):
            states = self._load_manifest()
            states.pop(app_id, None)
            self._replace_states(states)

    def uninstall(self, app_id: str) -> None:
        """Remove o app do manifesto e apaga a pasta local de arquivos baixados."""
        app_id = validate_app_id(app_id)
        app_path = self.downloads_dir / app_id
        if app_path.exists():
            shutil.rmtree(app_path, ignore_errors=True)
        self.clear(app_id)
