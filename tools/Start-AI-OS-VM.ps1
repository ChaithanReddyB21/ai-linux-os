#requires -Version 5.1
<#
.SYNOPSIS
Check one private Fedora derivative. Only -Launch opens a local, offline VM.
.DESCRIPTION
No discovery or installer fallback. See docs/RUN-VM.md for the input contract.
#>
[CmdletBinding(DefaultParameterSetName='Check')]
param(
    [string]$Artifact,
    [string]$Sha256,
    [Parameter(ParameterSetName='Check')] [switch]$DryRun,
    [Parameter(ParameterSetName='Start')] [switch]$Launch
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$root = [IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
$tools = Join-Path $root '.state\vm-tools'
$runtime = Join-Path $tools 'qemu'
$media = 'out/vm-artifact.json'
$toolsetPin = 'bc27189f2f2f6bc8dbfcc214ccbc1eef0749318257023584b0d62f81c6ff68b9'
$code = 'share/edk2-x86_64-code.fd'
$vars = 'share/edk2-i386-vars.fd'

function Assert-LocalPath([string]$Path) {
    # Reject junctions as well as links, including parents of an otherwise normal file.
    $dir = [IO.Path]::GetFullPath($Path)
    if ($dir -cnotmatch '\A[A-Za-z]:\\' -or
        [IO.DriveInfo]::new([IO.Path]::GetPathRoot($dir)).DriveType -ne 'Fixed') {
        throw 'A project on a local fixed drive is required.'
    }
    while ($dir) {
        if ([IO.File]::GetAttributes($dir) -band [IO.FileAttributes]::ReparsePoint) {
            throw "Link or junction refused: $dir"
        }
        $dir = [IO.Path]::GetDirectoryName($dir)
    }
}

function Get-Sha([string]$Path) {
    (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Test-Toolset {
    $receipt = Join-Path $tools 'SHA256SUMS'
    if (-not [IO.File]::Exists($receipt)) {
        throw 'Missing private QEMU receipt (.state\vm-tools\SHA256SUMS). Nothing was installed.'
    }
    Assert-LocalPath $receipt
    if ((Get-Sha $receipt) -cne $toolsetPin) {
        throw 'The portable QEMU receipt does not match the reviewed toolset.'
    }
    $expected = @{}
    foreach ($line in [IO.File]::ReadAllLines($receipt)) {
        if ($line -cnotmatch '\A([0-9a-f]{64})  (qemu/[^\r\n:\\]+)\z' -or
            $expected.ContainsKey($Matches[2])) { throw 'Malformed QEMU receipt.' }
        $expected[$Matches[2]] = $Matches[1]
    }
    foreach ($required in @('qemu-system-x86_64.exe','qemu-img.exe',$code,$vars)) {
        if (-not $expected.ContainsKey("qemu/$required")) { throw "Unpinned runtime file: $required" }
    }
    # Walk the actual tree, not untrusted receipt paths. Also reject extra DLLs/files.
    Assert-LocalPath $runtime
    $queue = [Collections.Generic.Queue[IO.DirectoryInfo]]::new()
    $queue.Enqueue([IO.DirectoryInfo]::new($runtime))
    while ($queue.Count) {
        foreach ($item in $queue.Dequeue().EnumerateFileSystemInfos()) {
            if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
                throw 'Linked QEMU component refused.'
            }
            if ($item -is [IO.DirectoryInfo]) {
                $queue.Enqueue($item)
                continue
            }
            $name = $item.FullName.Substring($tools.Length + 1).Replace('\','/')
            if (-not $expected.ContainsKey($name) -or (Get-Sha $item.FullName) -cne $expected[$name]) {
                throw "Unexpected or modified portable QEMU component: $name"
            }
            $expected.Remove($name)
        }
    }
    if ($expected.Count) { throw 'The portable QEMU runtime is incomplete.' }
}

function Get-GuestArguments([bool]$Installer) {
    # Every media filename is fixed and relative to a fresh run directory.
    $parameters = @(
        '-no-user-config','-nodefaults','-name','AI-Linux-OS',
        '-L',(Join-Path $runtime 'share'),
        '-machine','q35,accel=tcg','-cpu','max','-smp','4','-m','8192',
        '-nic','none','-serial','none','-parallel','none','-monitor','none',
        '-display','sdl,gl=off','-device','virtio-vga',
        '-device','qemu-xhci,id=usb','-device','usb-tablet,bus=usb.0',
        '-drive','if=pflash,unit=0,format=raw,readonly=on,file=code.fd',
        '-drive','if=pflash,unit=1,format=raw,file=vars.fd',
        '-drive','if=none,id=osdisk,format=qcow2,file=guest.qcow2',
        '-device','virtio-blk-pci,drive=osdisk'
    )
    if ($Installer) {
        $parameters += @(
            '-drive','if=none,id=install,media=cdrom,format=raw,readonly=on,file=installer.iso',
            '-device','ide-cd,bus=ide.0,drive=install','-boot','order=c,once=d,menu=on'
        )
    } else {
        $parameters += @('-boot','order=c,menu=on')
    }
    return $parameters
}

function Invoke-Portable([string]$Name, [string[]]$Options, [string]$Directory) {
    $start = [Diagnostics.ProcessStartInfo]::new()
    $start.FileName = Join-Path $runtime $Name
    $start.WorkingDirectory = $Directory
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    # No configurable command fragments. These are fixed ASCII tokens without spaces.
    foreach ($option in $Options) {
        if ($option -cnotmatch '\A[a-zA-Z0-9_.=,:\\-]+\z') { throw 'Unexpected VM argument.' }
    }
    $start.Arguments = $Options -join ' '
    $start.EnvironmentVariables.Clear()
    $start.EnvironmentVariables['SystemRoot'] = $env:SystemRoot
    $start.EnvironmentVariables['WINDIR'] = $env:SystemRoot
    $start.EnvironmentVariables['PATH'] = "$runtime;$env:SystemRoot\System32"
    foreach ($key in @('TEMP','TMP','HOME','USERPROFILE','APPDATA','LOCALAPPDATA')) {
        $start.EnvironmentVariables[$key] = $Directory
    }
    $child = [Diagnostics.Process]::Start($start)
    try {
        $child.WaitForExit()
        if ($child.ExitCode -ne 0) { throw "$Name failed with exit code $($child.ExitCode)." }
    } finally { $child.Dispose() }
}

if ($env:OS -ne 'Windows_NT' -or -not [Environment]::Is64BitProcess) {
    throw 'Use 64-bit PowerShell on Windows.'
}
if (-not $Artifact -or -not $Sha256) {
    throw 'Specify -Artifact out/dev-<16-hex-id>-qcow2/<name>.qcow2 (or matching -iso/..iso) and -Sha256 from an independent build record. No image selected.'
}
if ($Artifact -cnotmatch '\Aout/dev-[0-9a-f]{16}-(qcow2|iso)/(?:[A-Za-z0-9_][A-Za-z0-9_.-]*/)*[A-Za-z0-9_][A-Za-z0-9_.-]*\.\1\z' -or
    $Artifact -match '(\.\./|\./)' -or $Artifact.Length -gt 512) {
    throw 'Expected only the exact relative path of an os/build.py derivative under out/.'
}
$kind = [IO.Path]::GetExtension($Artifact).Substring(1)
$installer = $kind -eq 'iso'
if ($Sha256 -cnotmatch '\A[0-9a-fA-F]{64}\z') { throw 'Expected one SHA-256 digest.' }
$Sha256 = $Sha256.ToLowerInvariant()
Assert-LocalPath $PSScriptRoot
$helper = Join-Path $PSScriptRoot 'verify_vm_artifact.py'
Assert-LocalPath $helper
$manifest = Join-Path $root $media
if (-not [IO.File]::Exists($manifest)) { throw "Missing $media. Do not use a stock builder image." }
Assert-LocalPath $manifest
if ([IO.FileInfo]::new($manifest).Length -gt 4096) { throw 'Oversized artifact receipt.' }
$record = [IO.File]::ReadAllText($manifest) | ConvertFrom-Json
if ($record.artifact -cne $Artifact -or $record.sha256 -cne $Sha256 -or $record.kind -cne $kind) {
    throw 'Artifact, kind and independently supplied SHA-256 must match the receipt exactly.'
}
$python = (Get-Command python.exe -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
$raw = & $python -I -B $helper --manifest $media
$verified = $LASTEXITCODE -eq 0
$report = $raw | ConvertFrom-Json
if (-not $verified -or $report.ok -ne $true -or $report.status -cne 'header_verified' -or
    $report.sha256_verified -ne $true -or $report.artifact -cne $Artifact -or
    $report.kind -cne $kind -or $report.sha256 -cne $Sha256 -or $report.architecture -cne 'x86_64' -or
    ($installer -and $report.efi_entry -ne $true) -or
    (-not $installer -and ($report.virtual_bytes -le 0 -or $report.virtual_bytes -gt 256GB))) {
    throw "Artifact verification failed: $($report.status). No VM started."
}
$source = Join-Path $root $Artifact
Assert-LocalPath $source
$guestArgs = Get-GuestArguments $installer
Test-Toolset
Write-Output "Integrity checks passed: $Artifact ($Sha256). Architecture and boot not proven."
if (-not $Launch) {
    Write-Output 'DRY RUN: no state created; QEMU and installer not executed.'
    Write-Output ('qemu-system-x86_64.exe ' + ($guestArgs -join ' '))
    return
}

# Deliberately never used as an unattended or remote guest API.
if ($root -ine 'D:\AI-Linux-OS' -or -not [Environment]::UserInteractive -or
    [Console]::IsInputRedirected -or (Test-Path variable:PSSenderInfo)) {
    throw 'Launch only in the local interactive Windows console from D:\AI-Linux-OS.'
}
$drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($root))
$space = if ($installer) { $report.bytes + 48GB } else { [Math]::Max([long]$report.virtual_bytes, [long]$report.bytes) }
if ($drive.AvailableFreeSpace -lt ($space + 2GB)) { throw 'Insufficient free space for an isolated test copy.' }
Write-Output 'Offline test only: 4 virtual CPUs, 8 GiB RAM. Check available memory first.'
Write-Output 'A new private disk and firmware variables will remain in .state after shutdown.'
if ($installer) { Write-Output 'Installer: select ONLY the single empty 48 GiB virtual disk. No unattended install.' }
if ((Read-Host 'Type LAUNCH to open this disposable VM') -cne 'LAUNCH') {
    throw 'Launch cancelled. No run directory created.'
}

# Recheck after the interactive pause, before any new state or tool execution.
Assert-LocalPath $source
Test-Toolset
# Fresh directories and non-overwriting copies only. No guest drive points to the source.
$run = Join-Path $root ('.state\vm-run-' + [Guid]::NewGuid().ToString('N'))
$null = New-Item -ItemType Directory -Path $run -ErrorAction Stop
Assert-LocalPath $run
Write-Output "Private run directory: $run"
$disk = Join-Path $run 'guest.qcow2'
$target = if ($installer) { Join-Path $run 'installer.iso' } else { $disk }
[IO.File]::Copy($source, $target, $false)
if ((Get-Sha $target) -cne $Sha256) { throw 'The disposable copy failed its checksum.' }
foreach ($pair in @(@($code,'code.fd'), @($vars,'vars.fd'))) {
    $original = Join-Path $runtime $pair[0]
    $copy = Join-Path $run $pair[1]
    [IO.File]::Copy($original, $copy, $false)
    if ((Get-Sha $copy) -cne (Get-Sha $original)) { throw 'Firmware copy mismatch.' }
}
([IO.FileInfo]::new((Join-Path $run 'vars.fd'))).IsReadOnly = $false
if ($installer) {
    Invoke-Portable 'qemu-img.exe' @('create','-f','qcow2','guest.qcow2','48G') $run
} else {
    ([IO.FileInfo]::new($disk)).IsReadOnly = $false
}
Invoke-Portable 'qemu-img.exe' @('info','-f','qcow2','guest.qcow2') $run
Invoke-Portable 'qemu-img.exe' @('check','-f','qcow2','guest.qcow2') $run
Invoke-Portable 'qemu-system-x86_64.exe' $guestArgs $run
Write-Output 'QEMU exited. This is not a boot or installation verdict.'
