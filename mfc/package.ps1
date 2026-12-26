param([Parameter(Mandatory=$true)][string]$VcpkgRoot)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$proof = Get-Content build\protection.json -Raw | ConvertFrom-Json
if ($proof.dll -ne (Get-FileHash build\DBMTCore.dll).Hash) { throw "Protected core hash mismatch" }
$smoke = Start-Process -FilePath ".\build\DBMigrationTool-MFC.exe" -ArgumentList "/smoke" -Wait -PassThru
if ($smoke.ExitCode -ne 0) { throw "EXE and DLL smoke failed" }
$folder = "build\DBMigrationTool-MFC-x64"
$licenses = "$folder\licenses"
New-Item -Path $licenses -ItemType Directory -Force | Out-Null
Copy-Item "build\DBMigrationTool-MFC.exe","build\DBMTCore.dll" $folder
Copy-Item "..\docs\mfc.md" "$folder\README.md"
Copy-Item "..\docs\mfc.png","..\docs\mfc-errors.png" $folder
Copy-Item "..\LICENSE" $licenses
foreach ($lib in "libpq","openssl","sqlite3","nlohmann-json") {
    Copy-Item "$VcpkgRoot\installed\x64-windows-static\share\$lib\copyright" "$licenses\$lib.txt"
}
Compress-Archive -Path "$folder\DBMigrationTool-MFC.exe","$folder\DBMTCore.dll","$folder\README.md","$folder\mfc.png","$folder\mfc-errors.png",$licenses -DestinationPath "$folder.zip" -Force
Get-FileHash "$folder.zip","$folder\DBMigrationTool-MFC.exe","$folder\DBMTCore.dll" | Format-List
$compiler = @(
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (!$compiler) { throw "Inno Setup 6 is required" }
& $compiler /Qp installer.iss
if ($LASTEXITCODE) { throw "Installer build failed" }
$version = (Get-Item "$folder\DBMigrationTool-MFC.exe").VersionInfo.ProductVersion
$setup = Get-Item "build\DBMigrationTool-MFC-Setup-$version.exe"
if ($setup.VersionInfo.ProductVersion.Trim() -ne $version) { throw "Installer version mismatch" }
Get-FileHash $setup.FullName | Format-List
