"""Modelos de dados da Suite."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


def is_newer_version(remote: str, local: str) -> bool:
    """True somente quando ``remote`` e numericamente maior que ``local``.

    Segmentos ausentes contam como zero, entao ``1.0`` equivale a ``1.0.0``.
    Se um lado estiver vazio ou tiver segmento nao numerico (``beta``,
    ``1.2.0-rc1``), devolve False para nao sugerir downgrade nem troca indevida.
    """
    remote_parts = _numeric_version(remote)
    local_parts = _numeric_version(local)
    if remote_parts is None or local_parts is None:
        return False
    width = max(len(remote_parts), len(local_parts))
    remote_parts.extend([0] * (width - len(remote_parts)))
    local_parts.extend([0] * (width - len(local_parts)))
    return remote_parts > local_parts


def _numeric_version(value: str) -> list[int] | None:
    text = (value or "").strip()
    if not text:
        return None
    numbers: list[int] = []
    for part in text.split("."):
        if not part.isascii() or not part.isdigit():
            return None
        numbers.append(int(part))
    return numbers


class AppType(str, Enum):
    EXE = "exe"
    XLSX = "xlsx"
    XLSM = "xlsm"

    @classmethod
    def from_str(cls, value: str) -> "AppType":
        value = (value or "").strip().lower()
        for item in cls:
            if item.value == value:
                return item
        # fallback baseado na extensao do valor recebido
        if value.endswith("xlsm"):
            return cls.XLSM
        if value.endswith("xlsx") or value.endswith("xls"):
            return cls.XLSX
        return cls.EXE

    @property
    def is_spreadsheet(self) -> bool:
        """Planilhas Excel (.xlsx / .xlsm) — abertas via Excel, nao executadas."""
        return self in (AppType.XLSX, AppType.XLSM)

    @property
    def file_extension(self) -> str:
        return f".{self.value}"


class InstallStatus(str, Enum):
    NOT_INSTALLED = "not_installed"
    DOWNLOADING = "downloading"
    INSTALLED = "installed"
    ERROR = "error"


@dataclass
class SuiteUpdateInfo:
    """Metadados de atualizacao da propria Suite (catalog.json > suite)."""

    versao: str = ""
    download_url: str = ""
    sha256: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "SuiteUpdateInfo":
        if not isinstance(data, dict):
            return cls()
        return cls(
            versao=str(data.get("versao", "")).strip(),
            download_url=str(data.get("download_url", "")).strip(),
            sha256=str(data.get("sha256", "") or "").strip(),
        )

    @property
    def available(self) -> bool:
        return bool(self.versao and self.download_url)


@dataclass
class DicasInfo:
    """Bloco opcional catalog.json > dicas. Ausente: sem url e sem versao."""

    url: str = ""
    versao: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "DicasInfo":
        if not isinstance(data, dict):
            return cls()
        return cls(
            url=str(data.get("url", "")).strip(),
            versao=str(data.get("versao", "")).strip(),
        )

    @property
    def configured(self) -> bool:
        """Os dois campos precisam existir para a Suite buscar o tips.json."""
        return bool(self.url and self.versao)


@dataclass
class LinksInfo:
    """Bloco opcional catalog.json > links. Ausente: sem url e sem versao."""

    url: str = ""
    versao: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "LinksInfo":
        if not isinstance(data, dict):
            return cls()
        return cls(
            url=str(data.get("url", "")).strip(),
            versao=str(data.get("versao", "")).strip(),
        )

    @property
    def configured(self) -> bool:
        """Os dois campos precisam existir para a Suite buscar o links.json."""
        return bool(self.url and self.versao)


@dataclass
class FeedbackInfo:
    """Bloco opcional catalog.json > feedback. Ausente: sem url e sem versao.

    ``introducao`` e o texto guia da tela do aplicativo. Vazio nao esconde o botao.
    ``confirmacao`` e o texto da tela de sucesso. Vazio usa "Feedback enviado.".
    """

    url: str = ""
    versao: str = ""
    introducao: str = ""
    confirmacao: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "FeedbackInfo":
        if not isinstance(data, dict):
            return cls()
        return cls(
            url=str(data.get("url", "")).strip(),
            versao=str(data.get("versao", "")).strip(),
            introducao=str(data.get("introducao") or ""),
            confirmacao=str(data.get("confirmacao") or ""),
        )

    @property
    def configured(self) -> bool:
        """Os dois campos precisam existir para o botao Feedback aparecer."""
        return bool(self.url and self.versao)


@dataclass
class TelemetriaInfo:
    """Bloco opcional catalog.json > telemetria.

    ``url`` e o link do arquivo, no mesmo formato de dicas, links e feedback.
    ``pasta`` e a pasta para onde cada lote novo sobe. Sem pasta, so grava local.
    """

    url: str = ""
    versao: str = ""
    pasta: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "TelemetriaInfo":
        if not isinstance(data, dict):
            return cls()
        return cls(
            url=str(data.get("url", "")).strip(),
            versao=str(data.get("versao", "")).strip(),
            pasta=str(data.get("pasta", "")).strip(),
        )

    @property
    def configured(self) -> bool:
        """Os dois campos do ponteiro precisam existir, como nas outras abas."""
        return bool(self.url and self.versao)


@dataclass
class LinkItem:
    titulo: str
    descricao: str
    url: str


@dataclass
class LinkGroup:
    titulo: str
    links: list[LinkItem] = field(default_factory=list)


@dataclass
class Dica:
    titulo: str
    texto: str


@dataclass
class SubSetorInfo:
    id: str
    nome: str
    descricao: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SubSetorInfo":
        sid = str(data.get("id", "")).strip()
        return cls(
            id=sid,
            nome=str(data.get("nome", sid)).strip() or sid,
            descricao=str(data.get("descricao", "")).strip(),
        )


@dataclass
class SetorInfo:
    id: str
    nome: str
    descricao: str = ""
    sub_setores: list[SubSetorInfo] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SetorInfo":
        sid = str(data.get("id", "")).strip()
        subs_raw = data.get("sub_setores", [])
        subs: list[SubSetorInfo] = []
        if isinstance(subs_raw, list):
            for item in subs_raw:
                if isinstance(item, dict):
                    try:
                        subs.append(SubSetorInfo.from_dict(item))
                    except (KeyError, TypeError, ValueError):
                        continue
        return cls(
            id=sid,
            nome=str(data.get("nome", sid)).strip() or sid,
            descricao=str(data.get("descricao", "")).strip(),
            sub_setores=subs,
        )

    def sub_setor_by_id(self, sub_id: str) -> SubSetorInfo | None:
        alvo = (sub_id or "").strip()
        for sub in self.sub_setores:
            if sub.id == alvo:
                return sub
        return None


@dataclass
class GerenciaInfo:
    id: str
    nome: str
    descricao: str = ""
    apps: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "GerenciaInfo":
        gid = str(data.get("id", "")).strip()
        apps_raw = data.get("apps", [])
        app_ids: list[str] = []
        if isinstance(apps_raw, list):
            for item in apps_raw:
                aid = str(item).strip()
                if aid and aid not in app_ids:
                    app_ids.append(aid)
        return cls(
            id=gid,
            nome=str(data.get("nome", gid)).strip() or gid,
            descricao=str(data.get("descricao", "")).strip(),
            apps=app_ids,
        )


@dataclass
class AppInfo:
    """Metadados de um aplicativo do catalogo."""

    id: str
    nome: str
    descricao: str = ""
    setor: str = ""  # id do setor (catalog.json > setores[].id)
    sub_setor: str = ""  # id do sub-setor
    imagem: str = ""  # capa (tela de detalhe) — pode virar cache local na UI
    imagem_versao: str = "1"
    icone: str = ""  # icone pequeno (cards) — pode virar cache local na UI
    icone_versao: str = "1"
    catalog_imagem: str = ""  # URL original de catalog.json > imagem
    catalog_icone: str = ""  # URL original de catalog.json > icone
    tipo: AppType = AppType.EXE
    download_url: str = ""
    upload_url: str = ""  # link da pasta SharePoint para envio (opcional)
    versao: str = "1.0.0"
    sha256: str = ""
    tutorial_markdown_url: str = ""
    tutorial_markdown_versao: str = "1"
    tutorial_videos: list[tuple[str, str, str]] = field(default_factory=list)

    @property
    def has_tutorial(self) -> bool:
        """Ha markdown ou ao menos um video com url. O botao ainda exige app instalado."""
        if (self.tutorial_markdown_url or "").strip():
            return True
        return any((url or "").strip() for _titulo, url, _versao in self.iter_tutorial_videos())

    def iter_tutorial_videos(self):
        for item in self.tutorial_videos:
            yield tutorial_video_fields(item)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppInfo":
        imagem = str(data.get("imagem", "")).strip()
        icone = str(data.get("icone", "")).strip()
        markdown_url, markdown_versao, videos = _tutorial_from_dict(data.get("tutorial"))
        return cls(
            id=str(data["id"]).strip(),
            nome=str(data.get("nome", data["id"])).strip(),
            descricao=str(data.get("descricao", "")),
            setor=str(data.get("setor", "")).strip(),
            sub_setor=str(data.get("sub_setor", "")).strip(),
            imagem=imagem,
            imagem_versao=str(data.get("imagem_versao", "1")),
            icone=icone,
            icone_versao=str(data.get("icone_versao", "1")),
            catalog_imagem=imagem,
            catalog_icone=icone,
            tipo=AppType.from_str(str(data.get("tipo", "exe"))),
            download_url=str(data.get("download_url", "")).strip(),
            upload_url=str(data.get("upload_url", "")).strip(),
            versao=str(data.get("versao", "1.0.0")),
            sha256=str(data.get("sha256", "") or "").strip(),
            tutorial_markdown_url=markdown_url,
            tutorial_markdown_versao=markdown_versao,
            tutorial_videos=videos,
        )

    def to_dict(self) -> dict[str, Any]:
        """Campos do catalogo. ``sha256`` so entra quando estiver preenchido."""
        tipo = self.tipo.value if isinstance(self.tipo, AppType) else str(self.tipo)
        data: dict[str, Any] = {
            "id": self.id,
            "nome": self.nome,
            "descricao": self.descricao,
            "setor": self.setor,
            "sub_setor": self.sub_setor,
            "imagem": self.catalog_imagem or self.imagem,
            "imagem_versao": self.imagem_versao,
            "icone": self.catalog_icone or self.icone,
            "icone_versao": self.icone_versao,
            "tipo": tipo,
            "download_url": self.download_url,
            "upload_url": self.upload_url,
            "versao": self.versao,
        }
        if (self.tutorial_markdown_url or "").strip() or self.tutorial_videos:
            videos: list[dict[str, str]] = []
            for titulo, url, versao in self.iter_tutorial_videos():
                if not (url or "").strip():
                    continue
                videos.append({"titulo": titulo, "url": url, "versao": versao})
            data["tutorial"] = {
                "markdown_url": self.tutorial_markdown_url,
                "markdown_versao": self.tutorial_markdown_versao,
                "videos": videos,
            }
        digest = (self.sha256 or "").strip()
        if digest:
            data["sha256"] = digest
        return data


@dataclass
class CatalogData:
    """Catalogo completo apos parse (antes/depois do filtro por gerencia)."""

    apps: list[AppInfo] = field(default_factory=list)
    suite: SuiteUpdateInfo = field(default_factory=SuiteUpdateInfo)
    gerencias: list[GerenciaInfo] = field(default_factory=list)
    setores: list[SetorInfo] = field(default_factory=list)
    # Rotulo da opcao "sem filtro" no seletor de gerencia (default: Geral)
    gerencia_geral: str = "Geral"
    dicas: DicasInfo = field(default_factory=DicasInfo)
    links: LinksInfo = field(default_factory=LinksInfo)
    feedback: FeedbackInfo = field(default_factory=FeedbackInfo)
    telemetria: TelemetriaInfo = field(default_factory=TelemetriaInfo)
    # SHA-256 opcional de catalog.json > suite.sha256. Vazio: sem essa checagem.
    suite_sha256: str = ""

    def __post_init__(self) -> None:
        digest = (self.suite_sha256 or "").strip()
        suite_digest = (getattr(self.suite, "sha256", "") or "").strip()
        if not digest and suite_digest:
            self.suite_sha256 = suite_digest
        elif digest and not suite_digest and self.suite is not None:
            self.suite.sha256 = digest

    def gerencia_by_id(self, gerencia_id: str) -> GerenciaInfo | None:
        alvo = (gerencia_id or "").strip()
        for g in self.gerencias:
            if g.id == alvo:
                return g
        return None

    def setor_by_id(self, setor_id: str) -> SetorInfo | None:
        alvo = (setor_id or "").strip()
        for s in self.setores:
            if s.id == alvo:
                return s
        return None

    def filter_for_gerencia(self, gerencia_id: str) -> "CatalogData":
        """Apps da gerencia, na ordem de ``gerencias[].apps``.

        Id vazio nao filtra: a lista fica a do catalogo (``apps``).
        """
        if not (gerencia_id or "").strip():
            return CatalogData(
                apps=list(self.apps),
                suite=self.suite,
                gerencias=self.gerencias,
                setores=self.setores,
                gerencia_geral=self.gerencia_geral,
                dicas=self.dicas,
                links=self.links,
                feedback=self.feedback,
                telemetria=self.telemetria,
                suite_sha256=self.suite_sha256,
            )
        g = self.gerencia_by_id(gerencia_id)
        if g is None:
            # Sem gerencia no catalogo: se houver lista de gerencias, nao mostra nada;
            # se o catalogo legado nao tiver gerencias, mantem todos os apps.
            if self.gerencias:
                return CatalogData(
                    apps=[],
                    suite=self.suite,
                    gerencias=self.gerencias,
                    setores=self.setores,
                    gerencia_geral=self.gerencia_geral,
                    dicas=self.dicas,
                    links=self.links,
                    feedback=self.feedback,
                    telemetria=self.telemetria,
                    suite_sha256=self.suite_sha256,
                )
            return CatalogData(
                apps=list(self.apps),
                suite=self.suite,
                gerencias=self.gerencias,
                setores=self.setores,
                gerencia_geral=self.gerencia_geral,
                dicas=self.dicas,
                links=self.links,
                feedback=self.feedback,
                telemetria=self.telemetria,
                suite_sha256=self.suite_sha256,
            )
        by_id = {a.id: a for a in self.apps}
        apps: list[AppInfo] = []
        seen: set[str] = set()
        for aid in g.apps:
            if aid in seen or aid not in by_id:
                continue
            seen.add(aid)
            apps.append(by_id[aid])
        return CatalogData(
            apps=apps,
            suite=self.suite,
            gerencias=self.gerencias,
            setores=self.setores,
            gerencia_geral=self.gerencia_geral,
            dicas=self.dicas,
            links=self.links,
            feedback=self.feedback,
            telemetria=self.telemetria,
            suite_sha256=self.suite_sha256,
        )


def tutorial_video_fields(item) -> tuple[str, str, str]:
    """titulo, url e versao de um video do catalogo. Versao ausente vale ``1``."""
    if isinstance(item, (list, tuple)):
        titulo = str(item[0]) if len(item) > 0 else ""
        url = str(item[1]) if len(item) > 1 else ""
        versao = str(item[2]).strip() if len(item) > 2 else ""
        return titulo, url, versao or "1"
    return "", "", "1"


def _tutorial_from_dict(raw: Any) -> tuple[str, str, list[tuple[str, str, str]]]:
    """Le tutorial.markdown_url, markdown_versao e videos[{titulo, url, versao}].

    Catalogo sem o bloco continua vazio. Url vazia nao vira video.
    Versao ausente vale ``1`` e nao e um campo do formulario.
    """
    if not isinstance(raw, dict):
        return "", "1", []
    markdown_url = str(raw.get("markdown_url") or "").strip()
    markdown_versao = str(raw.get("markdown_versao") or "").strip() or "1"
    videos: list[tuple[str, str, str]] = []
    items = raw.get("videos")
    if isinstance(items, list):
        for item in items:
            if not isinstance(item, dict):
                continue
            titulo = str(item.get("titulo") or "").strip()
            url = str(item.get("url") or "").strip()
            versao = str(item.get("versao") or "").strip() or "1"
            if not url:
                continue
            videos.append((titulo, url, versao))
    return markdown_url, markdown_versao, videos


def parse_catalog_dict(data: dict[str, Any] | list[Any]) -> CatalogData:
    """Parseia o JSON do catalogo (dict completo ou lista legado de apps)."""
    if isinstance(data, list):
        apps: list[AppInfo] = []
        for item in data:
            if isinstance(item, dict):
                try:
                    apps.append(AppInfo.from_dict(item))
                except (KeyError, TypeError):
                    continue
        return CatalogData(apps=apps)

    if not isinstance(data, dict):
        return CatalogData()

    suite = SuiteUpdateInfo.from_dict(
        data.get("suite") if isinstance(data.get("suite"), dict) else None
    )

    gerencias: list[GerenciaInfo] = []
    for item in data.get("gerencias", []) if isinstance(data.get("gerencias"), list) else []:
        if isinstance(item, dict):
            try:
                g = GerenciaInfo.from_dict(item)
                if g.id:
                    gerencias.append(g)
            except (KeyError, TypeError, ValueError):
                continue

    setores: list[SetorInfo] = []
    for item in data.get("setores", []) if isinstance(data.get("setores"), list) else []:
        if isinstance(item, dict):
            try:
                s = SetorInfo.from_dict(item)
                if s.id:
                    setores.append(s)
            except (KeyError, TypeError, ValueError):
                continue

    apps = []
    for item in data.get("apps", []) if isinstance(data.get("apps"), list) else []:
        if isinstance(item, dict):
            try:
                apps.append(AppInfo.from_dict(item))
            except (KeyError, TypeError):
                continue

    geral_raw = data.get("gerencia_geral")
    gerencia_geral = (
        geral_raw.strip()
        if isinstance(geral_raw, str) and geral_raw.strip()
        else "Geral"
    )

    dicas_raw = data.get("dicas")
    dicas = DicasInfo.from_dict(dicas_raw if isinstance(dicas_raw, dict) else None)
    links_raw = data.get("links")
    links = LinksInfo.from_dict(links_raw if isinstance(links_raw, dict) else None)
    feedback_raw = data.get("feedback")
    feedback = FeedbackInfo.from_dict(feedback_raw if isinstance(feedback_raw, dict) else None)
    telemetria_raw = data.get("telemetria")
    telemetria = TelemetriaInfo.from_dict(
        telemetria_raw if isinstance(telemetria_raw, dict) else None
    )

    return CatalogData(
        apps=apps,
        suite=suite,
        gerencias=gerencias,
        setores=setores,
        gerencia_geral=gerencia_geral,
        dicas=dicas,
        links=links,
        feedback=feedback,
        telemetria=telemetria,
    )


def parse_tips_payload(data: Any) -> list[Dica]:
    """Le tips.json `{ "dicas": [ { "titulo", "texto" } ] }`.

    Item que nao e objeto e ignorado. Par sem titulo e sem texto tambem.
    Formato errado levanta ValueError — o download trata isso como falha.
    """
    if not isinstance(data, dict):
        raise ValueError("tips.json invalido")
    raw = data.get("dicas")
    if not isinstance(raw, list):
        raise ValueError("tips.json sem lista dicas")
    tips: list[Dica] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        titulo = str(item.get("titulo", "")).strip()
        texto = str(item.get("texto", "")).strip()
        if not titulo and not texto:
            continue
        tips.append(Dica(titulo=titulo, texto=texto))
    return tips


def parse_links_payload(data: Any) -> list[LinkGroup]:
    """Le links.json `{ "grupos": [ { "titulo", "links": [...] } ] }`.

    Grupo sem titulo ou sem item valido sai da lista. Item sem titulo ou
    sem url tambem. Descricao pode ficar vazia. Formato errado levanta
    ValueError — o download trata isso como falha e nao libera o menu.
    """
    if not isinstance(data, dict):
        raise ValueError("links.json invalido")
    raw = data.get("grupos")
    if not isinstance(raw, list):
        raise ValueError("links.json sem lista grupos")
    groups: list[LinkGroup] = []
    for group in raw:
        if not isinstance(group, dict):
            continue
        titulo = str(group.get("titulo", "")).strip()
        if not titulo:
            continue
        items_raw = group.get("links")
        if not isinstance(items_raw, list):
            continue
        items: list[LinkItem] = []
        for item in items_raw:
            if not isinstance(item, dict):
                continue
            item_titulo = str(item.get("titulo", "")).strip()
            url = str(item.get("url", "")).strip()
            descricao = str(item.get("descricao", "")).strip()
            if not item_titulo or not url:
                continue
            items.append(LinkItem(titulo=item_titulo, descricao=descricao, url=url))
        if not items:
            continue
        groups.append(LinkGroup(titulo=titulo, links=items))
    return groups


def tips_payload(pairs: list[tuple[str, str]]) -> dict[str, Any]:
    """Monta o tips.json a partir dos pares da aba Dicas."""
    dicas: list[dict[str, str]] = []
    for titulo, texto in pairs:
        titulo_s = (titulo or "").strip()
        texto_s = (texto or "").strip()
        if not titulo_s and not texto_s:
            continue
        dicas.append({"titulo": titulo_s, "texto": texto_s})
    return {"dicas": dicas}


def setores_visiveis(catalog: CatalogData) -> list[SetorInfo]:
    """Setores (na ordem do JSON) que tem pelo menos 1 app no catalogo filtrado."""
    used = {(a.setor or "").strip() for a in catalog.apps if (a.setor or "").strip()}
    result: list[SetorInfo] = []
    seen: set[str] = set()
    for s in catalog.setores:
        if s.id in used and s.id not in seen:
            result.append(s)
            seen.add(s.id)
    # Setores so referidos por apps, sem entrada em setores[]
    for app in catalog.apps:
        sid = (app.setor or "").strip()
        if sid and sid not in seen:
            result.append(SetorInfo(id=sid, nome=sid, descricao=""))
            seen.add(sid)
    return result


def apps_do_setor(apps: list[AppInfo], setor_id: str) -> list[AppInfo]:
    alvo = (setor_id or "").strip()
    return [a for a in apps if (a.setor or "").strip() == alvo]


def group_apps_by_sub_setor(
    apps: list[AppInfo],
    setor: SetorInfo | None,
) -> list[tuple[SubSetorInfo | None, list[AppInfo]]]:
    """Agrupa apps do setor na ordem dos sub_setores; resto em 'Outros'."""
    by_sub: dict[str, list[AppInfo]] = {}
    sem_sub: list[AppInfo] = []
    for app in apps:
        sid = (app.sub_setor or "").strip()
        if not sid:
            sem_sub.append(app)
            continue
        by_sub.setdefault(sid, []).append(app)

    groups: list[tuple[SubSetorInfo | None, list[AppInfo]]] = []
    known: set[str] = set()
    if setor is not None:
        for sub in setor.sub_setores:
            known.add(sub.id)
            chunk = by_sub.get(sub.id, [])
            if chunk:
                groups.append((sub, chunk))

    for sid, chunk in by_sub.items():
        if sid not in known and chunk:
            groups.append((SubSetorInfo(id=sid, nome=sid, descricao=""), chunk))

    if sem_sub:
        groups.append((None, sem_sub))

    return groups


@dataclass
class InstallState:
    """Estado local de instalacao de um aplicativo."""

    app_id: str
    status: InstallStatus = InstallStatus.NOT_INSTALLED
    local_path: str | None = None
    versao: str | None = None
    progress: float = 0.0
    message: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, app_id: str, data: dict[str, Any]) -> "InstallState":
        return cls(
            app_id=app_id,
            status=InstallStatus(data.get("status", InstallStatus.INSTALLED.value)),
            local_path=data.get("local_path"),
            versao=data.get("versao"),
            extra=data.get("extra", {}),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "local_path": self.local_path,
            "versao": self.versao,
            "extra": self.extra,
        }
