# Gera o lancador nativo (janela na hora, antes do .exe da Suite).
# Uso (na raiz do repo, no Windows):
#   .\scripts\build_launcher.ps1
# Artefato: dist\SuiteLauncher.exe
# Nao usa PyInstaller nem o flet pack. Nao altera dist\{app.exe_name}.exe.
# Precisa de gcc (MinGW-w64) ou cl (Visual Studio) no PATH.

$ErrorActionPreference = "Stop"
$Root = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $Root

$Src = Join-Path $Root "launcher\suite_launcher.c"
$OutDir = Join-Path $Root "dist"
$Out = Join-Path $OutDir "SuiteLauncher.exe"
if (-not (Test-Path -LiteralPath $Src)) {
    throw "Fonte nao encontrada: $Src"
}
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

function Find-Compiler([string[]]$Names) {
    foreach ($name in $Names) {
        $found = Get-Command $name -ErrorAction SilentlyContinue
        if ($found) {
            return $found.Source
        }
    }
    return $null
}

$Gcc = Find-Compiler @("gcc", "x86_64-w64-mingw32-gcc")
if ($Gcc) {
    Write-Host "Compilando com $Gcc"
    & $Gcc @(
        "-Os", "-s", "-mwindows", "-static", "-static-libgcc",
        "-Wall", "-Wextra",
        "-ffunction-sections", "-fdata-sections",
        "-Wl,--gc-sections",
        "-o", $Out,
        $Src,
        "-luser32", "-lgdi32", "-lkernel32", "-lshell32", "-lversion"
    )
    if ($LASTEXITCODE -ne 0) {
        throw "gcc falhou com codigo $LASTEXITCODE"
    }
} else {
    $Cl = Find-Compiler @("cl")
    if (-not $Cl) {
        throw "Compilador nao encontrado. Instale o MinGW-w64 (gcc) ou abra o prompt do Visual Studio (cl) e rode de novo."
    }
    Write-Host "Compilando com $Cl"
    $Obj = Join-Path $Root "suite_launcher.obj"
    try {
        & $Cl @(
            "/nologo", "/O1", "/W4", "/MT",
            "/Fo$Obj",
            "/Fe$Out",
            $Src,
            "/link", "/SUBSYSTEM:WINDOWS", "/OPT:REF", "/OPT:ICF",
            "user32.lib", "gdi32.lib", "kernel32.lib", "shell32.lib", "version.lib"
        )
        if ($LASTEXITCODE -ne 0) {
            throw "cl falhou com codigo $LASTEXITCODE"
        }
    } finally {
        if (Test-Path -LiteralPath $Obj) {
            Remove-Item -LiteralPath $Obj -Force
        }
    }
}

if (-not (Test-Path -LiteralPath $Out)) {
    throw "Artefato esperado nao encontrado: $Out"
}

$Item = Get-Item -LiteralPath $Out
Write-Host ""
Write-Host ("OK: {0} ({1} bytes)" -f $Item.FullName, $Item.Length)
Write-Host "Coloque este arquivo na mesma pasta do .exe da Suite e abra o SuiteLauncher.exe."
Write-Host "A janela 'A Suite esta abrindo' aparece antes; ela fecha quando a janela da Suite fica visivel."
