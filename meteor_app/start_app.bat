@echo off
rem Starts the meteor app: a local web page on this PC (127.0.0.1 only). Close this window to stop the app;
rem a search that is running goes on and is shown again when the app is started anew.
cd /d "%~dp0"
python app.py %*
pause
