"""
Единый метод создания заявки в ДОКС API.

Заменяет:
- _create_new_ticket() из upload.py
- create_ticket() из manual_routes.py

Использование:
    from core.ticket_api import create_ticket
    success, ticket_id, error = create_ticket(payload, token)
"""

import time
from http import HTTPStatus

import requests

BASE_URL = 'https://esmc.info/tickets-docs/api/v1/ticket/docs/'


def create_ticket(payload: dict, token: str,
                  max_retries: int = 1) -> tuple[bool, str | None, str]:
    """
    Создаёт заявку в ДОКС.

    Returns:
        (success, ticket_id, message)
    """
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                       'AppleWebKit/537.36 (KHTML, like Gecko) '
                       'Chrome/121.0.0.0 Safari/537.36',
        'Authorization': token,
        'Content-Type': 'application/json',
    }

    for attempt in range(max_retries + 1):
        try:
            response = requests.post(BASE_URL, headers=headers, json=payload)

            if response.status_code == HTTPStatus.CREATED:
                try:
                    ticket_id = response.json()['ticket']['ticket']['id']
                except (KeyError, TypeError):
                    ticket_id = 'N/A'
                return True, str(ticket_id), 'OK'

            if response.status_code == HTTPStatus.UNAUTHORIZED and attempt < max_retries:
                time.sleep(2)
                continue

            error_text = response.text[:300] if response.text else ''
            return False, None, f'Код {response.status_code}. {error_text}'

        except requests.RequestException as e:
            if attempt < max_retries:
                time.sleep(3)
                continue
            return False, None, f'Ошибка соединения: {e}'

    return False, None, 'Превышено число попыток'
