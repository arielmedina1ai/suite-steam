# ============================================================
# SCRIPT: Uma sessao PnP (1 Connect-PnPOnline -UseWebLogin)
# Placeholders: {{SITE_URL}} {{CONTROL_DIR}}
#
# Protocolo (arquivos em CONTROL_DIR):
#   ready.txt  — sessao autenticada
#   cmd.json   — comando { op, site_url?, ... }
#   ack.json   — resposta { ok, error?, path? }
#   quit       — encerra
# ============================================================

$env:PNPLEGACYMESSAGE = 'false'
$ErrorActionPreference = "Continue"

if (-not (Get-Module -ListAvailable -Name SharePointPnPPowerShellOnline)) {
    Write-Host "Instalando modulo SharePointPnPPowerShellOnline..." -ForegroundColor Yellow
    Install-PackageProvider -Name NuGet -MinimumVersion 2.8.5.201 -Force -Scope CurrentUser | Out-Null
    Install-Module SharePointPnPPowerShellOnline -Scope CurrentUser -Force -AllowClobber
}

Import-Module SharePointPnPPowerShellOnline -Force -WarningAction SilentlyContinue

if (-not (Get-Command Connect-PnPOnline -ErrorAction SilentlyContinue)) {
    Write-Host "FALHA: Modulo nao carregado." -ForegroundColor Red
    exit 1
}

$siteUrl    = "{{SITE_URL}}"
$controlDir = "{{CONTROL_DIR}}"

if (-not (Test-Path -Path $controlDir)) {
    New-Item -ItemType Directory -Path $controlDir -Force | Out-Null
}

function ConvertTo-GuidSafe([string]$raw) {
    $t = $raw.Trim().Trim("{}")
    try { return [Guid]::Parse($t) } catch { }
    $hex = ($t -replace "[^0-9a-fA-F]", "")
    if ($hex.Length -eq 32) {
        $withDashes = "{0}-{1}-{2}-{3}-{4}" -f `
            $hex.Substring(0,8), $hex.Substring(8,4), $hex.Substring(12,4), `
            $hex.Substring(16,4), $hex.Substring(20,12)
        return [Guid]::Parse($withDashes)
    }
    throw "UniqueId invalido: $raw"
}

function Resolve-CaminhoSp([string]$caminhoSP, [string]$nomeArquivo) {
    $partes = $caminhoSP -split "/"
    $totalPartes = $partes.Length
    if ($totalPartes -lt 2) {
        if ($nomeArquivo) { return "$caminhoSP/$nomeArquivo" }
        return $caminhoSP
    }
    $partasPasta = $partes[0..($totalPartes - 2)]
    $caminhoAtual = $partasPasta[0]
    if ($partasPasta.Length -gt 1) {
        foreach ($parte in $partasPasta[1..($partasPasta.Length - 1)]) {
            $encontrado = $null
            $alvo = (($parte -replace '[^a-zA-Z0-9\s\-_]', '')).Trim()
            if ($alvo) {
                $encontrado = Get-PnPFolderItem -FolderSiteRelativeUrl $caminhoAtual |
                              Where-Object {
                                  $nome = (([string]$_.Name -replace '[^a-zA-Z0-9\s\-_]', '')).Trim()
                                  $nome -and [string]::Equals($nome, $alvo, [System.StringComparison]::OrdinalIgnoreCase)
                              } |
                              Select-Object -First 1
            }
            if ($encontrado) {
                $caminhoAtual = "$caminhoAtual/$($encontrado.Name)"
            } else {
                $caminhoAtual = "$caminhoAtual/$parte"
            }
        }
    }
    if ($nomeArquivo) { return "$caminhoAtual/$nomeArquivo" }
    return $caminhoAtual
}

function Resolve-PastaSp([string]$caminhoSP) {
    $partes = @($caminhoSP -split "/" | Where-Object { $_ })
    if ($partes.Count -eq 0) { return $caminhoSP }
    $caminhoAtual = $partes[0]
    if ($partes.Count -gt 1) {
        foreach ($parte in $partes[1..($partes.Length - 1)]) {
            $encontrado = $null
            $alvo = (($parte -replace '[^a-zA-Z0-9\s\-_]', '')).Trim()
            if ($alvo) {
                $encontrado = Get-PnPFolderItem -FolderSiteRelativeUrl $caminhoAtual |
                              Where-Object {
                                  $nome = (([string]$_.Name -replace '[^a-zA-Z0-9\s\-_]', '')).Trim()
                                  $nome -and [string]::Equals($nome, $alvo, [System.StringComparison]::OrdinalIgnoreCase)
                              } |
                              Select-Object -First 1
            }
            if ($encontrado) {
                $caminhoAtual = "$caminhoAtual/$($encontrado.Name)"
            } else {
                $caminhoAtual = "$caminhoAtual/$parte"
            }
        }
    }
    return $caminhoAtual
}

function Get-FileByUniqueId([Guid]$uniqueGuid) {
    $serverRelativeUrl = $null
    $nomeRemoto = $null
    $detalhe = $null
    try {
        $ctx = Get-PnPContext
        $file = $ctx.Web.GetFileById($uniqueGuid)
        $ctx.Load($file)
        $ctx.ExecuteQuery()
        $serverRelativeUrl = [string]$file.ServerRelativeUrl
        $nomeRemoto = [string]$file.Name
    } catch {
        $detalhe = [string]$_.Exception.Message
    }
    if (-not $serverRelativeUrl) {
        try {
            $url = "_api/web/GetFileById('{0}')?`$select=Name,ServerRelativeUrl,Exists" -f $uniqueGuid
            $meta = Invoke-PnPSPRestMethod -Url $url
            if ($meta.ServerRelativeUrl) {
                $serverRelativeUrl = [string]$meta.ServerRelativeUrl
                $nomeRemoto = [string]$meta.Name
            } elseif ($meta.d -and $meta.d.ServerRelativeUrl) {
                $serverRelativeUrl = [string]$meta.d.ServerRelativeUrl
                $nomeRemoto = [string]$meta.d.Name
            }
        } catch {
            $rest = [string]$_.Exception.Message
            if ($rest) {
                if ($detalhe) { $detalhe = "$detalhe $rest" } else { $detalhe = $rest }
            }
        }
    }
    return @{ Url = $serverRelativeUrl; Name = $nomeRemoto; Error = $detalhe }
}

function Format-UniqueIdMiss([string]$frase, $meta) {
    $extra = ""
    if ($meta -and $meta.Error) { $extra = [string]$meta.Error }
    if ($extra) { return ($frase + ". " + $extra) }
    return $frase
}

function Get-FileUniqueId($file) {
    $uniqueId = $null
    if (-not $file) { return $null }
    try {
        $prop = $file.UniqueId
        if ($prop) { $uniqueId = [string]$prop }
    } catch {
        $uniqueId = $null
    }
    if (-not $uniqueId) {
        try {
            $ctx = Get-PnPContext
            $ctx.Load($file.ListItemAllFields)
            $ctx.ExecuteQuery()
            $campo = $file.ListItemAllFields["UniqueId"]
            if ($campo) { $uniqueId = [string]$campo }
        } catch {
            $uniqueId = $null
        }
    }
    return $uniqueId
}

function Save-OpenBinaryDirect([string]$serverRelativeUrl, [string]$destino) {
    $ctx = Get-PnPContext
    $bin = [Microsoft.SharePoint.Client.File]::OpenBinaryDirect($ctx, $serverRelativeUrl)
    $fs = [System.IO.File]::Create($destino)
    $bin.Stream.CopyTo($fs)
    $fs.Close()
    $bin.Dispose()
}

function Ensure-Site([string]$url) {
    if (-not $url) { return }
    if ($script:currentSite -eq $url) { return }
    Write-Host "Conectando ao SharePoint..." -ForegroundColor Cyan
    Connect-PnPOnline -Url $url -UseWebLogin -WarningAction SilentlyContinue
    $script:currentSite = $url
}

function Write-Ack($obj) {
    $ack = Join-Path $controlDir "ack.json"
    $tmp = Join-Path $controlDir "ack.json.tmp"
    ($obj | ConvertTo-Json -Compress -Depth 6) | Set-Content -Path $tmp -Encoding UTF8
    Move-Item -Path $tmp -Destination $ack -Force
}

function Invoke-DownloadPath($cmd) {
    $pastaDestino = [string]$cmd.pasta_destino
    $nomeArquivo  = [string]$cmd.nome_arquivo
    $caminhoSP    = [string]$cmd.caminho_sp
    if (-not (Test-Path -Path $pastaDestino)) {
        New-Item -ItemType Directory -Path $pastaDestino -Force | Out-Null
    }
    $caminhoFinal = Resolve-CaminhoSp $caminhoSP $nomeArquivo
    Get-PnPFile -Url $caminhoFinal -Path $pastaDestino -Filename $nomeArquivo -AsFile -Force -ErrorAction Stop
    $caminhoCompleto = Join-Path $pastaDestino $nomeArquivo
    if (-not (Test-Path $caminhoCompleto)) { throw "arquivo nao encontrado apos download" }
    return $caminhoCompleto
}

function Invoke-DownloadId($cmd) {
    $pastaDestino = [string]$cmd.pasta_destino
    $nomeArquivo  = [string]$cmd.nome_arquivo
    if (-not (Test-Path -Path $pastaDestino)) {
        New-Item -ItemType Directory -Path $pastaDestino -Force | Out-Null
    }
    $uniqueGuid = ConvertTo-GuidSafe ([string]$cmd.unique_id)
    $meta = Get-FileByUniqueId $uniqueGuid
    if (-not $meta.Url) { throw (Format-UniqueIdMiss "UniqueId sem ServerRelativeUrl" $meta) }
    if (-not $nomeArquivo -or $nomeArquivo.Trim() -eq "") {
        $nomeArquivo = $meta.Name
    }
    if (-not $nomeArquivo) { $nomeArquivo = "catalog.json" }
    $caminhoCompleto = Join-Path $pastaDestino $nomeArquivo
    try {
        Get-PnPFile -Url $meta.Url -Path $pastaDestino -Filename $nomeArquivo -AsFile -Force -ErrorAction Stop
    } catch {
        Save-OpenBinaryDirect $meta.Url $caminhoCompleto
    }
    if (-not (Test-Path $caminhoCompleto)) { throw "arquivo nao encontrado apos download" }
    return $caminhoCompleto
}

function Invoke-UploadFolder($cmd) {
    $arquivoLocal = [string]$cmd.arquivo_local
    $nomeArquivo  = [string]$cmd.nome_arquivo
    $caminhoSP    = [string]$cmd.caminho_sp
    if (-not (Test-Path -Path $arquivoLocal)) {
        throw "Arquivo local nao encontrado: $arquivoLocal"
    }
    $caminhoAtual = Resolve-PastaSp $caminhoSP
    try {
        Get-PnPFolder -Url $caminhoAtual -ErrorAction Stop | Out-Null
    } catch {
        $nomePastaNova = $caminhoAtual.Split("/")[-1]
        $idx = $caminhoAtual.LastIndexOf("/")
        if ($idx -lt 0) { throw "Pasta pai invalida: $caminhoAtual" }
        $pastaPai = $caminhoAtual.Substring(0, $idx)
        Add-PnPFolder -Name $nomePastaNova -Folder $pastaPai | Out-Null
    }
    $enviado = $null
    if ($nomeArquivo) {
        $enviado = Add-PnPFile -Path $arquivoLocal -Folder $caminhoAtual -NewFileName $nomeArquivo
    } else {
        $enviado = Add-PnPFile -Path $arquivoLocal -Folder $caminhoAtual
    }
    $arquivoSP = Get-PnPFile -Url "$caminhoAtual/$nomeArquivo" -ErrorAction SilentlyContinue
    if (-not $arquivoSP) { throw "Arquivo nao encontrado apos upload" }
    $uniqueId = Get-FileUniqueId $arquivoSP
    if (-not $uniqueId) { $uniqueId = Get-FileUniqueId $enviado }
    return @{ path = "$caminhoAtual/$nomeArquivo"; unique_id = [string]$uniqueId }
}

function Get-FolderByUniqueId([Guid]$uniqueGuid) {
    $serverRelativeUrl = $null
    try {
        $ctx = Get-PnPContext
        $folder = $ctx.Web.GetFolderById($uniqueGuid)
        $ctx.Load($folder)
        $ctx.ExecuteQuery()
        $serverRelativeUrl = [string]$folder.ServerRelativeUrl
    } catch { }
    if (-not $serverRelativeUrl) {
        try {
            $url = "_api/web/GetFolderById('{0}')?`$select=ServerRelativeUrl,Exists" -f $uniqueGuid
            $meta = Invoke-PnPSPRestMethod -Url $url
            if ($meta.ServerRelativeUrl) {
                $serverRelativeUrl = [string]$meta.ServerRelativeUrl
            } elseif ($meta.d -and $meta.d.ServerRelativeUrl) {
                $serverRelativeUrl = [string]$meta.d.ServerRelativeUrl
            }
        } catch { }
    }
    return $serverRelativeUrl
}

function Invoke-UploadNewInFolder($cmd) {
    $arquivoLocal = [string]$cmd.arquivo_local
    $nomeArquivo  = [string]$cmd.nome_arquivo
    if (-not (Test-Path -Path $arquivoLocal)) {
        throw "Arquivo local nao encontrado: $arquivoLocal"
    }
    if (-not $nomeArquivo -or $nomeArquivo.Trim() -eq "") {
        throw "Nome do arquivo ausente."
    }
    $uniqueGuid = ConvertTo-GuidSafe ([string]$cmd.unique_id)
    $serverRelativeUrl = Get-FolderByUniqueId $uniqueGuid
    if (-not $serverRelativeUrl) { throw "Pasta UniqueId sem ServerRelativeUrl" }
    $pasta = $serverRelativeUrl
    $sitePath = ([Uri]$script:currentSite).AbsolutePath.TrimEnd("/")
    if ($sitePath -and $pasta.StartsWith($sitePath, [System.StringComparison]::OrdinalIgnoreCase)) {
        $pasta = $pasta.Substring($sitePath.Length).TrimStart("/")
    }
    $enviado = Add-PnPFile -Path $arquivoLocal -Folder $pasta -NewFileName $nomeArquivo
    $arquivoSP = Get-PnPFile -Url "$pasta/$nomeArquivo" -ErrorAction SilentlyContinue
    $uniqueId = Get-FileUniqueId $arquivoSP
    if (-not $uniqueId) { $uniqueId = Get-FileUniqueId $enviado }
    return @{ path = "$pasta/$nomeArquivo"; unique_id = [string]$uniqueId }
}

function Invoke-UploadId($cmd) {
    $arquivoLocal = [string]$cmd.arquivo_local
    if (-not (Test-Path -Path $arquivoLocal)) {
        throw "Arquivo local nao encontrado: $arquivoLocal"
    }
    $uniqueGuid = ConvertTo-GuidSafe ([string]$cmd.unique_id)
    $ctx = Get-PnPContext
    $file = $ctx.Web.GetFileById($uniqueGuid)
    $ctx.Load($file)
    $ctx.ExecuteQuery()
    $serverRelativeUrl = [string]$file.ServerRelativeUrl
    $nomeRemoto = [string]$file.Name
    if (-not $serverRelativeUrl) { throw "ServerRelativeUrl vazio" }
    $idx = $serverRelativeUrl.LastIndexOf("/")
    $pasta = $serverRelativeUrl.Substring(0, $idx)
    $sitePath = ([Uri]$script:currentSite).AbsolutePath.TrimEnd("/")
    if ($sitePath -and $pasta.StartsWith($sitePath, [System.StringComparison]::OrdinalIgnoreCase)) {
        $pasta = $pasta.Substring($sitePath.Length).TrimStart("/")
    }
    $tempDir = Join-Path $env:TEMP ("suite-cat-" + [Guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $tempDir -Force | Out-Null
    $tempFile = Join-Path $tempDir $nomeRemoto
    Copy-Item -Path $arquivoLocal -Destination $tempFile -Force
    try {
        Add-PnPFile -Path $tempFile -Folder $pasta | Out-Null
    } finally {
        Remove-Item -Path $tempDir -Recurse -Force -ErrorAction SilentlyContinue
    }
    $check = Get-PnPFile -Url "$pasta/$nomeRemoto" -ErrorAction SilentlyContinue
    if (-not $check) { throw "arquivo nao encontrado apos upload" }
    return "$pasta/$nomeRemoto"
}

function Invoke-DeletePath($cmd) {
    $caminhoSP = [string]$cmd.caminho_sp
    $nomeArquivo = [string]$cmd.nome_arquivo
    $caminhoFinal = if ($nomeArquivo) { Resolve-CaminhoSp $caminhoSP $nomeArquivo } else { $caminhoSP }
    Remove-PnPFile -SiteRelativeUrl $caminhoFinal -Force -ErrorAction Stop
    return $caminhoFinal
}

function Invoke-DeleteId($cmd) {
    $uniqueGuid = ConvertTo-GuidSafe ([string]$cmd.unique_id)
    $meta = Get-FileByUniqueId $uniqueGuid
    if (-not $meta.Url) { throw (Format-UniqueIdMiss "UniqueId sem ServerRelativeUrl" $meta) }
    try {
        Remove-PnPFile -ServerRelativeUrl $meta.Url -Force -ErrorAction Stop
    } catch {
        Remove-PnPFile -SiteRelativeUrl $meta.Url -Force -ErrorAction Stop
    }
    return $meta.Url
}

function SiteRel-ToServer([string]$siteRel) {
    $sitePath = ([Uri]$script:currentSite).AbsolutePath.TrimEnd("/")
    $rel = $siteRel.Trim().TrimStart("/")
    if (-not $rel) { return $sitePath }
    if ($sitePath) {
        $trimSite = $sitePath.TrimStart("/")
        if ($rel.StartsWith($trimSite + "/", [StringComparison]::OrdinalIgnoreCase) -or $rel.Equals($trimSite, [StringComparison]::OrdinalIgnoreCase)) {
            return "/" + $rel
        }
        return "$sitePath/$rel"
    }
    return "/" + $rel
}

function Invoke-CreateFolder($cmd) {
    $pastaPai = [string]$cmd.pasta_pai
    $nome = [string]$cmd.nome_pasta
    if (-not $nome -or $nome.Trim() -eq "") { throw "Nome da pasta vazio." }
    if ($nome -match '[\\/]') { throw "Nome da pasta nao pode conter barras." }
    $parent = Resolve-PastaSp $pastaPai
    if (-not $parent) { throw "Pasta pai invalida." }
    $alvo = "$parent/$nome"
    try {
        Get-PnPFolder -Url $alvo -ErrorAction Stop | Out-Null
        return $alvo
    } catch { }
    try {
        Add-PnPFolder -Name $nome -Folder $parent -ErrorAction Stop | Out-Null
    } catch {
        throw ("Falha ao criar pasta '{0}': {1}" -f $nome, $_.Exception.Message)
    }
    try {
        Get-PnPFolder -Url $alvo -ErrorAction Stop | Out-Null
    } catch {
        throw ("Pasta '{0}' nao encontrada apos criar." -f $nome)
    }
    return $alvo
}

function Invoke-MoveFile($cmd) {
    $destPasta = Resolve-PastaSp ([string]$cmd.destino_sp)
    try {
        Get-PnPFolder -Url $destPasta -ErrorAction Stop | Out-Null
    } catch {
        throw "Pasta destino nao existe: $destPasta"
    }
    $nome = [string]$cmd.nome_arquivo
    $srcServer = $null
    if ($cmd.unique_id) {
        $meta = Get-FileByUniqueId (ConvertTo-GuidSafe ([string]$cmd.unique_id))
        if (-not $meta.Url) { throw (Format-UniqueIdMiss "UniqueId sem ServerRelativeUrl" $meta) }
        $srcServer = [string]$meta.Url
        if (-not $nome) { $nome = [string]$meta.Name }
    } else {
        $caminho = [string]$cmd.caminho_sp
        $srcSite = if ($nome) { Resolve-CaminhoSp $caminho $nome } else { Resolve-CaminhoSp $caminho $null }
        $srcServer = SiteRel-ToServer $srcSite
        if (-not $nome) { $nome = $srcServer.Split("/")[-1] }
        try {
            $f = Get-PnPFile -Url $srcServer -ErrorAction SilentlyContinue
            if (-not $f) { $f = Get-PnPFile -Url $srcSite -ErrorAction SilentlyContinue }
            if ($f -and $f.Name) { $nome = [string]$f.Name }
        } catch { }
    }
    if (-not $nome) { throw "Nome do arquivo remoto ausente." }
    $destServer = SiteRel-ToServer $destPasta
    $idx = $srcServer.LastIndexOf("/")
    if ($idx -lt 0) { throw "Caminho de origem invalido." }
    $srcParent = $srcServer.Substring(0, $idx)
    $normSrc = $srcParent.TrimEnd("/").ToLower()
    $normDest = $destServer.TrimEnd("/").ToLower()
    if ($normSrc -eq $normDest) {
        return @{ skipped = $true; name = $nome; path = $srcServer; unique_id = "" }
    }
    $alvo = "$destServer/$nome"
    $okMove = $false
    try {
        Move-PnPFile -ServerRelativeUrl $srcServer -TargetUrl $alvo -Force -ErrorAction Stop
        $okMove = $true
    } catch {
        try {
            Move-PnPFile -ServerRelativeUrl $srcServer -TargetUrl $destServer -Force -ErrorAction Stop
            $okMove = $true
        } catch {
            $sitePath = ([Uri]$script:currentSite).AbsolutePath.TrimEnd("/")
            $srcSite = $srcServer
            if ($sitePath -and $srcServer.StartsWith($sitePath, [StringComparison]::OrdinalIgnoreCase)) {
                $srcSite = $srcServer.Substring($sitePath.Length).TrimStart("/")
            }
            try {
                Move-PnPFile -SiteRelativeUrl $srcSite -TargetUrl "$destPasta/$nome" -AllowOverwrite -ErrorAction Stop
                $okMove = $true
            } catch {
                throw ("Falha ao mover '{0}': {1}" -f $nome, $_.Exception.Message)
            }
        }
    }
    if (-not $okMove) { throw "Falha ao mover arquivo." }
    $check = Get-PnPFile -Url $alvo -ErrorAction SilentlyContinue
    if (-not $check) {
        $check = Get-PnPFile -Url "$destPasta/$nome" -ErrorAction SilentlyContinue
    }
    if (-not $check) { throw "Arquivo nao encontrado na pasta destino apos mover." }
    $uniqueId = Get-FileUniqueId $check
    return @{ skipped = $false; name = $nome; path = $alvo; unique_id = [string]$uniqueId }
}

function Invoke-ListFolderFiles($cmd) {
    $caminho = Resolve-PastaSp ([string]$cmd.caminho_sp)
    try {
        Get-PnPFolder -Url $caminho -ErrorAction Stop | Out-Null
    } catch {
        return @()
    }
    $items = @(Get-PnPFolderItem -FolderSiteRelativeUrl $caminho -ItemType File -ErrorAction SilentlyContinue)
    $names = @()
    foreach ($it in $items) {
        if ($it.Name) { $names += [string]$it.Name }
    }
    return $names
}

function Invoke-DeleteFolder($cmd) {
    $caminho = Resolve-PastaSp ([string]$cmd.caminho_sp)
    function Clear-PastaSp([string]$pasta) {
        $subs = @(Get-PnPFolderItem -FolderSiteRelativeUrl $pasta -ItemType Folder -ErrorAction SilentlyContinue)
        foreach ($s in $subs) {
            $n = [string]$s.Name
            if ($n -and $n -ne "." -and $n -ne "..") {
                Clear-PastaSp "$pasta/$n"
            }
        }
        $files = @(Get-PnPFolderItem -FolderSiteRelativeUrl $pasta -ItemType File -ErrorAction SilentlyContinue)
        foreach ($f in $files) {
            $rel = "$pasta/$($f.Name)"
            try {
                Remove-PnPFile -SiteRelativeUrl $rel -Force -ErrorAction Stop
            } catch {
                Remove-PnPFile -ServerRelativeUrl (SiteRel-ToServer $rel) -Force -ErrorAction Stop
            }
        }
        $idx = $pasta.LastIndexOf("/")
        if ($idx -lt 0) { throw "Nao e possivel excluir a pasta raiz do site." }
        $pai = $pasta.Substring(0, $idx)
        $nome = $pasta.Substring($idx + 1)
        Remove-PnPFolder -Name $nome -Folder $pai -Force -ErrorAction Stop
    }
    try {
        Get-PnPFolder -Url $caminho -ErrorAction Stop | Out-Null
    } catch {
        return $caminho
    }
    Clear-PastaSp $caminho
    return $caminho
}

Write-Host "Conectando ao SharePoint (WebLogin)..." -ForegroundColor Cyan
Connect-PnPOnline -Url $siteUrl -UseWebLogin -WarningAction SilentlyContinue
$script:currentSite = $siteUrl
"ok" | Set-Content -Path (Join-Path $controlDir "ready.txt") -Encoding ASCII

$quitPath = Join-Path $controlDir "quit"
$cmdPath  = Join-Path $controlDir "cmd.json"

while ($true) {
    if (Test-Path $quitPath) { break }
    if (-not (Test-Path $cmdPath)) {
        Start-Sleep -Milliseconds 200
        continue
    }
    Start-Sleep -Milliseconds 80
    try {
        $raw = Get-Content -Path $cmdPath -Encoding UTF8 -Raw
        $cmd = $raw | ConvertFrom-Json
    } catch {
        Start-Sleep -Milliseconds 120
        continue
    }
    Remove-Item $cmdPath -Force -ErrorAction SilentlyContinue
    $op = [string]$cmd.op
    try {
        if ($cmd.site_url) { Ensure-Site ([string]$cmd.site_url) }
        switch ($op) {
            "download_path" {
                $p = Invoke-DownloadPath $cmd
                Write-Ack @{ ok = $true; path = $p }
            }
            "download_id" {
                $p = Invoke-DownloadId $cmd
                Write-Ack @{ ok = $true; path = $p }
            }
            "upload_folder" {
                $p = Invoke-UploadFolder $cmd
                Write-Ack @{ ok = $true; path = [string]$p.path; unique_id = [string]$p.unique_id }
            }
            "upload_id" {
                $p = Invoke-UploadId $cmd
                Write-Ack @{ ok = $true; path = $p }
            }
            "upload_new_in_folder" {
                $p = Invoke-UploadNewInFolder $cmd
                Write-Ack @{ ok = $true; path = [string]$p.path; unique_id = [string]$p.unique_id }
            }
            "delete_path" {
                $p = Invoke-DeletePath $cmd
                Write-Ack @{ ok = $true; path = $p }
            }
            "delete_id" {
                $p = Invoke-DeleteId $cmd
                Write-Ack @{ ok = $true; path = $p }
            }
            "create_folder" {
                $p = Invoke-CreateFolder $cmd
                Write-Ack @{ ok = $true; path = $p }
            }
            "move_file" {
                $p = Invoke-MoveFile $cmd
                Write-Ack @{ ok = $true; skipped = [bool]$p.skipped; name = [string]$p.name; path = [string]$p.path; unique_id = [string]$p.unique_id }
            }
            "list_folder_files" {
                $p = Invoke-ListFolderFiles $cmd
                Write-Ack @{ ok = $true; files = @($p) }
            }
            "delete_folder" {
                $p = Invoke-DeleteFolder $cmd
                Write-Ack @{ ok = $true; path = $p }
            }
            "quit" {
                Write-Ack @{ ok = $true }
                break
            }
            default { throw "op desconhecida: $op" }
        }
    } catch {
        Write-Ack @{ ok = $false; error = $_.Exception.Message }
    }
}

Disconnect-PnPOnline -ErrorAction SilentlyContinue
exit 0
