@echo off
cd /d "%~dp0"
py -3 -m venv entorno || goto error
entorno\Scripts\python -m pip install -r requirements.txt || goto error
echo.
echo Listo. Ahora abre ABRIR.bat
pause
exit /b 0
:error
echo.
echo No se pudo instalar. Revisa que Python este instalado desde python.org
pause
exit /b 1
