import json
import os
import sqlite3
import sys
from sqlite3 import Connection, Cursor
import settings



class DataBase:
    """Управление базой данных."""

    def __init__(self, db: str = 'database.db') -> None:
        self.db = db

    def _get_connect(self) -> tuple[Connection, Cursor]:
        try:
            connection = sqlite3.connect(self.db)
            cursor = connection.cursor()
            return (connection, cursor)
        except sqlite3.Error as err:
            raise sqlite3.Error(f'Возникла ошибка при подключении к БД: {err}')

    def _close_connect_with_update(self, connection) -> None:
        try:
            connection.commit()
            connection.close()
        except sqlite3.Error as err:
            raise sqlite3.Error(f'Возникла ошибка при изменении БД: {err}')

    def _close_connect(self, connection) -> None:
        connection.close()


class UserDataBase(DataBase):
    """Управление таблицей с пользователями."""

    def __init__(self) -> None:
        super().__init__()
        try:
            connection = sqlite3.connect(self.db)
            cursor = connection.cursor()
            default_path = settings.CHROME_DEFAULT_PATH.replace("'", "''")
            cursor.execute(f'''
                CREATE TABLE IF NOT EXISTS Users (
                id INTEGER PRIMARY KEY,
                os_login TEXT NOT NULL UNIQUE,
                login TEXT NOT NULL,
                password TEXT NOT NULL,
                token TEXT,
                chrome_path TEXT DEFAULT '{default_path}'
                )
            ''')
            connection.commit()
            connection.close()
        except sqlite3.Error as err:
            raise sqlite3.Error(f'Возникла ошибка при работе с SQlite: {err}')

    def add_user(self, login: str, password: str, os_login: str = None) -> tuple[str]:
        if os_login is None:
            os_login = os.getlogin()
        """Добавление нового пользователя."""
        connection, cursor = self._get_connect()
        try:
            cursor.execute(
                'INSERT INTO Users (os_login, login, password) VALUES (?, ?, ?)',
                (os_login, login, password)
            )
        except sqlite3.IntegrityError:
            # Если пользователь уже существует — обновляем
            cursor.execute(
                'UPDATE Users SET login = ?, password = ? WHERE os_login = ?',
                (login, password, os_login)
            )
        self._close_connect_with_update(connection)
        return (login, password)

    def get_info_or_create_user(self, os_login: str = None) -> tuple[str] | None:
        if os_login is None:
            os_login = os.getlogin()
        """Получение информации о пользователе."""
        connection, cursor = self._get_connect()
        cursor.execute(
            'SELECT login, password FROM Users WHERE os_login = ?',
            (os_login,)
        )
        user = cursor.fetchone()
        self._close_connect(connection)
        return user

    def update_user(self, login: str, password: str, os_login: str = None):
        if os_login is None:
            os_login = os.getlogin()
        """Изменение пользователя."""
        connection, cursor = self._get_connect()
        cursor.execute(
            'UPDATE Users SET login = ?, password = ? WHERE os_login = ?',
            (login, password, os_login)
        )
        self._close_connect_with_update(connection)

    def get_token_from_db(self, os_login: str = None) -> str | None:
        if os_login is None:
            os_login = os.getlogin()
        """Получение токена авторизации."""
        connection, cursor = self._get_connect()
        cursor.execute(
            'SELECT token FROM Users WHERE os_login = ?',
            (os_login,)
        )
        token = cursor.fetchone()
        self._close_connect(connection)
        try:
            return token[0]
        except TypeError:
            return None

    def update_token(self, token, os_login: str = None):
        if os_login is None:
            os_login = os.getlogin()
        """Обновление токена."""
        connection, cursor = self._get_connect()
        cursor.execute(
            'UPDATE Users SET token = ? WHERE os_login = ?',
            (token, os_login)
        )
        self._close_connect_with_update(connection)

    def get_chrome_path(self, os_login: str = None):
        if os_login is None:
            os_login = os.getlogin()
        """Получение пути к хрому."""
        connection, cursor = self._get_connect()
        cursor.execute(
            'SELECT chrome_path FROM Users WHERE os_login = ?',
            (os_login,)
        )
        result = cursor.fetchone()
        self._close_connect(connection)
        if result:
            return result[0]
        return settings.CHROME_DEFAULT_PATH


class DistrictDataBase(DataBase):
    """Управление таблицей районов."""

    def __init__(self) -> None:
        super().__init__()
        try:
            connection = sqlite3.connect(self.db)
            cursor = connection.cursor()
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS Districts (
                id INTEGER PRIMARY KEY,
                docs_id INTEGER NOT NULL,
                name TEXT NOT NULL UNIQUE
                )
            ''')
            connection.commit()
            connection.close()
        except sqlite3.Error as err:
            raise sqlite3.Error(f'Возникла ошибка при работе с SQlite: {err}')

    def add_data(self, data: list[tuple[int, str]]) -> None:
        connection, cursor = self._get_connect()
        for docs_id, name in data:
            try:
                cursor.execute(
                    'INSERT INTO Districts (docs_id, name) VALUES (?, ?)',
                    (docs_id, name)
                )
            except sqlite3.IntegrityError:
                pass
        self._close_connect_with_update(connection)

    def _get_info(self) -> list[tuple[int, str]]:
        connection, cursor = self._get_connect()
        cursor.execute('SELECT name, docs_id FROM Districts')
        districts = cursor.fetchall()
        self._close_connect(connection)
        return districts

    def create_districts_dict(self) -> dict[str, int]:
        district_list = self._get_info()
        return {name: idx for name, idx in district_list}


class AreaDataBase(DataBase):
    """Управление таблицей округов."""

    def __init__(self) -> None:
        super().__init__()
        try:
            connection = sqlite3.connect(self.db)
            cursor = connection.cursor()
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS Areas (
                id INTEGER PRIMARY KEY,
                docs_id INTEGER NOT NULL,
                name TEXT NOT NULL UNIQUE,
                shortname TEXT
                )
            ''')
            connection.commit()
            connection.close()
        except sqlite3.Error as err:
            raise sqlite3.Error(f'Возникла ошибка при работе с SQlite: {err}')

    def add_data(self, data: list[tuple[int, str]]) -> None:
        connection, cursor = self._get_connect()
        for docs_id, name in data:
            try:
                cursor.execute(
                    'INSERT INTO Areas (docs_id, name) VALUES (?, ?)',
                    (docs_id, name)
                )
            except sqlite3.IntegrityError:
                pass
        self._close_connect_with_update(connection)

    def _get_info(self) -> list[tuple[int, str]]:
        connection, cursor = self._get_connect()
        cursor.execute('SELECT shortname, docs_id FROM Areas')
        areas = cursor.fetchall()
        self._close_connect(connection)
        return areas

    def create_areas_dict(self) -> dict[str, int]:
        areas_list = self._get_info()
        return {name: idx for name, idx in areas_list}


class CafapUser(DataBase):
    """Управление таблицей с логином и паролем для ЦАФАПа."""

    def __init__(self) -> None:
        super().__init__()
        try:
            connection = sqlite3.connect(self.db)
            cursor = connection.cursor()
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS CafapUser (
                id INTEGER PRIMARY KEY,
                user TEXT NOT NULL,
                password TEXT NOT NULL
                )
            ''')
            connection.commit()
            connection.close()
        except sqlite3.Error as err:
            raise sqlite3.Error(f'Возникла ошибка при работе с SQlite: {err}')

    def get_auth(self) -> dict[str, str] | None:
        connection, cursor = self._get_connect()

        def dict_factory(cursor, row):
            fields = [column[0] for column in cursor.description]
            return {key: value for key, value in zip(fields, row)}

        cursor.row_factory = dict_factory
        cursor.execute('SELECT user, password FROM CafapUser LIMIT 1')
        auth = cursor.fetchone()
        self._close_connect(connection)
        return auth

    def update_user(self, login: str, password: str):
        """Обновление/создание пользователя ЦАФАП."""
        connection, cursor = self._get_connect()
        # Проверяем, есть ли запись
        cursor.execute('SELECT id FROM CafapUser LIMIT 1')
        exists = cursor.fetchone()
        if exists:
            cursor.execute(
                'UPDATE CafapUser SET user = ?, password = ? WHERE id = 1',
                (login, password)
            )
        else:
            cursor.execute(
                'INSERT INTO CafapUser (user, password) VALUES (?, ?)',
                (login, password)
            )
        self._close_connect_with_update(connection)
