@echo off
setlocal
for %%I in ("%~dp0..") do set "LIGHTEYE_REPO=%%~fI"
set "PY=%LIGHTEYE_PYTHON%"
if not defined PY set "PY=python"
"%PY%" -X utf8 "%LIGHTEYE_REPO%\tools\release_deploy.py" %*
exit /b %ERRORLEVEL%
