@echo off
setlocal
rem Avvia il server locale. La finestra deve restare aperta durante l'uso.
pushd "%~dp0"
if errorlevel 1 exit /b 1
if not exist ".venv\Scripts\python.exe" goto manca_installazione
".venv\Scripts\python.exe" scripts\run.py %*
set "VENA_PW_EXIT=%ERRORLEVEL%"
goto fine
:manca_installazione
echo Eseguire prima installa_windows.cmd.
set "VENA_PW_EXIT=1"
:fine
echo.
if not "%VENA_PW_EXIT%"=="0" echo Avvio non riuscito. Leggere l'errore qui sopra.
pause
popd
exit /b %VENA_PW_EXIT%
