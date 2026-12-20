@echo off
setlocal
for %%I in ("%~dp0..") do set "ODA_DEV_ROOT=%%~fI"
set "ODA_DEV_DATA=%ODA_DEV_ROOT%\_work\unified_development_profile"
set "ODA_ROOT=%ODA_DEV_DATA%\ODA"
set "APPDATA=%ODA_DEV_DATA%\roaming"
set "LOCALAPPDATA=%ODA_DEV_DATA%\local"
set "USERPROFILE=%ODA_DEV_DATA%\profile"
if not exist "%ODA_DEV_ROOT%\dist\LightEye\LightEye.exe" (
  echo Development build is missing. Run: python build.py --skip-installer
  exit /b 1
)
if not exist "%APPDATA%" mkdir "%APPDATA%"
if not exist "%LOCALAPPDATA%" mkdir "%LOCALAPPDATA%"
if not exist "%USERPROFILE%" mkdir "%USERPROFILE%"
"%ODA_DEV_ROOT%\dist\LightEye\LightEye.exe" --no-splash
endlocal
