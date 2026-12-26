param([Parameter(Mandatory=$true)][string]$VcpkgRoot)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$folder = "build\DBMigrationTool-MFC-x64"
$licenses = "$folder\licenses"
New-Item -Path $licenses -ItemType Directory -Force | Out-Null
Copy-Item "build\DBMigrationTool-MFC.exe" $folder
Copy-Item "..\docs\mfc.md" "$folder\README.md"
Copy-Item "..\docs\mfc.png" $folder
Copy-Item "..\LICENSE" $licenses
foreach ($lib in "libpq","openssl","sqlite3","nlohmann-json") {
    Copy-Item "$VcpkgRoot\installed\x64-windows-static\share\$lib\copyright" "$licenses\$lib.txt"
}
Compress-Archive -Path "$folder\DBMigrationTool-MFC.exe","$folder\README.md","$folder\mfc.png",$licenses -DestinationPath "$folder.zip" -Force
Get-FileHash "$folder.zip","$folder\DBMigrationTool-MFC.exe" | Format-List
