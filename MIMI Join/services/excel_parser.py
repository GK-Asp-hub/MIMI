import os
import time
import warnings
from http import HTTPStatus

import pandas as pd
import numpy as np
import requests
import urllib3
from jinja2 import Environment, FileSystemLoader, select_autoescape

# Отключаем предупреждения SSL (корпоративные прокси)
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
warnings.filterwarnings('ignore')

import settings
from core.auth import CafapAuth
from services.data import AreaData, DistrictData, GeoData, ImageData
from core.db import AreaDataBase, DistrictDataBase, UserDataBase


class ExcelToSeries:
    """Базовый класс для обработки строк Excel в формате pd.Series."""

    def __init__(self, series: pd.Series, area_dict: dict, district_dict: dict, issue_dict: dict) -> None:
        self.series = series
        self.area_dict = area_dict
        self.district_dict = district_dict
        self.issue_dict = issue_dict

    @staticmethod
    def update_db(db_class, data_class) -> None:
        data_obj, db_obj = (data_class(), db_class())
        data_dict = data_obj.create_dict_data()
        db_obj.add_data(data_dict)

    @staticmethod
    def _ensure_datetime(value):
        """Гарантирует что значение — pd.Timestamp. Если строка — парсит."""
        if value is None or (isinstance(value, float) and pd.isna(value)):
            raise ValueError('Дата отсутствует')
        if isinstance(value, str):
            return pd.to_datetime(value, dayfirst=True)
        return value

    def _get_str_date(self):
        raise NotImplementedError

    def _get_docs_area_id(self) -> int:
        raise NotImplementedError

    def _get_docs_district_id(self) -> int:
        raise NotImplementedError

    def _get_docs_issue_id(self) -> int:
        raise NotImplementedError

    def _add_images_in_data(self, *args, **kwargs) -> list:
        raise NotImplementedError

    def create_data(self):
        raise NotImplementedError


class PortalExcelToSeries(ExcelToSeries):
    """Класс для обработки строк Excel для Портала."""

    def _get_correct_text(self, message_num, ticket_num, text, user, images):
        if text == '':
            if not images and message_num != ticket_num:
                text = f'Без фото. Похожее к {ticket_num}.<br>{user}'
            elif not images and message_num == ticket_num:
                text = f'Без фото.<br>{user}'
            elif images and message_num != ticket_num:
                text = f'Похожее к {ticket_num}.<br>{user}'
            else:
                text = user
        else:
            if not images:
                text = f'{text} без фото'
            if message_num != ticket_num:
                text = f'{text} Похожее к {ticket_num}'
            text = f'{text}<br>{user}'
        return text

    def _add_images_in_data(self) -> list:
        if self.series['Ссылки на фотографии сообщения'] == '':
            return []
        images = self.series['Ссылки на фотографии сообщения'].split(';')
        attachment = []
        for indx in range(len(images)):
            response = requests.get(images[indx], verify=False)
            retries = 0
            while response.status_code != HTTPStatus.OK and retries < 5:
                time.sleep(5)
                retries += 1
                response = requests.get(images[indx], verify=False)
            i = ImageData(image=response.content, filename=f'{indx + 1}.jpg')
            attachment.append({'id': i.get_image_id()})
            time.sleep(0.5)
        return attachment

    def _get_str_date(self):
        date = self._ensure_datetime(self.series['Дата публикации сообщения'])
        timedelta = pd.Timedelta(days=7)
        try:
            return f"{(date + timedelta).strftime('%Y-%m-%d')}T08:00:00+03:00"
        except TypeError:
            raise TypeError('В данных с портала изменился тип столбца с датами.')

    def _get_docs_area_id(self) -> int:
        try:
            if self.series['Округ'] == 'ТиНАО':
                geo = GeoData(self.series['Широта'], self.series['Долгота'])
                area_id, district_id = geo.get_area_district_ids()
                return area_id
            return self.area_dict[self.series['Округ']]
        except KeyError:
            self.update_db(AreaDataBase, AreaData)
            try:
                return self.area_dict[self.series['Округ']]
            except KeyError as err:
                raise KeyError(
                    f'Неизвестный округ: {err}. Обновите информацию в базе данных.'
                )

    def _get_docs_district_id(self) -> int:
        try:
            if self.series['Округ'] == 'ТиНАО':
                geo = GeoData(self.series['Широта'], self.series['Долгота'])
                area_id, district_id = geo.get_area_district_ids()
                return district_id
            return self.district_dict[self.series['Район']]
        except KeyError:
            self.update_db(DistrictDataBase, DistrictData)
            try:
                return self.district_dict[self.series['Район']]
            except KeyError as err:
                raise KeyError(
                    f'Неизвестный район: {err}. Обновите информацию в базе данных.'
                )

    def _get_docs_issue_id(self) -> int:
        try:
            return self.issue_dict[self.series['Проблемная тема']]
        except KeyError:
            return 1  # "Вид работ не определен"

    def create_data(self) -> dict:
        ticket_num = self.series['Номер заявки']
        mos_er_id = self.series['Номер сообщения']
        text = self.series['Текст сообщения']
        user = self.series['Пользователь']
        images = self._add_images_in_data()
        return {
            'address_coordinate_lat': self.series['Широта'],
            'address_coordinate_lon': self.series['Долгота'],
            'address_string': self.series['Название объекта'],
            'agent': [],
            'area_id': self._get_docs_area_id(),
            'district_id': self._get_docs_district_id(),
            'issue_id': self._get_docs_issue_id(),
            'attachment': images,
            'completion_required_date': self._get_str_date(),
            'description': self._get_correct_text(mos_er_id, ticket_num, text, user, bool(images)),
            'mos_er_id': mos_er_id,
            'mos_er_is_arbiter_reassigned': False,
            'mos_er_is_repeated_ticket': False,
            'mos_er_oiv_ko_resolution_id': None,
            'mos_er_response_required_date': None,
            'priority_id': settings.PORTAL_PRIORITY_ID,
            'project_status_id': None,
        }


class CafapScreenshot:
    """Класс создания скриншота нарушения ЦАФАП."""

    def __init__(self, series: pd.Series):
        self.series = series

    def _get_screenshot_date(self, fixation: bool) -> str:
        raw = self.series['Дата фиксации нарушения']
        if isinstance(raw, str):
            raw = pd.to_datetime(raw, dayfirst=True)
        date = raw.strftime('%d.%m.%Y').split('.')
        date[1] = settings.MONTH_RU[date[1]]
        date = ' '.join(date)
        if fixation:
            time_val = self.series['Время фиксации нарушения']
            return f'{date}г., {time_val}'
        return f'{date}г.'

    def _get_deadline_date(self) -> str:
        raw = self.series['Дата нарушения']
        if isinstance(raw, str):
            raw = pd.to_datetime(raw, dayfirst=True)
        srok = self.series['Срок устранения']
        try:
            srok = int(srok)
        except (ValueError, TypeError):
            srok = 1
        date = raw + pd.Timedelta(days=srok)
        date = date.strftime('%d.%m.%Y').split('.')
        date[1] = settings.MONTH_RU[date[1]]
        date = ' '.join(date)
        return f'{date}г.'

    def _get_coordinate(self) -> str:
        if self.series['Координаты нарушения'] == '':
            return 'Координаты отсутствуют'
        return self.series['Координаты нарушения']

    def _create_screenshot_data(self) -> dict:
        try:
            return {
                'issue_number': self.series['ID предписания'],
                'img_path': os.path.join(os.getcwd(), 'cafap_template', 'favicon.ico'),
                'control_org': self.series['Контрольный орган'],
                'obj_id': self.series['ID объекта'],
                'obj_watch': self.series['Тип объекта (АСУ ОДС)'],
                'breach_adress': self.series['Адрес объекта'],
                'obj_element': self.series['Элемент объекта'],
                'breach_name': self.series['Наименование нарушения'],
                'data_source': self.series['Источник данных'],
                'urgentcy': self.series['Критичность'],
                'breach_fixation_date': self._get_screenshot_date(fixation=True),
                'breach_date': self._get_screenshot_date(fixation=False),
                'breach_coordinates': self._get_coordinate(),
                'status': self.series['Статус нарушения'],
                'regulatory_deadline_elimination': self.series['Срок устранения'],
                'control_deadline_elimination': self._get_deadline_date(),
                'commentary': self.series['Комментарий при фиксации'],
            }
        except Exception as err:
            raise TypeError(
                f"Не получилось преобразовать данные из предписания "
                f"\"{self.series['ID предписания']}\" для скриншота. Ошибка: {err}."
            )

    def take_screenshot(self) -> None:
        """Создает скриншот нарушения ЦАФАП в формате jpg."""
        from html2image import Html2Image

        data = self._create_screenshot_data()
        template_dir = os.path.join(os.getcwd(), 'cafap_template')
        env = Environment(
            loader=FileSystemLoader(template_dir),
            autoescape=select_autoescape(['html'])
        )
        template = env.get_template('template.html')

        # Пытаемся использовать встроенный chromium или путь из БД
        chrome_paths = [
            os.path.join(os.getcwd(), 'chromium_131', 'chrome.exe'),
            settings.CHROME_DEFAULT_PATH,
        ]

        # Пробуем найти путь из БД
        try:
            user = UserDataBase()
            db_path = user.get_chrome_path()
            if db_path:
                chrome_paths.insert(0, db_path)
        except Exception:
            pass

        hti = None
        for path in chrome_paths:
            if os.path.exists(path):
                try:
                    hti = Html2Image(
                        browser_executable=path,
                        custom_flags=[
                            '--force-device-scale-factor=1.5',
                            '--window-size=950,1000',
                            '--hide-scrollbars',
                            '--headless=old',
                            '--no-sandbox',
                        ],
                        disable_logging=True,
                        output_path='tmp'
                    )
                    break
                except Exception:
                    continue

        if hti is None:
            raise FileNotFoundError(
                'Не найден браузер Chrome для создания скриншотов. '
                f'Поместите Chrome в папку chromium_131 или по пути {settings.CHROME_DEFAULT_PATH}'
            )

        html = template.render(data)
        tmp_file = os.path.join('tmp', '1.jpg')
        try:
            os.remove(tmp_file)
        except FileNotFoundError:
            pass
        os.makedirs('tmp', exist_ok=True)
        hti.screenshot(html_str=html, save_as='1.jpg')


class CafapExcelToSeries(ExcelToSeries):
    """Класс обработки строк экселя для ЦАФАПа."""

    def __init__(self, series, area_dict, district_dict, issue_dict, session: CafapAuth) -> None:
        super().__init__(series, area_dict, district_dict, issue_dict)
        self.session = session

    def _get_address_coordinate(self) -> tuple:
        id_val = self.series['ID предписания']
        if self.series['Координаты нарушения'] == '':
            return (55.77033, 37.519925)
        try:
            lat, lon = self.series['Координаты нарушения'].split(', ')
        except ValueError as err:
            raise ValueError(
                f'В заявке {id_val} невозможно определить координаты. Ошибка: {err}.'
            )
        except AttributeError as err:
            raise AttributeError(
                f'В заявке {id_val} неожиданный тип данных координат. Ошибка: {err}.'
            )
        if lat == '' or lon == '':
            raise ValueError(f'В заявке {id_val} отсутствуют координаты.')
        return (float(lat), float(lon))

    def _get_docs_issue_id(self) -> int:
        try:
            return self.issue_dict[self.series['Наименование нарушения']]
        except KeyError:
            return 1

    def _get_docs_area_id(self) -> int:
        try:
            return self.area_dict[self.series['Округ']]
        except KeyError:
            self.update_db(AreaDataBase, AreaData)
            try:
                return self.area_dict[self.series['Округ']]
            except KeyError as err:
                raise KeyError(f'Неизвестный округ: {err}.')

    def _get_docs_district_id(self) -> int:
        try:
            return self.district_dict[self.series['Район']]
        except KeyError:
            self.update_db(DistrictDataBase, DistrictData)
            try:
                return self.district_dict[self.series['Район']]
            except KeyError as err:
                raise KeyError(f'Неизвестный район: {err}.')

    def _get_geodata(self, lat, lon) -> tuple:
        if self.series['Район'] == 'Без района' or self.series['Округ'] == 'Общегородской':
            geo = GeoData(float(lat), float(lon))
            area_id, district_id = geo.get_area_district_ids()
            if area_id is not None and district_id is not None:
                return (area_id, district_id)
            # Fallback: пробуем взять округ из area_dict если он есть но не "Общегородской"
            okrug = str(self.series.get('Округ', ''))
            if okrug and okrug != 'Общегородской' and okrug in self.area_dict:
                try:
                    return (self.area_dict[okrug], self._get_docs_district_id())
                except Exception:
                    pass
            raise ValueError(
                f'Не удалось получить идентификатор округа/района по координатам '
                f'({lat}, {lon}). Попробуйте вручную указать Округ и Район.'
            )
        area_id = self._get_docs_area_id()
        district_id = self._get_docs_district_id()
        return (area_id, district_id)

    def _get_str_date(self):
        date = self._ensure_datetime(self.series['Дата фиксации нарушения'])
        srok = self.series['Срок устранения']
        try:
            srok = int(srok)
        except (ValueError, TypeError):
            srok = 1
        if srok == 0:
            srok = 1
        timedelta = pd.Timedelta(days=srok)
        try:
            return f"{(date + timedelta).strftime('%Y-%m-%d')}T08:00:00+03:00"
        except TypeError:
            raise TypeError('В данных изменился тип столбца с датами.')

    def _add_screenshot_to_attachment(self) -> dict:
        screenshot = CafapScreenshot(self.series)
        screenshot.take_screenshot()
        with open(os.path.join('tmp', '1.jpg'), 'rb') as file:
            f = file.read()
        image = ImageData(f, 'screenshot.jpg')
        return {'id': image.get_image_id()}

    def _get_images_links(self) -> list:
        response = requests.get(
            url=settings.CAFAP.get('attachment_url'),
            params={
                'issueNumber': self.series['ID предписания'],
                'mode': 'INITIAL'
            }
        )
        retries = 0
        while response.status_code != HTTPStatus.OK and retries < 5:
            time.sleep(5)
            retries += 1
            response = requests.get(
                url=settings.CAFAP.get('attachment_url'),
                params={
                    'issueNumber': self.series['ID предписания'],
                    'mode': 'INITIAL'
                }
            )
        try:
            images = response.json()['attachments']
            return [f"https://cafap.mos.ru{image['url']}" for image in images]
        except KeyError as err:
            raise KeyError(f'Изменились ключи для получения изображений ЦАФАП. {err}')

    def _add_images_in_data(self) -> list:
        screenshot = self._add_screenshot_to_attachment()
        attachment = [screenshot]
        links_list = self._get_images_links()
        for indx in range(len(links_list)):
            response = self.session.cafap_get(links_list[indx])
            retries = 0
            while response.status_code != HTTPStatus.OK and retries < 5:
                time.sleep(5)
                retries += 1
                response = self.session.cafap_get(links_list[indx])
            image = ImageData(image=response.content, filename=f'{indx + 1}.jpg')
            attachment.append({'id': image.get_image_id()})
            time.sleep(1 + np.random.uniform(0, 1))
        return attachment

    def create_data(self) -> dict:
        lat, lon = self._get_address_coordinate()
        area_id, district_id = self._get_geodata(lat, lon)
        images = self._add_images_in_data()
        return {
            'address_coordinate_lat': lat,
            'address_coordinate_lon': lon,
            'address_string': self.series['Наименование объекта'],
            'agent': [],
            'area_id': area_id,
            'district_id': district_id,
            'issue_id': self._get_docs_issue_id(),
            'attachment': images,
            'completion_required_date': self._get_str_date(),
            'description': self.series['ID предписания'],
            'mos_er_is_arbiter_reassigned': False,
            'mos_er_is_repeated_ticket': False,
            'mos_er_oiv_ko_resolution_id': None,
            'mos_er_response_required_date': None,
            'priority_id': settings.CAFAP_PRIORITY_ID,
            'project_status_id': None,
        }
