param(
    [int[]]$Threads = @(1..[Environment]::ProcessorCount),
    [int]$Seconds = 100
)
# Compara o hashrate com diferentes números de threads usando o benchmark offline do XMRig.
# Uso:  powershell -ExecutionPolicy Bypass -File scripts\benchmark.ps1 [-Threads 2,4,6] [-Seconds 100]
# Feche o XMRig antes: dois mineradores ao mesmo tempo distorcem o resultado.
$root = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$exe = Join-Path $root 'xmrig.exe'
if (-not (Test-Path $exe)) { throw "xmrig.exe não encontrado. Rode 'Instalar XMRig.bat' primeiro." }
if (Get-Process xmrig -ErrorAction SilentlyContinue) { throw 'Há um XMRig rodando. Feche-o antes do benchmark.' }

$work = Join-Path $env:TEMP 'xmrig-benchmark'
New-Item -ItemType Directory -Force $work | Out-Null
$results = @()
foreach ($n in $Threads) {
    $log = Join-Path $work "bench_$n.log"
    Remove-Item $log -ErrorAction SilentlyContinue
    Write-Host "Testando $n thread(s) por $Seconds s..."
    # --threads=N: neste tipo de CPU o XMRig ignora listas de threads do config acima de 2
    $p = Start-Process -FilePath $exe -WorkingDirectory $work -WindowStyle Hidden -PassThru -ArgumentList @(
        '--bench=1M', "--threads=$n", '--print-time=10', '--no-color', '--log-file', "`"$log`"")
    Start-Sleep -Seconds $Seconds
    if (-not $p.HasExited) { Stop-Process -Id $p.Id -Force }
    Start-Sleep -Seconds 3

    $speeds = @(Select-String -Path $log -Pattern 'speed 10s/60s/15m\s+([\d.]+)' |
        ForEach-Object { [double]$_.Matches[0].Groups[1].Value } | Select-Object -Skip 1)  # ignora o aquecimento
    $avg = if ($speeds.Count) { ($speeds | Measure-Object -Average).Average } else { 0 }
    $results += [pscustomobject]@{ Threads = $n; 'H/s' = [math]::Round($avg, 1); 'H/s por thread' = [math]::Round($avg / $n, 1) }
}
$results | Format-Table -AutoSize
$best = $results | Sort-Object 'H/s' -Descending | Select-Object -First 1
Write-Host "Melhor: $($best.Threads) threads ($($best.'H/s') H/s). Escolha esse valor em 'Threads de mineração' no XMRig Control."
