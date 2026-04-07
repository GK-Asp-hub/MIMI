"""
Модуль автозагрузки Excel-отчётов с cafap.mos.ru (ЦАФАП).

Флоу:
1. POST /api/report/v2/get → запуск генерации, response содержит notification_id
2. GET /api/notification/get?id={id} → ждём status=SUCCESS, получаем attachment.id
3. GET /api/attachment/get/{attachment_id} → скачиваем Excel
"""

import os
import time
from datetime import datetime

from core.auth import CafapAuth
from core.exceptions import AuthError


class CafapDownloader:
    """Скачивает Excel-отчёты с cafap.mos.ru."""

    REPORT_URL = 'https://cafap.mos.ru/api/report/v2/get'
    NOTIFICATION_URL = 'https://cafap.mos.ru/api/notification/get'
    ATTACHMENT_URL = 'https://cafap.mos.ru/api/attachment/get'

    def __init__(self):
        self.cafap_auth = CafapAuth()

    def _cafap_post(self, url, json_data):
        """POST-запрос к ЦАФАП с автообновлением авторизации."""
        response = self.cafap_auth.session.post(url, json=json_data)

        retries = 0
        while response.status_code != 200 and retries < 3:
            time.sleep(3)
            retries += 1
            self.cafap_auth._CafapAuth__update_cookies()
            response = self.cafap_auth.session.post(url, json=json_data)

        return response

    def download_cafap_report(self, date_str: str = None,
                               save_dir: str = 'uploads') -> str | None:
        """
        Скачивает отчёт "Нарушения за..." за указанную дату.

        date_str: дата в формате "DD.MM.YYYY", по умолчанию — сегодня
        save_dir: папка для сохранения файла

        Возвращает путь к файлу или None.
        """
        if date_str is None:
            date_str = datetime.now().strftime('%d.%m.%Y')

        try:
            # Парсим дату в формат ЦАФАП
            dt = datetime.strptime(date_str, '%d.%m.%Y')
            date_from = dt.strftime('%Y-%m-%d')
            date_to = dt.strftime('%Y-%m-%d')

            # Шаг 1: Запуск генерации отчёта
            print(f'[ЦАФАП] Запрос отчёта за {date_str}...')
            report_resp = self._cafap_post(self.REPORT_URL, {
                'from': date_from,
                'fromTime': '00:00',
                'to': date_to,
                'toTime': '23:59',
                'allIssues': True,
                'filterByCreated': True,
                'type': 'ALL_ISSUES_V2',
            })

            if report_resp.status_code != 200:
                print(f'[ЦАФАП] Ошибка запроса отчёта: {report_resp.status_code}')
                return None

            report_data = report_resp.json()
            print(f'[ЦАФАП] report response: {str(report_data)[:200]}')

            # Извлекаем notification_id
            notification_id = None
            data_val = report_data.get('data')
            if isinstance(data_val, dict):
                notification_id = data_val.get('id')
            elif isinstance(data_val, str):
                notification_id = data_val

            if notification_id is None:
                print('[ЦАФАП] Не удалось получить notification_id')
                return None

            print(f'[ЦАФАП] Notification ID: {notification_id}')

            # Шаг 2: Ждём генерации (polling notification/get)
            attachment_id = self._wait_for_report(notification_id)

            if attachment_id is None:
                return None

            # Шаг 3: Скачиваем файл
            print(f'[ЦАФАП] Скачивание файла...')
            download_url = f'{self.ATTACHMENT_URL}/{attachment_id}'
            file_resp = self.cafap_auth.cafap_get(download_url)

            if file_resp.status_code != 200:
                print(f'[ЦАФАП] Ошибка скачивания: {file_resp.status_code}')
                return None

            os.makedirs(save_dir, exist_ok=True)
            filename = f'Нарушения за {date_str.replace(".", "_")}.xlsx'
            filepath = os.path.join(save_dir, filename)

            with open(filepath, 'wb') as f:
                f.write(file_resp.content)

            size = len(file_resp.content)
            print(f'[ЦАФАП] Файл сохранён: {filepath} ({size} байт)')
            return filepath

        except AuthError as e:
            print(f'[ЦАФАП] Ошибка авторизации: {e}')
            return None
        except Exception as e:
            print(f'[ЦАФАП] Ошибка: {e}')
            import traceback
            traceback.print_exc()
            return None

    def _wait_for_report(self, notification_id: str,
                          max_wait: int = 120) -> str | None:
        """
        Ожидает генерации отчёта, проверяя notification/get.
        Возвращает attachment_id или None.
        """
        start = time.time()
        attempt = 0

        while time.time() - start < max_wait:
            attempt += 1
            time.sleep(3)

            resp = self.cafap_auth.cafap_get(
                self.NOTIFICATION_URL,
                params={'id': notification_id}
            )

            if resp.status_code != 200:
                print(f'[ЦАФАП] notification/get: status={resp.status_code}')
                continue

            data = resp.json().get('data', {})
            if not isinstance(data, dict):
                continue

            status = data.get('status', '')
            attachment = data.get('attachment')

            if status == 'SUCCESS' and attachment:
                att_id = attachment.get('id')
                att_name = attachment.get('name', '')
                att_size = attachment.get('size', 0)
                print(f'[ЦАФАП] Отчёт готов (попытка {attempt}, '
                      f'{int(time.time() - start)} сек): '
                      f'{att_name} ({att_size} байт)')
                return att_id

            if status == 'PROCESS':
                if attempt == 1:
                    print('[ЦАФАП] Отчёт генерируется...')
                continue

            if status == 'ERROR':
                print('[ЦАФАП] Ошибка генерации отчёта')
                return None

        print(f'[ЦАФАП] Таймаут ожидания ({max_wait} сек)')
        return None


# ── Для тестирования ──
if __name__ == '__main__':
    downloader = CafapDownloader()

    today = datetime.now().strftime('%d.%m.%Y')
    filepath = downloader.download_cafap_report(date_str=today)

    if filepath:
        print(f'\nУспешно: {filepath}')
    else:
        print('\nНе удалось скачать отчёт')
