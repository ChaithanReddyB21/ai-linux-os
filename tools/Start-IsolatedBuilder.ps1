param([switch]$Launch, [switch]$BuildNetwork, [switch]$Hold, [ValidateSet('whpx','tcg')][string]$Acceleration='tcg')
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$state = Join-Path $root '.state\builder'
$tools = Join-Path $root '.state\vm-tools\qemu'
$qemu = Join-Path $tools 'qemu-system-x86_64.exe'
$qemuImg = Join-Path $tools 'qemu-img.exe'
$manifest = Join-Path $root '.state\vm-tools\SHA256SUMS'
$manifestPin = 'bc27189f2f2f6bc8dbfcc214ccbc1eef0749318257023584b0d62f81c6ff68b9'
$base = Join-Path $state 'Fedora-Cloud-Base-Generic-45-1.4.x86_64.qcow2'
$digest = '50bdc5e70f6a24f540932d15411c1c6ae9fcfa40fb990d876d83c5cc823b2ad0'
$seed = Join-Path $state 'builder-seed.iso'
$port = 0

function Assert-ProjectFile([string]$path) {
    $full = [IO.Path]::GetFullPath($path)
    if (-not $full.StartsWith($root.TrimEnd('\')+'\',[StringComparison]::OrdinalIgnoreCase)) { throw "Outside project: $path" }
    $item = Get-Item -LiteralPath $full
    if ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw "Not a regular project file: $path" }
    $dir = $item.Directory
    while ($null -ne $dir -and $dir.FullName -ne $root) {
        if ($dir.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Linked project folder: $dir" }
        $dir = $dir.Parent
    }
    if ($null -eq $dir -or ($dir.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw 'Cannot verify project root' }
    return $item
}
$missing = @($qemu,$qemuImg,$manifest,$base,$seed | Where-Object { -not (Test-Path -LiteralPath $_ -PathType Leaf) })
if ($missing.Count) {
    $missing | ForEach-Object { "Waiting for: $_" }
    if($Launch){ throw 'Builder prerequisites are not ready' }
    return
}
foreach($file in @($qemu,$qemuImg,$manifest,$base,$seed)){ $null=Assert-ProjectFile $file }
if ((Get-FileHash -LiteralPath $manifest -Algorithm SHA256).Hash.ToLowerInvariant() -ne $manifestPin) {
    throw 'Portable QEMU runtime manifest does not match its verified pin'
}
$seen = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
foreach ($line in (Get-Content -LiteralPath $manifest)) {
    if ($line -notmatch '^([0-9a-f]{64})  (qemu/[A-Za-z0-9_.+ /-]+)$') { throw 'Malformed QEMU runtime manifest' }
    $want = $Matches[1]; $relative = $Matches[2]
    if ($relative.Split('/') -contains '..' -or $relative.Split('/') -contains '.' -or !$seen.Add($relative)) { throw 'Invalid QEMU runtime path' }
    $item = Assert-ProjectFile (Join-Path (Split-Path $tools -Parent) $relative)
    if ((Get-FileHash -LiteralPath $item.FullName -Algorithm SHA256).Hash.ToLowerInvariant() -ne $want) { throw 'A portable QEMU runtime file changed' }
}
if (!$seen.Contains('qemu/qemu-img.exe') -or !$seen.Contains('qemu/qemu-system-x86_64.exe')) { throw 'Missing emulator pins' }
$actualFiles = @(Get-ChildItem -LiteralPath $tools -Recurse -File -Force)
if ($actualFiles.Count -ne $seen.Count) { throw 'Unexpected files in portable QEMU runtime' }
if((Get-FileHash -LiteralPath $base -Algorithm SHA256).Hash.ToLowerInvariant() -ne $digest){throw 'Fedora builder base checksum did not pass'}
if($root.IndexOfAny([char[]]',"') -ge 0){throw 'Unsupported project path for QEMU argument encoding'}
if (-not $Launch) {
    "Builder disk verified: $base"
    "Plan only: $Acceleration; offline by default; 4 vCPUs; 8 GiB RAM; private writable overlay; no host disks or shares."
    'Builder SSH forward: an available port bound to 127.0.0.1 only. No process started.'
    return
}
$listener=[Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,$port)
try { $listener.Start(); $port=([Net.IPEndPoint]$listener.LocalEndpoint).Port } finally { $listener.Stop() }
$slot=Join-Path $state ('run-'+[guid]::NewGuid().ToString('N'))
$null=New-Item -ItemType Directory -Path $slot
$overlay=Join-Path $slot 'fedora-builder-work.qcow2'
$log=Join-Path $slot 'serial.log'
& $qemuImg create -q -f qcow2 -F qcow2 -b $base $overlay 96G
if($LASTEXITCODE -ne 0){throw 'Could not allocate disposable guest overlay'}
$firmwareCode=Join-Path $tools 'share\edk2-x86_64-code.fd'
$firmwareTemplate=Join-Path $tools 'share\edk2-i386-vars.fd'
foreach($f in $firmwareCode,$firmwareTemplate){$null=Assert-ProjectFile $f}
$firmwareVars=Join-Path $slot 'UEFI-vars.fd'
Copy-Item -LiteralPath $firmwareTemplate -Destination $firmwareVars
$restrict=if($BuildNetwork){'off'}else{'on'}
$arglist=@(
    '-machine',"q35,accel=$Acceleration",'-cpu','max','-smp','4','-m','8192',
    '-L',(Join-Path $tools 'share'),
    '-drive',"if=pflash,format=raw,readonly=on,file=$firmwareCode",
    '-drive',"if=pflash,format=raw,file=$firmwareVars",
    '-drive',"file=$overlay,format=qcow2,if=virtio",
    '-drive',"file=$seed,format=raw,media=cdrom,readonly=on",
    '-boot','c','-serial',"file:$log",'-monitor','none','-display','none','-no-reboot',
    '-netdev',"user,id=buildernet,restrict=$restrict,ipv6=off,hostfwd=tcp:127.0.0.1:$port-:22",
    '-device','virtio-net-pci,netdev=buildernet'
)
$psi=[Diagnostics.ProcessStartInfo]::new()
$psi.FileName=$qemu
$psi.WorkingDirectory=$slot
$psi.UseShellExecute=$false
$psi.CreateNoWindow=$true
foreach($value in $arglist){$psi.ArgumentList.Add($value)}
$process=[Diagnostics.Process]::Start($psi)
if ($null -eq $process) { throw 'QEMU process failed to start' }
Start-Sleep -Milliseconds 800
if($process.HasExited){throw "QEMU exited early with code $($process.ExitCode); inspect the builder log"}
[pscustomobject]@{ProcessId=$process.Id;Serial=$log;Disk=$overlay;SSH="127.0.0.1:$port";GuestNetwork=[bool]$BuildNetwork;Guest='Official upstream Fedora build host, not AI Linux OS'} | ConvertTo-Json

if ($Hold) {
    $process.WaitForExit()
    if ($process.ExitCode -ne 0) { throw ("Builder QEMU exited with code "+$process.ExitCode) }
}
