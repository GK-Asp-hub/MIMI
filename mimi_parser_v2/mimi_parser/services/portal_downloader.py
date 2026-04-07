"""
Модуль автозагрузки Excel-отчётов с gorod.mos.ru (Портал "Наш город").

Флоу:
1. POST /api/service/auth/auth/login → cookies + redirect
2. GET /api/service/auth/auth → redirect с ?code=...
3. POST /api/service/auth/oauth2/access-token → JWT токены
4. POST /api/service/report/direct/report-download → Excel файл
"""

import os
import re
import time
from datetime import datetime, timedelta
from http import HTTPStatus
from urllib.parse import urlparse, parse_qs

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


class PortalDownloader:
    """Скачивает Excel-отчёты с gorod.mos.ru."""

    BASE_URL = 'https://gorod.mos.ru'
    LOGIN_URL = f'{BASE_URL}/api/service/auth/auth/login'
    AUTH_URL = f'{BASE_URL}/api/service/auth/auth'
    TOKEN_URL = f'{BASE_URL}/api/service/auth/oauth2/access-token'
    REPORT_DOWNLOAD_URL = f'{BASE_URL}/api/service/report/direct/report-download'
    REPORT_CHECK_URL = f'{BASE_URL}/api/service/report/direct/report-csv-check'
    GENFILES_LIST_URL = f'{BASE_URL}/api/service/special/olap/genfiles/list'

    CLIENT_ID = '839ca472691a9c4172d0a2cc7b298694'
    ER_BASE_URL = 'https://er.mos.ru'
    REDIRECT_URI = f'{ER_BASE_URL}/ker/auth/login'
    ORGANIZATION_ID = 2222  # ГБУ «Автомобильные дороги»

    HEADERS = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                       '(KHTML, like Gecko) Chrome/144.0.0.0 YaBrowser/26.3.0.0 Safari/537.36',
        'Accept': 'application/json, text/plain, */*',
        'Accept-Language': 'ru,en;q=0.9',
    }

    def __init__(self, login: str, password: str):
        self.login = login
        self.password = password
        self.session = requests.Session()
        self.session.headers.update(self.HEADERS)
        self.session.verify = False

        self._access_token = None      # Bearer для authorization header
        self._jwt_token = None          # x-jwt-token header
        self._authenticated = False

    def authenticate(self) -> bool:
        """Полный цикл авторизации на gorod.mos.ru."""
        try:
            # Шаг 1: POST login
            print('[Портал] Авторизация...')
            login_resp = self.session.post(
                self.LOGIN_URL,
                json={
                    'login': self.login,
                    'password': self.password,
                    'captcha': None,
                    'captcha_code': None,
                    'captcha_session': None,
                },
                allow_redirects=False
            )

            print(f'[Портал] Логин: status={login_resp.status_code}')
            
            if login_resp.status_code not in (200, 301, 302):
                print(f'[Портал] Ошибка логина: {login_resp.status_code}')
                return False

            # Шаг 2: Получаем code, проходя redirect chain вручную
            # Цепочка: /auth/auth → er.mos.ru/ker → oauth2/authorization → er.mos.ru/ker/auth/login?code=...
            # Нужно поймать code ДО того как по нему перейдут
            code = None
            next_url = self.AUTH_URL
            max_redirects = 15

            for step in range(max_redirects):
                resp = self.session.get(next_url, allow_redirects=False)
                print(f'[Портал] Step {step}: {resp.status_code} ← {next_url[:80]}')

                if resp.status_code in (301, 302):
                    location = resp.headers.get('Location', '')
                    
                    # Проверяем есть ли code в redirect URL
                    found_code = self._extract_code(location)
                    if found_code:
                        code = found_code
                        print(f'[Портал] Code найден на шаге {step}!')
                        break
                    
                    # Преобразуем относительный URL в абсолютный
                    if location.startswith('/'):
                        from urllib.parse import urlparse as _up
                        parsed = _up(next_url)
                        location = f'{parsed.scheme}://{parsed.netloc}{location}'
                    
                    next_url = location
                else:
                    # Не redirect — проверяем тело на наличие code
                    text = resp.text
                    match = re.search(r'[?&]code=([^&\s"\']+)', text)
                    if match:
                        code = match.group(1)
                        print(f'[Портал] Code найден в теле ответа на шаге {step}!')
                    break

            if not code:
                print('[Портал] Не удалось получить authorization code')
                return False
            
            print(f'[Портал] Code получен: {code[:40]}...')

            # Шаг 3: Обмениваем code на JWT токены
            print(f'[Портал] Получение токенов (code={code[:30]}...)...')
            
            # Отправляем как multipart/form-data (так работает gorod.mos.ru)
            token_resp = self.session.post(
                self.TOKEN_URL,
                files={
                    'code': (None, code),
                    'client_id': (None, self.CLIENT_ID),
                    'redirect_uri': (None, self.REDIRECT_URI),
                    'grant_type': (None, 'authorization_code'),
                }
            )

            if token_resp.status_code != 200:
                print(f'[Портал] Ошибка получения токена: {token_resp.status_code}')
                try:
                    print(f'[Портал] Ответ: {token_resp.text[:300]}')
                except Exception:
                    pass
                return False

            token_data = token_resp.json()
            self._access_token = token_data.get('access_token')
            self._jwt_token = token_data.get('user_access_token')

            if not self._access_token or not self._jwt_token:
                print('[Портал] Токены не получены')
                return False

            self._authenticated = True
            print('[Портал] Авторизация успешна!')
            return True

        except Exception as e:
            print(f'[Портал] Ошибка авторизации: {e}')
            return False

    @staticmethod
    def _extract_code(url: str) -> str | None:
        """Извлекает code из URL."""
        try:
            parsed = urlparse(url)
            params = parse_qs(parsed.query)
            codes = params.get('code', [])
            return codes[0] if codes else None
        except Exception:
            return None

    def _get_auth_headers(self) -> dict:
        """Возвращает headers с авторизацией."""
        headers = self.HEADERS.copy()
        headers['authorization'] = f'Bearer {self._access_token}'
        headers['x-jwt-token'] = self._jwt_token
        headers['content-type'] = 'application/json'
        headers['origin'] = self.BASE_URL
        headers['referer'] = f'{self.BASE_URL}/admin/ker/olap/report/61'
        return headers

    def _get_latest_genfile_id(self, headers: dict) -> int | None:
        """Получает ID последнего отчёта из genfiles/list."""
        resp = self.session.post(
            self.GENFILES_LIST_URL,
            headers=headers,
            json={
                'filter': {'search': '', 'system': 'pdo'},
                'pages': {'page': 1, 'perPage': 5},
                'sort': {'by': 'created_at', 'order': 'desc'},
            },
            timeout=30
        )
        if resp.status_code == 200:
            data = resp.json()
            items = data.get('data', {}).get('list', [])
            if items:
                return items[0].get('id')
        return None

    def _wait_for_new_report(self, headers: dict, old_id: int | None,
                              max_wait: int = 120) -> str | None:
        """
        Ждёт появления нового отчёта в genfiles/list.
        Возвращает URL для скачивания или None.
        """
        start = time.time()
        attempt = 0

        while time.time() - start < max_wait:
            attempt += 1
            time.sleep(5)

            resp = self.session.post(
                self.GENFILES_LIST_URL,
                headers=headers,
                json={
                    'filter': {'search': '', 'system': 'pdo'},
                    'pages': {'page': 1, 'perPage': 5},
                    'sort': {'by': 'created_at', 'order': 'desc'},
                },
                timeout=30
            )

            if resp.status_code != 200:
                print(f'[Портал] genfiles/list: status={resp.status_code}')
                continue

            data = resp.json()
            items = data.get('data', {}).get('list', [])

            if not items:
                continue

            latest = items[0]
            latest_id = latest.get('id')
            latest_status = latest.get('status')
            latest_url = latest.get('url')

            # Новый отчёт появился и готов (status=1)
            if latest_id != old_id and latest_status == 1 and latest_url:
                print(f'[Портал] Отчёт готов (попытка {attempt}, '
                      f'{int(time.time() - start)} сек)')
                return latest_url

            # Новый отчёт появился но ещё генерируется
            if latest_id != old_id and latest_status != 1:
                print(f'[Портал] Отчёт генерируется (status={latest_status})...')

            # Если old_id не было — берём первый готовый
            if old_id is None and latest_status == 1 and latest_url:
                return latest_url

        print(f'[Портал] Таймаут ожидания отчёта ({max_wait} сек)')
        return None

    def download_portal_report(self, date_str: str = None,
                                save_dir: str = 'uploads') -> str | None:
        """
        Скачивает отчёт "ОИВ Сообщения" за указанную дату.

        date_str: дата в формате "DD.MM.YYYY", по умолчанию — сегодня
        save_dir: папка для сохранения файла

        Возвращает путь к скачанному файлу или None.
        """
        if not self._authenticated:
            if not self.authenticate():
                return None

        if date_str is None:
            date_str = datetime.now().strftime('%d.%m.%Y')

        headers = self._get_auth_headers()

        # Запоминаем ID последнего отчёта (чтобы отличить новый)
        old_id = self._get_latest_genfile_id(headers)
        print(f'[Портал] Последний отчёт ID: {old_id}')

        payload = {
            'filter': {
                'issue_or_comment_id': None,
                'c_responsible_for_answer_id': [self.ORGANIZATION_ID],
                'i_region_id': [],
                'i_object_category_id': [],
                'problem_theme_issue': [],
                'showFields': [],
                'c_comment_type': [],
                'm_monitor_flag': None,
                'hide_monitor': None,
                'c_last_responsible_oiv1': [],
                'i_sub_theme_id': [],
                'additional_attributes': [],
                'i_theme_season': [],
                'a_deadline_at_answer_beg': None,
                'a_deadline_at_answer_end': None,
                'u_comment_user_role_id': [],
                'a_mark': [],
                'flag_all_message': None,
                'c_monitor_tab': False,
                'c_answer_status': [],
                'i_region_id_old': [],
                'i_changed_oiv1_coordinator': [],
                'i_coordinator': [],
                'i_change_oiv1': [],
                'i_first_oiv1': [],
                'i_system_code': [],
                'a_answer_first_assign_date_beg': None,
                'a_answer_first_assign_date_end': None,
                'c_comment_publish_date_beg': date_str,
                'c_comment_publish_date_end': date_str,
            },
            'pages': {'page': 1, 'perPage': 20},
            'report_id': 61,
            'name': 'ОИВ Сообщения',
            'export_type': 'Excel',
        }

        try:
            # Шаг 1: csv-check
            print(f'[Портал] Инициализация отчёта...')
            self.session.post(
                self.REPORT_CHECK_URL,
                headers=headers,
                json={'id': 61},
                timeout=30
            )

            # Шаг 2: Ставим отчёт в очередь
            print(f'[Портал] Запрос отчёта за {date_str}...')
            resp = self.session.post(
                self.REPORT_DOWNLOAD_URL,
                headers=headers,
                json=payload,
                timeout=60
            )
            print(f'[Портал] report-download: status={resp.status_code}')

            # Шаг 3: Ждём появления нового файла в genfiles/list
            print('[Портал] Ожидание генерации файла...')
            download_url = self._wait_for_new_report(headers, old_id)

            if not download_url:
                return None

            # Шаг 4: Скачиваем файл
            print(f'[Портал] Скачивание файла...')
            file_resp = self.session.get(download_url, headers=headers, timeout=180)

            if file_resp.status_code != 200:
                print(f'[Портал] Ошибка скачивания: {file_resp.status_code}')
                return None

            os.makedirs(save_dir, exist_ok=True)
            filename = f'ОИВ Сообщения {date_str.replace(".", "_")}.xlsx'
            filepath = os.path.join(save_dir, filename)

            with open(filepath, 'wb') as f:
                f.write(file_resp.content)

            size = len(file_resp.content)
            print(f'[Портал] Файл сохранён: {filepath} ({size} байт)')
            return filepath

        except requests.Timeout:
            print('[Портал] Таймаут при скачивании отчёта')
            return None
        except Exception as e:
            print(f'[Портал] Ошибка: {e}')
            return None


# ── Для тестирования ──
if __name__ == '__main__':
    downloader = PortalDownloader(
        login='shakirov_6732',
        password='#6#215Mario!#'
    )

    today = datetime.now().strftime('%d.%m.%Y')
    filepath = downloader.download_portal_report(date_str=today)

    if filepath:
        print(f'\nУспешно скачан: {filepath}')
    else:
        print('\nНе удалось скачать отчёт')
