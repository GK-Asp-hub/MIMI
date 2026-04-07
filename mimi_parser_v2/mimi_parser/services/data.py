import time
from http import HTTPStatus

import requests
import settings
from core.auth import get_token


class DocsData:
    """Базовый класс данных из докса."""

    def __init__(self, headers=None) -> None:
        if headers is None:
            headers = settings.PORTAL.get('headers').copy()
        self.headers = headers
        self.headers['Authorization'] = get_token()

    def _get_url(self, *args):
        raise NotImplementedError

    def _check_response_and_get_json(self, page_num=None) -> dict:
        url = self._get_url(page_num)
        response = requests.get(url=url, headers=self.headers)
        connection_try = 1
        while response.status_code != HTTPStatus.OK and connection_try < settings.MAX_CONNECTION_TRY:
            if response.status_code == HTTPStatus.UNAUTHORIZED:
                self.headers['Authorization'] = get_token(write=True)
                response = requests.get(url=url, headers=self.headers)
                if response.status_code == HTTPStatus.OK:
                    break
            connection_try += 1
            if connection_try == settings.MAX_CONNECTION_TRY:
                raise ConnectionError('Эндпоинт недоступен. Повторите попытку позже.')
            time.sleep(settings.RECONNECT_TIME)
            response = requests.get(url=url, headers=self.headers)
        return response.json()

    def create_dict_data(self) -> dict:
        raise NotImplementedError


class IssueData(DocsData):
    """Класс данных о виде проблем."""

    def _get_url(self, *args) -> str:
        return 'https://esmc.info/tickets-docs/api/v1/ticket/docs/create/meta'

    def create_dict_data(self) -> dict[str, int]:
        data = self._check_response_and_get_json()
        try:
            issue_data = data['ticket']['meta']['issue']['options']
            issue_dict = {issue_data[idx]['name']: int(idx) for idx in issue_data}
        except KeyError as err:
            raise KeyError(f'Получен неожиданный ключ при получении списка "Вид работ": {err}.')
        return issue_dict


class AreaData(DocsData):
    """Класс данных об округах."""

    def _get_url(self, page_num=None) -> str:
        if page_num is None:
            return 'https://esmc.info/tickets-docs/api/v1/docs_geo/list/area'
        return f'https://esmc.info/tickets-docs/api/v1/docs_geo/list/area?page={page_num}'

    def create_dict_data(self) -> list:
        data = self._check_response_and_get_json()
        area_list = []
        try:
            for page in range(1, data['total-pages']):
                paginated_data = self._check_response_and_get_json(page_num=page)
                for idx in paginated_data['list']:
                    area_list.append((int(idx['id']), idx['name']))
        except KeyError as err:
            raise KeyError(f'Получен неожиданный ключ при получении списка округов: {err}.')
        return area_list


class DistrictData(DocsData):
    """Класс данных о районах."""

    def _get_url(self, page_num=None) -> str:
        if page_num is None:
            return 'https://esmc.info/tickets-docs/api/v1/docs_geo/list/district'
        return f'https://esmc.info/tickets-docs/api/v1/docs_geo/list/district?page={page_num}'

    def create_dict_data(self) -> list:
        data = self._check_response_and_get_json()
        district_list = []
        try:
            for page in range(1, data['total-pages']):
                paginated_data = self._check_response_and_get_json(page_num=page)
                for idx in paginated_data['list']:
                    district_list.append(
                        (int(idx['id']), idx['name'].replace('район ', '').replace('поселение ', ''))
                    )
        except KeyError as err:
            raise KeyError(f'Получен неожиданный ключ при получении списка районов: {err}.')
        return district_list


class ImageData(DocsData):
    """Класс данных о фотографиях."""

    def __init__(self, image: bytes, filename: str) -> None:
        super().__init__()
        self.headers['Authorization'] = get_token()
        self.image = image
        self.filename = filename
        self.content_type = 'image/jpeg'

    def _get_url(self):
        return 'https://esmc.info/tickets-docs/api/v1/ticket/docs/attachment_group/before_execution/attachment'

    def _check_response_and_get_json(self) -> dict:
        url = self._get_url()
        payload = {'attachment': (self.filename, self.image, self.content_type)}
        response = requests.post(url, headers=self.headers, files=payload)
        connection_try = 1
        while response.status_code != HTTPStatus.OK and connection_try < settings.MAX_CONNECTION_TRY:
            if response.status_code == HTTPStatus.UNAUTHORIZED:
                new_token = get_token(write=True)
                self.headers['Authorization'] = new_token
                response = requests.post(url, headers=self.headers, files=payload)
                if response.status_code == HTTPStatus.OK:
                    break
            connection_try += 1
            if connection_try == settings.MAX_CONNECTION_TRY:
                raise ConnectionError('Эндпоинт недоступен. Повторите попытку позже.')
            time.sleep(settings.RECONNECT_TIME)
            response = requests.post(url, headers=self.headers, files=payload)
        return response.json()

    def get_image_id(self) -> int:
        try:
            return self._check_response_and_get_json()['attachment']['id']
        except KeyError as err:
            raise KeyError(f'Получен неожиданный ключ при получении айди фотографии. {err}')


class PortalTicketData(DocsData):
    """Класс для получения информации о дублирующих заявках (Портал)."""

    def __init__(self, id_list: list[int], headers=None) -> None:
        super().__init__(headers)
        self.headers['Authorization'] = get_token()
        self.mos_er_id_list = id_list

    def _get_url(self, *args):
        tickets = ','.join(map(str, self.mos_er_id_list))
        return (
            f'https://esmc.info/tickets-docs/api/v1/ticket/docs/'
            f'?filter=%5B%7B%22param%22:%22mos_er_id%22,%22operator%22:%22in%22,'
            f'%22value%22:%5B{tickets}%5D%7D%5D&per_page=5000'
        )

    def get_dublicated_ticket_list(self) -> list[int]:
        ticket_list = []
        tickets_info = self._check_response_and_get_json()
        try:
            if tickets_info['total'] == 0:
                return ticket_list
            for ticket in tickets_info['ticket']:
                ticket_list.append(ticket['mos_er_id'])
            return ticket_list
        except KeyError as err:
            raise KeyError(f'Получен неожиданный ключ при проверке заявок на дубликаты. {err}')
        except TypeError as err:
            raise TypeError(f'Невозможно проверить заявки на дубликаты. Ошибка {err}.')


class CafapTicketData(DocsData):
    """Класс для получения информации о дублирующих заявках (ЦАФАП)."""

    def __init__(self, headers=None) -> None:
        super().__init__(headers)
        self.headers['Authorization'] = get_token()

    def _get_url(self, *args):
        return (
            'https://esmc.info/tickets-docs/api/v1/ticket/docs/'
            '?filter=[{"param":"priority","operator":"equ","value":[11]}]'
            '&sort=["-creation_date"]&per_page=1000'
        )

    def get_dublicared_ticket_set(self) -> set[int]:
        data = self._check_response_and_get_json()
        result = set()
        try:
            for ticket in data['ticket']:
                try:
                    result.add(int(ticket['description']))
                except ValueError:
                    pass
        except KeyError as err:
            raise KeyError(f'Изменились данные в ДОКСе. Неизвестный ключ: {err}.')
        return result


class GeoData(DocsData):
    """Класс для получения геоданных по координатам."""

    def __init__(self, lat, lon, headers=None) -> None:
        super().__init__(headers)
        self.lat = float(lat)
        self.lon = float(lon)
        self.headers['Authorization'] = get_token()

    def _get_url(self, *args) -> str:
        return f'https://esmc.info/tickets-docs/api/v1/docs_geo/coordinate/{self.lat}/{self.lon}'

    def get_area_district_ids(self) -> tuple:
        # Пробуем до 3 раз (API иногда возвращает None)
        for attempt in range(3):
            try:
                geodata = self._check_response_and_get_json()
                area_id = geodata['area']['id']
                district_id = geodata['district']['id']
                return (area_id, district_id)
            except (KeyError, TypeError):
                if attempt < 2:
                    time.sleep(2)
                    continue
                return (None, None)
