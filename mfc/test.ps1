param([string]$PgBin = "$env:ProgramFiles\PostgreSQL\16\bin")
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$root = Join-Path $env:TEMP ("dbmt-" + [guid]::NewGuid())
$cluster = Join-Path $root "pg"
$port = Get-Random -Minimum 28000 -Maximum 45000
function Invoke-PgTool([string]$tool, [string[]]$arguments) {
    & "$PgBin\$tool.exe" @arguments
    if ($LASTEXITCODE) { throw "$tool failed ($LASTEXITCODE)" }
}
New-Item -Type Directory $root | Out-Null
try {
    $env:DBMT_TEST_SOURCE_PORT = "$port"
    $env:DBMT_TEST_TARGET_PORT = "$port"
    $env:DBMT_TEST_PASSWORD = [guid]::NewGuid().ToString()
    $env:PGPASSWORD = $env:DBMT_TEST_PASSWORD
    $env:PGCLIENTENCODING = "UTF8"
    $env:DBMT_TEST_PASSWORD | Set-Content -Encoding ascii "$root\pgpass"
    Invoke-PgTool initdb @("-N","-U","dbmt","--locale=C","--encoding=UTF8","--auth=scram-sha-256","--pwfile=$root\pgpass","-D",$cluster)
    Invoke-PgTool pg_ctl @("-D",$cluster,"-l","$root\server.log","-o","-h 127.0.0.1 -p $port","-w","start")
    $opts = @("-h","127.0.0.1","-p","$port","-U","dbmt")
    foreach($db in "dbmt_source","dbmt_target","dbmt_restore") {
        Invoke-PgTool createdb ($opts + $db)
    }
    Invoke-PgTool psql ($opts + @("-X","-d","dbmt_source","-v","ON_ERROR_STOP=1","-f","fixtures/source.sql"))
    & "$PSScriptRoot\test-ui.ps1"
    & ".\build\tests.exe" "$root\data"
    if ($LASTEXITCODE) { throw "Migration tests failed" }
    foreach($db in "dbmt_target","dbmt_restore") {
        $rows = Invoke-PgTool psql ($opts + @("-X","-d",$db,"-Atc","SELECT count(*) FROM partition_table_info"))
        if ($rows -ne '5') { throw "Metadata mismatch in $db" }
    }
} finally {
    if (Test-Path "$cluster\postmaster.pid") {
        Invoke-PgTool pg_ctl @("-D",$cluster,"-m","fast","-w","stop")
    }
    Remove-Item -LiteralPath $root -Recurse -Force
}
