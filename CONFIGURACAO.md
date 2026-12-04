# Guia de Configuracao do SuiteApps

Este repositorio e uma **casca publica**: o codigo nao contem informacoes internas.
Textos/cores ficam no `settings.json` local. O **catalogo oficial** (apps, gerencias,
setores, versoes, imagens e links) vive no **SharePoint** e e sincronizado a cada
abertura do programa.

## Modelo

| Publico (versionado) | Local / SharePoint | Para que serve |
| -------------------- | ------------------ | -------------- |
| `settings.example.json` | `settings.json` | Nome/empresa/exe/pasta de dados, textos da home, cores, URL do catalog.json |
| `catalog.example.json` | `catalog.json` no SharePoint | Suite update, gerencias, setores, apps, ponteiros `dicas`, `links`, `feedback` e `telemetria` |
| `tips.example.json` | `tips.json` no SharePoint | Corpo das dicas (`titulo` e `texto`). Nao e o bloco do catalogo |
| `links.example.json` | `links.json` no SharePoint | Corpo dos links (grupos com `titulo`, `descricao` e `url`). Nao e o bloco do catalogo |
| `feedback.example.json` | `feedback.json` no SharePoint | Lista de envios. Nao e o bloco do catalogo |
| `telemetria.example.json` | `telemetria.json` no link do arquivo | Consolidado dos lotes. Nao e o bloco do catalogo nem os .jsonl da pasta |
| `assets/branding/*.example.png` | `logo.png` / `hero.png` / `window_icon.png` | Logo sidebar, banner home, icone janela |
| `scripts/*.ps1` | (fixos) | Download/upload via PnP |

## Passo a passo

1. Copie `settings.example.json` para `settings.json`.
2. Edite textos do setor (home), cores e `catalog.remote_url`.
3. Publique no SharePoint um `catalog.json` no formato do exemplo (com links reais).
4. Publique as imagens no SharePoint e use os links nos campos `imagem` / `icone`.
5. Rode `python src/main.py` — o SuiteApps sincroniza o catalogo (pode abrir WebLogin).

---

## 1. settings.json (local)

```json
{
  "app": {
    "name": "SuiteApps",
    "version": "0.1.0",
    "company": "Nome da Empresa",
    "exe_name": "SuiteApps",
    "data_dir": "SuiteApps"
  },
  "sector": {
    "name": "Nome do setor",
    "tagline": "Frase de efeito",
    "description": "Apresentacao no banner da tela Inicio..."
  },
  "theme": {
    "primary": "#008542",
    "primary_dark": "#00522A",
    "accent": "#FFD000",
    "bg": "#0E1512",
    "surface": "#16211C",
    "text": "#EAF3EE"
  },
  "catalog": {
    "remote_url": "https://empresa.sharepoint.com/teams/.../_layouts/15/download.aspx?UniqueId=..."
  },
  "publish": {
    "users": ["DOMINIO\\maria", "joao"],
    "folder_url": "https://empresa.sharepoint.com/sites/seu-site/Documentos%20Compartilhados/apps"
  }
}
```

- `app.name`: **titulo da janela**, nome na sidebar e `--product-name` no pack. Default se vazio: SuiteApps. Vale o texto do `settings.json` (ex.: `SuiteAPPs`).
- `app.exe_name`: **arquivo** gerado (`dist\{exe_name}.exe`), `flet pack --name`, atalho de inicio e staging de update. Default se vazio: SuiteApps. O `.\scripts\build_exe.ps1` le este campo do `settings.json` e imprime o valor usado.
- `app.company`: metadado do `.exe` no pack (`--company-name`), se preenchido.
- `app.data_dir`: pasta sob `%LOCALAPPDATA%` (padrao `SuiteApps`).
- `app.version`: versao instalada (comparada com `suite.versao` do catalogo).
- `sector.*`: titulo, tagline e descricao do **banner** na tela Inicio (sempre no mesmo lugar).

O unico link sensivel necessario no PC e `catalog.remote_url` (PnP + WebLogin).

`publish.users`: logins Windows (`DOMINIO\usuario` ou `usuario`), comparacao sem
maiusculas. Entrada sem `DOMINIO\` (so o usuario) casa qualquer dominio com o
mesmo nome. Para prender um dominio, grave `DOMINIO\usuario`. Lista vazia ou
ausente: ninguem ve **Catalogo**. Nao use e-mail nem grupo do SharePoint.
`publish.folder_url`: pasta raiz; na aba Publicar o Arquivo
escolhe uma subpasta (ou cria uma) para o upload. Capa/icone usam a raiz, salvo
substituicao no mesmo destino.
O `catalog.json` continua em `catalog.remote_url`. Trocar a lista exige novo `.exe`.

---

## 2. catalog.json no SharePoint

Estrutura completa (veja `catalog.example.json`):

```json
{
  "suite": {
    "versao": "0.2.0",
    "download_url": "https://empresa.sharepoint.com/.../SuiteApps.exe"
  },
  "dicas": {
    "url": "https://empresa.sharepoint.com/teams/seu-time/_layouts/15/download.aspx?UniqueId=...",
    "versao": "1"
  },
  "links": {
    "url": "https://empresa.sharepoint.com/teams/seu-time/_layouts/15/download.aspx?UniqueId=...",
    "versao": "1"
  },
  "feedback": {
    "url": "https://empresa.sharepoint.com/teams/seu-time/_layouts/15/download.aspx?UniqueId=...",
    "versao": "1",
    "introducao": "Pode falar do uso no dia a dia, agradecer, sugerir uma melhoria ou apontar um bug.",
    "confirmacao": "Feedback enviado."
  },
  "telemetria": {
    "url": "https://empresa.sharepoint.com/teams/seu-time/_layouts/15/download.aspx?UniqueId=...",
    "versao": "1",
    "pasta": "https://empresa.sharepoint.com/sites/seu-site/Documentos%20Compartilhados/Forms/AllItems.aspx?id=%2Fsites%2Fseu-site%2FDocumentos%20Compartilhados%2Fpasta-telemetria"
  },
  "gerencia_geral": "Geral",
  "gerencias": [
    {
      "id": "gerencia-1",
      "nome": "Gerencia 1",
      "descricao": "Texto exibido no Inicio (acima de Todos os aplicativos).",
      "apps": ["relatorio-producao", "monitor-ativos"]
    }
  ],
  "setores": [
    {
      "id": "setor-1",
      "nome": "Setor 1",
      "descricao": "Descricao do setor.",
      "sub_setores": [
        { "id": "sub-a", "nome": "Sub-setor A", "descricao": "..." }
      ]
    }
  ],
  "apps": [
    {
      "id": "relatorio-producao",
      "nome": "Relatorio de Producao",
      "descricao": "Descricao do app...",
      "setor": "setor-1",
      "sub_setor": "sub-a",
      "imagem": "https://...",
      "imagem_versao": "1",
      "icone": "https://...",
      "icone_versao": "1",
      "tipo": "xlsm",
      "download_url": "https://...",
      "versao": "1.2.0",
      "tutorial": {
        "markdown_url": "https://.../tutorial.md",
        "markdown_versao": "1",
        "videos": [{ "titulo": "Como instalar", "url": "https://.../instalar.mp4", "versao": "1" }]
      }
    }
  ]
}
```

### SuiteApps (atualizacao)

Se `suite.versao` for diferente de `settings.app.version` e houver `download_url`,
a sidebar mostra **Baixar Atualizacao**. O download **nao** comeca sozinho (nem no
sync da abertura nem em **Buscar atualizacoes**).

Depois do clique, no Windows empacotado, o download usa o **nome do arquivo no
link do catalogo** (ex. `SuiteAPPs.exe` / UniqueId) e grava so em
`%LOCALAPPDATA%/<app.data_dir>/updates/`. Nao procura `*.new.exe` no SharePoint
e nao deixa extras ao lado do `.exe`. Um helper substitui o binario em uso pelo
nome padrao (`app.exe_name` / nome em execucao, **sem** sufixo de versao),
relanca, e apaga `updates/`, `*.new.exe`, `*.bak` e `*.old`. Um `settings.json`
ao lado do executavel, se existir, nao e apagado.

Uma segunda abertura do hub (clique impaciente) nao inicia outro processo: o
mutex nomeado reativa a janela ja aberta, inclusive se estiver na bandeja.

Enquanto baixa, a sidebar (e a home) mostram barra com percentual; no WebLogin a
barra fica indeterminada ate haver progresso mensuravel.

Se o download ou a troca falhar, aparece mensagem curta e o botao **Baixar Atualizacao**
permanece como fallback. O app atual continua usavel.

O botao **Buscar atualizacoes** na sidebar dispara o mesmo sync do SharePoint da
abertura (catalogo, badges de versao e banner do proprio SuiteApps).

### Dicas (opcional)

O bloco `dicas` aponta para o `tips.json` no SharePoint. `dicas.url` e o link
`download.aspx?UniqueId=`, o mesmo tipo de `catalog.remote_url` no
`settings.json`, porque o `tips.json` e baixado como o catalogo. Nao use link
de compartilhamento (`:u:/r/...`). Sem `url` ou sem `versao`, o Suite segue
igual: sem balao e sem aviso. Catalogo antigo, sem o bloco, continua valendo.

O corpo desse arquivo — a lista de pares, nao o ponteiro `dicas` do
`catalog.json` — esta em [`tips.example.json`](tips.example.json), na raiz,
ao lado de `catalog.example.json`. No SharePoint o arquivo continua se
chamando `tips.json`.

A copia local fica em `%LOCALAPPDATA%/<app.data_dir>/catalog/tips.json`, e a
versao ja salva ao lado, em `tips.versao`. Essa versao so muda depois de um
download que deu certo.

Na abertura, em **Buscar atualizacoes** e na checagem das 10:00
(America/Sao_Paulo), depois de ler o `catalog.json`:

- sem `dicas.url` ou sem `dicas.versao`: nao baixa;
- versao remota igual a salva e o arquivo local existe: nao baixa de novo;
- versao diferente, ou ainda sem copia: baixa o `tips.json`.

Se o download falhar, nao ha banner de erro nem balao novo. A copia anterior,
se houver, permanece.

Na tela **Inicio**, um balao solto na base mostra o titulo e o texto. No texto, um `https://` solto ou `[rotulo](https://...)` abre no navegador; sem link, titulo e texto seguem puros.
A lista
e embaralhada sem repetir: uma dica por vez, troca a cada 1 minuto, e ao
acabar embaralha de novo. Uma dica so volta no minuto seguinte. Lista vazia
ou arquivo ausente: sem balao. O ciclo vale enquanto o programa esta aberto.

A aba **Dicas** do Catalogo usa o mesmo acesso de `publish.users`. O bloco
**Selecionar ou adicionar** recebe o `tips.json`: colar o link do SharePoint
ou escolher um arquivo local (o envio vai para a pasta de destino com o nome
original). O bloco **Editar** so abre com esse arquivo: pares **Título da dica**
e **Dica**, quantos quiser, com uma linha entre cada par. Salvar envia o
`tips.json` e grava `dicas.url`, somando 1 em `dicas.versao`. Um link
`download.aspx?UniqueId=` colado entra no catalogo como foi colado, sem virar
`:u:`. Se o envio do `tips.json` falhar, a versao nao muda. Um WebLogin so,
PowerShell sem janela,
como o restante do Catalogo.

### Links (opcional)

O bloco `links` aponta para o `links.json` no SharePoint, no mesmo formato de
`dicas`: `url` com `download.aspx?UniqueId=` e `versao`. Sem `url` ou sem
`versao`, a Suite nao busca o arquivo. Catalogo antigo, sem o bloco, continua
valendo.

O corpo — os grupos, nao o ponteiro `links` do `catalog.json` — esta em
[`links.example.json`](links.example.json), na raiz, ao lado de
`tips.example.json`. No SharePoint o arquivo continua se chamando `links.json`.

```json
{
  "grupos": [
    {
      "titulo": "Portais",
      "links": [
        {
          "titulo": "Ponto",
          "descricao": "Registro de ponto",
          "url": "https://exemplo.com/ponto"
        }
      ]
    }
  ]
}
```

Grupo sem titulo ou sem nenhum item valido e ignorado. Item sem titulo ou sem
`url` e ignorado. A descricao pode ficar vazia.

A copia local fica em `%LOCALAPPDATA%/<app.data_dir>/catalog/links.json`, e a
versao ja salva ao lado, em `links.versao`. Essa versao so muda depois de um
download que deu certo.

Na abertura, em **Buscar atualizacoes** e na checagem das 10:00
(America/Sao_Paulo), depois de ler o `catalog.json`, no mesmo ponto das dicas:

- sem `links.url` ou sem `links.versao`: nao baixa;
- versao remota igual a salva e o arquivo local existe: nao baixa de novo;
- versao diferente, ou ainda sem copia: baixa o `links.json`.

Se o download falhar, vier HTML ou o JSON for invalido, nao ha aviso. A copia
anterior, se houver, permanece, e o item **Links** nao aparece no menu.

Com arquivo valido, o menu mostra **Links** entre **Favoritos** e **Catalogo**.
A pagina lista os grupos na ordem do JSON. Cada item e um botao com o titulo e
a descricao; o clique abre a `url` https no navegador. A estrela, no mesmo
cartao, alterna o favorito e nao abre o link. Arquivo valido sem nenhum
link: a pagina abre com a linha "Nenhum link.". Se a pessoa estiver nessa pagina
e um sync seguinte falhar, o item some e a tela volta para Inicio.

A estrela grava só neste computador, em
`%LOCALAPPDATA%/<app.data_dir>/link_favorites.json`, ao lado de
`favorites.json` e sem misturar com o favorito de aplicativo. Nao altera o
`links.json` nem o SharePoint. A pagina **Links** continua só com os grupos
do arquivo. Os escolhidos aparecem na tela **Favoritos** da sidebar, na secao
**Links**, abaixo da secao **Aplicativos**, na ordem em que foram marcados.
Sem links marcados, essa secao nao aparece. Sem aplicativos favoritos, o item
**Favoritos** continua se houver link marcado e mostra so **Links**. Sem
nenhum dos dois, o item some. Se a pessoa estiver nessa tela e desmarcar o
ultimo, volta para Inicio. A mesma url conta uma vez. Se a url sair do
`links.json` valido, ela deixa de aparecer.

A aba **Links** do Catalogo fica entre **Estrutura** e **Dicas** e usa o mesmo
acesso de `publish.users`. O bloco **Selecionar ou adicionar** recebe o
`links.json`: colar o link do SharePoint ou escolher um arquivo local (o envio
vai para a pasta de destino com o nome original). O bloco **Editar** so abre
com esse arquivo. Cada item tem grupo, titulo, descricao e link. A descricao
pode ficar vazia. Sem titulo ou sem url, o item nao entra no arquivo. Grupo
sem titulo nao entra. A ordem editada e a ordem da pagina. **Subir** e
**Descer** movem o grupo, ou o item dentro do grupo. Item novo entra no fim
do grupo. Grupo novo entra no fim. Trocar o campo de grupo move o item para
esse grupo, no fim dele. Salvar envia o `links.json` e, so se esse envio der
certo, grava `links.url` e soma 1 em `links.versao`. A copia local
(`links.json` e `links.versao`) atualiza nesse mesmo sucesso. Um link
`download.aspx?UniqueId=` colado entra como foi colado. Se o envio falhar, a
versao nao muda. Um WebLogin so, PowerShell sem janela, como o restante do
Catalogo.

### Feedback (opcional)

O bloco `feedback` aponta para o `feedback.json` no SharePoint, no mesmo
formato de `dicas` e `links`: `url` com `download.aspx?UniqueId=` e `versao`.
`introducao` fica nesse bloco, ao lado dos dois, e e o texto guia da tela
do aplicativo. `confirmacao`, ao lado de `introducao`, e o texto da tela
de sucesso. Vazio, a tela usa "Feedback enviado.". Sem `url` ou sem `versao`,
o botao **Feedback** nao aparece. `introducao` vazia nao esconde o botao.
Catalogo antigo, sem o bloco,
continua valendo. Nao ha feedback da Suite.

O corpo — a lista, nao o ponteiro `feedback` do `catalog.json` — esta em
[`feedback.example.json`](feedback.example.json), na raiz, ao lado de
`tips.example.json`. No SharePoint o arquivo continua se chamando
`feedback.json` e e so a lista, que so cresce:

```json
[
  {
    "usuario": "EMPRESA\\maria",
    "quando": "2026-11-03 15:04:05",
    "app_id": "relatorio-producao",
    "texto": "A planilha nao abriu na primeira vez."
  }
]
```

`usuario` e o login Windows no formato NameSamCompatible (`DOMINIO\\usuario`),
o mesmo de `publish.users`. `quando` e data e hora em America/Sao_Paulo.
A tela nao pede login nem data.

Na tela do aplicativo, o botao **Feedback** fica entre **Executar** (ou
**Baixar / Instalar**) e **Tutorial**, com o icone de balao e o mesmo tamanho
dos outros botoes da linha. A tela ocupa o lugar da tela do aplicativo, como
o tutorial. **Voltar** e o mesmo botao do tutorial, no mesmo canto. O titulo
e `Feedback de {nome do app}`, fora do cartao. O texto guia vem de
`feedback.introducao` no catalogo. Se houver texto, ele fica num cartao
com fundo de superficie, borda `#2C4036`, cantos arredondados e espaco
interno. O campo fica abaixo, num segundo cartao do mesmo estilo, com o
titulo **Escreva seu feedback:** e foco. A coluna estica os cartoes na
horizontal, na largura da janela, sem largura fixa. **Enviar** fica no fim do campo
e tem a largura do conteudo, sem esticar na horizontal.
Sem texto guia, esse cartao nao aparece.

**Voltar** antes de enviar sai e descarta o texto. **Enviar** le o
`feedback.json` pelo PnP, como as dicas, acrescenta o item e grava de novo.
No clique, o botao passa a **Enviando...** e fica desabilitado ate o fim.
O texto digitado nao e apagado nem recolocado. `feedback.versao` sobe 1 so
se esse envio deu certo. Um WebLogin so, PowerShell sem janela. Um link
`download.aspx?UniqueId=` colado permanece como foi colado.

Se o envio falhar, o botao volta a **Enviar**, o texto permanece e aparece
uma linha curta de erro. Se der certo, o lugar do formulario vira um cartao
do mesmo estilo (fundo de superficie, borda `#2C4036`, raio 12), com um
icone de confirmacao na cor de destaque, o texto de `feedback.confirmacao`
(ou "Feedback enviado." se estiver vazio) e um botao
**OK**. So **OK** ou **Voltar** nessa hora voltam para o aplicativo. A tela
nao volta sozinha.

A aba **Feedback** do Catalogo fica depois de **Dicas** e usa o mesmo
acesso de `publish.users`. Ao abrir a aba, a Suite compara
`feedback.versao` do catalogo com a copia local
(`catalog/feedback.json` e `catalog/feedback.versao`, ao lado das dicas).
Versao igual: nao baixa e mostra o que ja esta na maquina. Versao diferente:
baixa de novo pelo PnP e mostra a lista nova. A versao local so muda depois
que o arquivo novo foi gravado. Sem `url` ou sem `versao`, nao baixa.
O bloco **Selecionar ou adicionar** e o mesmo
da aba Dicas: colar o link ou escolher um arquivo local para ver a lista.
**Selecionar ou adicionar** e **Introdução** ficam lado a lado e dividem
a largura. **Feedbacks enviados** fica abaixo, na largura toda.
Introdução e o unico campo editavel. Cada envio nao usa o titulo
"Texto": o titulo e `N - usuario - AAAA-MM-DD - App`, na mesma linha,
a esquerda do texto, numa largura fixa para o texto comecar sempre no
mesmo ponto. O dominio do login nao aparece: `EMPRESA\usuario` vira
`usuario`. O arquivo guarda o login completo. O mais recente
aparece primeiro. O mais antigo e o numero 1 e o mais recente e o enesimo.
O numero so existe na tela, nao entra no `feedback.json`. Sem apagar e
sem editar um feedback ja enviado. Se alguma data nao puder ser lida,
a ordem da tela fica a do arquivo. `App` e o nome no catalogo; sem nome,
fica o `app_id`.

**Salvar** grava `introducao` e `confirmacao` no bloco `feedback` do `catalog.json`, junto
com a url como foi colada (um `download.aspx?UniqueId=` nao e reescrito).
`feedback.versao` sobe 1 so se esse envio do catalogo der certo. A lista
no `feedback.json` nao e regravada.

### Telemetria (opcional)

O bloco `telemetria` segue o formato de `dicas`, `links` e `feedback`: `url`
e o link do arquivo (`download.aspx?UniqueId=` colado como esta) e `versao`.
`pasta` e o link da pasta para onde cada lote novo sobe. Sem `pasta`, a Suite
so grava na maquina. O envio nao usa `url` e nao regrava um arquivo compartilhado.

O arquivo local e `%LOCALAPPDATA%/<app.data_dir>/telemetria.jsonl` (uma linha
JSON por evento: `usuario`, `quando`, `acao`, `app`, `versao`; `duracao_s` so
em `encerrou`). `usuario` e so a parte depois da barra. `quando` usa o mesmo
formato do feedback, em America/Sao_Paulo.

`pasta` e o link da pasta (AllItems, caminho direto ou link `:f:` da pasta).
O envio usa o mesmo upload de pasta de Dicas, Links e Feedback. Um
`download.aspx?UniqueId=` nao e pasta: esse formato so regrava o arquivo
do link. Cada lote continua um arquivo novo
`telemetria-<usuario>-<YYYYMMDDTHHMMSS>.jsonl` dentro da pasta indicada.
Os .jsonl da pasta nao sao regravados.

**Consolidar**, na aba, baixa todos os `.jsonl` dessa pasta, junta as linhas
sem repetir a mesma linha e grava um unico `telemetria.json` no link do
arquivo, no mesmo envio do `feedback.json`. So depois de gravar e de reler o
arquivo remoto com as mesmas linhas, apaga esses `.jsonl` da pasta. Se a
gravacao ou a conferencia falhar, os lotes ficam. `telemetria.versao` sobe 1 so
se esse arquivo foi gravado. O exemplo desse consolidado esta em
[`telemetria.example.json`](telemetria.example.json), na raiz, ao lado de
`feedback.example.json`. A metade de baixo da aba le esse consolidado e mostra
totais por acao, por app e por usuario, e um grafico por vez. O seletor troca
entre uso no tempo (linha), por aplicativo (barras), por usuario (barras
horizontais), acoes por aplicativo (barras empilhadas), participacao das acoes
(rosca) e aberturas da Suite (area). Os filtros de usuario, app, acao e
periodo (`quando`) valem para o grafico escolhido. Sem o arquivo, diz que
ainda nao ha consolidado. Falha de pasta ou de link nao interrompe a Suite.

A Suite grava `abriu_suite` (app `suite`), `executou`, `encerrou`, `baixou`,
`atualizou` e `desinstalou`. **Sair** nao envia: o `telemetria.jsonl` fica na
maquina. Na abertura seguinte, se ainda houver linha de antes, sobe um arquivo
novo `telemetria-<usuario>-<YYYYMMDDTHHMMSS>.jsonl` para `pasta`. Logo depois
da atualizacao automatica das 10:00, se houver linha local nao enviada, sobe
o lote do mesmo jeito. Sucesso apaga so essas linhas. Falha, ou nenhuma linha,
nao mexe no arquivo. O envio usa a sessao PnP WebLogin.

A aba **Telemetria** fica logo depois de **Feedback**, com o mesmo acesso de
`publish.users`. Os campos sao **Link** e **Pasta destino**. Nao ha formulario
para a pessoa preencher. A aba mostra que o registro esta ativo. **Salvar**
grava o link do arquivo no `catalog.json` como foi colado, grava a pasta e
sobe `versao` em 1 so se esse envio do catalogo der certo.

### Gerencias

Cada gerencia lista os `id`s dos apps que ela exibe. O mesmo app pode entrar em
varias gerencias.

Na sidebar, o seletor **GERENCIA** fica acima de **SETORES** (dropdown;
nomes longos usam reticencias e tooltip com o texto completo):
- **Geral** (nada selecionado / `gerencia_geral`): nao filtra — mostra todos os apps.
  O rotulo default e `Geral`; personalize com o campo raiz `gerencia_geral` no `catalog.json`.
- Gerencia escolhida: so os apps listados em `gerencias[].apps`.

A escolha fica em `%LOCALAPPDATA%/<app.data_dir>/preferences.json` e e
restaurada na proxima abertura.

Com gerencia selecionada, o **Inicio** mostra nome + descricao da gerencia
**acima** do topico "Todos os aplicativos" (o banner continua com `settings.sector`).

### Setores e sub-setores

- `setores[]`: id, nome, descricao e lista de `sub_setores`.
- Cada app aponta `setor` e `sub_setor` por **id**.
- Sidebar lista setores (com pelo menos 1 app visivel) na ordem do JSON.
- Dentro do setor, apps sao agrupados por sub-setor (com divisor e descricao).

### Campos do app

- `download_url`: link do arquivo (PnP).
- `setor` / `sub_setor`: ids no bloco `setores`.
- `imagem` / `imagem_versao`: capa (detalhe).
- `icone` / `icone_versao`: icone nos cards.
- `versao`: bump ao publicar arquivo novo do app.
- `upload_url` (opcional): habilita envio ao SharePoint.
- `tipo`: `exe`, `xlsx` ou `xlsm`.
- `tutorial` (opcional): some se o bloco nao existir.
  - `markdown_url` / `markdown_versao`: link do passo a passo `.md`. A versao fica no `catalog.json` e nao aparece no formulario. Sobe um numero quando um arquivo `.md` novo e enviado. Colar o link, sem arquivo novo, nao muda a versao.
  - `videos[]`: `{ "titulo", "url", "versao" }` de um `.mp4` (H.264 + AAC). Url vazia nao conta. `versao` sobe so quando aquele video recebe um arquivo novo.
  - Sem `markdown_url` e sem video com url, o card nao ganha selo e a tela do app nao tem botao.

O selo **Tutorial** no card e o botao **Tutorial** na tela do app aparecem so depois que o app esta instalado (o mesmo estado de **Executar** e **Desinstalar**). Sem conteudo de tutorial, nao ha selo nem botao.

**Baixar / Instalar** baixa o arquivo do app e, na mesma acao, o markdown e cada `.mp4` do tutorial (o mesmo PnP). O SharePoint usa o nome do link do catalogo (por exemplo `Meu Tutorial.md`). O hash fica so no arquivo local em `catalog/tutorials/`. Se um arquivo do tutorial falhar, a mensagem diz que ele nao foi salvo. Abrir **Tutorial** usa esse cache e nao baixa de novo enquanto o arquivo da versao atual (`markdown_versao` / `versao`) existir. So baixa outra vez se a versao no `catalog.json` mudou ou se o arquivo local sumiu.

A pagina empilha um bloco por video, cada um numa caixa propria (superficie,
borda, cantos arredondados e espaco entre elas). O titulo fica em texto,
centralizado, acima do quadro 16:9. Play, pause e os demais controles sao os
do proprio player, dentro do quadro. Outra extensao mostra um aviso curto e
nao entra no player. O markdown fica numa caixa separada, embaixo dos videos:
o texto antes do primeiro `##` fica visivel;
cada `##` abre e fecha. Imagem `https://` publica aparece. Imagem no SharePoint nao.
Video escrito no markdown continua link.

Na aba **Publicar**, em **Editar**, o markdown e cada video seguem Arquivo, capa
e icone. **Pasta Destino** e a pasta do envio: se nao existir, e criada com o
nome exatamente como digitado. **Escolher arquivo** envia o arquivo local com o
nome original (markdown `.md`; video `.mp4`, senao o aviso curto "Somente .mp4.").
Um link colado, sem arquivo novo, entra no `catalog.json` e nao e enviado. Se
houver arquivo novo e link antigo, o arquivo escolhido vale e vai para a Pasta
Destino. O campo mostra a URL do catalogo por inteiro; o arquivo recem escolhido
aparece a parte, como arquivo local a enviar. O que mudou fica destacado ate o
save. Markdown, videos e o restante da publicacao usam o mesmo WebLogin oculto.
`markdown_versao` e `versao` de cada video nao sao campos do formulario.

### Imagens e cache

Capas/icones em `%LOCALAPPDATA%/<app.data_dir>/catalog/images/`, com
`images_manifest.json`. So rebaixam se URL ou `*_versao` mudarem.

### Favoritos

Estrela nos cards e no detalhe. Persistidos em
`%LOCALAPPDATA%/<app.data_dir>/favorites.json`. Os links marcados na pagina
**Links** entram na mesma tela, secao **Links**, a partir de
`link_favorites.json`. Se houver ao menos 1 aplicativo favorito visivel no
filtro atual, ou 1 link marcado que ainda esteja no `links.json`, o item
**Favoritos** aparece na sidebar (apos Inicio).

Nessa tela, a frase sob o titulo conta aplicativos e links favoritados, sem
escrever zero. Um clique curto no cartao abre o app ou o link; o espaco vazio
da linha nao abre nada. A estrela alterna o favorito e nao abre nem arrasta.
Passar o mouse na area do titulo e da descricao destaca essa superficie, como
nos cartoes do Inicio. A estrela continua com o destaque dela. O detector do
segurar e do tamanho do cartao e fica atras dessa area, para nao engolir o
mouse nem cobrir o fim vazio da linha.
Segurar o cartao por mais de 0,5 segundo levanta esse
item (sombra, leve aumento) e a secao abre um vao vazio, do tamanho do cartao,
com a borda na cor de destaque. O vao acompanha o ponteiro e os outros cartoes
da mesma secao se afastam. Trocar de lugar nao interrompe o arraste: o mesmo
gesto segue o ponteiro ate soltar. O vao, o tamanho da secao e o cartao
flutuante ja estao montados quando a tela abre, entao o primeiro arraste
e tao fluido quanto os seguintes. Ao soltar, o item entra nesse vao, a ordem
grava na hora em `favorites.json` ou `link_favorites.json` e o cartao volta ao
normal. O gesto continua montado no cartao, entao soltar nao deixa o cartao
no ar. Soltar fora usa o vao mais proximo da propria secao. Um link nao entra
no meio dos aplicativos. Favorito novo entra no fim. Tirar a estrela nao muda
a ordem dos outros. Com menos de dois itens na secao, segurar nao reordena.

A cada abertura, o SuiteApps:
1. Baixa o `catalog.json` via PnP/WebLogin.
2. Aplica o filtro de gerencia salvo em `preferences.json` (se houver).
3. Sincroniza capas/icones em lote quando necessario.
4. Em falha, usa o ultimo cache.

Todo dia as **10:00** em **America/Sao_Paulo** (Brasilia, o mesmo fuso de
Sao Paulo — nao o relogio do Windows e nao UTC), o mesmo sync do botao
**Buscar atualizacoes** roda somente se o processo ja estava aberto antes
das 10:00 e continua aberto quando o relogio chega nesse horario, ou passa
dele (janela, barra de tarefas ou bandeja). Abrir a suite as 10:00:00 ou
depois nao dispara essa sincronizacao: a abertura ja baixa o `catalog.json`,
e o dia de hoje fica gravado em `preferences.json`
(`last_auto_catalog_check`, calendario de Sao Paulo). Quem abriu antes das
10:00 nao marca o dia na hora; a sincronizacao ocorre uma vez na passagem
das 10:00 e so entao grava o dia. No maximo uma vez por dia civil. No dia
seguinte, so roda de novo se a suite estiver aberta na passagem das 10:00.
Com a janela na tela, a sidebar mostra por
um instante `100% Catalogo sincronizado.` debaixo do botao e depois apaga. A
frase nao fica em Publicar nem em Estrutura. Na barra de tarefas ou na
bandeja a checagem roda sem essa linha. Se falhar, a mensagem e curta e o
catalogo atual permanece. O PowerShell do SharePoint continua sem console
(`CREATE_NO_WINDOW` / janela oculta). **Baixar Atualizacao** segue sendo o
unico jeito de baixar o instalador do Suite.

O fuso sai do banco IANA com o nome `America/Sao_Paulo` (`zoneinfo`). No
Linux o arquivo do sistema basta. No Windows o sistema nao traz esse banco:
o pacote `tzdata` (requirements e o `.exe`, via `--collect-all=tzdata`)
entrega a mesma zona. So se os dois faltarem o relogio cai para BRT fixo
(UTC-3), sem horario de verao.

---

## 2.1 Branding local (nao vai no SharePoint)

```text
copy assets\branding\logo.example.png assets\branding\logo.png
copy assets\branding\hero.example.png assets\branding\hero.png
copy assets\branding\window_icon.example.png assets\branding\window_icon.png
```

| Arquivo (producao) | Exemplo | Onde aparece | Resolucao |
|--------------------|---------|--------------|-----------|
| `logo.png` | `logo.example.png` | Emblema da **sidebar** | **512 x 512** px (1:1) |
| `hero.png` | `hero.example.png` | Banner da **tela inicial** | **480 x 246** px (ideal; proporcao 2220:1140) |
| `window_icon.png` | `window_icon.example.png` | Icone da janela (gera `.ico`) | **256 x 256** px |

**Nota Windows:** o SuiteApps converte `window_icon.png` → `window_icon.ico` ao abrir.
O mesmo icone e usado na bandeja. Fechar (X) envia o app para a area de
notificacao (Abrir / Sair). Minimizar deixa a janela na barra de tarefas. **Iniciar com o Windows** vem ligado por padrao
(atalho na pasta Startup); da para desligar no interruptor da sidebar
(`preferences.json` > `start_with_windows`).

---

## 3. Acoes na tela do aplicativo

- **Favoritar** (estrela)
- **Baixar / Instalar** ou **Executar** (nao abre segunda instancia **do mesmo** app
  se ele ja estiver em execucao, inclusive iniciado antes do hub / pelo Startup;
  outros apps do catalogo podem ficar abertos ao mesmo tempo)
- **Tutorial** (contornado, so com o app instalado e se houver markdown ou video)
- **Atualizar versao** (quando `versao` do catalogo difere da instalada; se **esse**
  processo estiver aberto, o hub encerra, instala e reabre)
- **Catalogo** (so se o login Windows estiver em `publish.users`): abas Publicar (criar/editar apps), Estrutura (gerencias, setores, sub-setores), Links (links.json), Dicas (tips.json), Feedback (ponteiro e leitura do feedback.json) e Telemetria (registro ativo, link do arquivo e pasta do SharePoint); envio para `publish.folder_url`
- Barra de progresso com percentual durante download/update (indeterminado no WebLogin)
- `upload_url` e a pasta de destino na aba Publicar do Catalogo
- **Desinstalar**

Arquivos dos apps: `%LOCALAPPDATA%/<app.data_dir>/apps/<id>/`

---

## 4. Distribuicao como .exe

O **desenvolvedor** edita `settings.json` e gera o pack. O arquivo e embutido no
`.exe`; o usuario final nao precisa editar nem colocar `settings.json` ao lado.

```powershell
# 1. edite settings.json (app.name, company, exe_name, data_dir, ...) e assets/branding/
.\scripts\build_exe.ps1
# 2. distribua dist\{exe_name}.exe
```

No pack, o bootloader recebe um PNG gerado desse `settings.json`. O texto e
`app.name` seguido de " esta abrindo." Fundo e texto usam `theme.bg` e
`theme.text` (as mesmas cores do app). A imagem entra na frente so na abertura;
outra janela pode cobri-la se o usuario clicar nela. O splash fecha quando a
janela do Flet fica pronta, nao antes. O PNG de entrada fica em
`assets\branding\boot_splash.png`, fora de `build\` e `dist\`: o `flet pack --yes`
apaga essas pastas antes de o PyInstaller abrir a imagem.

| Item | Onde fica |
|------|-----------|
| `{exe_name}.exe` | `dist\` (nome = `app.exe_name`) |
| `settings.json` do build | **Dentro** do bundle (congelado no pack) |
| Assets / scripts PnP | Dentro do bundle |
| Apps, favoritos, cache, telemetria.jsonl | `%LOCALAPPDATA%/<app.data_dir>/` |
| `build_date.txt` | Dentro do bundle; entra no rotulo do `.exe` |

O pack grava `build_date.txt` com a data local e embute esse arquivo no `.exe`.
No pacote, o rotulo da janela mostra `v{versao} - dd/mm/yyyy`. A data muda de
proposito entre packs do mesmo commit; ela nao sai do rotulo.

Override opcional: se existir `settings.json` **ao lado** do `.exe`, ele tem prioridade
sobre o embutido (util para suporte; nao e o fluxo normal).

**Pre-requisitos no PC destino:** PowerShell e modulo SharePointPnPPowerShellOnline (WebLogin). O `.exe` nao substitui essa dependencia e nao embute o PnP.

---

## 5. O que NAO versionar

- `settings.json` (local — nao sobe no Git, mas entra no .exe no momento do build)
- Links/tokens internos no codigo
- Catalogo real ou dados sensiveis no GitHub
- `dist/` / `build/` (artefatos do `flet pack`)
- `assets/branding/boot_splash.png` (PNG gerado para o splash; fora de `build/` e `dist/`)
