"""Registro local da Suite e envio de um arquivo novo para a pasta do catalogo.

O arquivo e ``%LOCALAPPDATA%/<data_dir>/telemetria.jsonl``. Uma linha JSON por
evento. O envio sobe so as linhas ainda nao enviadas, com outro nome, e nao
regrava um arquivo compartilhado.
"""
from __future__ import annotations

import inspect
import json
import os
import tempfile
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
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


def has_unsent_telemetry(path: Path | None = None) -> bool:
    """True se o jsonl local ainda tem evento para enviar."""
    _blob, events = _read_batch(telemetry_path(path), None)
    return bool(events)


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


def _event_identity(item: dict[str, Any]) -> str:
    return json.dumps(item, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def merge_existing_events(
    existing: list[dict[str, Any]],
    incoming: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Mantem o que ja esta no arquivo e acrescenta so a linha nova."""
    seen: set[str] = set()
    merged: list[dict[str, Any]] = []
    for item in existing:
        merged.append(item)
        seen.add(_event_identity(item))
    for item in incoming:
        ident = _event_identity(item)
        if ident in seen:
            continue
        seen.add(ident)
        merged.append(item)
    return merged


def parse_existing_events(text: str) -> tuple[list[dict[str, Any]], str]:
    """Eventos do telemetria.json. Vazio e valido. Conteudo ilegivel e erro."""
    raw = text or ""
    stripped = raw.strip()
    if not stripped:
        return [], ""
    if stripped.startswith("<"):
        return [], "telemetria.json remoto invalido."
    try:
        data = json.loads(stripped)
    except json.JSONDecodeError:
        return [], "telemetria.json remoto invalido."
    if isinstance(data, dict):
        nested = data.get("eventos")
        if not isinstance(nested, list):
            return [], "telemetria.json remoto invalido."
        data = nested
    if not isinstance(data, list):
        return [], "telemetria.json remoto invalido."
    events: list[dict[str, Any]] = []
    for item in data:
        if not isinstance(item, dict):
            return [], "telemetria.json remoto invalido."
        events.append(item)
    return events, ""


def consolidated_document(events: list[dict[str, Any]]) -> str:
    """Um JSON so, no formato do feedback.json. Nao e jsonl."""
    return json.dumps(events, indent=2, ensure_ascii=False) + "\n"


ACAO_ROTULO = {
    "abriu_suite": "Abriu a Suite",
    "executou": "Executou",
    "encerrou": "Encerrou",
    "baixou": "Baixou",
    "atualizou": "Atualizou",
    "desinstalou": "Desinstalou",
}


def parse_consolidated_events(text: str) -> list[dict[str, Any]]:
    """Le o telemetria.json consolidado. Texto vazio ou invalido vira lista vazia."""
    raw = (text or "").strip()
    if not raw or raw.startswith("<"):
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if isinstance(data, dict):
        nested = data.get("eventos")
        data = nested if isinstance(nested, list) else []
    if not isinstance(data, list):
        return []
    return [item for item in data if isinstance(item, dict)]


def resumir_telemetria(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Totais por acao, app e usuario. So conta o que o consolidado tem."""
    por_acao_n = {acao: 0 for acao in ACOES}
    extras: dict[str, int] = {}
    por_app: dict[str, int] = {}
    por_usuario: dict[str, int] = {}
    for item in events:
        acao = str(item.get("acao") or "").strip()
        if acao in por_acao_n:
            por_acao_n[acao] += 1
        elif acao:
            extras[acao] = extras.get(acao, 0) + 1
        app = str(item.get("app") or "").strip() or "sem app"
        usuario = str(item.get("usuario") or "").strip() or "sem usuario"
        por_app[app] = por_app.get(app, 0) + 1
        por_usuario[usuario] = por_usuario.get(usuario, 0) + 1

    def _ordem(contagem: dict[str, int]) -> list[tuple[str, int]]:
        return sorted(contagem.items(), key=lambda par: (-par[1], par[0].lower()))

    acoes = [(ACAO_ROTULO.get(acao, acao), por_acao_n[acao]) for acao in ACOES if por_acao_n[acao]]
    acoes.extend(_ordem(extras))
    return {
        "total": len(events),
        "por_acao": acoes,
        "por_app": _ordem(por_app),
        "por_usuario": _ordem(por_usuario),
    }


def dia_do_quando(quando: str) -> str:
    """``AAAA-MM-DD`` do campo quando. Vazio se a data nao puder ser lida."""
    text = (quando or "").strip()
    if len(text) >= 10 and text[4] == "-" and text[7] == "-":
        dia = text[:10]
        if dia[0:4].isdigit() and dia[5:7].isdigit() and dia[8:10].isdigit():
            return dia
    return ""


def valores_filtro(valor: str | Sequence[str] | None) -> list[str]:
    """Valores marcados no filtro. Vazio, ou a opcao todos, significa sem recorte."""
    if valor is None:
        return []
    if isinstance(valor, str):
        partes = valor.split("\n")
    else:
        partes = []
        for item in valor:
            if item is None:
                continue
            partes.extend(str(item).split("\n"))
    saida: list[str] = []
    for parte in partes:
        texto = parte.strip()
        if not texto or texto == "todos":
            continue
        if texto not in saida:
            saida.append(texto)
    return saida


def texto_filtro(valores: Sequence[str]) -> str:
    """Junta os valores do filtro. Texto vazio significa todos."""
    return "\n".join(valores_filtro(list(valores)))


def _dias_filtro(valor: str | Sequence[str] | None) -> list[str]:
    dias: list[str] = []
    for item in valores_filtro(valor):
        dia = dia_do_quando(item)
        if dia and dia not in dias:
            dias.append(dia)
    return dias


def _no_periodo(dia: str, des: list[str], ates: list[str]) -> bool:
    """Um dia em De e um em Ate fecham o periodo. Varios dias contam so esses dias."""
    if not des and not ates:
        return True
    if not dia:
        return False
    if len(des) <= 1 and len(ates) <= 1:
        de_f = des[0] if des else ""
        ate_f = ates[0] if ates else ""
        if de_f and dia < de_f:
            return False
        if ate_f and dia > ate_f:
            return False
        return True
    return dia in set(des) | set(ates)


def filtrar_telemetria(
    events: list[dict[str, Any]],
    *,
    usuario: str | Sequence[str] = "",
    app: str | Sequence[str] = "",
    acao: str | Sequence[str] = "",
    de: str | Sequence[str] = "",
    ate: str | Sequence[str] = "",
) -> list[dict[str, Any]]:
    """Aplica usuario, app, acao e o periodo de quando.

    Cada variavel aceita um valor ou varios ao mesmo tempo. Vazio significa
    todos. Dentro da variavel, basta um dos valores. Entre variaveis, todas
    as escolhas valem juntas. Um dia em De e um em Ate continuam o periodo
    inclusive. Mais de um dia em De ou em Ate conta somente esses dias.
    """
    usuarios = valores_filtro(usuario)
    apps = valores_filtro(app)
    acoes = valores_filtro(acao)
    des = _dias_filtro(de)
    ates = _dias_filtro(ate)
    saida: list[dict[str, Any]] = []
    for item in events:
        if usuarios and str(item.get("usuario") or "").strip() not in usuarios:
            continue
        if apps and str(item.get("app") or "").strip() not in apps:
            continue
        if acoes and str(item.get("acao") or "").strip() not in acoes:
            continue
        if des or ates:
            dia = dia_do_quando(str(item.get("quando") or ""))
            if not _no_periodo(dia, des, ates):
                continue
        saida.append(item)
    return saida


def usuario_de_publicacao(usuario: str, usuarios_publicacao: Sequence[str]) -> bool:
    """O usuario do evento e alguem de publish.users. Compara so o nome."""
    nome = telemetry_usuario(usuario).casefold()
    if not nome:
        return False
    for item in usuarios_publicacao:
        permitido = telemetry_usuario(str(item)).casefold()
        if permitido and permitido == nome:
            return True
    return False


def sem_usuarios_de_publicacao(
    events: list[dict[str, Any]],
    usuarios_publicacao: Sequence[str],
) -> list[dict[str, Any]]:
    """Tira da analise quem esta em publish.users. Nao mexe na lista original."""
    if not usuarios_publicacao:
        return list(events)
    return [
        item
        for item in events
        if not usuario_de_publicacao(str(item.get("usuario") or ""), usuarios_publicacao)
    ]


def opcoes_filtro(events: list[dict[str, Any]]) -> dict[str, list[str]]:
    usuarios = sorted(
        {str(item.get("usuario") or "").strip() for item in events if str(item.get("usuario") or "").strip()}
    )
    apps = sorted({str(item.get("app") or "").strip() for item in events if str(item.get("app") or "").strip()})
    presentes = {str(item.get("acao") or "").strip() for item in events}
    acoes = [acao for acao in ACOES if acao in presentes]
    acoes.extend(sorted(acao for acao in presentes if acao and acao not in ACOES))
    dias = sorted(
        {
            dia
            for item in events
            if (dia := dia_do_quando(str(item.get("quando") or "")))
        }
    )
    return {"usuarios": usuarios, "apps": apps, "acoes": acoes, "dias": dias}


VISUALIZACAO_PADRAO = "uso_no_tempo"

VISUALIZACOES: tuple[dict[str, str], ...] = (
    {
        "chave": "uso_no_tempo",
        "titulo": "Uso no tempo",
        "nota": "Eventos por dia. Serve para ver tendencia.",
        "tipo": "linha",
    },
    {
        "chave": "tempo_de_uso",
        "titulo": "Tempo de uso",
        "nota": "Soma de duracao_s por dia, em segundos. Serve para ver o tempo de uso.",
        "tipo": "linha",
    },
    {
        "chave": "por_aplicativo",
        "titulo": "Por aplicativo",
        "nota": "Total por app. Serve para comparar volume.",
        "tipo": "barras",
    },
    {
        "chave": "por_usuario",
        "titulo": "Por usuario",
        "nota": "Total por usuario. Serve quando ha muitos nomes.",
        "tipo": "barras_h",
    },
    {
        "chave": "acoes_por_aplicativo",
        "titulo": "Acoes por aplicativo",
        "nota": "Cada app com as acoes empilhadas. Serve para ver a composicao.",
        "tipo": "empilhadas",
    },
    {
        "chave": "participacao_das_acoes",
        "titulo": "Participacao das acoes",
        "nota": "Fatia de cada acao no total filtrado. Serve para proporcao.",
        "tipo": "rosca",
    },
    {
        "chave": "aberturas_da_suite",
        "titulo": "Aberturas da Suite",
        "nota": "So abriu_suite por dia. Serve para ver adocao ao longo do tempo.",
        "tipo": "area",
    },
)

_VISUAL_POR_CHAVE = {item["chave"]: item for item in VISUALIZACOES}

_MENSAGEM_VAZIA = {
    "uso_no_tempo": "Nenhum evento com data neste filtro.",
    "tempo_de_uso": "Nenhum tempo de uso neste filtro.",
    "por_aplicativo": "Nenhum aplicativo neste filtro.",
    "por_usuario": "Nenhum usuario neste filtro.",
    "acoes_por_aplicativo": "Nenhuma acao neste filtro.",
    "participacao_das_acoes": "Nenhuma acao neste filtro.",
    "aberturas_da_suite": "Nenhuma abertura da Suite neste filtro.",
}


def visualizacao_por_chave(chave: str) -> dict[str, str]:
    return dict(_VISUAL_POR_CHAVE.get(chave) or _VISUAL_POR_CHAVE[VISUALIZACAO_PADRAO])


def _eixo_dias(events: list[dict[str, Any]]) -> list[str]:
    """Dias do recorte, preenchendo buracos curtos para a linha nao pular o zero."""
    dias = sorted(
        {
            dia
            for item in events
            if (dia := dia_do_quando(str(item.get("quando") or "")))
        }
    )
    if len(dias) < 2:
        return dias
    inicio = date.fromisoformat(dias[0])
    fim = date.fromisoformat(dias[-1])
    if (fim - inicio).days > 120:
        return dias
    eixo: list[str] = []
    atual = inicio
    while atual <= fim:
        eixo.append(atual.isoformat())
        atual += timedelta(days=1)
    return eixo


def _duracao_registrada(item: dict[str, Any]) -> int:
    """Segundos de duracao_s. Ausente, invalido ou negativo vale zero."""
    bruto = item.get("duracao_s")
    if isinstance(bruto, bool) or bruto is None:
        return 0
    if isinstance(bruto, int):
        return max(0, bruto)
    if isinstance(bruto, float):
        return max(0, int(bruto))
    if isinstance(bruto, str) and bruto.strip().lstrip("-").isdigit():
        return max(0, int(bruto.strip()))
    return 0


def duracao_por_dia(events: list[dict[str, Any]]) -> list[tuple[str, int]]:
    """Soma de duracao_s por dia. O eixo e o mesmo da contagem de eventos."""
    eixo = _eixo_dias(events)
    soma = {dia: 0 for dia in eixo}
    for item in events:
        dia = dia_do_quando(str(item.get("quando") or ""))
        if not dia or dia not in soma:
            continue
        soma[dia] += _duracao_registrada(item)
    return [(dia, soma[dia]) for dia in eixo]


def contagem_por_dia(events: list[dict[str, Any]], *, somente: str = "") -> list[tuple[str, int]]:
    """Eventos por dia. ``somente`` conta uma acao e mantem os outros dias em zero."""
    eixo = _eixo_dias(events)
    contagem = {dia: 0 for dia in eixo}
    alvo = (somente or "").strip()
    for item in events:
        dia = dia_do_quando(str(item.get("quando") or ""))
        if not dia or dia not in contagem:
            continue
        if alvo and str(item.get("acao") or "").strip() != alvo:
            continue
        contagem[dia] += 1
    return [(dia, contagem[dia]) for dia in eixo]


def _acoes_presentes(events: list[dict[str, Any]]) -> list[str]:
    presentes = {str(item.get("acao") or "").strip() for item in events}
    presentes.discard("")
    ordem = [acao for acao in ACOES if acao in presentes]
    ordem.extend(sorted(acao for acao in presentes if acao not in ACOES))
    return ordem


def acoes_por_aplicativo(
    events: list[dict[str, Any]],
) -> tuple[list[tuple[str, str]], list[tuple[str, list[int]]]]:
    """Acoes na ordem fixa e, por app, as contagens alinhadas a essa ordem."""
    acoes = _acoes_presentes(events)
    por_app: dict[str, dict[str, int]] = {}
    for item in events:
        app = str(item.get("app") or "").strip() or "sem app"
        acao = str(item.get("acao") or "").strip()
        if not acao:
            continue
        por_app.setdefault(app, {})
        por_app[app][acao] = por_app[app].get(acao, 0) + 1
    linhas = [
        (app, [mapa.get(acao, 0) for acao in acoes])
        for app, mapa in por_app.items()
    ]
    linhas.sort(key=lambda par: (-sum(par[1]), par[0].lower()))
    rotulos = [(acao, ACAO_ROTULO.get(acao, acao)) for acao in acoes]
    return rotulos, linhas


def dados_visualizacao(events: list[dict[str, Any]], chave: str) -> dict[str, Any]:
    """Serie do grafico escolhido. O recorte ja vem filtrado."""
    base = visualizacao_por_chave(chave)
    chave_ok = base["chave"]
    resumo = resumir_telemetria(events)
    serie: list[tuple[str, int]] = []
    fatias: list[tuple[str, str, int]] = []
    acoes: list[tuple[str, str]] = []
    linhas: list[tuple[str, list[int]]] = []
    if chave_ok == "uso_no_tempo":
        serie = contagem_por_dia(events)
        vazio = not serie
    elif chave_ok == "tempo_de_uso":
        serie = duracao_por_dia(events)
        vazio = not serie or not any(qtd for _dia, qtd in serie)
    elif chave_ok == "por_aplicativo":
        serie = list(resumo["por_app"])
        vazio = not serie
    elif chave_ok == "por_usuario":
        serie = list(resumo["por_usuario"])
        vazio = not serie
    elif chave_ok == "acoes_por_aplicativo":
        acoes, linhas = acoes_por_aplicativo(events)
        vazio = not linhas
    elif chave_ok == "participacao_das_acoes":
        presentes = _acoes_presentes(events)
        contagem = {str(item.get("acao") or "").strip(): 0 for item in events}
        for item in events:
            acao = str(item.get("acao") or "").strip()
            if acao:
                contagem[acao] = contagem.get(acao, 0) + 1
        fatias = [
            (acao, ACAO_ROTULO.get(acao, acao), contagem.get(acao, 0))
            for acao in presentes
            if contagem.get(acao, 0)
        ]
        vazio = not fatias
    else:
        serie = contagem_por_dia(events, somente="abriu_suite")
        vazio = not serie or not any(qtd for _dia, qtd in serie)
    return {
        **base,
        "serie": serie,
        "fatias": fatias,
        "acoes": acoes,
        "linhas": linhas,
        "vazio": vazio,
        "mensagem": _MENSAGEM_VAZIA[chave_ok] if vazio else "",
        "unidade": " s" if chave_ok == "tempo_de_uso" else "",
    }


def load_consolidated_copy(path: Path | None = None) -> list[dict[str, Any]]:
    dest = path or config.TELEMETRIA_CONSOLIDADO_FILE
    try:
        return parse_consolidated_events(dest.read_text(encoding="utf-8"))
    except (OSError, UnicodeError):
        return []


def read_consolidated_version(path: Path | None = None) -> str:
    version_path = path or config.TELEMETRIA_CONSOLIDADO_VERSION_FILE
    try:
        return version_path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def save_consolidated_copy(
    body: str,
    versao: str,
    *,
    path: Path | None = None,
    version_path: Path | None = None,
) -> None:
    """Grava a copia local so depois do arquivo. Nao mexe nos .jsonl."""
    dest = path or config.TELEMETRIA_CONSOLIDADO_FILE
    version_dest = version_path or config.TELEMETRIA_CONSOLIDADO_VERSION_FILE
    dest.parent.mkdir(parents=True, exist_ok=True)
    writing = dest.with_name(dest.name + ".writing")
    writing.write_text(body, encoding="utf-8")
    writing.replace(dest)
    version_dest.parent.mkdir(parents=True, exist_ok=True)
    version_dest.write_text((versao or "").strip(), encoding="utf-8")


def should_download_consolidated(
    *,
    url: str,
    versao: str,
    saved_versao: str,
    local_exists: bool,
) -> bool:
    remote_url = (url or "").strip()
    remote_versao = (versao or "").strip()
    if not remote_url or not remote_versao:
        return False
    if (saved_versao or "").strip() == remote_versao and local_exists:
        return False
    return True


def sync_consolidated(
    catalog: Any,
    *,
    download: Callable[[str, Path], Any] | None = None,
    dest: Path | None = None,
    version_path: Path | None = None,
) -> str:
    """``skipped``, ``downloaded`` ou ``failed``. Falha nao levanta."""
    try:
        return _sync_consolidated(
            catalog,
            download=download,
            dest=dest,
            version_path=version_path,
        )
    except Exception:
        return "failed"


def _sync_consolidated(
    catalog: Any,
    *,
    download: Callable[[str, Path], Any] | None,
    dest: Path | None,
    version_path: Path | None,
) -> str:
    info = getattr(catalog, "telemetria", None)
    url = str(getattr(info, "url", "") or "").strip()
    versao = str(getattr(info, "versao", "") or "").strip()
    arquivo = dest or config.TELEMETRIA_CONSOLIDADO_FILE
    versao_arquivo = version_path or config.TELEMETRIA_CONSOLIDADO_VERSION_FILE
    if not should_download_consolidated(
        url=url,
        versao=versao,
        saved_versao=read_consolidated_version(versao_arquivo),
        local_exists=arquivo.is_file(),
    ):
        return "skipped"
    partial = arquivo.with_name(arquivo.name + ".partial")
    try:
        if partial.is_file():
            partial.unlink()
    except OSError:
        pass
    baixar = download or _download_consolidated
    try:
        result = baixar(url, partial)
    except Exception:
        _quiet_remove(partial)
        return "failed"
    if not getattr(result, "ok", False):
        _quiet_remove(partial)
        return "failed"
    source = getattr(result, "path", None) or partial
    try:
        text = Path(source).read_text(encoding="utf-8")
        if text.lstrip().startswith("<"):
            raise ValueError("consolidado invalido")
        data = json.loads(text)
        if not isinstance(data, list):
            raise ValueError("consolidado invalido")
        corpo = text if text.endswith("\n") else text + "\n"
        save_consolidated_copy(corpo, versao, path=arquivo, version_path=versao_arquivo)
    except (OSError, UnicodeError, ValueError):
        _quiet_remove(partial)
        return "failed"
    _quiet_remove(partial)
    return "downloaded"


def _quiet_remove(path: Path) -> None:
    try:
        if path.is_file():
            path.unlink()
    except OSError:
        pass


def _download_consolidated(url: str, dest: Path) -> Any:
    from services.sharepoint_manager import baixar_do_sharepoint

    dest.parent.mkdir(parents=True, exist_ok=True)
    return baixar_do_sharepoint(
        link=url,
        pasta_destino=dest.parent,
        nome_arquivo=dest.name,
    )


def remote_matches_consolidated(text: str, events: list[dict[str, Any]]) -> bool:
    """O arquivo remoto tem as mesmas linhas, na mesma ordem."""
    if not (text or "").strip() or not events:
        return False
    return parse_consolidated_events(text) == events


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
    document: str = ""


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
    read_remote: Callable[[], tuple[str, str]] | None = None,
    delete_names: Callable[[list[str]], tuple[bool, str]] | None = None,
    read_existing: Callable[[], tuple[str, str]] | None = None,
) -> ConsolidateResult:
    """Baixa o telemetria.json, junta os .jsonl sem repetir e so entao substitui.

    A exclusao espera a gravacao e a conferencia do arquivo remoto. Falha de
    pasta, de leitura, de gravacao ou da conferencia devolve erro, nao apaga
    os lotes e deixa o telemetria.json anterior intacto.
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
            read_remote=read_remote,
            delete_names=delete_names,
            read_existing=read_existing,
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
    read_remote: Callable[[], tuple[str, str]] | None,
    delete_names: Callable[[list[str]], tuple[bool, str]] | None,
    read_existing: Callable[[], tuple[str, str]] | None,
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
        or read_remote is not None
        or delete_names is not None
    )
    if hooks:
        if (
            list_names is None
            or download_name is None
            or upload_file is None
            or fetch_catalog is None
            or upload_catalog is None
            or read_remote is None
            or delete_names is None
        ):
            return ConsolidateResult(ok=False, message="Consolidar telemetria incompleto.")
        return _consolidate_with_hooks(
            list_names=list_names,
            download_name=download_name,
            upload_file=upload_file,
            fetch_catalog=fetch_catalog,
            upload_catalog=upload_catalog,
            read_remote=read_remote,
            delete_names=delete_names,
            read_existing=read_existing,
            progress=progress,
        )
    return _consolidate_live(folder, file_link, target, progress)


def _accepts_keyword(fn: Callable[..., Any], name: str) -> bool:
    target: Callable[..., Any] = fn
    side = getattr(fn, "side_effect", None)
    if side is not None and callable(side):
        target = side
    try:
        params = inspect.signature(target).parameters
    except (TypeError, ValueError):
        return False
    if name in params:
        return True
    return any(param.kind == inspect.Parameter.VAR_KEYWORD for param in params.values())


def _call_upload_catalog(
    upload_catalog: Callable[..., tuple[bool, str, Any]],
    data: dict[str, Any],
    fingerprint: str,
) -> tuple[bool, str, Any]:
    if _accepts_keyword(upload_catalog, "expected_fingerprint"):
        return upload_catalog(data, expected_fingerprint=fingerprint)
    return upload_catalog(data)


def _finish_consolidated(
    events: list[dict[str, Any]],
    names: list[str],
    *,
    upload_file: Callable[[str], tuple[bool, str]],
    fetch_catalog: Callable[[], tuple[str, str]],
    upload_catalog: Callable[[dict[str, Any]], tuple[bool, str, Any]],
    read_remote: Callable[[], tuple[str, str]],
    delete_names: Callable[[list[str]], tuple[bool, str]],
    progress: Callable[[float, str], None] | None,
    previous_body: str | None = None,
) -> ConsolidateResult:
    if not events:
        return ConsolidateResult(ok=False, message="Nenhum evento nos lotes.")
    body = consolidated_document(events)
    _report(progress, "Gravando telemetria.json...")
    ok, message = upload_file(body)
    if not ok:
        return ConsolidateResult(ok=False, message=message or "Nao foi possivel gravar telemetria.json.")
    _report(progress, "Conferindo telemetria.json...")
    remote_text, remote_err = read_remote()
    if remote_err or not remote_matches_consolidated(remote_text, events):
        if previous_body is not None:
            _report(progress, "Restaurando telemetria.json...")
            try:
                restored, restore_message = upload_file(previous_body)
            except Exception:
                restored, restore_message = False, ""
            if not restored:
                return ConsolidateResult(
                    ok=False,
                    message=restore_message or "Nao foi possivel restaurar telemetria.json.",
                )
        return ConsolidateResult(
            ok=False,
            message=remote_err or "O arquivo remoto nao confere com o consolidado.",
        )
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
    from services.catalog_publish import catalog_fingerprint

    remote_fp = catalog_fingerprint(text)
    saved_ok, saved_message, catalog = _call_upload_catalog(upload_catalog, data, remote_fp)
    if not saved_ok:
        return ConsolidateResult(
            ok=False,
            message=saved_message or "Nao foi possivel atualizar a versao.",
        )
    _report(progress, "Apagando lotes...")
    removed, remove_message = delete_names(list(names))
    if not removed:
        _report(progress, "Apagando lotes de novo...")
        removed, remove_message = delete_names(list(names))
    if not removed:
        left = ", ".join(str(name) for name in names)
        detail = remove_message or "Nao foi possivel apagar os lotes."
        return ConsolidateResult(
            ok=False,
            message=f"{detail} Lotes remanescentes: {left}.",
            versao=versao,
            catalog=catalog,
            count=len(events),
            document=body,
        )
    return ConsolidateResult(
        ok=True,
        message="Telemetria consolidada.",
        versao=versao,
        catalog=catalog,
        count=len(events),
        document=body,
    )


def _consolidate_with_hooks(
    *,
    list_names: Callable[[], tuple[list[str], str]],
    download_name: Callable[[str], tuple[bytes, str]],
    upload_file: Callable[[str], tuple[bool, str]],
    fetch_catalog: Callable[[], tuple[str, str]],
    upload_catalog: Callable[[dict[str, Any]], tuple[bool, str, Any]],
    read_remote: Callable[[], tuple[str, str]],
    delete_names: Callable[[list[str]], tuple[bool, str]],
    read_existing: Callable[[], tuple[str, str]] | None,
    progress: Callable[[float, str], None] | None,
) -> ConsolidateResult:
    _report(progress, "Baixando lotes...")
    names, err = list_names()
    if err:
        return ConsolidateResult(ok=False, message=err)
    chosen = jsonl_names(list(names or []))
    if not chosen:
        return ConsolidateResult(ok=False, message="Nenhum lote .jsonl na pasta.")
    previous_body: str | None = None
    existing_events: list[dict[str, Any]] = []
    if read_existing is not None:
        _report(progress, "Baixando telemetria.json...")
        existing_text, existing_err = read_existing()
        if existing_err:
            return ConsolidateResult(ok=False, message=existing_err)
        existing_events, invalid = parse_existing_events(existing_text)
        if invalid:
            return ConsolidateResult(ok=False, message=invalid)
        previous_body = existing_text
    _report(progress, "Baixando lotes...")
    chunks: list[bytes] = []
    for name in chosen:
        blob, down_err = download_name(name)
        if down_err:
            return ConsolidateResult(ok=False, message=down_err)
        chunks.append(blob)
    return _finish_consolidated(
        merge_existing_events(existing_events, merge_jsonl_lines(chunks)),
        chosen,
        upload_file=upload_file,
        fetch_catalog=fetch_catalog,
        upload_catalog=upload_catalog,
        read_remote=read_remote,
        delete_names=delete_names,
        progress=progress,
        previous_body=previous_body,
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

        def baixar_arquivo(erro: str) -> tuple[str, str]:
            folder = Path(tempfile.mkdtemp(prefix="suite-telemetria-confere-"))
            dest = folder / "telemetria.json"
            try:
                downloaded = session.download(
                    {
                        "tipo": "unique_id",
                        "site_url": target["site_url"],
                        "unique_id": target["unique_id"],
                    },
                    str(folder),
                    "telemetria.json",
                )
                path = getattr(downloaded, "path", None)
                if not getattr(downloaded, "ok", False) or path is None or not Path(path).is_file():
                    return "", erro
                return Path(path).read_text(encoding="utf-8"), ""
            except (OSError, UnicodeError):
                return "", erro
            finally:
                try:
                    if dest.is_file():
                        dest.unlink()
                    folder.rmdir()
                except OSError:
                    pass

        _report(progress, "Baixando telemetria.json...")
        existing_text, existing_err = baixar_arquivo("Nao foi possivel baixar telemetria.json.")
        if existing_err:
            return ConsolidateResult(ok=False, message=existing_err)
        existing_events, invalid = parse_existing_events(existing_text)
        if invalid:
            return ConsolidateResult(ok=False, message=invalid)

        _report(progress, "Baixando lotes...")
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

        def read_remote() -> tuple[str, str]:
            return baixar_arquivo("Nao foi possivel verificar telemetria.json.")

        def remove_lots(names: list[str]) -> tuple[bool, str]:
            for name in names:
                removed = session.delete_file_in_folder(folder_url, name)
                if not getattr(removed, "ok", False):
                    return False, getattr(removed, "message", "") or "Nao foi possivel apagar os lotes."
            return True, ""

        saved: list[Any] = []

        def upload_catalog(
            data: dict[str, Any],
            expected_fingerprint: str | None = None,
        ) -> tuple[bool, str, Any]:
            if _accepts_keyword(_upload_catalog_text, "expected_fingerprint"):
                outcome = _upload_catalog_text(
                    data,
                    progress,
                    session=session,
                    expected_fingerprint=expected_fingerprint,
                )
            else:
                outcome = _upload_catalog_text(data, progress, session=session)
            if outcome.ok:
                saved.append(outcome)
            return outcome.ok, outcome.message, outcome.catalog

        result = _finish_consolidated(
            merge_existing_events(existing_events, merge_jsonl_lines(chunks)),
            chosen,
            upload_file=upload_body,
            fetch_catalog=fetch,
            upload_catalog=upload_catalog,
            read_remote=read_remote,
            delete_names=remove_lots,
            progress=progress,
            previous_body=existing_text,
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
    events: list[dict[str, Any]] = field(default_factory=list)
    panel_busy: bool = False
    filtro_usuario: str = ""
    filtro_app: str = ""
    filtro_acao: str = ""
    filtro_de: str = ""
    filtro_ate: str = ""
    visualizacao: str = ""
    excluir_publicadores: bool = False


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
        data, remote_fp = applied
        report(-1.0, "Enviando catalog.json...")
        return _upload_catalog_text(
            data,
            report,
            session=session,
            expected_fingerprint=remote_fp,
        )
    finally:
        if session is not None:
            session.close()
