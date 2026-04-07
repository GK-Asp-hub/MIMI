import time
from http import HTTPStatus

import requests
from bs4 import BeautifulSoup
from requests.exceptions import ConnectionError

import settings
from core.db import CafapUser, UserDataBase
from core.exceptions import AuthError


def get_response(login: str, password: str) -> str:
    """Получает страницу авторизации после post-запроса."""
    payload = {'login': login, 'password': password}
    response = requests.post(
        'https://esmc.info/auth/login',
        data=payload,
        headers=settings.PORTAL.get('headers')
    )
    if response.status_code == HTTPStatus.UNAUTHORIZED:
        raise AuthError()
    elif response.status_code != HTTPStatus.OK:
        raise ConnectionError(
            f'Не удалось подключиться к роуту аутентификации. Код ошибки {response.status_code}.'
        )
    return response.text


def get_str_part_token(text) -> str:
    """Получение токена авторизации через Bs4."""
    soup = BeautifulSoup(text, 'html.parser')
    token = soup.select('li.nav-user a')
    try:
        return f"ESMC-Token {token[0]['data-token']}"
    except KeyError as err:
        raise KeyError(
            f'При получении токена авторизации был получен неожиданный ключ: {err}'
        )
    except IndexError:
        raise AuthError()


def check_token(token: str) -> None:
    """Проверка действительности токена."""
    headers = settings.PORTAL.get('headers').copy()
    headers['Authorization'] = token
    response = requests.get(
        'https://esmc.info/auth/api/v1/token/user',
        headers=headers
    )
    if response.status_code == HTTPStatus.UNAUTHORIZED:
        raise AuthError()
    elif response.status_code != HTTPStatus.OK:
        raise ConnectionError(
            f'Не удалось подключиться к серверу при проверке токена. Код ошибки {response.status_code}.'
        )


def get_token_with_credentials(login: str, password: str) -> str:
    """Получение токена по логину и паролю (для веб-интерфейса)."""
    response = get_response(login, password)
    token = get_str_part_token(text=response)
    check_token(token)
    user = UserDataBase()
    user.add_user(login, password)
    user.update_token(token)
    return token


def get_token(write: bool = False) -> str:
    """Получения полного доступа к сайту и получение токена."""
    user = UserDataBase()

    if write:
        # В веб-версии write=True вызывается только когда уже есть credentials
        info = user.get_info_or_create_user()
        if info is None:
            raise AuthError('Необходимо сначала авторизоваться через веб-интерфейс.')
        login, password = info
        response = get_response(login, password)
        token = get_str_part_token(text=response)
        check_token(token)
        user.update_token(token)
        return token
    else:
        token = user.get_token_from_db()
        if token is None:
            raise AuthError('Токен не найден. Необходимо авторизоваться.')
        try:
            check_token(token)
        except AuthError:
            token = get_token(write=True)
        return token


class CafapAuth:
    """Класс для авторизации на ЦАФАПе."""

    def __init__(self) -> None:
        self.base_url = 'https://cafap.mos.ru'
        self.session = requests.Session()
        self.session.headers.update(settings.CAFAP['headers'])
        self.cafap_user = CafapUser()

    def __update_cookies(self):
        """Обновление куков и авторизация на ЦАФАП."""
        try:
            self.session.get('https://cafap.mos.ru/api/settings/env')
            self.session.headers.update({
                'X-Xsrf-Token': self.session.cookies['XSRF-TOKEN']
            })
            auth_data = self.cafap_user.get_auth()
            if auth_data is None:
                raise AuthError('Необходимо ввести данные учетной записи ЦАФАП.')

            response = self.session.post(
                'https://cafap.mos.ru/api/login',
                json=auth_data
            )

            retries = 0
            while (response.status_code == HTTPStatus.FORBIDDEN or
                   response.json().get('status') == 11) and retries < 5:
                time.sleep(5)
                raise AuthError(
                    'Неверный логин/пароль ЦАФАП. Обновите данные учетной записи.'
                )
        except Exception as err:
            if isinstance(err, AuthError):
                raise
            raise ConnectionError(f'Ошибка в получении доступа к ЦАФАП: {err}.')

    def cafap_get(self, url, params=None):
        """GET-запрос к ЦАФАП с автообновлением авторизации."""
        response = self.session.get(url=url, params=params)

        retries = 0
        while response.status_code != HTTPStatus.OK and retries < 3:
            time.sleep(5)
            retries += 1
            self.__update_cookies()
            response = self.session.get(url=url, params=params)

        try:
            if response.status_code == HTTPStatus.OK and response.json().get('status') == 401:
                self.__update_cookies()
                response = self.session.get(url=url, params=params)
        except requests.exceptions.JSONDecodeError:
            pass

        return response
