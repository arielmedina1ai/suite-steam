"""Arquivo local, usuario, nome remoto, lote e a ordem da aba Telemetria."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import flet as ft

import config
from models import CatalogData, parse_catalog_dict
from services.catalog_publish import PublishFormState, PublishOutcome, StructureFormState
from services.sharepoint_manager import parsear_link_pasta_sharepoint
from services.telemetria import (
    TelemetriaCatalogState,
    build_event,
    consolidate_telemetria,
    consolidated_document,
    filename_usuario,
    leading_valid_blob,
    merge_jsonl_lines,
    note_open_mark,
    publish_telemetria_block,
    read_events,
    record_event,
    remote_filename,
    save_telemetria_pointer,
    send_pending,
    has_unsent_telemetry,
    remote_matches_consolidated,
    telemetry_folder_url,
    telemetry_path,
    telemetry_usuario,
    upload_new_file,
    resumir_telemetria,
    filtrar_telemetria,
    dados_visualizacao,
    load_consolidated_copy,
    read_consolidated_version,
    save_consolidated_copy,
    sync_consolidated,
)
from services.sharepoint_manager import SharePointResult
from ui.catalog_view import bind_catalog_view

UNIQUE = (
    "https://empresa.sharepoint.com/teams/seu-time/_layouts/15/download.aspx"
    "?UniqueId=11111111-1111-1111-1111-111111111111"
)
PASTA = (
    "https://empresa.sharepoint.com/sites/seu-site/Documentos/Forms/AllItems.aspx"
    "?id=%2Fsites%2Fseu-site%2FDocumentos%2Ftelemetria"
)


def _walk(control):
    yield control
    content = getattr(control, "content", None)
    if content is not None and not isinstance(content, str):
        yield from _walk(content)
    controls = getattr(control, "controls", None)
    if isinstance(controls, (list, tuple)):
        for child in controls:
            yield from _walk(child)


def _texts(control) -> list[str]:
    found = []
    for node in _walk(control):
        value = getattr(node, "value", None)
        if isinstance(value, str) and value:
            found.append(value)
        content = getattr(node, "content", None)
        if isinstance(content, str) and content:
            found.append(content)
    return found


class UsuarioTests(unittest.TestCase):
    def test_recorte_tira_dominio_email_e_caminho(self) -> None:
        self.assertEqual(telemetry_usuario(r"EMPRESA\maria"), "maria")
        self.assertEqual(telemetry_usuario("EMPRESA/maria"), "maria")
        self.assertEqual(telemetry_usuario("maria@empresa.com"), "maria")
        self.assertEqual(telemetry_usuario(r"EMPRESA\maria@empresa.com"), "maria")
        self.assertEqual(telemetry_usuario(r"C:\Users\maria"), "maria")
        self.assertNotIn("\\", telemetry_usuario(r"EMPRESA\maria"))
        self.assertNotIn("@", telemetry_usuario("maria@empresa.com"))
        self.assertNotIn(":", telemetry_usuario(r"C:\Users\maria"))

    def test_nome_remoto_nao_leva_a_empresa(self) -> None:
        when = datetime(2026, 11, 30, 13, 5, 20, tzinfo=timezone.utc)
        name = remote_filename(r"EMPRESA\maria", when)
        self.assertEqual(name, "telemetria-maria-20261130T100520.jsonl")
        self.assertNotIn("EMPRESA", name)
        self.assertNotIn("empresa", name)
        self.assertEqual(filename_usuario("maria@empresa.com"), "maria")


class ArquivoLocalTests(unittest.TestCase):
    def test_caminho_e_o_data_dir(self) -> None:
        self.assertEqual(config.TELEMETRIA_FILE, config.USER_DATA_DIR / "telemetria.jsonl")
        self.assertEqual(telemetry_path().name, "telemetria.jsonl")

    def test_linha_interrompida_nao_estraga_as_anteriores(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "telemetria.jsonl"
            primeiro = record_event(
                acao="abriu_suite",
                app="outro",
                versao="1.0.0",
                usuario=r"EMPRESA\maria",
                now=datetime(2026, 11, 30, 10, 0, 0),
                path=path,
            )
            record_event(
                acao="executou",
                app="relatorio",
                versao="1.2.0",
                usuario="maria",
                now=datetime(2026, 11, 30, 10, 1, 0),
                path=path,
            )
            with path.open("ab") as fh:
                fh.write(b'{"usuario":"que')
            self.assertEqual(
                [item["acao"] for item in read_events(path)],
                ["abriu_suite", "executou"],
            )
            record_event(
                acao="baixou",
                app="relatorio",
                versao="1.2.0",
                usuario="maria",
                now=datetime(2026, 11, 30, 10, 2, 0),
                path=path,
            )
            eventos = read_events(path)
            self.assertEqual([item["acao"] for item in eventos], ["abriu_suite", "executou", "baixou"])
            bruto = path.read_bytes()
            self.assertNotIn(b"que", bruto)
            self.assertEqual(primeiro["usuario"], "maria")
            self.assertEqual(primeiro["app"], "suite")
            self.assertEqual(primeiro["quando"], "2026-11-30 10:00:00")
            self.assertNotIn("duracao_s", primeiro)
            for line in bruto.splitlines():
                json.loads(line.decode("utf-8"))

    def test_encerrou_grava_duracao(self) -> None:
        item = build_event(
            acao="encerrou",
            app="relatorio",
            versao="1.2.0",
            duracao_s=12,
            usuario=r"EMPRESA\maria",
            now=datetime(2026, 11, 30, 10, 5, 0),
        )
        self.assertEqual(item["duracao_s"], 12)
        self.assertEqual(
            list(item),
            ["usuario", "quando", "acao", "app", "versao", "duracao_s"],
        )


class LoteTests(unittest.TestCase):
    def _duas(self, path: Path) -> None:
        record_event(
            acao="abriu_suite",
            app="suite",
            versao="1.0.0",
            usuario="maria",
            now=datetime(2026, 11, 30, 10, 0, 0),
            path=path,
        )
        record_event(
            acao="executou",
            app="relatorio",
            versao="1.2.0",
            usuario="maria",
            now=datetime(2026, 11, 30, 10, 1, 0),
            path=path,
        )

    def test_sucesso_apaga_so_o_lote(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "telemetria.jsonl"
            self._duas(path)
            enviados: list[tuple[str, bytes]] = []

            def upload(local: Path, name: str) -> bool:
                enviados.append((name, local.read_bytes()))
                record_event(
                    acao="baixou",
                    app="relatorio",
                    versao="1.2.0",
                    usuario="maria",
                    now=datetime(2026, 11, 30, 10, 2, 0),
                    path=path,
                )
                return True

            status = send_pending(
                PASTA,
                path=path,
                upload=upload,
                usuario=r"EMPRESA\maria",
                now=datetime(2026, 11, 30, 13, 5, 20, tzinfo=timezone.utc),
            )
            self.assertEqual(status, "sent")
            self.assertEqual(enviados[0][0], "telemetria-maria-20261130T100520.jsonl")
            self.assertEqual(
                [json.loads(line)["acao"] for line in enviados[0][1].splitlines()],
                ["abriu_suite", "executou"],
            )
            self.assertEqual([item["acao"] for item in read_events(path)], ["baixou"])

    def test_falha_conserva_as_linhas(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "telemetria.jsonl"
            self._duas(path)
            antes = path.read_bytes()

            def upload(_local: Path, _name: str) -> bool:
                return False

            status = send_pending(PASTA, path=path, upload=upload, usuario="maria")
            self.assertEqual(status, "kept")
            self.assertEqual(path.read_bytes(), antes)

            def quebra(_local: Path, _name: str) -> bool:
                raise OSError("rede")

            status = send_pending(PASTA, path=path, upload=quebra, usuario="maria")
            self.assertEqual(status, "kept")
            self.assertEqual(path.read_bytes(), antes)

    def test_sem_ponteiro_nao_envia(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "telemetria.jsonl"
            self._duas(path)
            antes = path.read_bytes()
            chamadas = []

            def upload(local: Path, name: str) -> bool:
                chamadas.append(name)
                return True

            status = send_pending("", path=path, upload=upload, usuario="maria")
            self.assertEqual(status, "local")
            self.assertEqual(chamadas, [])
            self.assertEqual(path.read_bytes(), antes)

    def test_sem_linha_nao_ha_lote_para_enviar(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "telemetria.jsonl"
            self.assertFalse(has_unsent_telemetry(path))
            path.write_text("nao e json\n", encoding="utf-8")
            self.assertFalse(has_unsent_telemetry(path))
            path.unlink()
            self._duas(path)
            self.assertTrue(has_unsent_telemetry(path))

    def test_conferencia_exige_as_mesmas_linhas(self) -> None:
        eventos = [{"usuario": "maria", "acao": "abriu_suite", "app": "suite", "versao": "1", "quando": "2026-11-03 15:04:05"}]
        self.assertTrue(remote_matches_consolidated(consolidated_document(eventos), eventos))
        self.assertFalse(remote_matches_consolidated("[]", eventos))
        self.assertFalse(remote_matches_consolidated("", eventos))

    def test_abertura_envia_so_o_prefixo_anterior(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "telemetria.jsonl"
            self._duas(path)
            prefixo = note_open_mark(path)
            record_event(
                acao="abriu_suite",
                app="suite",
                versao="1.0.0",
                usuario="maria",
                now=datetime(2026, 11, 30, 11, 0, 0),
                path=path,
            )
            blob, _events = leading_valid_blob(prefixo)
            self.assertIn(b"executou", blob)

            def upload(local: Path, _name: str) -> bool:
                self.assertNotIn(b'"quando":"2026-11-30 11:00:00"', local.read_bytes())
                return True

            status = send_pending(PASTA, path=path, upload=upload, usuario="maria", only_prefix=prefixo)
            self.assertEqual(status, "sent")
            self.assertEqual([item["quando"] for item in read_events(path)], ["2026-11-30 11:00:00"])


class UploadPastaTests(unittest.TestCase):
    def test_unique_id_de_arquivo_nao_e_pasta(self) -> None:
        class Sessao:
            def upload_folder(self, *args, **kwargs):
                raise AssertionError("UniqueId de arquivo nao e upload de pasta")

            def upload_new_in_folder(self, *args, **kwargs):
                raise AssertionError("GetFolderById nao e o upload de pasta")

        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp) / "lote.jsonl"
            local.write_text('{"acao":"abriu_suite"}\n', encoding="utf-8")
            with patch("services.sharepoint_manager.enviar_por_unique_id") as overwrite:
                ok = upload_new_file(
                    Sessao(),
                    local,
                    UNIQUE,
                    "telemetria-maria-20261130T100520.jsonl",
                )
        self.assertFalse(ok)
        overwrite.assert_not_called()

    def test_link_de_pasta_usa_o_upload_que_ja_existe(self) -> None:
        class Sessao:
            def __init__(self) -> None:
                self.calls = []

            def upload_folder(self, arquivo, info, nome_final):
                self.calls.append((dict(info), nome_final))
                return SharePointResult(ok=True, path=arquivo)

            def upload_new_in_folder(self, *args, **kwargs):
                raise AssertionError("GetFolderById nao e o upload de pasta")

        with tempfile.TemporaryDirectory() as tmp:
            local = Path(tmp) / "lote.jsonl"
            local.write_bytes(b"{}\n")
            sessao = Sessao()
            ok = upload_new_file(sessao, local, PASTA, "telemetria-maria-20261130T100520.jsonl")
        self.assertTrue(ok)
        self.assertEqual(sessao.calls[0][1], "telemetria-maria-20261130T100520.jsonl")
        self.assertTrue(str(sessao.calls[0][0]["caminho_sp"]).endswith("telemetria"))

    def test_link_f_mantem_o_nome_da_pasta(self) -> None:
        url = (
            "https://empresa.sharepoint.com/:f:/r/sites/seu-site/"
            "Documentos%20Compartilhados/pasta-telemetria"
        )
        info = parsear_link_pasta_sharepoint(url)
        self.assertEqual(info["caminho_sp"], "Documentos Compartilhados/pasta-telemetria")
        arquivo = (
            "https://empresa.sharepoint.com/:u:/r/sites/seu-site/"
            "Documentos%20Compartilhados/feedback.json"
        )
        pai = parsear_link_pasta_sharepoint(arquivo)
        self.assertEqual(pai["caminho_sp"], "Documentos Compartilhados")


class AbaTests(unittest.TestCase):
    def test_telemetria_fica_depois_de_feedback(self) -> None:
        row = ft.Row()
        host = ft.Container()
        layout = ft.Column()
        holder = ft.Container()

        def noop(*_args, **_kwargs):
            return None

        bind_catalog_view(
            CatalogData(),
            PublishFormState(),
            StructureFormState(),
            "telemetria",
            on_tab=noop,
            on_select_app=noop,
            on_save=noop,
            on_cancel=noop,
            on_pick=noop,
            on_field=noop,
            on_reopen=noop,
            on_structure_select=noop,
            on_structure_field=noop,
            on_structure_toggle_app=noop,
            on_structure_new=noop,
            on_structure_new_subsetor=noop,
            on_structure_delete=noop,
            on_structure_save=noop,
            on_structure_reopen=noop,
            tab_row=row,
            session_host=host,
            publish_layout=ft.Column(),
            estrutura_layout=ft.Row(),
            publish_select=ft.Container(),
            publish_edit=ft.Container(),
            structure_select=ft.Container(),
            structure_edit=ft.Container(),
            telemetria=TelemetriaCatalogState(
                url="https://empresa.sharepoint.com/pasta"
            ),
            telemetria_layout=layout,
            telemetria_body=holder,
        )
        nomes = _texts(row)
        self.assertEqual(
            nomes,
            ["Publicar", "Estrutura", "Links", "Dicas", "Feedback", "Telemetria"],
        )
        self.assertEqual(nomes.index("Telemetria"), nomes.index("Feedback") + 1)
        self.assertIs(host.content, layout)
        tela = "\n".join(_texts(host))
        self.assertIn("Selecionar ou adicionar", tela)
        self.assertIn("Link", tela)
        self.assertIn("Pasta destino", tela)
        self.assertNotIn("O registro esta ativo neste computador.", tela)
        self.assertNotIn("Ninguem preenche formulario.", tela)
        self.assertNotIn("Cole o link do arquivo e a pasta de destino.", tela)
        self.assertIn("Consolidar", tela)
        self.assertIn("Ainda nao ha consolidado.", tela)
        self.assertNotIn("Por acao", tela)
        self.assertNotIn("Visualizacao", tela)
        self.assertNotIn("Uso no tempo", tela)
        self.assertEqual(len(layout.controls), 2)
        self.assertEqual(holder.height, 240)
        self.assertLess(holder.height, 280)
        self.assertIs(holder.expand, False)
        self.assertTrue(layout.controls[1].expand)
        self.assertIsNone(layout.controls[1].height)
        self.assertNotIn("Escreva", tela)
        self.assertNotIn("Escolher arquivo", tela)

    def test_painel_le_o_consolidado(self) -> None:
        eventos = json.loads((ROOT / "telemetria.example.json").read_text(encoding="utf-8"))
        resumo = resumir_telemetria(eventos)
        self.assertEqual(resumo["total"], 6)
        self.assertIn(("Abriu a Suite", 1), resumo["por_acao"])
        self.assertEqual(dict(resumo["por_usuario"]), {"maria": 6})
        self.assertEqual(dict(resumo["por_app"])["relatorio-producao"], 3)
        row = ft.Row()
        host = ft.Container()
        layout = ft.Column()
        holder = ft.Container()

        def noop(*_args, **_kwargs):
            return None

        bind_catalog_view(
            CatalogData(),
            PublishFormState(),
            StructureFormState(),
            "telemetria",
            on_tab=noop,
            on_select_app=noop,
            on_save=noop,
            on_cancel=noop,
            on_pick=noop,
            on_field=noop,
            on_reopen=noop,
            on_structure_select=noop,
            on_structure_field=noop,
            on_structure_toggle_app=noop,
            on_structure_new=noop,
            on_structure_new_subsetor=noop,
            on_structure_delete=noop,
            on_structure_save=noop,
            on_structure_reopen=noop,
            tab_row=row,
            session_host=host,
            publish_layout=ft.Column(),
            estrutura_layout=ft.Row(),
            publish_select=ft.Container(),
            publish_edit=ft.Container(),
            structure_select=ft.Container(),
            structure_edit=ft.Container(),
            telemetria=TelemetriaCatalogState(
                url=UNIQUE,
                dest_folder=PASTA,
                events=eventos,
            ),
            telemetria_layout=layout,
            telemetria_body=holder,
        )
        tela = "\n".join(_texts(host))
        self.assertIn("Link", tela)
        self.assertIn("Pasta destino", tela)
        self.assertIn("Consolidar", tela)
        self.assertIn("Por acao", tela)
        self.assertIn("Por app", tela)
        self.assertIn("Por usuario", tela)
        self.assertIn("Abriu a Suite", tela)
        self.assertIn("Visualizacao", tela)
        self.assertIn("Uso no tempo", tela)
        self.assertIn("Serve para ver tendencia.", tela)
        self.assertNotIn("Serve para comparar volume.", tela)
        self.assertIn("Usuario", tela)
        self.assertIn("Acao", tela)
        self.assertIn("De", tela)
        self.assertIn("Ate", tela)
        self.assertNotIn("Ainda nao ha consolidado.", tela)

    def test_seletor_troca_uma_visualizacao(self) -> None:
        eventos = json.loads((ROOT / "telemetria.example.json").read_text(encoding="utf-8"))

        def montar(visualizacao: str) -> str:
            row = ft.Row()
            host = ft.Container()
            layout = ft.Column()
            holder = ft.Container()

            def noop(*_args, **_kwargs):
                return None

            bind_catalog_view(
                CatalogData(),
                PublishFormState(),
                StructureFormState(),
                "telemetria",
                on_tab=noop,
                on_select_app=noop,
                on_save=noop,
                on_cancel=noop,
                on_pick=noop,
                on_field=noop,
                on_reopen=noop,
                on_structure_select=noop,
                on_structure_field=noop,
                on_structure_toggle_app=noop,
                on_structure_new=noop,
                on_structure_new_subsetor=noop,
                on_structure_delete=noop,
                on_structure_save=noop,
                on_structure_reopen=noop,
                tab_row=row,
                session_host=host,
                publish_layout=ft.Column(),
                estrutura_layout=ft.Row(),
                publish_select=ft.Container(),
                publish_edit=ft.Container(),
                structure_select=ft.Container(),
                structure_edit=ft.Container(),
                telemetria=TelemetriaCatalogState(
                    url=UNIQUE,
                    dest_folder=PASTA,
                    events=eventos,
                    visualizacao=visualizacao,
                ),
                telemetria_layout=layout,
                telemetria_body=holder,
            )
            tela = "\n".join(_texts(host))
            self.assertIn("Link", tela)
            self.assertIn("Pasta destino", tela)
            self.assertIn("Consolidar", tela)
            return tela

        rosca = montar("participacao_das_acoes")
        self.assertIn("Serve para proporcao.", rosca)
        self.assertIn("16,7%", rosca)
        self.assertNotIn("Serve para ver tendencia.", rosca)
        self.assertNotIn("Serve para ver adocao ao longo do tempo.", rosca)
        area = montar("aberturas_da_suite")
        self.assertIn("Serve para ver adocao ao longo do tempo.", area)
        self.assertIn("Pico: 1 em 03/11", area)
        self.assertNotIn("16,7%", area)
        barras = montar("por_aplicativo")
        self.assertIn("Serve para comparar volume.", barras)
        self.assertIn("relatorio-producao", barras)
        self.assertNotIn("Pico:", barras)
        nomes = montar("por_usuario")
        self.assertIn("Serve quando ha muitos nomes.", nomes)
        self.assertNotIn("Serve para comparar volume.", nomes)
        empilhadas = montar("acoes_por_aplicativo")
        self.assertIn("Serve para ver a composicao.", empilhadas)
        self.assertIn("Executou 1", empilhadas)
        padrao = montar("nao-existe")
        self.assertIn("Serve para ver tendencia.", padrao)

    def test_filtro_restringe_grafico_e_totais(self) -> None:
        eventos = [
            {
                "usuario": "maria",
                "quando": "2026-11-03 15:04:05",
                "acao": "abriu_suite",
                "app": "suite",
                "versao": "0.2.0",
            },
            {
                "usuario": "joao",
                "quando": "2026-11-04 09:00:00",
                "acao": "executou",
                "app": "relatorio-producao",
                "versao": "1.2.0",
            },
            {
                "usuario": "maria",
                "quando": "2026-11-04 10:00:00",
                "acao": "encerrou",
                "app": "relatorio-producao",
                "versao": "1.2.0",
                "duracao_s": 30,
            },
        ]
        so_maria = filtrar_telemetria(eventos, usuario="maria")
        self.assertEqual(resumir_telemetria(so_maria)["total"], 2)
        no_dia = filtrar_telemetria(eventos, de="2026-11-04", ate="2026-11-04")
        self.assertEqual([item["usuario"] for item in no_dia], ["joao", "maria"])
        fora = filtrar_telemetria(eventos, de="2026-11-05", ate="2026-11-05")
        self.assertEqual(fora, [])
        uso = dados_visualizacao(so_maria, "uso_no_tempo")
        self.assertEqual(uso["tipo"], "linha")
        self.assertEqual(dict(uso["serie"]), {"2026-11-03": 1, "2026-11-04": 1})
        apps = dados_visualizacao(filtrar_telemetria(eventos, acao="executou"), "por_aplicativo")
        self.assertEqual(apps["serie"], [("relatorio-producao", 1)])
        aberturas = dados_visualizacao(eventos, "aberturas_da_suite")
        self.assertEqual(aberturas["tipo"], "area")
        self.assertEqual(aberturas["serie"], [("2026-11-03", 1), ("2026-11-04", 0)])
        sem_abertura = dados_visualizacao(
            filtrar_telemetria(eventos, acao="executou"),
            "aberturas_da_suite",
        )
        self.assertTrue(sem_abertura["vazio"])
        self.assertIn("abertura", sem_abertura["mensagem"])
        usuarios = dados_visualizacao(eventos, "por_usuario")
        self.assertEqual(usuarios["tipo"], "barras_h")
        self.assertEqual(usuarios["serie"][0], ("maria", 2))
        fatias = dados_visualizacao(eventos, "participacao_das_acoes")
        self.assertEqual(
            [(rotulo, qtd) for _chave, rotulo, qtd in fatias["fatias"]],
            [("Abriu a Suite", 1), ("Executou", 1), ("Encerrou", 1)],
        )
        empilhadas = dados_visualizacao(eventos, "acoes_por_aplicativo")
        self.assertEqual(empilhadas["linhas"][0][0], "relatorio-producao")
        self.assertEqual(sum(empilhadas["linhas"][0][1]), 2)
        com_buraco = filtrar_telemetria(
            eventos
            + [
                {
                    "usuario": "maria",
                    "quando": "2026-11-06 08:00:00",
                    "acao": "abriu_suite",
                    "app": "suite",
                    "versao": "0.2.0",
                }
            ],
            usuario="maria",
        )
        dias = dict(dados_visualizacao(com_buraco, "uso_no_tempo")["serie"])
        self.assertEqual(dias["2026-11-05"], 0)
        self.assertEqual(dias["2026-11-06"], 1)

    def test_leitura_falha_nao_apaga_o_consolidado(self) -> None:
        class Catalogo:
            class Bloco:
                url = UNIQUE
                versao = "4"

            telemetria = Bloco()

        class Falha:
            ok = False
            path = None

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "telemetria.json"
            versao = Path(tmp) / "telemetria.versao"
            corpo = consolidated_document(
                [
                    {
                        "usuario": "maria",
                        "quando": "2026-11-03 15:04:05",
                        "acao": "abriu_suite",
                        "app": "suite",
                        "versao": "0.2.0",
                    }
                ]
            )
            save_consolidated_copy(corpo, "1", path=dest, version_path=versao)
            status = sync_consolidated(
                Catalogo(),
                download=lambda _url, _path: Falha(),
                dest=dest,
                version_path=versao,
            )
            self.assertEqual(status, "failed")
            self.assertEqual(load_consolidated_copy(dest)[0]["usuario"], "maria")
            self.assertEqual(read_consolidated_version(versao), "1")

    def test_catalogo_antigo_sem_ponteiro_continua_valendo(self) -> None:
        catalog = parse_catalog_dict({"apps": [{"id": "a", "nome": "Relatorio"}]})
        self.assertFalse(catalog.telemetria.configured)
        filtrado = catalog.filter_for_gerencia("")
        self.assertFalse(filtrado.telemetria.configured)
        exemplo = parse_catalog_dict(
            json.loads((ROOT / "catalog.example.json").read_text(encoding="utf-8"))
        )
        self.assertIn("UniqueId=", exemplo.telemetria.url)
        self.assertEqual(exemplo.telemetria.versao, "1")
        self.assertIn("AllItems.aspx", exemplo.telemetria.pasta)
        self.assertTrue(exemplo.telemetria.configured)
        self.assertEqual(telemetry_folder_url(exemplo.telemetria), exemplo.telemetria.pasta)
        self.assertNotEqual(telemetry_folder_url(exemplo.telemetria), exemplo.telemetria.url)
        so_arquivo = parse_catalog_dict({"telemetria": {"url": UNIQUE}})
        self.assertFalse(so_arquivo.telemetria.configured)
        self.assertEqual(telemetry_folder_url(so_arquivo.telemetria), "")

    def test_salvar_grava_arquivo_e_pasta_sem_regravar_lote(self) -> None:
        form = TelemetriaCatalogState(url=UNIQUE + "  ", dest_folder=PASTA)
        capturado: dict = {}

        def upload(data: dict) -> PublishOutcome:
            capturado["data"] = data
            return PublishOutcome(
                ok=True,
                message="ok",
                catalog=parse_catalog_dict(data),
                fingerprint="fp",
            )

        with patch("services.sharepoint_manager.enviar_por_unique_id") as overwrite:
            resultado = save_telemetria_pointer(
                form,
                expected_fingerprint="",
                fetch_text=lambda: (
                    json.dumps(
                        {"telemetria": {"url": "antiga", "versao": "2", "pasta": "velha"}}
                    ),
                    "",
                ),
                upload_catalog=upload,
            )
        overwrite.assert_not_called()
        self.assertTrue(resultado.ok)
        bloco = capturado["data"]["telemetria"]
        self.assertEqual(bloco, {"url": UNIQUE, "versao": "3", "pasta": PASTA})
        self.assertEqual(resultado.catalog.telemetria.url, UNIQUE)
        self.assertEqual(telemetry_folder_url(resultado.catalog.telemetria), PASTA)
        vazio = save_telemetria_pointer(
            TelemetriaCatalogState(dest_folder=PASTA),
            expected_fingerprint="",
            fetch_text=lambda: ("{}", ""),
            upload_catalog=lambda data: PublishOutcome(ok=True),
        )
        self.assertFalse(vazio.ok)
        self.assertIn("link", vazio.message.lower())

    def test_bloco_sobe_versao_e_separa_pasta_do_arquivo(self) -> None:
        data = {"telemetria": {"url": "arquivo-antigo", "versao": "4", "pasta": "pasta-antiga"}}
        versao = publish_telemetria_block(data, url=UNIQUE, pasta=PASTA)
        self.assertEqual(versao, "5")
        self.assertEqual(data["telemetria"]["url"], UNIQUE)
        self.assertEqual(data["telemetria"]["pasta"], PASTA)

    def test_exemplo_e_o_consolidado(self) -> None:
        bruto = (ROOT / "telemetria.example.json").read_text(encoding="utf-8")
        self.assertTrue(bruto.endswith("\n"))
        self.assertTrue(bruto.lstrip().startswith("["))
        eventos = json.loads(bruto)
        self.assertIsInstance(eventos, list)
        self.assertEqual(
            [evento["acao"] for evento in eventos],
            ["abriu_suite", "executou", "encerrou", "baixou", "atualizou", "desinstalou"],
        )
        self.assertEqual(eventos[0]["app"], "suite")
        for evento in eventos:
            self.assertEqual(evento["usuario"], "maria")
            self.assertNotIn("\\", evento["usuario"])
            self.assertNotIn("@", evento["usuario"])
            self.assertRegex(evento["quando"], r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
            chaves = ["usuario", "quando", "acao", "app", "versao"]
            if evento["acao"] == "encerrou":
                chaves.append("duracao_s")
                self.assertIsInstance(evento["duracao_s"], int)
            else:
                self.assertNotIn("duracao_s", evento)
            self.assertEqual(list(evento), chaves)
        self.assertEqual(bruto, consolidated_document(eventos))

    def test_consolidar_junta_sem_repetir_e_sobe_versao(self) -> None:
        linha = (
            '{"usuario":"maria","quando":"2026-11-03 15:04:05",'
            '"acao":"abriu_suite","app":"suite","versao":"0.2.0"}\n'
        )
        outra = (
            '{"usuario":"maria","quando":"2026-11-03 15:04:20",'
            '"acao":"executou","app":"relatorio-producao","versao":"1.2.0"}\n'
        )
        enviado: dict = {}
        catalogo = {"telemetria": {"url": UNIQUE, "versao": "2", "pasta": PASTA}}

        def upload_file(body: str) -> tuple[bool, str]:
            enviado["body"] = body
            return True, ""

        def upload_catalog(data: dict):
            enviado["catalogo"] = data
            return True, "", parse_catalog_dict(data)

        def read_remote() -> tuple[str, str]:
            return enviado["body"], ""

        def delete_names(names: list[str]) -> tuple[bool, str]:
            enviado["apagados"] = list(names)
            return True, ""

        resultado = consolidate_telemetria(
            folder_url=PASTA,
            file_url=UNIQUE,
            list_names=lambda: (["b.jsonl", "a.jsonl", "notas.txt"], ""),
            download_name=lambda name: ((linha + outra).encode("utf-8"), "")
            if name == "a.jsonl"
            else (linha.encode("utf-8"), ""),
            upload_file=upload_file,
            fetch_catalog=lambda: (json.dumps(catalogo), ""),
            upload_catalog=upload_catalog,
            read_remote=read_remote,
            delete_names=delete_names,
        )
        self.assertTrue(resultado.ok)
        self.assertEqual(resultado.versao, "3")
        self.assertEqual(resultado.count, 2)
        eventos = json.loads(enviado["body"])
        self.assertEqual([item["acao"] for item in eventos], ["abriu_suite", "executou"])
        self.assertEqual(enviado["catalogo"]["telemetria"]["url"], UNIQUE)
        self.assertEqual(enviado["catalogo"]["telemetria"]["pasta"], PASTA)
        self.assertEqual(enviado["catalogo"]["telemetria"]["versao"], "3")
        self.assertNotIn(".jsonl", enviado["body"])
        self.assertEqual(enviado["apagados"], ["a.jsonl", "b.jsonl"])

    def test_consolidar_mantem_linhas_antigas_e_acrescenta_as_novas(self) -> None:
        antiga = {
            "usuario": "joao",
            "quando": "2026-11-01 09:00:00",
            "acao": "abriu_suite",
            "app": "suite",
            "versao": "0.1.0",
        }
        repetida = {
            "usuario": "maria",
            "quando": "2026-11-03 15:04:05",
            "acao": "abriu_suite",
            "app": "suite",
            "versao": "0.2.0",
        }
        nova = {
            "usuario": "maria",
            "quando": "2026-11-03 15:04:20",
            "acao": "executou",
            "app": "relatorio-producao",
            "versao": "1.2.0",
        }
        remoto = consolidated_document([antiga, repetida])
        linha_repetida = (
            '{"acao":"abriu_suite","app":"suite","quando":"2026-11-03 15:04:05",'
            '"usuario":"maria","versao":"0.2.0"}\n'
        )
        linha_nova = json.dumps(nova, ensure_ascii=False) + "\n"
        enviado: dict = {}
        ordem: list[str] = []
        catalogo = {"telemetria": {"url": UNIQUE, "versao": "2", "pasta": PASTA}}

        def read_existing() -> tuple[str, str]:
            ordem.append("arquivo")
            return remoto, ""

        def download_name(name: str) -> tuple[bytes, str]:
            ordem.append(name)
            if name == "a.jsonl":
                return (linha_repetida + linha_nova).encode("utf-8"), ""
            return linha_repetida.encode("utf-8"), ""

        def upload_file(body: str) -> tuple[bool, str]:
            ordem.append("grava")
            enviado["body"] = body
            return True, ""

        def upload_catalog(data: dict):
            ordem.append("versao")
            enviado["catalogo"] = data
            return True, "", parse_catalog_dict(data)

        def read_remote() -> tuple[str, str]:
            ordem.append("confere")
            return enviado["body"], ""

        def delete_names(names: list[str]) -> tuple[bool, str]:
            ordem.append("apaga")
            enviado["apagados"] = list(names)
            return True, ""

        resultado = consolidate_telemetria(
            folder_url=PASTA,
            file_url=UNIQUE,
            list_names=lambda: (["b.jsonl", "a.jsonl", "notas.txt"], ""),
            download_name=download_name,
            upload_file=upload_file,
            fetch_catalog=lambda: (json.dumps(catalogo), ""),
            upload_catalog=upload_catalog,
            read_remote=read_remote,
            delete_names=delete_names,
            read_existing=read_existing,
        )
        self.assertTrue(resultado.ok)
        self.assertEqual(resultado.versao, "3")
        self.assertEqual(resultado.count, 3)
        eventos = json.loads(enviado["body"])
        self.assertEqual(
            [(item["usuario"], item["acao"]) for item in eventos],
            [
                ("joao", "abriu_suite"),
                ("maria", "abriu_suite"),
                ("maria", "executou"),
            ],
        )
        self.assertEqual(eventos[0], antiga)
        self.assertEqual(eventos[1], repetida)
        self.assertEqual(eventos[2], nova)
        self.assertEqual(enviado["catalogo"]["telemetria"]["url"], UNIQUE)
        self.assertEqual(enviado["catalogo"]["telemetria"]["pasta"], PASTA)
        self.assertEqual(enviado["catalogo"]["telemetria"]["versao"], "3")
        self.assertEqual(enviado["apagados"], ["a.jsonl", "b.jsonl"])
        self.assertEqual(
            ordem,
            ["arquivo", "a.jsonl", "b.jsonl", "grava", "confere", "versao", "apaga"],
        )

    def test_consolidar_nao_grava_se_o_arquivo_remoto_falha(self) -> None:
        def download_name(_name: str) -> tuple[bytes, str]:
            raise AssertionError("nao baixa o lote")

        def upload_file(_body: str) -> tuple[bool, str]:
            raise AssertionError("nao grava")

        def upload_catalog(_data: dict):
            raise AssertionError("nao sobe a versao")

        def read_remote() -> tuple[str, str]:
            raise AssertionError("nao confere")

        def delete_names(_names: list[str]) -> tuple[bool, str]:
            raise AssertionError("nao apaga")

        resultado = consolidate_telemetria(
            folder_url=PASTA,
            file_url=UNIQUE,
            list_names=lambda: (["a.jsonl"], ""),
            download_name=download_name,
            upload_file=upload_file,
            fetch_catalog=lambda: ("{}", ""),
            upload_catalog=upload_catalog,
            read_remote=read_remote,
            delete_names=delete_names,
            read_existing=lambda: ("", "Nao foi possivel baixar telemetria.json."),
        )
        self.assertFalse(resultado.ok)
        self.assertIn("baixar", resultado.message.lower())

    def test_consolidar_nao_substitui_arquivo_invalido(self) -> None:
        def upload_file(_body: str) -> tuple[bool, str]:
            raise AssertionError("nao grava")

        def delete_names(_names: list[str]) -> tuple[bool, str]:
            raise AssertionError("nao apaga")

        resultado = consolidate_telemetria(
            folder_url=PASTA,
            file_url=UNIQUE,
            list_names=lambda: (["a.jsonl"], ""),
            download_name=lambda _name: (
                b'{"usuario":"maria","acao":"abriu_suite","app":"suite","versao":"1","quando":"2026-11-03 15:04:05"}\n',
                "",
            ),
            upload_file=upload_file,
            fetch_catalog=lambda: ("{}", ""),
            upload_catalog=lambda data: (True, "", None),
            read_remote=lambda: ("", ""),
            delete_names=delete_names,
            read_existing=lambda: ("<html>negado</html>", ""),
        )
        self.assertFalse(resultado.ok)
        self.assertIn("invalido", resultado.message.lower())

    def test_consolidar_gravacao_falha_deixa_o_anterior(self) -> None:
        anterior = consolidated_document(
            [
                {
                    "usuario": "joao",
                    "quando": "2026-11-01 09:00:00",
                    "acao": "abriu_suite",
                    "app": "suite",
                    "versao": "0.1.0",
                }
            ]
        )
        gravados: list[str] = []

        def upload_file(body: str) -> tuple[bool, str]:
            gravados.append(body)
            return False, "Nao foi possivel gravar telemetria.json."

        def read_remote() -> tuple[str, str]:
            raise AssertionError("nao confere")

        def delete_names(_names: list[str]) -> tuple[bool, str]:
            raise AssertionError("nao apaga")

        def upload_catalog(_data: dict):
            raise AssertionError("nao sobe a versao")

        resultado = consolidate_telemetria(
            folder_url=PASTA,
            file_url=UNIQUE,
            list_names=lambda: (["a.jsonl"], ""),
            download_name=lambda _name: (
                b'{"usuario":"maria","acao":"executou","app":"suite","versao":"1","quando":"2026-11-03 15:04:20"}\n',
                "",
            ),
            upload_file=upload_file,
            fetch_catalog=lambda: ("{}", ""),
            upload_catalog=upload_catalog,
            read_remote=read_remote,
            delete_names=delete_names,
            read_existing=lambda: (anterior, ""),
        )
        self.assertFalse(resultado.ok)
        self.assertIn("gravar", resultado.message.lower())
        self.assertEqual(len(gravados), 1)
        eventos = json.loads(gravados[0])
        self.assertEqual([item["usuario"] for item in eventos], ["joao", "maria"])

    def test_consolidar_restaura_o_anterior_se_a_conferencia_falha(self) -> None:
        anterior = consolidated_document(
            [
                {
                    "usuario": "joao",
                    "quando": "2026-11-01 09:00:00",
                    "acao": "abriu_suite",
                    "app": "suite",
                    "versao": "0.1.0",
                }
            ]
        )
        gravados: list[str] = []

        def upload_file(body: str) -> tuple[bool, str]:
            gravados.append(body)
            return True, ""

        def delete_names(_names: list[str]) -> tuple[bool, str]:
            raise AssertionError("nao apaga")

        def upload_catalog(_data: dict):
            raise AssertionError("nao sobe a versao")

        resultado = consolidate_telemetria(
            folder_url=PASTA,
            file_url=UNIQUE,
            list_names=lambda: (["a.jsonl"], ""),
            download_name=lambda _name: (
                b'{"usuario":"maria","acao":"executou","app":"suite","versao":"1","quando":"2026-11-03 15:04:20"}\n',
                "",
            ),
            upload_file=upload_file,
            fetch_catalog=lambda: ("{}", ""),
            upload_catalog=upload_catalog,
            read_remote=lambda: ("[]", ""),
            delete_names=delete_names,
            read_existing=lambda: (anterior, ""),
        )
        self.assertFalse(resultado.ok)
        self.assertIn("confere", resultado.message.lower())
        self.assertEqual(len(gravados), 2)
        self.assertEqual([item["usuario"] for item in json.loads(gravados[0])], ["joao", "maria"])
        self.assertEqual(gravados[-1], anterior)

    def test_consolidar_nao_apaga_se_a_gravacao_falha(self) -> None:
        def read_remote() -> tuple[str, str]:
            raise AssertionError("nao confere")

        def delete_names(_names: list[str]) -> tuple[bool, str]:
            raise AssertionError("nao apaga")

        resultado = consolidate_telemetria(
            folder_url=PASTA,
            file_url=UNIQUE,
            list_names=lambda: (["a.jsonl"], ""),
            download_name=lambda _name: (
                b'{"usuario":"maria","acao":"abriu_suite","app":"suite","versao":"1","quando":"2026-11-03 15:04:05"}\n',
                "",
            ),
            upload_file=lambda _body: (False, "Nao foi possivel gravar telemetria.json."),
            fetch_catalog=lambda: ("{}", ""),
            upload_catalog=lambda data: (True, "", None),
            read_remote=read_remote,
            delete_names=delete_names,
        )
        self.assertFalse(resultado.ok)
        self.assertIn("gravar", resultado.message.lower())

    def test_consolidar_nao_apaga_se_a_conferencia_falha(self) -> None:
        def delete_names(_names: list[str]) -> tuple[bool, str]:
            raise AssertionError("nao apaga")

        def upload_catalog(_data: dict):
            raise AssertionError("nao sobe a versao")

        resultado = consolidate_telemetria(
            folder_url=PASTA,
            file_url=UNIQUE,
            list_names=lambda: (["a.jsonl"], ""),
            download_name=lambda _name: (
                b'{"usuario":"maria","acao":"abriu_suite","app":"suite","versao":"1","quando":"2026-11-03 15:04:05"}\n',
                "",
            ),
            upload_file=lambda _body: (True, ""),
            fetch_catalog=lambda: ("{}", ""),
            upload_catalog=upload_catalog,
            read_remote=lambda: ("[]", ""),
            delete_names=delete_names,
        )
        self.assertFalse(resultado.ok)
        self.assertIn("confere", resultado.message.lower())

    def test_consolidar_nao_grava_se_a_pasta_falha(self) -> None:
        def upload_file(_body: str) -> tuple[bool, str]:
            raise AssertionError("nao grava o arquivo")

        def read_remote() -> tuple[str, str]:
            raise AssertionError("nao confere")

        def delete_names(_names: list[str]) -> tuple[bool, str]:
            raise AssertionError("nao apaga")

        resultado = consolidate_telemetria(
            folder_url=PASTA,
            file_url=UNIQUE,
            list_names=lambda: ([], "Nao foi possivel ler a pasta."),
            download_name=lambda _name: (b"", ""),
            upload_file=upload_file,
            fetch_catalog=lambda: ("{}", ""),
            upload_catalog=lambda data: (True, "", None),
            read_remote=read_remote,
            delete_names=delete_names,
        )
        self.assertFalse(resultado.ok)
        self.assertIn("pasta", resultado.message.lower())

    def test_mesma_linha_entra_uma_vez(self) -> None:
        linha = b'{"usuario":"maria","acao":"baixou"}\n'
        eventos = merge_jsonl_lines([linha, linha + b'{"usuario":"maria","acao":"atualizou"}\n'])
        self.assertEqual([item["acao"] for item in eventos], ["baixou", "atualizou"])


if __name__ == "__main__":
    unittest.main()
