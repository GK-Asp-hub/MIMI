"""
Blueprint: удаление заявок.

Роуты:
    GET  /delete                  — страница
    POST /api/delete/tickets      — удалить заявки по списку ID (синхронно)
"""

from http import HTTPStatus

import requests
from flask import Blueprint, render_template, request, jsonify

import settings
from core.auth import get_token
from core.exceptions import AuthError

delete_bp = Blueprint('delete', __name__)

DELETE_URL = 'https://esmc.info/tickets-docs/api/v1/ticket/docs/{id}'


@delete_bp.route('/delete')
def delete_page():
    return render_template('delete.html')


@delete_bp.route('/api/delete/tickets', methods=['POST'])
def delete_tickets():
    data = request.json or {}
    ids = data.get('ids', [])

    if not ids:
        return jsonify({'error': 'Не указаны ID заявок'}), 400

    # Нормализуем: убираем пустоты, приводим к строкам
    clean_ids = []
    for raw in ids:
        s = str(raw).strip()
        if s and s.isdigit():
            clean_ids.append(s)

    if not clean_ids:
        return jsonify({'error': 'Нет валидных ID (должны быть числа)'}), 400

    try:
        token = get_token()
    except AuthError:
        return jsonify({'error': 'Не авторизован в ДОКС'}), 401
    except Exception as e:
        return jsonify({'error': f'Ошибка получения токена: {e}'}), 500

    headers = settings.PORTAL.get('headers').copy()
    headers['Authorization'] = token

    results = []
    for ticket_id in clean_ids:
        try:
            response = requests.delete(
                DELETE_URL.format(id=ticket_id),
                headers=headers,
                timeout=30
            )
            if response.status_code == HTTPStatus.NO_CONTENT:
                results.append({'id': ticket_id, 'ok': True, 'message': 'Удалена'})
            elif response.status_code == HTTPStatus.UNAUTHORIZED:
                # Пробуем перелогиниться один раз
                try:
                    token = get_token(write=True)
                    headers['Authorization'] = token
                    retry = requests.delete(
                        DELETE_URL.format(id=ticket_id),
                        headers=headers, timeout=30
                    )
                    if retry.status_code == HTTPStatus.NO_CONTENT:
                        results.append({'id': ticket_id, 'ok': True, 'message': 'Удалена'})
                    else:
                        results.append({
                            'id': ticket_id, 'ok': False,
                            'message': f'Код {retry.status_code}'
                        })
                except Exception as e:
                    results.append({'id': ticket_id, 'ok': False, 'message': f'Авторизация: {e}'})
            elif response.status_code == HTTPStatus.NOT_FOUND:
                results.append({'id': ticket_id, 'ok': False, 'message': 'Не найдена'})
            else:
                results.append({
                    'id': ticket_id, 'ok': False,
                    'message': f'Код {response.status_code}'
                })
        except requests.RequestException as e:
            results.append({'id': ticket_id, 'ok': False, 'message': f'Сеть: {e}'})

    deleted = sum(1 for r in results if r['ok'])
    failed = len(results) - deleted

    return jsonify({
        'success': True,
        'total': len(results),
        'deleted': deleted,
        'failed': failed,
        'results': results,
    })
