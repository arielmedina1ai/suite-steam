# SuiteApps

Hub de aplicativos internos no estilo "Steam", desenvolvido em Python + [Flet](https://flet.dev).
Casca configuravel: marca, textos, cores e URL do catalogo vem do `settings.json`
e das imagens em `assets/branding/` — o codigo publico nao amarra a nenhuma empresa.
No menu lateral, um seletor de **gerencia** filtra quais apps do catalogo SharePoint
aparecem; sem selecao, o SuiteApps mostra todos.

> Veja **[CONFIGURACAO.md](CONFIGURACAO.md)**.

## Recursos

- Catalogo sincronizado do SharePoint (PnP) a cada execucao, com cache local.
- Botao **Buscar atualizacoes** na sidebar (mesmo sync da abertura).
- Checagem automatica do catalogo todo dia as **10:00** em **America/Sao_Paulo** (Brasilia, o mesmo fuso de Sao Paulo — nao o fuso do Windows nem UTC). So roda se o processo ja estava aberto antes das 10:00 e continua aberto quando o relogio chega nesse horario (janela, barra de tarefas ou bandeja): e o mesmo sync do botao **Buscar atualizacoes**. Abrir as 10:00 ou depois nao dispara essa sincronizacao — a abertura ja baixa o catalogo — e grava o dia em `preferences.json` > `last_auto_catalog_check`. Quem abriu antes das 10:00 nao marca o dia na hora; a sincronizacao ocorre uma vez na passagem das 10:00. No maximo uma vez por dia civil de Sao Paulo. No dia seguinte, so de novo se a suite estiver aberta na passagem das 10:00. Nao baixa o instalador do Suite — isso continua no clique **Baixar Atualizacao**.
- Filtro por **gerencia** na sidebar (persistido em `preferences.json`).
- Home: banner com textos do `settings.sector`; com gerencia selecionada, nome/descricao acima de "Todos os aplicativos".
- Sidebar: Inicio, Favoritos (se houver app ou link marcado), Links (se o arquivo valer), seletor de gerencia, setores.
- Sub-setores com descricoes e divisores na tela de cada setor.
- Favoritos locais (estrela) em `%LOCALAPPDATA%/<app.data_dir>/favorites.json`.
- Atualizacao do proprio SuiteApps: o banner aparece no sync; **Baixar Atualizacao** baixa, substitui o `.exe` e relanca (Windows empacotado). Arquivo com o nome padrao do exe, sem sufixo de versao. `settings.json` ao lado e preservado.
- Barra com percentual (ou indeterminado + texto no WebLogin) em download/update/sync.
- Executar nao abre segunda instancia **do mesmo** app ja em execucao (mesmo fora desta sessao). Outros apps do catalogo podem rodar ao mesmo tempo. Com atualizacao pendente, **Atualizar versao** encerra so aquele processo, instala e reabre.
- **Catalogo** (sidebar): so aparece se o login Windows estiver em `settings.json` > `publish.users`. Abas **Publicar** (apps), **Estrutura** (gerencias/setores), **Links** (links.json) e **Dicas** (tips.json). Envio ao SharePoint via PnP WebLogin.
- Bandeja no Windows (fechar nao encerra; minimizar fica na barra de tarefas) e **iniciar com o Windows** ligado por padrao.
- Branding local em `assets/branding/` (logo, hero, icone da janela e da bandeja).
- Capas/icones em cache por `*_versao`.
- Tutorial por app (opcional no catalogo): selo no card e botao na tela do app so depois de instalar, markdown com topicos `##` e player de `.mp4` local. Em Publicar, o `.md` e cada `.mp4` escolhidos sobem para a Pasta Destino como o arquivo do app. **Baixar / Instalar** tambem grava esses arquivos no cache.

## Estrutura

```
suite-steam/
  settings.example.json      # modelo (copie p/ settings.json)
  catalog.example.json       # modelo do catalogo para publicar no SharePoint
  assets/branding/           # logo, hero e icone da janela (locais)
  CONFIGURACAO.md
  launcher/suite_launcher.c  # janela nativa que abre antes do .exe da Suite
  scripts/
  src/
    main.py
    config.py
    catalog/provider.py
    models.py
    services/
    ui/
```

## Como rodar

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install --trusted-host pypi.org --trusted-host files.pythonhosted.org -r requirements.txt

copy settings.example.json settings.json
# edite: app (name, company, exe_name, data_dir), sector, catalog.remote_url

python src/main.py
```

Para gerar o `.exe`, apos o `pip install` (inclui `pyinstaller` e `flet-cli`):

```powershell
.\scripts\build_exe.ps1
```

Veja a secao **Gerar .exe** abaixo. Para a janela que aparece na hora, antes da Suite, veja **Aviso na hora**.

## Configurando

1. Em `settings.json`, defina `app` (nome, empresa, exe, pasta de dados), textos do `sector`, cores e `catalog.remote_url`.
2. Publique no SharePoint o `catalog.json` (formato em `catalog.example.json`).
3. No catalogo: `suite`, `gerencias`, `setores` (com `sub_setores`) e `apps`.
4. Apps referenciam `setor` / `sub_setor` por **id**; entram nas gerencias via `gerencias[].apps`.
5. Copie `assets/branding/*.example.png` para os nomes de producao.

## Dados locais

Pasta sob `%LOCALAPPDATA%` definida por `app.data_dir` (padrao `SuiteApps`):

```
%LOCALAPPDATA%/SuiteApps/
  apps/                    # arquivos baixados dos programas
  catalog/
    catalog.json           # cache do catalogo
    images/                # capas e icones
    images_manifest.json
    tutorials/             # cache do markdown e dos mp4 do tutorial
  installed.json           # manifesto de instalacao
  favorites.json           # favoritos de aplicativos
  link_favorites.json      # favoritos de links, so neste computador
  preferences.json         # gerencia, iniciar com o Windows, dia da checagem automatica
  telemetria.jsonl         # eventos locais, uma linha JSON por uso
  updates/                 # staging da nova versao do proprio SuiteApps
```

Atualizacao (Windows + `.exe`, apos **Baixar Atualizacao**): baixa o objeto com o **nome da URL do catalogo** para `%LOCALAPPDATA%/<data_dir>/updates/`; o helper substitui o exe em uso pelo nome padrao (sem versao) e apaga `updates/`, `*.new.exe` e `*.bak`. Uma segunda abertura do hub reativa a instancia ja em execucao (mutex), inclusive da bandeja.
Fallback (falha ou ambiente sem pack): `%USERPROFILE%\Downloads\{exe_name}.exe`.

## Gerar .exe (Windows)

Empacota com `flet pack` (PyInstaller). Na raiz do repo, com o venv ativo:

```powershell
.\scripts\build_exe.ps1
```

Artefato: `dist\{app.exe_name}.exe` lido do `settings.json` pelo `.\scripts\build_exe.ps1` (`flet pack --name`). Janela e nome no programa: `app.name`. Default so se o campo estiver vazio: `SuiteApps`.

Fluxo do desenvolvedor:

1. Edite `settings.json` (nome, empresa, exe_name, data_dir, URL do catalogo, textos, cores, versao) **antes** do pack.
2. Garanta branding em `assets/branding/` (logo/hero/icone) — entra no bundle.
3. Rode `.\scripts\build_exe.ps1` — o `settings.json` e **embutido** no `.exe`; metadados do Windows (product/company) saem do settings.
4. Distribua so o `.exe`. O usuario final nao precisa editar nem copiar `settings.json`.
5. No PC destino: PowerShell + modulo PnP ainda sao necessarios (o exe nao embute o SharePoint). Login continua `Connect-PnPOnline -UseWebLogin`.

Equivalente manual (substitua pelos valores do seu `settings.json`):

```powershell
# --name e --product-name saem de settings.json (app.exe_name / app.name)
flet pack src\main.py `
  --name <app.exe_name> `
  --product-name "<app.name>" `
  --company-name "<app.company>" `
  --icon assets\branding\window_icon.ico `
  --add-data "assets;assets" `
  --add-data "scripts;scripts" `
  --add-data "settings.json;." `
  --add-data "settings.example.json;." `
  --add-data "catalog.example.json;." `
  --hidden-import pystray `
  --hidden-import pystray._win32 `
  --hidden-import PIL `
  --hidden-import flet_video `
  --hidden-import tzdata `
  --pyinstaller-build-args=--collect-all=pystray `
  --pyinstaller-build-args=--collect-all=flet_video `
  --pyinstaller-build-args=--collect-all=tzdata `
  --yes
```

## Aviso na hora (Windows)

O `.exe` da Suite pode demorar ate a janela aparecer. O `SuiteLauncher.exe` e um programa nativo pequeno, separado desse `.exe`: abre uma janela na hora com o texto **A Suite esta abrindo** e so depois inicia o `.exe` atual da Suite. A janela do lancador fecha quando a janela da Suite fica visivel. Fechar o lancador no X nao cancela a Suite, que ja foi iniciada.

Nao e o splash do PyInstaller. O `.\scripts\build_exe.ps1` nao muda.

Na raiz do repo, no Windows, com `gcc` do MinGW-w64 ou com `cl` do Visual Studio no PATH:

```powershell
.\scripts\build_launcher.ps1
```

Artefato: `dist\SuiteLauncher.exe`. Deixe esse arquivo na mesma pasta do `.exe` da Suite (o `dist\{app.exe_name}.exe` gerado pelo `.\scripts\build_exe.ps1`) e abra o lancador. Se a pasta tiver mais de um outro `.exe`, passe o caminho. O nome real e o `app.exe_name` do `settings.json`; o exemplo usa o default:

```powershell
.\dist\SuiteLauncher.exe .\dist\SuiteApps.exe
```

O atalho de iniciar com o Windows continua apontando para o `.exe` da Suite. Quem quer a janela na hora abre o `SuiteLauncher.exe`.

Equivalente manual, na raiz do repo (a pasta `dist` precisa existir):

```powershell
gcc -Os -s -mwindows -static -static-libgcc -ffunction-sections -fdata-sections -Wl,--gc-sections -o dist\SuiteLauncher.exe launcher\suite_launcher.c -luser32 -lgdi32 -lkernel32 -lshell32 -lversion
```

Com o Visual Studio, no prompt em que `cl` ja esta no PATH:

```powershell
cl /nologo /O1 /W4 /MT /Fe:dist\SuiteLauncher.exe launcher\suite_launcher.c /link /SUBSYSTEM:WINDOWS /OPT:REF /OPT:ICF user32.lib gdi32.lib kernel32.lib shell32.lib version.lib
```
