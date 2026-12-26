$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$env:VSLANG = '1033'
$lib = Join-Path $env:VCPKG_ROOT 'installed\x64-windows-static'
$core = 'build\core'
New-Item -ItemType Directory -Force $core | Out-Null
Remove-Item build\core_digest.h,build\protection.json -Force -ErrorAction SilentlyContinue
$lyra = Join-Path $env:LYRA_HOME 'bin\lyra.exe'
$clang = Join-Path $env:LYRA_LLVM_BIN 'clang-cl.exe'
function Check-Tool($file, $expected) {
    if ((Get-FileHash -LiteralPath $file).Hash -ne $expected) { throw "Tool integrity check failed: $file" }
}
$manifest = Join-Path $env:LYRA_HOME 'MANIFEST.json'
Check-Tool $manifest '881a14904030abc388598d204cf140b7a6700da533724583ea520278360de56a'
foreach ($binary in (Get-Content $manifest -Raw | ConvertFrom-Json).binaries) {
    Check-Tool (Join-Path $env:LYRA_HOME "bin\$($binary.name)") $binary.sha256
}
Check-Tool $clang '520e2e0782afce4776f43f9309995fc79be762923487f2fc4b2978bb716566cc'
Check-Tool (Join-Path $env:LYRA_LLVM_BIN 'llc.exe') '561a544eae4eee97c8241ba376521fdba6561dda1e1772b3f9062fe15b510475'
$compiler = "$core\clang-cl.exe"
Copy-Item $clang $compiler -Force
& editbin.exe /NOLOGO /STACK:16777216 $compiler
if ($LASTEXITCODE) { throw 'Cannot configure compiler stack' }
$resource = Join-Path (Split-Path $env:LYRA_LLVM_BIN) 'lib\clang\23'
$metrics = @{}
$objects = @()
foreach ($name in 'domain','archive','migration','core','common') {
    $obj = "$core\$name.obj"
    $objects += $obj
    Remove-Item $obj -Force -ErrorAction SilentlyContinue
    $log = "$core\$name.log"
    $inputIR = "$core\$name.ll"
    $protectedIR = "$core\$name.protected.ll"
    & $compiler "/clang:-resource-dir=$resource" /nologo /std:c++17 /O2 /MT /EHsc /utf-8 /DNDEBUG /DNOMINMAX /D_WIN32_WINNT=0x0603 /DWINVER=0x0603 "/I$lib\include" /clang:-S /clang:-emit-llvm "$name.cpp" "/Fo$inputIR"
    if ($LASTEXITCODE) { throw "Compile failed: $name" }
    $argsList = @('ir','--opaque-symbols','--constant-blind','--shuffle-blocks','--string-enc',
        '--input',$inputIR,'--output',$protectedIR)
    $command = ($argsList | ForEach-Object { '"' + $_ + '"' }) -join ' '
    $job = Start-Process $lyra -ArgumentList $command -Wait -PassThru -NoNewWindow -RedirectStandardOutput $log -RedirectStandardError "$log.err"
    $text = [string](Get-Content $log -Raw -Encoding UTF8) + (Get-Content "$log.err" -Raw -Encoding UTF8)
    Write-Output "$name $text"
    if ($job.ExitCode -ne 0 -or !(Test-Path $protectedIR)) { throw "Lyra failed: $name" }
    $stats = @{}
    foreach ($pass in 'Renamed','Blinded','Shuffled','Encrypted') {
        $stats[$pass] = [int][regex]::Match($text,"$pass (\d+)").Groups[1].Value
    }
    if ($stats.Renamed + $stats.Blinded + $stats.Shuffled -eq 0) { throw "No transformation: $name" }
    & "$env:LYRA_LLVM_BIN\llc.exe" -filetype=obj $protectedIR -o $obj
    if ($LASTEXITCODE) { throw "Object generation failed: $name" }
    $metrics[$name]=$stats
}
& link.exe /NOLOGO /DLL /MACHINE:X64 /SUBSYSTEM:WINDOWS,6.03 /DYNAMICBASE /NXCOMPAT /OPT:REF /OPT:ICF /OUT:build\DBMTCore.dll /IMPLIB:build\core\DBMTCore.lib @objects "/LIBPATH:$lib\lib" pq.lib pgcommon.lib pgport.lib libssl.lib libcrypto.lib ws2_32.lib secur32.lib crypt32.lib bcrypt.lib wldap32.lib iphlpapi.lib userenv.lib advapi32.lib shell32.lib user32.lib
if ($LASTEXITCODE) { throw 'Core link failed' }
$hash = (Get-FileHash build\DBMTCore.dll).Hash
$bytes = [regex]::Matches($hash,'..') | ForEach-Object { "0x$($_.Value)" }
"constexpr unsigned char expectedDigest[] = { $($bytes -join ',') };" | Set-Content build\core_digest.h -Encoding ascii
@{dll=$hash;lyra='0.3.0';units=$metrics} | ConvertTo-Json -Depth 4 | Set-Content build\protection.json -Encoding ascii
