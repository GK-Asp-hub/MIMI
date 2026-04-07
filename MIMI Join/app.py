"""
MIMI Parser — точка входа.

Вся логика вынесена в blueprints/.
Этот файл только инициализирует Flask и регистрирует модули.
"""

import os
import sys
import webbrowser

from flask import Flask

# ── Базовая директория (для PyInstaller) ──
if getattr(sys, 'frozen', False):
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

os.chdir(BASE_DIR)

# ── Flask ──
app = Flask(
    __name__,
    template_folder=os.path.join(BASE_DIR, 'templates'),
    static_folder=os.path.join(BASE_DIR, 'static')
)
app.config['MAX_CONTENT_LENGTH'] = 50 * 1024 * 1024  # 50MB

# ── Регистрация Blueprints ──
from blueprints.progress_bp import progress_bp
from blueprints.auth_bp import auth_bp
from blueprints.auto_loader_bp import auto_loader_bp, load_auto_settings, get_auto_state
from blueprints.manual_loader_bp import manual_bp
from blueprints.cache_bp import cache_bp
from blueprints.errors_bp import errors_bp
from blueprints.delete_bp import delete_bp

app.register_blueprint(progress_bp)
app.register_blueprint(auth_bp)
app.register_blueprint(auto_loader_bp)
app.register_blueprint(manual_bp)
app.register_blueprint(cache_bp)
app.register_blueprint(errors_bp)
app.register_blueprint(delete_bp)


if __name__ == '__main__':
    load_auto_settings()

    port = 5000
    print(f'\n  MIMI Parser — веб-интерфейс')
    print(f'  Откройте в браузере: http://localhost:{port}\n')

    webbrowser.open(f'http://localhost:{port}')
    app.run(host='127.0.0.1', port=port, debug=False, threaded=True)
