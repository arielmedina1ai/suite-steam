"""Registro local da Suite e envio de um arquivo novo para a pasta do catalogo.

O arquivo e ``%LOCALAPPDATA%/<data_dir>/telemetria.jsonl``. Uma linha JSON por
evento. O envio sobe so as linhas ainda nao enviadas, com outro nome, e nao
regrava um arquivo compartilhado.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import config
from services.catalog_check import as_sao_paulo, sao_paulo_now
from services.windows_identity import current_windows_login

ACOES = ("abriu_suite", "executou", "encerrou", "baixou", "atualizou", "desinstalou")
_ACAO_SET = frozenset(ACOES)

_LOCK = threading.Lock()
_SEND_LOCK = threading.Lock()

UploadCb = Callable[[Path, str], bool]


def telemetry_path(path: Path | None = None) -> Path:
    return path or (config.USER_DATA_DIR / "telemetria.jsonl")


def telemetry_usuario(login: str | None = None) -> str:
    """So o usuario, sem dominio, e-mail ou caminho."""
    raw = current_windows_login() if login is None else (login or "")
    text = raw.replace("/", "\\").strip()
    if "\\" in text:
        text = text.rsplit("\\", 1)[-1].strip()
    if "@" in text:
        text = text.split("@", 1)[0].strip()
    if "\\" in text or "/" in text:
        text = text.replace("/", "\\").rsplit("\\", 1)[-1].strip()
    if ":" in text:
        text = text.rsplit(":", 1)[-1].strip()
    return text.strip()


def filename_usuario(login: str | None = None) -> str:
    """Trecho seguro do nome do arquivo. Sem a empresa."""
    name = telemetry_usuario(login)
    chars: list[str] = []
    for ch in name:
        if ch.isascii() and (ch.isalnum() or ch in "._-"):
            chars.append(ch)
        elif ch.isspace():
            chars.append("-")
    token = "".join(chars).strip(".-")
    return token or "usuario"


def quando_stamp(now: datetime | None = None) -> str:
    """Mesmo formato do feedback: ``%Y-%m-%d %H:%M:%S`` em America/Sao_Paulo."""
    moment = sao_paulo_now() if now is None else as_sao_paulo(now)
    return moment.strftime("%Y-%m-%d %H:%M:%S")


def remote_filename(usuario: str | None = None, now: datetime | None = None) -> str:
    """``telemetria-<usuario>-<YYYYMMDDTHHMMSS>.jsonl`` no fuso de Sao Paulo."""
    token = filename_usuario(usuario)
    moment = sao_paulo_now() if now is None else as_sao_paulo(now)
    stamp = moment.strftime("%Y%m%dT%H%M%S")
    return f"telemetria-{token}-{stamp}.jsonl"


def build_event(
    *,
    acao: str,
    app: str,
    versao: str,
    duracao_s: int | None = None,
    usuario: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    if acao not in _ACAO_SET:
        raise ValueError(f"acao desconhecida: {acao}")
    item: dict[str, Any] = {
        "usuario": telemetry_usuario(usuario),
        "quando": quando_stamp(now),
        "acao": acao,
        "app": "suite" if acao == "abriu_suite" else (app or "").strip(),
        "versao": str(versao or "").strip(),
    }
    if acao == "encerrou":
        item["duracao_s"] = max(0, int(duracao_s or 0))
    return item


def _discard_partial_tail(fh) -> None:
    """Tira o resto de uma escrita interrompida. Linhas ja fechadas ficam."""
    fh.seek(0, os.SEEK_END)
    size = fh.tell()
    if size <= 0:
        return
    fh.seek(size - 1)
    if fh.read(1) == b"\n":
        return
    fh.seek(0)
    data = fh.read(size)
    nl = data.rfind(b"\n")
    cut = nl + 1 if nl >= 0 else 0
    fh.seek(cut)
    fh.truncate()


def _fsync(fh) -> None:
    try:
        os.fsync(fh.fileno())
    except OSError:
        pass


def append_event(item: dict[str, Any], path: Path | None = None) -> None:
    """Acrescenta uma linha inteira. Uma escrita pela metade nao cola na seguinte."""
    dest = telemetry_path(path)
    payload = (json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        if dest.exists():
            with dest.open("r+b") as fh:
                _discard_partial_tail(fh)
                fh.seek(0, os.SEEK_END)
                fh.write(payload)
                fh.flush()
                _fsync(fh)
        else:
            with dest.open("wb") as fh:
                fh.write(payload)
                fh.flush()
                _fsync(fh)


def record_event(
    *,
    acao: str,
    app: str,
    versao: str,
    duracao_s: int | None = None,
    usuario: str | None = None,
    now: datetime | None = None,
    path: Path | None = None,
) -> dict[str, Any]:
    item = build_event(
        acao=acao,
        app=app,
        versao=versao,
        duracao_s=duracao_s,
        usuario=usuario,
        now=now,
    )
    append_event(item, path)
    return item


def leading_valid_blob(data: bytes) -> tuple[bytes, list[dict[str, Any]]]:
    """Linhas JSON completas no comeco. O resto (linha cortada ou invalida) fica de fora."""
    if not data:
        return b"", []
    end = len(data)
    if not data.endswith(b"\n"):
        nl = data.rfind(b"\n")
        if nl < 0:
            return b"", []
        end = nl + 1
    raw: list[bytes] = []
    events: list[dict[str, Any]] = []
    for line in data[:end].splitlines(keepends=True):
        if not line.endswith(b"\n"):
            break
        try:
            obj = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            break
        if not isinstance(obj, dict):
            break
        raw.append(line)
        events.append(obj)
    return b"".join(raw), events


def read_events(path: Path | None = None) -> list[dict[str, Any]]:
    dest = telemetry_path(path)
    if not dest.is_file():
        return []
    try:
        data = dest.read_bytes()
    except OSError:
        return []
    _blob, events = leading_valid_blob(data)
    return events


def note_open_mark(path: Path | None = None) -> bytes:
    """Bytes das linhas completas que ja estavam no arquivo antes desta abertura."""
    dest = telemetry_path(path)
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK:
            if not dest.exists():
                return b""
            with dest.open("r+b") as fh:
                _discard_partial_tail(fh)
                fh.seek(0)
                data = fh.read()
        blob, _events = leading_valid_blob(data)
        return blob
    except OSError:
        return b""


def _atomic_replace(path: Path, rest: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("wb") as fh:
        fh.write(rest)
        fh.flush()
        _fsync(fh)
    os.replace(tmp, path)


def _drop_prefix(path: Path, blob: bytes) -> bool:
    if not blob:
        return True
    with _LOCK:
        if not path.is_file():
            return False
        try:
            data = path.read_bytes()
        except OSError:
            return False
        if not data.startswith(blob):
            return False
        rest = data[len(blob) :]
        try:
            if rest:
                _atomic_replace(path, rest)
            else:
                path.unlink()
        except OSError:
            return False
        return True


def _read_batch(path: Path, only_prefix: bytes | None) -> tuple[bytes, list[dict[str, Any]]]:
    with _LOCK:
        if not path.is_file():
            return b"", []
        try:
            data = path.read_bytes()
        except OSError:
            return b"", []
    if only_prefix is not None:
        if not only_prefix or not data.startswith(only_prefix):
            return b"", []
        return leading_valid_blob(only_prefix)
    return leading_valid_blob(data)


def send_pending(
    folder_url: str,
    *,
    path: Path | None = None,
    upload: UploadCb | None = None,
    usuario: str | None = None,
    now: datetime | None = None,
    only_prefix: bytes | None = None,
) -> str:
    """Envia o lote. ``sent`` apaga so essas linhas. ``kept`` ou ``local`` deixa o arquivo.

    Sem url, nao chama a rede. Qualquer falha devolve ``kept`` e nao levanta.
    ``only_prefix`` limita o lote as linhas de antes desta abertura.
    """
    try:
        return _send_pending(
            folder_url,
            path=path,
            upload=upload,
            usuario=usuario,
            now=now,
            only_prefix=only_prefix,
        )
    except Exception:
        return "kept"


def _send_pending(
    folder_url: str,
    *,
    path: Path | None,
    upload: UploadCb | None,
    usuario: str | None,
    now: datetime | None,
    only_prefix: bytes | None,
) -> str:
    dest = telemetry_path(path)
    url = (folder_url or "").strip()
    with _SEND_LOCK:
        blob, events = _read_batch(dest, only_prefix)
        if not events:
            return "empty"
        if not url:
            return "local"
        sender = upload or (lambda local, name: _upload_live(local, name, url))
        remote = remote_filename(usuario, now)
        tmp = Path(tempfile.mkdtemp(prefix="suite-telemetria-")) / remote
        try:
            tmp.write_bytes(blob)
            ok = bool(sender(tmp, remote))
        except Exception:
            return "kept"
        finally:
            try:
                tmp.unlink(missing_ok=True)
                tmp.parent.rmdir()
            except OSError:
                pass
        if not ok:
            return "kept"
        if not _drop_prefix(dest, blob):
            return "kept"
        return "sent"


def _upload_live(local: Path, remote_name: str, folder_url: str) -> bool:
    from services.sharepoint_manager import PnPWebLoginSession, parsear_link_sharepoint

    cat_url = config.REMOTE_CATALOG_URL
    if not cat_url:
        return False
    try:
        site = str(parsear_link_sharepoint(cat_url).get("site_url") or "")
    except ValueError:
        return False
    if not site:
        return False
    session = PnPWebLoginSession(site)
    try:
        err = session.start()
        if err:
            return False
        return upload_new_file(session, local, folder_url, remote_name)
    except Exception:
        return False
    finally:
        session.close()


def upload_new_file(session, local: Path, folder_url: str, remote_name: str) -> bool:
    """Arquivo novo na pasta, pelo mesmo upload de Dicas, Links e Feedback.

    O destino e o caminho da pasta (AllItems, link direto ou ``:f:``).
    UniqueId de arquivo nao entra aqui: esse caminho so regrava um arquivo.
    """
    from services.sharepoint_manager import parsear_link_pasta_sharepoint

    raw = (folder_url or "").strip()
    if not raw or not local.is_file() or not (remote_name or "").strip():
        return False
    try:
        info = parsear_link_pasta_sharepoint(raw)
    except ValueError:
        return False
    if not str(info.get("caminho_sp") or "").strip():
        return False
    try:
        result = session.upload_folder(local, info, remote_name)
        return bool(getattr(result, "ok", False))
    except Exception:
        return False


def telemetry_folder_url(info: Any) -> str:
    """Pasta do catalogo. O link do arquivo nao e destino de envio."""
    return str(getattr(info, "pasta", "") or "").strip()


def _file_unique_id(url: str) -> dict[str, str] | None:
    from services.sharepoint_manager import parsear_link_sharepoint

    raw = (url or "").strip()
    if "download.aspx" not in raw.lower() or "uniqueid=" not in raw.lower():
        return None
    try:
        info = parsear_link_sharepoint(raw)
    except ValueError:
        return None
    if info.get("tipo") != "unique_id":
        return None
    site = str(info.get("site_url") or "").strip()
    unique = str(info.get("unique_id") or "").strip()
    if not site or not unique:
        return None
    return {"site_url": site, "unique_id": unique}


def merge_jsonl_lines(chunks: list[bytes]) -> list[dict[str, Any]]:
    """Junta as linhas dos lotes. A mesma linha, repetida, entra uma vez."""
    seen: set[str] = set()
    events: list[dict[str, Any]] = []
    for chunk in chunks:
        text = chunk.decode("utf-8", errors="replace")
        for line in text.splitlines():
            raw = line.strip()
            if not raw or raw in seen:
                continue
            try:
                item = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(item, dict):
                continue
            seen.add(raw)
            events.append(item)
    return events


def consolidated_document(events: list[dict[str, Any]]) -> str:
    """Um JSON so, no formato do feedback.json. Nao e jsonl."""
    return json.dumps(events, indent=2, ensure_ascii=False) + "\n"


def jsonl_names(names: list[str]) -> list[str]:
    found = [name for name in names if str(name).lower().endswith(".jsonl")]
    return sorted(found, key=str.lower)


def bump_saved_telemetria(data: dict[str, Any]) -> str:
    """Sobe telemetria.versao. Nao mexe na url, na pasta nem nos lotes."""
    from services.tips import bump_dicas_version

    block = data.get("telemetria")
    if not isinstance(block, dict):
        return ""
    updated = dict(block)
    updated["versao"] = bump_dicas_version(str(updated.get("versao") or ""))
    data["telemetria"] = updated
    return str(updated["versao"])


@dataclass
class ConsolidateResult:
    ok: bool
    message: str = ""
    versao: str = ""
    catalog: Any = None
    fingerprint: str = ""
    count: int = 0


def consolidate_telemetria(
    *,
    folder_url: str,
    file_url: str,
    progress: Callable[[float, str], None] | None = None,
    list_names: Callable[[], tuple[list[str], str]] | None = None,
    download_name: Callable[[str], tuple[bytes, str]] | None = None,
    upload_file: Callable[[str], tuple[bool, str]] | None = None,
    fetch_catalog: Callable[[], tuple[str, str]] | None = None,
    upload_catalog: Callable[[dict[str, Any]], tuple[bool, str, Any]] | None = None,
) -> ConsolidateResult:
    """Baixa os .jsonl da pasta, grava telemetria.json no link e sobe a versao.

    Nao regrava os lotes. Falha de pasta ou de link devolve erro e nao levanta.
    """
    try:
        return _consolidate_telemetria(
            folder_url=folder_url,
            file_url=file_url,
            progress=progress,
            list_names=list_names,
            download_name=download_name,
            upload_file=upload_file,
            fetch_catalog=fetch_catalog,
            upload_catalog=upload_catalog,
        )
    except Exception:
        return ConsolidateResult(ok=False, message="Nao foi possivel consolidar.")


def _report(progress: Callable[[float, str], None] | None, msg: str) -> None:
    if progress:
        progress(-1.0, msg)


def _consolidate_telemetria(
    *,
    folder_url: str,
    file_url: str,
    progress: Callable[[float, str], None] | None,
    list_names: Callable[[], tuple[list[str], str]] | None,
    download_name: Callable[[str], tuple[bytes, str]] | None,
    upload_file: Callable[[str], tuple[bool, str]] | None,
    fetch_catalog: Callable[[], tuple[str, str]] | None,
    upload_catalog: Callable[[dict[str, Any]], tuple[bool, str, Any]] | None,
) -> ConsolidateResult:
    from services.sharepoint_manager import parsear_link_pasta_sharepoint

    folder = (folder_url or "").strip()
    file_link = (file_url or "").strip()
    if not folder:
        return ConsolidateResult(ok=False, message="Informe a pasta no catalogo.")
    if not file_link:
        return ConsolidateResult(ok=False, message="Cole o link do arquivo no catalogo.")
    try:
        folder_info = parsear_link_pasta_sharepoint(folder)
    except ValueError:
        return ConsolidateResult(ok=False, message="A pasta do catalogo nao e um link de pasta.")
    if not str(folder_info.get("caminho_sp") or "").strip():
        return ConsolidateResult(ok=False, message="A pasta do catalogo nao e um link de pasta.")
    target = _file_unique_id(file_link)
    if target is None:
        return ConsolidateResult(
            ok=False,
            message="O link do arquivo precisa ser download.aspx?UniqueId=.",
        )
    hooks = (
        list_names is not None
        or download_name is not None
        or upload_file is not None
        or fetch_catalog is not None
        or upload_catalog is not None
    )
    if hooks:
        if (
            list_names is None
            or download_name is None
            or upload_file is None
            or fetch_catalog is None
            or upload_catalog is None
        ):
            return ConsolidateResult(ok=False, message="Consolidar telemetria incompleto.")
        return _consolidate_with_hooks(
            list_names=list_names,
            download_name=download_name,
            upload_file=upload_file,
            fetch_catalog=fetch_catalog,
            upload_catalog=upload_catalog,
            progress=progress,
        )
    return _consolidate_live(folder, file_link, target, progress)


def _finish_consolidated(
    events: list[dict[str, Any]],
    *,
    upload_file: Callable[[str], tuple[bool, str]],
    fetch_catalog: Callable[[], tuple[str, str]],
    upload_catalog: Callable[[dict[str, Any]], tuple[bool, str, Any]],
    progress: Callable[[float, str], None] | None,
) -> ConsolidateResult:
    if not events:
        return ConsolidateResult(ok=False, message="Nenhum evento nos lotes.")
    body = consolidated_document(events)
    _report(progress, "Gravando telemetria.json...")
    ok, message = upload_file(body)
    if not ok:
        return ConsolidateResult(ok=False, message=message or "Nao foi possivel gravar telemetria.json.")
    text, err = fetch_catalog()
    if err or not text:
        return ConsolidateResult(ok=False, message=err or "Nao foi possivel reler o catalogo.")
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return ConsolidateResult(ok=False, message="Catalogo remoto invalido.")
    if not isinstance(data, dict):
        return ConsolidateResult(ok=False, message="Catalogo remoto invalido.")
    versao = bump_saved_telemetria(data)
    if not versao:
        return ConsolidateResult(ok=False, message="O catalogo nao tem o bloco telemetria.")
    saved_ok, saved_message, catalog = upload_catalog(data)
    if not saved_ok:
        return ConsolidateResult(
            ok=False,
            message=saved_message or "Nao foi possivel atualizar a versao.",
        )
    return ConsolidateResult(
        ok=True,
        message="Telemetria consolidada.",
        versao=versao,
        catalog=catalog,
        count=len(events),
    )


def _consolidate_with_hooks(
    *,
    list_names: Callable[[], tuple[list[str], str]],
    download_name: Callable[[str], tuple[bytes, str]],
    upload_file: Callable[[str], tuple[bool, str]],
    fetch_catalog: Callable[[], tuple[str, str]],
    upload_catalog: Callable[[dict[str, Any]], tuple[bool, str, Any]],
    progress: Callable[[float, str], None] | None,
) -> ConsolidateResult:
    _report(progress, "Baixando lotes...")
    names, err = list_names()
    if err:
        return ConsolidateResult(ok=False, message=err)
    chosen = jsonl_names(list(names or []))
    if not chosen:
        return ConsolidateResult(ok=False, message="Nenhum lote .jsonl na pasta.")
    chunks: list[bytes] = []
    for name in chosen:
        blob, down_err = download_name(name)
        if down_err:
            return ConsolidateResult(ok=False, message=down_err)
        chunks.append(blob)
    return _finish_consolidated(
        merge_jsonl_lines(chunks),
        upload_file=upload_file,
        fetch_catalog=fetch_catalog,
        upload_catalog=upload_catalog,
        progress=progress,
    )


def _consolidate_live(
    folder_url: str,
    file_url: str,
    target: dict[str, str],
    progress: Callable[[float, str], None] | None,
) -> ConsolidateResult:
    from services.catalog_publish import _upload_catalog_text, fetch_remote_catalog_text
    from services.sharepoint_manager import (
        PnPWebLoginSession,
        enviar_por_unique_id,
        parsear_link_pasta_sharepoint,
        parsear_link_sharepoint,
    )

    cat_url = config.REMOTE_CATALOG_URL
    if not cat_url:
        return ConsolidateResult(ok=False, message="catalog.remote_url nao configurado.")
    try:
        site = str(parsear_link_sharepoint(cat_url).get("site_url") or "")
    except ValueError as exc:
        return ConsolidateResult(ok=False, message=str(exc))
    if not site:
        return ConsolidateResult(ok=False, message="Site do catalog.remote_url nao determinado.")
    session = PnPWebLoginSession(site, progress=progress)
    try:
        start_err = session.start()
        if start_err:
            return ConsolidateResult(ok=False, message=start_err)
        _report(progress, "Baixando lotes...")
        listed = session.list_folder_files(folder_url)
        if not listed.ok:
            return ConsolidateResult(
                ok=False,
                message=listed.message or "Nao foi possivel ler a pasta.",
            )
        chosen = jsonl_names(list(listed.files or []))
        if not chosen:
            return ConsolidateResult(ok=False, message="Nenhum lote .jsonl na pasta.")
        folder_info = parsear_link_pasta_sharepoint(folder_url)
        base = str(folder_info.get("caminho_sp") or "").strip("/")
        site_url = str(folder_info.get("site_url") or "")
        chunks: list[bytes] = []
        tmp = Path(tempfile.mkdtemp(prefix="suite-telemetria-lotes-"))
        try:
            for name in chosen:
                caminho = f"{base}/{name}" if base else name
                result = session.download(
                    {
                        "tipo": "path",
                        "site_url": site_url,
                        "caminho_sp": caminho,
                        "nome_arquivo": name,
                    },
                    str(tmp),
                    name,
                )
                path = getattr(result, "path", None)
                if not getattr(result, "ok", False) or path is None or not Path(path).is_file():
                    return ConsolidateResult(ok=False, message="Nao foi possivel baixar os lotes.")
                chunks.append(Path(path).read_bytes())
        finally:
            try:
                for child in tmp.iterdir():
                    child.unlink(missing_ok=True)
                tmp.rmdir()
            except OSError:
                pass

        def upload_body(body: str) -> tuple[bool, str]:
            folder = Path(tempfile.mkdtemp(prefix="suite-telemetria-json-"))
            dest = folder / "telemetria.json"
            try:
                dest.write_text(body, encoding="utf-8")
                result = enviar_por_unique_id(
                    dest,
                    site_url=target["site_url"],
                    unique_id=target["unique_id"],
                    session=session,
                )
                if not getattr(result, "ok", False):
                    return False, result.message or "Nao foi possivel gravar telemetria.json."
                return True, ""
            finally:
                try:
                    dest.unlink(missing_ok=True)
                    folder.rmdir()
                except OSError:
                    pass

        def fetch() -> tuple[str, str]:
            return fetch_remote_catalog_text(session=session)

        saved: list[Any] = []

        def upload_catalog(data: dict[str, Any]) -> tuple[bool, str, Any]:
            outcome = _upload_catalog_text(data, progress, session=session)
            if outcome.ok:
                saved.append(outcome)
            return outcome.ok, outcome.message, outcome.catalog

        result = _finish_consolidated(
            merge_jsonl_lines(chunks),
            upload_file=upload_body,
            fetch_catalog=fetch,
            upload_catalog=upload_catalog,
            progress=progress,
        )
        if result.ok and saved:
            result.fingerprint = str(getattr(saved[-1], "fingerprint", "") or "")
        return result
    finally:
        session.close()


def publish_telemetria_block(data: dict[str, Any], *, url: str, pasta: str) -> str:
    """Grava o link do arquivo e a pasta. A versao sobe 1. Nao regrava um jsonl."""
    from services.tips import bump_dicas_version

    block = data.get("telemetria")
    current = ""
    if isinstance(block, dict):
        current = str(block.get("versao") or "").strip()
    versao = bump_dicas_version(current)
    data["telemetria"] = {
        "url": (url or "").strip(),
        "versao": versao,
        "pasta": (pasta or "").strip(),
    }
    return versao


@dataclass
class TelemetriaCatalogState:
    """Aba Telemetria: link do arquivo, pasta de destino e o registro ativo."""

    url: str = ""
    dest_folder: str = ""
    versao: str = ""
    fingerprint: str = ""
    busy: bool = False
    message: str = ""
    notice: str = ""
    notice_ok: bool = False
    conflict: bool = False
    progress: float | None = None
    hold_scroll: bool = False
    select_scroll: float = 0.0


def save_telemetria_pointer(
    form: TelemetriaCatalogState,
    *,
    expected_fingerprint: str,
    progress: Callable[[float, str], None] | None = None,
    fetch_text: Callable[[], tuple[str, str]] | None = None,
    upload_catalog: Callable[[dict[str, Any]], Any] | None = None,
):
    """Grava url e pasta no catalog.json. Nao envia o jsonl."""
    from services.catalog_publish import (
        PublishOutcome,
        _upload_catalog_text,
        catalog_fingerprint,
        fetch_remote_catalog_text,
    )
    from services.sharepoint_manager import PnPWebLoginSession, parsear_link_sharepoint

    def report(pct: float, msg: str) -> None:
        if progress:
            progress(pct, msg)

    stored = form.url or ""
    if not stored.strip():
        return PublishOutcome(ok=False, message="Cole o link do arquivo.")
    pasta = form.dest_folder or ""

    def _apply(text: str):
        remote_fp = catalog_fingerprint(text)
        if expected_fingerprint and remote_fp != expected_fingerprint:
            return PublishOutcome(
                ok=False,
                conflict=True,
                message=(
                    "O catalogo remoto mudou desde que esta tela abriu. "
                    "Reabra o catalogo e tente de novo."
                ),
                fingerprint=remote_fp,
            )
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            return PublishOutcome(ok=False, message=f"Catalogo remoto invalido: {exc}")
        if not isinstance(data, dict):
            return PublishOutcome(ok=False, message="Catalogo remoto invalido.")
        publish_telemetria_block(data, url=stored, pasta=pasta)
        return data, remote_fp

    if fetch_text is not None or upload_catalog is not None:
        if fetch_text is None or upload_catalog is None:
            return PublishOutcome(ok=False, message="Salvar telemetria incompleto.")
        text, err = fetch_text()
        if err:
            return PublishOutcome(ok=False, message=err)
        applied = _apply(text)
        if isinstance(applied, PublishOutcome):
            return applied
        data, _fp = applied
        report(-1.0, "Enviando catalog.json...")
        return upload_catalog(data)

    session = None
    try:
        cat_url = config.REMOTE_CATALOG_URL
        if not cat_url:
            return PublishOutcome(ok=False, message="catalog.remote_url nao configurado.")
        try:
            site = str(parsear_link_sharepoint(cat_url).get("site_url") or "")
        except ValueError as exc:
            return PublishOutcome(ok=False, message=str(exc))
        if not site:
            return PublishOutcome(ok=False, message="Site do catalog.remote_url nao determinado.")
        session = PnPWebLoginSession(site, progress=report)
        start_err = session.start()
        if start_err:
            return PublishOutcome(ok=False, message=start_err)
        report(-1.0, "Relendo catalogo remoto...")
        text, err = fetch_remote_catalog_text(progress=report, session=session)
        if err:
            return PublishOutcome(ok=False, message=err)
        applied = _apply(text)
        if isinstance(applied, PublishOutcome):
            return applied
        data, _fp = applied
        report(-1.0, "Enviando catalog.json...")
        return _upload_catalog_text(data, report, session=session)
    finally:
        if session is not None:
            session.close()
