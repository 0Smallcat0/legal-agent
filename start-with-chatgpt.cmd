@echo off
rem Opens the assistant in the browser. Answers come from your own ChatGPT plan through the Codex CLI.
cd /d "%~dp0"
set LEGAL_AGENT_PROVIDER=codex
set LEGAL_AGENT_OPEN_BROWSER=1
python -X utf8 app.py
pause
