@echo off
rem Coraline Wii AIO Tool (viewer + level editor) for an extracted copy of the game.
rem Drag your extracted game folder onto this file, or double-click it and pick the folder.
setlocal
set "PY=py -3"
where python >nul 2>nul && set "PY=python"
%PY% -I "%~dp0tools\coraline_app.py" %*
if errorlevel 1 pause
