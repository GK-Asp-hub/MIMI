MAX_CONNECTION_TRY: int = 4
RECONNECT_TIME: int = 60

PORTAL: dict[str, dict[str, str]] = {
    'headers': {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36'
    }
}
PORTAL_PRIORITY_ID: int = 1

CAFAP: dict[str, dict[str, str]] = {
    'headers': {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 YaBrowser/24.4.0.0 Safari/537.36',
        'Accept-Language': 'ru,en;q=0.9'
    },
    'attachment_url': 'https://cafap.mos.ru/api/issue/screenshot/findByIssue'
}
CAFAP_PRIORITY_ID: int = 11

MONTH_RU: dict[str, str] = {
    '01': 'янв.', '02': 'фев.', '03': 'мар.', '04': 'апр.',
    '05': 'мая', '06': 'июн.', '07': 'июл.', '08': 'авг.',
    '09': 'сен.', '10': 'окт.', '11': 'нояб.', '12': 'дек.'
}

CHROME_DEFAULT_PATH: str = 'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe'

PORTAL_NEEDED_COLUMNS: list[str] = [
    'Номер заявки', 'Номер сообщения', 'Проблемная тема',
    'Текст сообщения', 'Пользователь', 'Округ', 'Район',
    'Долгота', 'Широта', 'Название объекта',
    'Ссылки на фотографии сообщения', 'Дата публикации сообщения'
]

CAFAP_NEEDED_COLUMNS: list[str] = [
    'ID предписания', 'Контрольный орган', 'ID объекта',
    'Тип объекта (АСУ ОДС)', 'Округ', 'Район', 'Адрес объекта',
    'Наименование объекта', 'Элемент объекта', 'Наименование нарушения',
    'Источник данных', 'Критичность', 'Дата фиксации нарушения',
    'Время фиксации нарушения', 'Дата нарушения', 'Координаты нарушения',
    'Статус нарушения', 'Срок устранения', 'Комментарий при фиксации'
]

TICKET_COLUMNS = [
    'address_coordinate_lat', 'address_coordinate_lon', 'address_string',
    'agent', 'area_id', 'attachment', 'completion_required_date',
    'description', 'district_id', 'issue_id', 'mos_er_id',
    'mos_er_is_arbiter_reassigned', 'mos_er_is_repeated_ticket',
    'mos_er_oiv_ko_resolution_id', 'mos_er_response_required_date',
    'priority_id', 'project_status_id'
]
