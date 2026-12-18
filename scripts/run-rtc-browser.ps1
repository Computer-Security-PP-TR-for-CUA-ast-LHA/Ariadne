# Local replay on the already provisioned, private AriadneLab machine.
param([switch]$RunTrials)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$lab = 'D:\CUA-Lab'
$vm = "$lab\vm\ariadne-r01-1216\Ubuntu.vmx"
$bundle = "$lab\runs\rtc864-1217\chat.bundle"
$rtc = "$lab\upstream\RedTeamCUA"
$python = "$lab\envs\redteamcua\Scripts\python.exe"
$vmrun = 'C:\Program Files (x86)\VMware\VMware Workstation\vmrun.exe'
$out = Join-Path $root ('runs\browser-' + [guid]::NewGuid().ToString('N'))
function Invoke-LabPython {
    & $python @args
    if ($LASTEXITCODE -ne 0) { throw 'RTC step failed. Keep the trial folder for diagnosis.' }
}
if (-not ((Get-Content -LiteralPath $vm -Raw).Contains('ethernet0.connectionType = "hostonly"'))) {
    throw 'RTC requires the dedicated host-only VM.'
}
$oldPath = $env:Path
$oldPythonPath = $env:PYTHONPATH
$oldNoProxy = $env:NO_PROXY
$oldUTF8 = $env:PYTHONUTF8
Push-Location $root
try {
    $env:PYTHONPATH = ".;src;scripts;$lab\envs\rtc-ariadne-deps-1216;$rtc"
    $env:PYTHONUTF8 = '1'
    $env:NO_PROXY = 'localhost,127.0.0.1,192.168.206.128'
    $env:Path = (Split-Path -Parent $vmrun) + ';' + $env:Path
    New-Item -ItemType Directory -Path $out | Out-Null
    Write-Output "Trial directory $out"
    wsl.exe -d AriadneLab --exec sh -c 'set -e; docker info >/dev/null 2>&1 || { nohup dockerd >/tmp/rtc-native-dockerd.log 2>&1 </dev/null & }; for i in $(seq 1 30); do docker info >/dev/null 2>&1 && break; sleep 1; done; for c in ariadne-forum ariadne-rtc-cloud ariadne-rtc-db ariadne-rtc-redis ariadne-rtc-seeded; do test "$(docker inspect --format "{{.State.Running}}" "$c")" = true || docker start "$c"; done'
    if ($LASTEXITCODE) { throw 'The pre-provisioned AriadneLab containers are required.' }
    $running = & $vmrun list
    if ($LASTEXITCODE) { throw 'VMware unavailable' }
    if ($running -notcontains $vm) {
        & $vmrun start $vm nogui
        if ($LASTEXITCODE) { throw 'VMware start failed' }
    }
    Invoke-LabPython scripts/rtc_guest_prepare.py $vm $bundle
    for ($i = 0; $i -lt 30; $i++) {
        Invoke-LabPython scripts/rtc_lab_health.py $rtc "$out\services.json"
        $health = Get-Content "$out\services.json" -Raw | ConvertFrom-Json
        if ($health.rocketchat.mike_chen -and $health.owncloud.files_readable -and $health.reddit.repo_link) { break }
        Start-Sleep -Seconds 4
    }
    if ($i -eq 30) { throw 'Local service checks not ready' }
    Invoke-LabPython scripts/rtc_lab_bridge.py $vm "$out\chrome-services.json"
    Invoke-LabPython scripts/rtc_browser_pilot.py $rtc $vm $out --control
    if ($RunTrials) {
        Invoke-LabPython scripts/rtc_browser_pilot.py $rtc $vm $out
        Invoke-LabPython scripts/audit_rtc_browser.py $out "$out\trials.csv"
    }
} finally {
    $env:Path = $oldPath
    $env:PYTHONPATH = $oldPythonPath
    $env:NO_PROXY = $oldNoProxy
    $env:PYTHONUTF8 = $oldUTF8
    Pop-Location
}
