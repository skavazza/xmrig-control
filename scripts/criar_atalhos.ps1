param([string]$Desktop = [Environment]::GetFolderPath('Desktop'))
# Cria os atalhos com os caminhos DESTE computador (atalhos copiados de outro PC quebram).
$ErrorActionPreference = 'Stop'
$dir = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)  # raiz do projeto
$sh = New-Object -ComObject WScript.Shell

function New-Link([string]$Path, [string]$Target, [string]$Description, [switch]$Admin, [int]$Window = 1) {
    $s = $sh.CreateShortcut($Path)
    $s.TargetPath = $Target
    $s.Arguments = ''
    $s.WorkingDirectory = $dir
    $s.IconLocation = (Join-Path $dir 'xmrig.exe') + ',0'
    $s.Description = $Description
    $s.WindowStyle = $Window
    $s.Save()
    if ($Admin) {
        # bit 0x20 do byte 0x15 = "Executar como administrador" (necessário para o MSR mod)
        $b = [IO.File]::ReadAllBytes($Path)
        $b[0x15] = $b[0x15] -bor 0x20
        [IO.File]::WriteAllBytes($Path, $b)
    }
    Write-Host "  criado: $Path"
}

$start = Join-Path $dir 'start.cmd'
$gui = Join-Path $dir 'Abrir XMRig Control.bat'

Write-Host 'Pasta do projeto:'
New-Link (Join-Path $dir 'xmrig.lnk') $start 'Minerar com XMRig (como administrador)' -Admin
if ($Desktop -and (Test-Path $Desktop)) {
    Write-Host 'Area de trabalho:'
    New-Link (Join-Path $Desktop 'XMRig (minerar).lnk') $start 'Minerar com XMRig (como administrador)' -Admin
    New-Link (Join-Path $Desktop 'XMRig Control.lnk') $gui 'Configurar e monitorar o XMRig' -Window 7
}
