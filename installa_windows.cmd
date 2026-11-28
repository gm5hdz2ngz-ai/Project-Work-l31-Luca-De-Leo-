@echo off
setlocal
rem Installa soltanto il Project Work nella cartella che contiene questo file.
pushd "%~dp0"
if errorlevel 1 exit /b 1
where py >nul 2>nul
if not errorlevel 1 goto usa_py
where python >nul 2>nul
if not errorlevel 1 goto usa_python
echo Python non trovato. Installare Python 3.11 o superiore e riaprire questo file.
set "VENA_PW_EXIT=1"
goto fine
:usa_py
py -3 scripts\install.py %*
set "VENA_PW_EXIT=%ERRORLEVEL%"
goto fine
:usa_python
python scripts\install.py %*
set "VENA_PW_EXIT=%ERRORLEVEL%"
:fine
echo.
if not "%VENA_PW_EXIT%"=="0" echo Installazione non completata. Leggere l'errore qui sopra.
if "%VENA_PW_EXIT%"=="0" echo Installazione completata. Usare avvia_windows.cmd per avviare l'app.
pause
popd
exit /b %VENA_PW_EXIT%
