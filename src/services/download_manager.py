"""Download de aplicativos a partir de links SharePoint (PnP + PowerShell)."""
from __future__ import annotations

import hashlib
import os
import re
import webbrowser
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable

import config
from models import AppInfo, InstallStatus
from services.sharepoint_manager import (
    SharePointResult,
    baixar_do_sharepoint,
    parsear_link_sharepoint,
)
from services.storage import Storage
from services.tutorial import download_tutorial_assets

ProgressCb = Callable[[float, str], None]
SHA256_MISMATCH_MESSAGE = "Falha de integridade: SHA-256 diferente do esperado."
_SHA256_HEX = re.compile(r"^[0-9a-fA-F]{64}$")


class DownloadOutcome(str, Enum):
    SUCCESS = "success"
    NEEDS_BROWSER = "needs_browser"
    ERROR = "error"


@dataclass
class DownloadResult:
    outcome: DownloadOutcome
    local_path: Path | None = None
    message: str = ""

    @property
    def ok(self) -> bool:
        return self.outcome == DownloadOutcome.SUCCESS


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            block = handle.read(1024 * 1024)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def _unlink_file(path: Path | None) -> None:
    if path is None:
        return
    try:
        if path.is_file() or path.is_symlink():
            path.unlink()
    except OSError:
        pass


def _partial_filename(nome: str) -> str:
    leaf = Path(str(nome).replace("\\", "/")).name or "download.bin"
    return f"{leaf}.part"


def download_sharepoint_file(
    link: str,
    pasta_destino: str | Path | None = None,
    nome_arquivo: str | None = None,
    progress: ProgressCb | None = None,
    expected_sha256: str = "",
    session=None,
) -> SharePointResult:
    """Baixa o arquivo. Com SHA-256, confere o temporario antes de aceitar.

    ``expected_sha256`` vazio nao bloqueia e nao olha o conteudo. Nao ha
    checagem de cabecalho de executavel.
    """
    expected = (expected_sha256 or "").strip()
    kwargs: dict = {}
    if session is not None:
        kwargs["session"] = session
    if not expected:
        return baixar_do_sharepoint(
            link=link,
            pasta_destino=pasta_destino,
            nome_arquivo=nome_arquivo,
            progress=progress,
            **kwargs,
        )

    pasta = Path(pasta_destino) if pasta_destino is not None else Path(config.DOWNLOADS_DIR)
    final_name = Path(str(nome_arquivo).replace("\\", "/")).name if nome_arquivo else ""
    if not final_name:
        final_name = "download.bin"
    partial_name = _partial_filename(final_name)
    result = baixar_do_sharepoint(
        link=link,
        pasta_destino=pasta,
        nome_arquivo=partial_name,
        progress=progress,
        **kwargs,
    )
    downloaded = result.path if result.path is not None else None
    partial_path = pasta / partial_name
    if not (result.ok and downloaded is not None and downloaded.is_file()):
        _unlink_file(downloaded)
        if downloaded is None or downloaded != partial_path:
            _unlink_file(partial_path)
        return result

    matches = False
    if _SHA256_HEX.fullmatch(expected):
        try:
            matches = _sha256_file(downloaded).lower() == expected.lower()
        except OSError:
            matches = False
    if not matches:
        _unlink_file(downloaded)
        if downloaded != partial_path:
            _unlink_file(partial_path)
        return SharePointResult(ok=False, message=SHA256_MISMATCH_MESSAGE)

    dest = pasta / final_name
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        if downloaded.resolve() != dest.resolve():
            os.replace(downloaded, dest)
    except OSError as exc:
        _unlink_file(downloaded)
        return SharePointResult(ok=False, message=f"Falha ao gravar o arquivo: {exc}")
    return SharePointResult(
        ok=True,
        path=dest,
        message=result.message or "Download concluido.",
        stdout=result.stdout or "",
    )


class DownloadManager:
    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    # ------------------------------------------------------------------
    def download(
        self,
        app: AppInfo,
        progress: ProgressCb | None = None,
        expected_sha256: str = "",
    ) -> DownloadResult:
        if not app.download_url:
            return DownloadResult(DownloadOutcome.ERROR, message="App sem download_url definido.")

        def report(pct: float, msg: str) -> None:
            if progress:
                progress(pct, msg)

        try:
            pasta = self.storage.app_dir(app.id)
        except ValueError as exc:
            detail = str(exc).strip() or "ID de aplicativo invalido."
            return DownloadResult(DownloadOutcome.ERROR, message=detail)
        nome = self._guess_filename(app)
        try:
            ja_instalado = self.storage.get_state(app.id).status == InstallStatus.INSTALLED
        except Exception:
            ja_instalado = False

        report(0.0, "Iniciando download via SharePoint (PnP)...")
        try:
            result = download_sharepoint_file(
                link=app.download_url,
                pasta_destino=pasta,
                nome_arquivo=nome,
                progress=report,
                expected_sha256=expected_sha256,
            )
        except Exception as exc:
            return self._browser_fallback(app, f"Falha ao chamar o SharePoint Manager: {exc}")

        if (result.message or "") == SHA256_MISMATCH_MESSAGE:
            return DownloadResult(DownloadOutcome.ERROR, message=SHA256_MISMATCH_MESSAGE)

        if result.ok and result.path and result.path.exists():
            self.storage.set_installed(app.id, result.path, app.versao)
            try:
                from services.telemetria import record_event

                record_event(
                    acao="atualizou" if ja_instalado else "baixou",
                    app=app.id,
                    versao=app.versao,
                )
            except Exception:
                pass
            message = (result.message or "Download concluido.").strip()
            try:
                note, errors = download_tutorial_assets(app, progress=report)
            except Exception as exc:
                note, errors = "", [f"Tutorial nao foi salvo. {exc}"]
            parts = [message]
            if note:
                parts.append(note)
            parts.extend(errors)
            return DownloadResult(
                DownloadOutcome.SUCCESS,
                local_path=result.path,
                message="\n".join(part for part in parts if part),
            )

        return self._browser_fallback(
            app,
            result.message or "Nao foi possivel baixar via SharePoint/PnP.",
        )

    # ------------------------------------------------------------------
    def _guess_filename(self, app: AppInfo) -> str:
        try:
            info = parsear_link_sharepoint(app.download_url)
            nome = info.get("nome_arquivo")
            if nome:
                return nome
        except ValueError:
            pass
        return f"{app.id}{app.tipo.file_extension}"

    def _browser_fallback(self, app: AppInfo, reason: str) -> DownloadResult:
        try:
            webbrowser.open(app.download_url)
        except Exception:
            pass
        return DownloadResult(
            DownloadOutcome.NEEDS_BROWSER,
            message=(
                f"{reason}\n\nAbrimos o link no navegador. "
                "Tente novamente pelo botao de download apos autenticar."
            ),
        )
