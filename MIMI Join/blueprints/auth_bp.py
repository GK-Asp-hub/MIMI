"""
Blueprint: авторизация ДОКС + ЦАФАП.

Роуты:
    GET  /api/auth/status  — статус авторизации
    POST /api/auth/docs    — логин ДОКС
    POST /api/auth/cafap   — логин ЦАФАП
"""

import os

from flask import Blueprint, request, jsonify

from core.auth import get_token_with_credentials, get_token, check_token
from core.db import UserDataBase, CafapUser
from core.exceptions import AuthError

auth_bp = Blueprint('auth', __name__)


@auth_bp.route('/api/auth/status')
def auth_status():
    user_db = UserDataBase()
    info = user_db.get_info_or_create_user()

    cafap_user = CafapUser()
    cafap_info = cafap_user.get_auth()

    docs_ok = False
    if info:
        try:
            token = get_token()
            check_token(token)
            docs_ok = True
        except Exception:
            pass

    cafap_ok = cafap_info is not None

    # Получаем состояние автозагрузки
    try:
        from blueprints.auto_loader_bp import get_auto_state
        auto_state = get_auto_state()
    except Exception:
        auto_state = {}

    return jsonify({
        'os_user': os.getlogin(),
        'docs': {
            'authenticated': docs_ok,
            'login': info[0] if info else None
        },
        'cafap': {
            'authenticated': cafap_ok,
            'login': cafap_info.get('user') if cafap_info else None
        },
        'portal': {
            'authenticated': True
        },
        'auto_download': auto_state,
    })


@auth_bp.route('/api/auth/docs', methods=['POST'])
def auth_docs():
    data = request.json
    login = data.get('login', '')
    password = data.get('password', '')

    if not login or not password:
        return jsonify({'error': 'Введите логин и пароль'}), 400

    try:
        get_token_with_credentials(login, password)
        return jsonify({'success': True, 'message': 'Авторизация в ДОКС успешна!'})
    except AuthError:
        return jsonify({'error': 'Неверный логин или пароль ДОКС'}), 401
    except Exception as err:
        return jsonify({'error': f'Ошибка подключения: {err}'}), 500


@auth_bp.route('/api/auth/cafap', methods=['POST'])
def auth_cafap():
    data = request.json
    login = data.get('login', '')
    password = data.get('password', '')

    if not login or not password:
        return jsonify({'error': 'Введите логин и пароль'}), 400

    try:
        cafap_user = CafapUser()
        cafap_user.update_user(login, password)
        return jsonify({'success': True, 'message': 'Данные ЦАФАП сохранены!'})
    except Exception as err:
        return jsonify({'error': f'Ошибка: {err}'}), 500
