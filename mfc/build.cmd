@echo off
setlocal
cd /d "%~dp0"
if "%~1"=="" (set "DBMT_VCPKG=%VCPKG_ROOT%") else (set "DBMT_VCPKG=%~f1")
if not exist "%DBMT_VCPKG%\vcpkg.exe" exit /b 2
for /f "usebackq tokens=*" %%i in (`"%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe" -latest -products * -requires Microsoft.VisualStudio.Component.VC.ATLMFC -property installationPath`) do set "VSROOT=%%i"
if not defined VSROOT exit /b 3
call "%VSROOT%\VC\Auxiliary\Build\vcvars64.bat" || exit /b 1
set "VCPKG_ROOT=%DBMT_VCPKG%"
"%VCPKG_ROOT%\vcpkg.exe" install libpq[core,openssl]:x64-windows-static sqlite3:x64-windows-static nlohmann-json:x64-windows-static || exit /b 1
msbuild DBMigrationTool.sln /p:Configuration=Release /p:Platform=x64 /m /v:minimal || exit /b 1
set "APP=build\DBMigrationTool-MFC.exe"
dumpbin /imports "%APP%" > build\imports.txt || exit /b 1
dumpbin /imports build\DBMTCore.dll >> build\imports.txt || exit /b 1
dumpbin /exports build\DBMTCore.dll > build\exports.txt || exit /b 1
findstr /c:"dbmt_execute_v1" build\exports.txt >nul || exit /b 4
findstr /i /r "\.dll$" build\imports.txt
findstr /i "vcruntime msvcp140 mfc140 ucrtbase api-ms-win-crt libpq.dll libssl libcrypto sqlite3.dll WebView2 bcryptprimitives" build\imports.txt >nul && exit /b 4
start "" /wait "%APP%" /smoke
if not "%errorlevel%"=="0" exit /b 5
if /i not "%~2"=="test" exit /b 0
set "DEPS=%VCPKG_ROOT%\installed\x64-windows-static"
cl /nologo /EHsc /utf-8 /std:c++17 /MT /DNOMINMAX /D_WIN32_WINNT=0x0603 /I"%DEPS%\include" /Fo:build\tests.obj /Fe:build\tests.exe tests.cpp build\obj\common.obj build\obj\storage.obj build\obj\core_client.obj build\obj\errors.obj build\core\domain.obj build\core\archive.obj /link /LIBPATH:"%DEPS%\lib" pq.lib pgcommon.lib pgport.lib sqlite3.lib libssl.lib libcrypto.lib ws2_32.lib secur32.lib crypt32.lib bcrypt.lib wldap32.lib iphlpapi.lib userenv.lib advapi32.lib shell32.lib user32.lib || exit /b 6
powershell.exe -NoProfile -ExecutionPolicy Bypass -File test.ps1
exit /b %errorlevel%
