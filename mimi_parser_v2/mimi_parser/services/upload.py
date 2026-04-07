import warnings
from http import HTTPStatus

import pandas as pd
import requests

import settings
from core.auth import CafapAuth, get_token
from core.exceptions import TicketCreateError
from services.excel_parser import CafapExcelToSeries, PortalExcelToSeries

try:
    from services.auto_assign import AutoAssigner
    _AUTO_ASSIGN_AVAILABLE = True
except Exception as _import_err:
    _AUTO_ASSIGN_AVAILABLE = False
    print(f'[auto_assign] не загружен: {_import_err}')

warnings.filterwarnings('ignore')


class UploadTickets:
    """Базовый класс загрузки заявок в ДОКС."""

    def __init__(self, file_path: str, issue_dict, area_dict, district_dict,
                 needed_columns, ticket_loader_cls, progress_callback=None,
                 stop_check=None) -> None:
        self._file = file_path
        self._issue_dict = issue_dict
        self._area_dict = area_dict
        self._district_dict = district_dict
        self._needed_columns = needed_columns
        self._ticket_loader_cls = ticket_loader_cls
        self._settings = settings.PORTAL
        self._token_docs = get_token()
        self._progress_callback = progress_callback or (lambda msg, pct: None)
        self._stop_check = stop_check or (lambda: False)

    def _log(self, message: str, percent: int = -1):
        self._progress_callback(message, percent)

    def _get_correct_dataframe(self) -> pd.DataFrame:
        raise NotImplementedError

    def _create_ticket_data(self, row: pd.Series) -> dict:
        raise NotImplementedError

    def _create_new_ticket(self, data: dict, ticket_id: str) -> str:
        headers = self._settings.get('headers').copy()
        headers['Authorization'] = self._token_docs
        response = requests.post(
            'https://esmc.info/tickets-docs/api/v1/ticket/docs/',
            headers=headers,
            json=data
        )
        if response.status_code != HTTPStatus.CREATED:
            raise TicketCreateError(
                f'Заявка {ticket_id} не создана! Код ошибки: {response.status_code}.'
            )
        return f'Заявка {ticket_id} успешно создана!'

    def _iter_rows_and_create_tickets(self, df: pd.DataFrame, id_col_name: str) -> dict:
        errors = []
        created = 0
        total = len(df)

        for idx, row in df.iterrows():
            if self._stop_check():
                self._log(f'⏹ Остановлено пользователем после {created} из {total} заявок.', -1)
                break

            try:
                data = self._create_ticket_data(row)
                msg = self._create_new_ticket(data, row[id_col_name])
                created += 1
                percent = int((idx + 1) / total * 100)
                self._log(f'✓ {idx + 1}/{total}) {msg}', percent)
            except Exception as err:
                row_data = {}
                for col in row.index:
                    val = row[col]
                    if pd.isna(val):
                        row_data[col] = ''
                    else:
                        row_data[col] = str(val)
                errors.append({
                    'index': idx + 1,
                    'id': str(row[id_col_name]),
                    'error': str(err),
                    'row_data': row_data,
                    'columns': list(row.index)
                })
                percent = int((idx + 1) / total * 100)
                self._log(
                    f'✗ {idx + 1}/{total}) Ошибка для {row[id_col_name]}: {err}',
                    percent
                )

        return {
            'total': total,
            'created': created,
            'errors': errors
        }

    def upload_tickets(self, filename: str, id_col_name: str) -> dict:
        self._log('Чтение файла...', 0)
        df = self._get_correct_dataframe()

        total_rows = df.shape[0]
        self._log(f'Файл {filename}: всего строк — {total_rows}.', 5)

        self._log('Проверка дубликатов...', 10)
        id_list = self._get_dublicated_tickets(id_list=df[id_col_name].to_list())
        duplicates_count = len(id_list)
        self._log(f'Уже создано в ДОКС: {duplicates_count}.', 15)

        if duplicates_count == df[id_col_name].count():
            self._log('Все заявки уже созданы!', 100)
            return {
                'total': total_rows,
                'created': 0,
                'errors': [],
                'duplicates': duplicates_count,
                'all_exist': True
            }

        df = df[~df[id_col_name].isin(id_list)].reset_index(drop=True)
        to_create = df.shape[0]
        self._log(f'К созданию: {to_create} заявок.', 20)

        self._log('Создание заявок...', 20)
        result = self._iter_rows_and_create_tickets(df=df, id_col_name=id_col_name)
        result['duplicates'] = duplicates_count
        result['all_exist'] = False

        self._log('Готово!', 100)
        return result

    def _init_auto_assigner(self):
        if not _AUTO_ASSIGN_AVAILABLE:
            self._log('⚠ Модуль auto_assign не загружен — автоназначение отключено.')
            return None
        try:
            assigner = AutoAssigner()
            if assigner.titul is None:
                self._log('⚠ Файл "Титул по ДЭУ" не найден — автоназначение отключено.')
                return None
            self._log('✓ Автоназначение инициализировано.')
            return assigner
        except Exception as e:
            self._log(f'⚠ Ошибка инициализации автоназначения: {e}')
            return None


class UploadPortalToDocs(UploadTickets):
    """Загрузка заявок из Портала в ДОКС.
    Автоназначение: исполнитель + инспектор (по 3-уровневой логике).
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._auto_assigner = self._init_auto_assigner()

    def _get_correct_dataframe(self) -> pd.DataFrame:
        try:
            df = pd.read_excel(self._file, na_filter=False)
            mask = df['Название объекта'] == ''
            df.loc[mask, 'Название объекта'] = df.loc[mask, 'Адрес']
            df = df[self._needed_columns]
        except KeyError as err:
            raise KeyError(
                f'Изменились названия столбцов в выгрузке Портала. Неизвестный столбец: {err}.'
            )
        return df

    def _get_dublicated_tickets(self, id_list) -> list:
        if len(id_list) <= 400:
            tickets = self._ticket_loader_cls(id_list)
            return tickets.get_dublicated_ticket_list()
        dublicated = []
        p1, p2, p_max = (0, 400, len(id_list))
        while True:
            tickets = self._ticket_loader_cls(id_list[p1:p2])
            dublicated += tickets.get_dublicated_ticket_list()
            p1 = p2
            if p2 == p_max:
                break
            elif p2 + 400 <= p_max:
                p2 += 400
            else:
                p2 = p_max
        return dublicated

    def _create_ticket_data(self, row) -> dict:
        series = PortalExcelToSeries(
            row,
            issue_dict=self._issue_dict,
            area_dict=self._area_dict,
            district_dict=self._district_dict
        )
        data = series.create_data()

        if self._auto_assigner:
            address = data.get('address_string', '')
            issue_name = str(row['Проблемная тема']) if 'Проблемная тема' in row.index else ''
            okrug = str(row['Округ']) if 'Округ' in row.index else ''

            assignment = self._auto_assigner.get_assignment(address, issue_name, okrug)
            if assignment:
                data['agent'] = self._auto_assigner.build_agent_field(
                    assignment, include_inspector=True
                )
                self._log(f'  → {assignment["info"]}')

        return data

    def __str__(self):
        return 'сообщения'


class UploadCafapToDocs(UploadTickets):
    """Загрузка заявок из ЦАФАПа в ДОКС.
    +3 дня к сроку + исполнитель (без инспектора).
    """

    def __init__(self, file_path, issue_dict, area_dict, district_dict,
                 needed_columns, ticket_loader_cls, progress_callback=None,
                 stop_check=None):
        super().__init__(
            file_path, issue_dict, area_dict, district_dict,
            needed_columns, ticket_loader_cls, progress_callback, stop_check
        )
        self.session = CafapAuth()
        self._auto_assigner = self._init_auto_assigner()

    def _get_correct_dataframe(self) -> pd.DataFrame:
        try:
            df = pd.read_excel(self._file, na_filter=False, skiprows=4)
            df = df[self._needed_columns]
        except KeyError as err:
            raise KeyError(
                f'Изменились названия столбцов в выгрузке ЦАФАПа. Неизвестный столбец: {err}.'
            )
        return df

    def _get_dublicated_tickets(self, id_list) -> list:
        id_set = set(id_list)
        breach_id = self._ticket_loader_cls()
        breach_id_set = breach_id.get_dublicared_ticket_set()
        return list(id_set & breach_id_set)

    @staticmethod
    def _add_days_to_date(date_str: str, days: int = 3) -> str:
        try:
            date_part = date_str.split('T')[0]
            dt = pd.Timestamp(date_part) + pd.Timedelta(days=days)
            return f"{dt.strftime('%Y-%m-%d')}T08:00:00+03:00"
        except Exception:
            return date_str

    def _create_ticket_data(self, row) -> dict:
        series = CafapExcelToSeries(
            row,
            issue_dict=self._issue_dict,
            area_dict=self._area_dict,
            district_dict=self._district_dict,
            session=self.session
        )
        data = series.create_data()

        # +3 дня к сроку устранения
        if data.get('completion_required_date'):
            data['completion_required_date'] = self._add_days_to_date(
                data['completion_required_date'], days=3
            )

        # Автоназначение: только исполнитель, без инспектора
        if self._auto_assigner:
            address = data.get('address_string', '')
            issue_name = str(row['Наименование нарушения']) if 'Наименование нарушения' in row.index else ''
            okrug = str(row['Округ']) if 'Округ' in row.index else ''

            assignment = self._auto_assigner.get_assignment(address, issue_name, okrug)
            if assignment:
                data['agent'] = self._auto_assigner.build_agent_field(
                    assignment, include_inspector=False
                )
                self._log(f'  → {assignment["info"]}')

        return data

    def __str__(self):
        return 'предписания'
