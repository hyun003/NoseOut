@echo off
chcp 65001 >nul
setlocal
rem NoseOut first-run helper for the public package. Saved as UTF-8 without BOM, CRLF.
rem python314.dll itself needs the Microsoft VC++ runtime, so NoseOut.exe cannot report a missing runtime.
rem It checks that the same five files as runtime_setup.py exist. NoseOut.exe checks their versions and prepares the NumPy alias.
rem Keep comments ASCII: cmd misplaces line offsets after some long UTF-8 comment lines.
set "NOSEOUT_SYS=%SystemRoot%\System32"
set "NOSEOUT_MISSING="
for %%D in (vcruntime140.dll vcruntime140_1.dll msvcp140.dll msvcp140_1.dll msvcp140_2.dll) do if not exist "%NOSEOUT_SYS%\%%D" set "NOSEOUT_MISSING=1"
if defined NOSEOUT_MISSING goto need_runtime
start "" "%~dp0NoseOut.exe"
exit /b 0

:need_runtime
echo.
echo NoseOut에 필요한 Microsoft Visual C++ v14 Redistributable ^(x64^)가 설치되어 있지 않거나 일부가 빠져 있습니다.
echo Microsoft 안내 페이지에서 X64 파일을 받아 설치하세요.
echo   https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist
echo 설치한 뒤 이 파일이나 NoseOut.exe를 다시 실행하세요.
echo 안내 페이지를 브라우저로 엽니다.
echo.
start "" "https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist"
pause
exit /b 1
