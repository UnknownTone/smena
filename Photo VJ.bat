@echo off
cd /d "%~dp0"
start "Photo VJ" /min python app\photo_vj.py %*
