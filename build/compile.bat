@echo off
setlocal EnableExtensions
chcp 65001 >nul
title Compilation - La Plume Lumineuse 3
cd /d "%~dp0.."

rem ================================================================
rem  La Plume Lumineuse 3 - construction de l'installateur
rem   1. Python 3.12 integre (build\python) + dependances de base
rem   2. Lanceur "La Plume Lumineuse.exe" (PyInstaller)
rem   3. Installateur Inno Setup (installer\Output)
rem  Le moteur de voix clonee (Chatterbox, ~3 Go) n'est PAS inclus :
rem  il s'installe a la demande dans ce Python integre.
rem ================================================================

set "ROOT=%CD%"
set "PYVER=3.12.10"
set "EMBED=%ROOT%\build\python"
set "WORK=%ROOT%\build\_work"
set "DIST=%ROOT%\build\dist"
set "ISCC="

for %%P in ("%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe") do (
    if exist "%%~P" set "ISCC=%%~P"
)
if not defined ISCC goto no_inno

where python >nul 2>nul || goto no_python
python -c "import PyInstaller" >nul 2>nul || (
    echo  PyInstaller absent : installation...
    python -m pip install --quiet pyinstaller || goto failed
)

echo.
echo  [1/3] Python integre %PYVER%
if exist "%EMBED%\python.exe" (
    echo        deja pret : %EMBED%
) else (
    if not exist "%WORK%" mkdir "%WORK%"
    "%SystemRoot%\System32\curl.exe" -fsSL -o "%WORK%\python-embed.zip" "https://www.python.org/ftp/python/%PYVER%/python-%PYVER%-embed-amd64.zip" || goto failed
    if not exist "%EMBED%" mkdir "%EMBED%"
    "%SystemRoot%\System32\tar.exe" -xf "%WORK%\python-embed.zip" -C "%EMBED%" || goto failed
    rem Activer "import site" pour que pip et site-packages fonctionnent
    powershell -NoProfile -Command "(Get-Content '%EMBED%\python312._pth') -replace '^#import site','import site' | Set-Content '%EMBED%\python312._pth'"
    "%SystemRoot%\System32\curl.exe" -fsSL -o "%WORK%\get-pip.py" "https://bootstrap.pypa.io/get-pip.py" || goto failed
    "%EMBED%\python.exe" "%WORK%\get-pip.py" --no-warn-script-location --quiet || goto failed
)
echo        dependances de base...
"%EMBED%\python.exe" -m pip install --quiet --no-warn-script-location -r "%ROOT%\requirements.txt" || goto failed

echo.
echo  [2/3] Lanceur
if not exist "%DIST%" mkdir "%DIST%"
set "CSC=%SystemRoot%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if exist "%CSC%" (
    "%CSC%" /nologo /target:winexe /optimize+ /win32icon:"%ROOT%\assets\icon.ico" /out:"%DIST%\La Plume Lumineuse.exe" "%ROOT%\build\launcher.cs" || goto failed
) else (
    python -m PyInstaller --noconfirm --onefile --windowed --name "La Plume Lumineuse" ^
        --icon "%ROOT%\assets\icon.ico" --distpath "%DIST%" --workpath "%WORK%\pyi" ^
        --specpath "%WORK%" "%ROOT%\build\launcher.py" || goto failed
)

echo.
echo  [3/3] Installateur
"%ISCC%" "%ROOT%\installer\LaPlumeLumineuse3.iss" || goto failed

echo.
echo  ================================================================
echo   TERMINE : installer\Output\LaPlumeLumineuse3_Installateur.exe
echo  ================================================================
if "%~1"=="" pause
exit /b 0

:no_inno
echo  [ERREUR] Inno Setup 6 introuvable. Installez-le depuis https://jrsoftware.org
if "%~1"=="" pause
exit /b 1

:no_python
echo  [ERREUR] Python introuvable dans le PATH (necessaire pour PyInstaller).
if "%~1"=="" pause
exit /b 1

:failed
echo  [ERREUR] La compilation a echoue (voir le message ci-dessus).
if "%~1"=="" pause
exit /b 1
