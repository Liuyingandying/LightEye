@echo off
setlocal
pushd "%~dp0.."
set "PY=%LIGHTEYE_PYTHON%"
if not defined PY set "PY=python"
"%PY%" -X utf8 tools/check_release_consistency.py --source-only || exit /b 1
"%PY%" -X utf8 docs/report/verify_results.py || exit /b 1
"%PY%" -X utf8 -m pytest -q -rs
set "RC=%ERRORLEVEL%"
popd
exit /b %RC%
