@echo off
chcp 65001 >nul
echo === Build DOCS Loader ===
echo.

pip install pyinstaller

pyinstaller --noconfirm --onedir --console ^
    --add-data "templates;templates" ^
    --add-data "static;static" ^
    --add-data "cafap_template;cafap_template" ^
    --hidden-import=jinja2 ^
    --hidden-import=flask ^
    --hidden-import=engineio.async_drivers.threading ^
    --name "DocsLoader" ^
    app.py

echo.
echo === Done! ===
echo Result: dist\DocsLoader\DocsLoader.exe
echo Copy database.db and chromium_131 folder to dist\DocsLoader\
pause
