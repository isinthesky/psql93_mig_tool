$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$version = (Get-Item build\DBMigrationTool-MFC.exe).VersionInfo.ProductVersion
$setup = Get-Item "build\DBMigrationTool-MFC-Setup-$version.exe"
$registry = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{B5509D6A-A79E-4F36-A7A4-D76F38CD02AE}_is1'
if (Test-Path $registry) { throw "Use a test account without an existing MFC installation" }
$dir = Join-Path $env:TEMP ("dbmt-install-" + [guid]::NewGuid())
$exe = Join-Path $dir 'DBMigrationTool-MFC.exe'
$dll = Join-Path $dir 'DBMTCore.dll'
$uninstall = Join-Path $dir 'unins000.exe'
function Invoke-CheckedProcess($file, $options) {
    $proc = Start-Process -FilePath $file -ArgumentList $options -PassThru
    if (!$proc.WaitForExit(60000)) { throw "Timeout running $file" }
    if ($proc.ExitCode -ne 0) { throw "$file returned $($proc.ExitCode)" }
}
try {
    Invoke-CheckedProcess $setup.FullName "/VERYSILENT /NORESTART /SUPPRESSMSGBOXES /NOICONS /DIR=`"$dir`""
    if ((Get-FileHash $exe).Hash -ne (Get-FileHash build\DBMigrationTool-MFC.exe).Hash) { throw "Payload mismatch" }
    if ((Get-ItemProperty $registry).DisplayVersion -ne $version) { throw "Version mismatch" }
    if ((Get-FileHash $dll).Hash -ne (Get-FileHash build\DBMTCore.dll).Hash) { throw "DLL mismatch" }
    Invoke-CheckedProcess $exe "/smoke"
    Move-Item $dll "$dll.original"
    try {
        foreach ($case in "missing","changed") {
            if ($case -eq "changed") {
                Copy-Item "$dll.original" $dll
                [IO.File]::AppendAllText($dll,"test")
            }
            $process = Start-Process $exe -ArgumentList "/smoke" -Wait -PassThru
            if ($process.ExitCode -ne 1) { throw "Unexpected exit for $case DLL" }
            Write-Output "$case DLL correctly rejected"
        }
    } finally {
        Move-Item "$dll.original" $dll -Force
    }
    Invoke-CheckedProcess $exe "/smoke"
    Write-Output "Installed $version, verified payload and smoke"
} finally {
    if (Test-Path $uninstall) {
        Invoke-CheckedProcess $uninstall "/VERYSILENT /NORESTART /SUPPRESSMSGBOXES"
    }
}
if ((Test-Path $dll) -or (Test-Path $exe) -or (Test-Path $registry)) { throw "Uninstall incomplete" }
Write-Output "Uninstall ok"
