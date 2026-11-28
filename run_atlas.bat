@echo off
REM Start MANU Code Atlas (web server + worker) on http://127.0.0.1:8642
cd /d "%~dp0"
python manage.py atlas_serve %*
