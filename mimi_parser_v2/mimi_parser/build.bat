@echo off
chcp 65001 >nul
echo === Build MIMI Parser ===
echo.

pip install pyinstaller

pyinstaller --noconfirm --onedir --console ^
    --add-data "templates;templates" ^
    --add-data "static;static" ^
    --add-data "cafap_template;cafap_template" ^
    --add-data "core;core" ^
    --add-data "dictionaries;dictionaries" ^
    --add-data "services;services" ^
    --add-data "blueprints;blueprints" ^
    --hidden-import=jinja2 ^
    --hidden-import=flask ^
    --hidden-import=engineio.async_drivers.threading ^
    --hidden-import=core.progress ^
    --hidden-import=core.ticket_api ^
    --hidden-import=core.auth ^
    --hidden-import=core.db ^
    --hidden-import=core.exceptions ^
    --collect-submodules=dictionaries ^
    --collect-submodules=services ^
    --collect-submodules=blueprints ^
    --name "MIMIParser" ^
    app.py

echo.
echo === Done! ===
echo Result: dist\MIMIParser\MIMIParser.exe
echo Copy data\ folder and chromium_131\ folder to dist\MIMIParser\
pause
