@echo off
setlocal
if not "%~1"=="" (
    echo Este bot se inicia con ejecutar.bat, sin parametros.
    exit /b 2
)

rem Ejecutar siempre desde la carpeta del proyecto, incluso desde otra unidad.
pushd "%~dp0"
if errorlevel 1 exit /b 1

if not exist "%~dp0.venv\Scripts\python.exe" (
    echo ERROR: No se encuentra el Python del entorno virtual .venv.
    echo Cree el entorno e instale requirements.txt antes de ejecutar el robot.
    pause
    popd
    exit /b 1
)

"%~dp0.venv\Scripts\python.exe" "%~dp0main.py"
set "CODIGO_SALIDA=%ERRORLEVEL%"
if not "%CODIGO_SALIDA%"=="0" (
    echo.
    echo ERROR: SUPERMERCADO termino con codigo %CODIGO_SALIDA%.
    echo Revise el mensaje anterior y el ultimo archivo de la carpeta fallos.
    pause
)
popd
exit /b %CODIGO_SALIDA%
