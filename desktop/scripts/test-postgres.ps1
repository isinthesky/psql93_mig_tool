param(
    [string]$PostgresBin = "$env:ProgramFiles\PostgreSQL\16\bin"
)

$ErrorActionPreference = 'Stop'

function Invoke-CheckedProgram([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Program failed (exit $LASTEXITCODE)."
    }
}

function Get-LoopbackPort {
    $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, 0)
    try {
        $listener.Start()
        return $listener.LocalEndpoint.Port
    } finally {
        $listener.Stop()
    }
}

function Start-TestCluster([string]$Data, [int]$Port, [string[]]$Databases) {
    Invoke-CheckedProgram "$PostgresBin\initdb.exe" @(
        '-D', $Data, '-N', '-U', 'dbmt', '--locale=C', '--encoding=UTF8',
        '--auth=scram-sha-256', "--pwfile=$passwordFile"
    ) | Out-Null
    Invoke-CheckedProgram "$PostgresBin\pg_ctl.exe" @(
        '-D', $Data, '-l', "$Data\server.log", '-o', "-h 127.0.0.1 -p $Port", '-w', 'start'
    )
    $connection = @('-w', '-h', '127.0.0.1', '-p', "$Port", '-U', 'dbmt')
    foreach ($database in $Databases) {
        Invoke-CheckedProgram "$PostgresBin\createdb.exe" ($connection + $database)
    }
    Invoke-CheckedProgram "$PostgresBin\psql.exe" ($connection + @(
        '-X', '-d', 'postgres', '-Atc', 'SHOW server_version'
    ))
}

$saved = @{}
foreach ($key in @(
    'DBMT_TEST_PASSWORD', 'DBMT_TEST_SOURCE_PORT', 'DBMT_TEST_TARGET_PORT',
    'PGPASSWORD', 'PGHOSTADDR', 'PGSERVICE', 'PGOPTIONS', 'PGSSLMODE'
)) {
    $saved[$key] = [Environment]::GetEnvironmentVariable($key)
}
$path = Join-Path ([IO.Path]::GetTempPath()) ("dbmt-postgres-" + [guid]::NewGuid())
$root = (New-Item -ItemType Directory -Path $path).FullName
$passwordFile = Join-Path $root 'password'
try {
    $bytes = [byte[]]::new(32)
    $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $rng.GetBytes($bytes)
    } finally {
        $rng.Dispose()
    }
    $env:DBMT_TEST_PASSWORD = [BitConverter]::ToString($bytes).Replace('-', '')
    [IO.File]::WriteAllText($passwordFile, $env:DBMT_TEST_PASSWORD, [Text.Encoding]::ASCII)
    $env:PGHOSTADDR = '127.0.0.1'
    $env:PGSERVICE = $null
    $env:PGOPTIONS = $null
    $env:PGSSLMODE = 'disable'
    $env:PGPASSWORD = $env:DBMT_TEST_PASSWORD
    $env:DBMT_TEST_SOURCE_PORT = Get-LoopbackPort
    Start-TestCluster "$root\source" $env:DBMT_TEST_SOURCE_PORT @('dbmt_source')
    $env:DBMT_TEST_TARGET_PORT = Get-LoopbackPort
    Start-TestCluster "$root\target" $env:DBMT_TEST_TARGET_PORT @(
        'dbmt_target', 'dbmt_restore', 'dbmt_schema'
    )
    [IO.File]::Delete($passwordFile)
    $env:PGPASSWORD = $null
    Push-Location -LiteralPath (Join-Path $PSScriptRoot '..')
    try {
        Invoke-CheckedProgram 'cargo.exe' @(
            'test', '--release', '--locked', '--', '--ignored', '--test-threads=1'
        )
    } finally {
        Pop-Location
    }
} finally {
    foreach ($key in $saved.Keys) {
        [Environment]::SetEnvironmentVariable($key, $saved[$key])
    }
    $stopped = $true
    foreach ($data in @("$root\source", "$root\target")) {
        if (Test-Path -LiteralPath "$data\postmaster.pid") {
            try {
                Invoke-CheckedProgram "$PostgresBin\pg_ctl.exe" @(
                    '-D', $data, '-m', 'immediate', '-w', 'stop'
                )
            } catch {
                $stopped = $false
                Write-Warning "Could not stop the test cluster at $data."
            }
        }
    }
    if (-not $stopped) {
        [IO.File]::Delete($passwordFile)
        throw "Could not confirm shutdown. Test data retained at $root."
    }
    Remove-Item -LiteralPath $root -Recurse -Force
}
