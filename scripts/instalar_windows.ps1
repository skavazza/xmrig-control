param(
    [string]$Version = '',   # ex.: 6.27.0 (padrão: o release mais recente)
    [string]$ZipPath = '',   # instala a partir de um .zip já baixado (o hash é conferido do mesmo jeito)
    [switch]$Force,          # reinstala mesmo se a versão já estiver instalada
    [switch]$DryRun          # só mostra o que seria baixado
)
# Baixa o XMRig oficial (Windows x64) do GitHub, confere o SHA256 e instala na raiz do projeto.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # deixa o download muito mais rápido no PowerShell 5.1
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
function Info($m) { Write-Host "==> $m" -ForegroundColor Cyan }
function Ok($m)   { Write-Host " OK $m" -ForegroundColor Green }
function Warn($m) { Write-Host "[aviso] $m" -ForegroundColor Yellow }

if (-not [Environment]::Is64BitOperatingSystem) { throw 'O XMRig oficial para Windows exige sistema 64 bits.' }
if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') {
    Warn 'Windows ARM64: o pacote x64 roda emulado e lento. Há um pacote windows-arm64 no GitHub, mas ele não é suportado por este script.'
}

Info 'Consultando o release do XMRig no GitHub...'
$api = 'https://api.github.com/repos/xmrig/xmrig/releases/' + $(if ($Version) { "tags/v$($Version.TrimStart('v'))" } else { 'latest' })
$rel = Invoke-RestMethod -Uri $api -Headers @{ 'User-Agent' = 'xmrig-control-setup'; 'Accept' = 'application/vnd.github+json' }
$asset = $rel.assets | Where-Object { $_.name -like '*-windows-x64.zip' } | Select-Object -First 1
$sums  = $rel.assets | Where-Object { $_.name -eq 'SHA256SUMS' } | Select-Object -First 1
if (-not $asset -or -not $sums) { throw "Release $($rel.tag_name) sem o pacote windows-x64.zip ou sem SHA256SUMS." }
Ok "Release $($rel.tag_name): $($asset.name)"

if ($DryRun) {
    "  pacote : $($asset.browser_download_url)"
    "  hashes : $($sums.browser_download_url)"
    "  destino: $root"
    return
}

# Módulos opcionais do GUI (ícone na bandeja). Falhar aqui não impede a instalação do XMRig.
$py = Get-Command py, python -ErrorAction SilentlyContinue | Select-Object -First 1
if ($py) {
    & $py.Source -c 'import pystray, PIL' 2>$null
    if ($LASTEXITCODE -eq 0) { Ok 'Módulos da bandeja (pystray, Pillow) já instalados' }
    else {
        Info 'Instalando os módulos da bandeja do sistema (pystray, Pillow)...'
        & $py.Source -m pip install --user --disable-pip-version-check -q -r (Join-Path $root 'requirements.txt')
        if ($LASTEXITCODE -eq 0) { Ok 'pystray e Pillow instalados' }
        else { Warn 'Não deu para instalar pystray/Pillow: o GUI funciona, mas sem ícone na bandeja.' }
    }
} else {
    Warn 'Python não encontrado: instale o Python 3 (python.org) para usar o XMRig Control.'
}

$exe = Join-Path $root 'xmrig.exe'
if (-not $Force -and -not $ZipPath -and (Test-Path $exe)) {
    $current = (& $exe --version | Select-Object -First 1) -replace '.*?(\d+\.\d+\.\d+).*', '$1'
    if ("v$current" -eq $rel.tag_name) { Ok "XMRig $current já está instalado (use -Force para reinstalar)"; return }
}
if (Get-Process xmrig -ErrorAction SilentlyContinue) { throw 'Feche o XMRig antes de instalar/atualizar.' }

$tmp = Join-Path $env:TEMP ('xmrig-setup-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $tmp | Out-Null
try {
    $zip = Join-Path $tmp $asset.name
    if ($ZipPath) {
        Copy-Item $ZipPath $zip
        Info "Usando o arquivo local $ZipPath"
    } else {
        Info "Baixando $($asset.name) ($([math]::Round($asset.size / 1MB, 1)) MB)..."
        Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $zip -UseBasicParsing
    }
    $sumsFile = Join-Path $tmp 'SHA256SUMS'
    Invoke-WebRequest -Uri $sums.browser_download_url -OutFile $sumsFile -UseBasicParsing

    Info 'Conferindo SHA256...'
    $line = Get-Content $sumsFile | Where-Object { $_ -match ('[ *]' + [regex]::Escape($asset.name) + '$') } | Select-Object -First 1
    if (-not $line) { throw "$($asset.name) não aparece no SHA256SUMS do release." }
    $expected = ($line -split '\s+')[0].ToLower()
    $actual = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
    if ($expected -ne $actual) { throw "SHA256 NÃO confere! esperado $expected, obtido $actual. Nada foi instalado." }
    Ok "SHA256 confere ($actual)"

    Expand-Archive -Path $zip -DestinationPath (Join-Path $tmp 'x') -Force
    $bin = Get-ChildItem (Join-Path $tmp 'x') -Recurse -Filter 'xmrig.exe' | Select-Object -First 1
    if (-not $bin) { throw 'O pacote não contém o xmrig.exe.' }
    $src = $bin.DirectoryName

    # O pacote traz um SHA256SUMS interno com o hash de cada arquivo
    $inner = Join-Path $src 'SHA256SUMS'
    $files = @('xmrig.exe', 'WinRing0x64.sys')
    if (Test-Path $inner) {
        foreach ($f in $files) {
            $l = Get-Content $inner | Where-Object { $_ -match ('[ *]' + [regex]::Escape($f) + '$') } | Select-Object -First 1
            if ($l -and (Test-Path (Join-Path $src $f))) {
                if (($l -split '\s+')[0].ToLower() -ne (Get-FileHash (Join-Path $src $f) -Algorithm SHA256).Hash.ToLower()) {
                    throw "Hash de $f não confere."
                }
            }
        }
        Ok 'Hashes do xmrig.exe e do WinRing0x64.sys conferem'
    }

    foreach ($f in $files) {
        if (Test-Path (Join-Path $src $f)) { Copy-Item (Join-Path $src $f) (Join-Path $root $f) -Force }
    }
    $cfg = Join-Path $root 'config.json'
    if (-not (Test-Path $cfg) -and (Test-Path (Join-Path $root 'config.example.json'))) {
        Copy-Item (Join-Path $root 'config.example.json') $cfg
        Warn 'config.json criado a partir do config.example.json: coloque sua carteira na aba Pool do XMRig Control.'
    }
    Ok "XMRig instalado: $((& $exe --version | Select-Object -First 1))"
} finally {
    Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
}

Write-Host ''
Warn 'O Windows Defender e outros antivírus costumam bloquear mineradores (xmrig.exe e WinRing0x64.sys).'
Write-Host '        Se sumirem da pasta, restaure-os pela Segurança do Windows e permita-os conscientemente.'
Write-Host ''
Info 'Pronto! Próximos passos:'
Write-Host '  1. Abrir XMRig Control.bat  -> configure a carteira e clique em Iniciar'
Write-Host '  2. Criar atalhos.bat        -> atalhos na Área de Trabalho (opcional)'
