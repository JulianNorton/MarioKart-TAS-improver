@echo off
rem Double-click to start the tool. The first time it makes a private Python environment in the folder .venv next to this file
rem and asks before it downloads anything.
setlocal
title kartsearch
cd /d "%~dp0"
set "PIP_DISABLE_PIP_VERSION_CHECK=1"
set "VENV=%~dp0.venv"
set "VPY=%VENV%\Scripts\python.exe"
set "BUSY=%VENV%\installing.txt"
set "DONE=%VENV%\installed.txt"

rem 64-bit Python 3.12 to 3.14: the pinned packages have ready-built files for these only.
set "FITS=import sys; sys.exit(not ((3, 12) <= sys.version_info < (3, 15) and sys.maxsize > 2**32))"
set "PY="
for %%V in (3.12 3.13 3.14) do if not defined PY py -%%V -c "%FITS%" >nul 2>nul && set "PY=py -%%V"
if not defined PY python -c "%FITS%" >nul 2>nul && set "PY=python"

if not exist "%VENV%" goto make_venv
if exist "%BUSY%" goto half_made
"%VPY%" -c "%FITS%" >nul 2>nul
if errorlevel 1 goto half_made
"%VPY%" -m pip --version >nul 2>nul
if errorlevel 1 goto half_made
goto have_venv

:half_made
if not defined PY goto no_python
echo.
echo The folder .venv is not complete: an earlier start was cut off while it was being made, or it does not work any more.
echo If an installation is still running in another window, close this window and wait for that one.
echo Press a key to remove the folder .venv and make it anew.
pause >nul
rmdir /s /q "%VENV%"
if exist "%VENV%" goto no_remove

:make_venv
if not defined PY goto no_python
echo First start: making a private Python environment in the folder .venv ...
mkdir "%VENV%"
if errorlevel 1 goto no_venv
echo cut off while the environment was made> "%BUSY%"
%PY% -m venv "%VENV%"
if errorlevel 1 goto no_venv
del "%BUSY%"

:have_venv
set "NUMPY="
set "PILLOW="
set "CUPY="
"%VPY%" -c "import numpy" >nul 2>nul && set "NUMPY=1"
"%VPY%" -c "import PIL" >nul 2>nul && set "PILLOW=1"
"%VPY%" -c "import warnings; warnings.filterwarnings('ignore'); import cupy" >nul 2>nul && set "CUPY=1"
fc /b "%~dp0requirements.txt" "%DONE%" >nul 2>nul
if errorlevel 1 goto install
if defined NUMPY if defined CUPY goto run

:install
set "NVIDIA="
nvidia-smi -L >nul 2>nul && set "NVIDIA=1"
if not defined NVIDIA goto no_card

rem Without long path support Windows allows 259 characters for a file, and the longest one in .venv takes 141 of them below this folder.
"%SystemRoot%\System32\reg.exe" query "HKLM\SYSTEM\CurrentControlSet\Control\FileSystem" /v LongPathsEnabled 2>nul | "%SystemRoot%\System32\find.exe" "0x1" >nul && goto path_ok
set "HERE=%~dp0"
if not "%HERE:~116,1%"=="" goto long_path
:path_ok

echo.
if defined CUPY goto small_install
echo The tool needs Python packages that are not installed yet: numpy, pillow, and cupy-cuda12x with Nvidia's CUDA parts.
echo This downloads about 1.7 GB from the internet (the Python Package Index) and needs about 2.6 GB of disk space in the folder .venv.
goto ask_install
:small_install
echo The tool has changed and needs a package that is not installed yet. What you have already is not downloaded again.
:ask_install
set "ANSWER="
set /p "ANSWER=Install them now? [y/N] "
if /i not "%ANSWER%"=="y" goto declined
echo cut off while the packages were installed> "%BUSY%"
"%VPY%" -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 goto pip_failed
del "%BUSY%"
copy /y "%~dp0requirements.txt" "%DONE%" >nul
echo.
echo Installed. Starting the tool ...
goto run

:no_card
echo.
echo No Nvidia graphics card was found (the program nvidia-smi does not answer).
echo Without one the search cannot run. The pages, judging, watching and comparing runs do work.
echo If you have an Nvidia card: install its current driver from nvidia.com and start this file again.
if defined NUMPY if defined PILLOW goto run
echo.
echo The Python packages numpy and pillow are needed in any case (a small download from the Python Package Index).
set "ANSWER="
set /p "ANSWER=Install them now? [y/N] "
if /i not "%ANSWER%"=="y" goto declined
"%VPY%" -m pip install numpy==2.3.5 pillow==12.0.0
if errorlevel 1 goto pip_failed

:run
"%VPY%" -m kartsearch.app %*
if errorlevel 1 goto failed
exit /b 0

:declined
echo.
if not defined NUMPY goto declined_all
if not defined CUPY echo Nothing was installed. The tool starts without the search.
if defined CUPY echo Nothing was installed. What needs the new package does not work until you install it.
if not defined PILLOW echo Videos cannot be exported without the package pillow.
goto run
:declined_all
echo Nothing was installed. The tool cannot start without numpy. Start this file again when you want to install it.
goto halt

:pip_failed
if exist "%BUSY%" del "%BUSY%"
echo.
echo The installation did not work; the lines above say why.
echo Most often there is no internet connection, or a firewall or proxy blocks the Python Package Index (pypi.org).
echo Nothing outside the folder .venv was changed. Start this file again to try again.
goto halt

:long_path
echo.
echo The path of this folder is too long for Windows to hold the packages: move the folder to a shorter place,
echo for example C:\kartsearch, and start this file again. Nothing was downloaded.
goto halt

:no_python
echo.
echo A 64-bit Python 3.12, 3.13 or 3.14 was not found on this computer (the tool was tested with 3.12).
echo Get 3.12 from https://www.python.org/downloads/ (in the installer, tick "Add python.exe to PATH"), then start this file again.
goto halt

:no_remove
echo.
echo The folder .venv could not be removed. Close other windows of the tool, or remove the folder yourself, then start this file again.
goto halt

:no_venv
echo.
echo The private Python environment could not be made (see the lines above). Is this folder write-protected?
goto halt

:failed
echo.
echo The tool ended with an error; the lines above say why.

:halt
echo.
pause
exit /b 1
