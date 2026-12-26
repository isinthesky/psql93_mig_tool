@echo off
setlocal
cd /d "%~dp0"
if not defined LYRA_HOME exit /b 2
if not defined LYRA_LLVM_BIN exit /b 2
if not defined VSCMD_ARG_TGT_ARCH call "%~2Auxiliary\Build\vcvars64.bat"
set "VCPKG_ROOT=%~1"
if not exist "%VCPKG_ROOT%\installed\x64-windows-static\include\nlohmann\json.hpp" exit /b 3
powershell.exe -NoProfile -ExecutionPolicy Bypass -File build-core.ps1
exit /b %errorlevel%
