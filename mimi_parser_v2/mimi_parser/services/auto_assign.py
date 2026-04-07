"""
Модуль автоназначения исполнителя и инспектора по фотофиксации.

Логика (3 уровня):

1. Разметка/знаки (issue_id 29, 36):
   - Наш ОДХ (адрес в Титуле) → исполнитель: Направление ГМС, инспектор: Вдовиченко
   - Не наш ОДХ → исполнители по округу (1 или 2), инспектор: Вдовиченко

2. 14 целевых тем (Неубранная проезжая часть и т.д.):
   - Наш ОДХ → исполнитель: ДЭУ, инспектор: по файлу Распределение
   - Не наш ОДХ → без назначения

3. Все остальные проблемы из ISSUE.py:
   - Не наш ОДХ → исполнитель: Отдел ремонта по округу, инспектор: по Распределению
   - Наш ОДХ → без назначения
"""

import re
from glob import glob

import openpyxl
from docx import Document

from dictionaries.EXECUTORS import EXECUTORS
from dictionaries.FIELD_INSPECTORS import FIELD_INSPECTORS_SHORT


# ── Проблемы: разметка/знаки ──
RAZMETKA_ISSUES = [
    'Стертая дорожная разметка',
    'Противоречия при установке дорожных знаков',
]

# ── 14 целевых тем ──
AUTO_ASSIGN_14 = [
    'Снег и гололед на проезжей части/тротуаре',
    'Грязное ограждение',
    'Не очищен от снега и наледи объект дорожного хозяйства',
    'Неубранная проезжая часть/тротуар',
    'Грязные дорожные знаки, информационные щиты, указатели',
    'Снег и гололед во дворе',
    'Повреждение люка/незакрытый люк на проезжей части/тротуаре',
    'Неубранная остановка общественного транспорта',
    'Снег и гололед на остановке',
    'Снег и гололед в парке',
    'Неубранная территория',
    'Неубранный снег на остановке',
    'Подтопление на проезжей части/тротуаре',
    'Просадка люка',
]

# ── Вдовиченко — инспектор для разметки ──
VDOVICHENKO_USER_ID = 6546

# ── Маппинг округ → исполнители для разметки (не наш ОДХ) ──
# organization_id берём из EXECUTORS
RAZMETKA_EXECUTORS_BY_OKRUG = {
    'ЦАО': [496],           # Направление ЦАО
    'ЗелАО': [494],         # Направление САО
    'ТиНАО': [496],         # Направление ЦАО
    'НАО': [496],           # Новомосковский → Направление ЦАО
    'ЗАО': [306, 490],      # Северное направление, Направление ЗАО
    'ЮЗАО': [307, 485],     # Южное направление, Направление ЮЗАО
    'СЗАО': [306, 492],     # Северное направление, Направление СЗАО
    'СВАО': [306, 491],     # Северное направление, Направление СВАО
    'САО': [306, 494],      # Северное направление, Направление САО
    'ВАО': [307, 489],      # Южное направление, Направление ВАО
    'ЮВАО': [307, 486],     # Южное направление, Направление ЮВАО
    'ЮАО': [307, 487],      # Южное направление, Направление ЮАО
}

# ── Маппинг округ → исполнитель: Направление ГМС (наш ОДХ, разметка) ──
GMS_ORG_ID = 495  # Направление ГМС

# ── Маппинг округ → Отдел ремонта (не наш ОДХ, не разметка) ──
REMONT_BY_OKRUG = {
    'ЦАО': [620],     # Отдел ремонта ЦАО
    'ЗАО': [625],     # Отдел ремонта Запад
    'ЮЗАО': [625],    # Отдел ремонта Запад
    'ЮАО': [624],     # Отдел ремонта Юг
    'ЮВАО': [624],    # Отдел ремонта Юг
    'ВАО': [623],     # Отдел ремонта Восток
    'СВАО': [623],    # Отдел ремонта Восток
    'САО': [807],     # Отдел ремонта САО
    'СЗАО': [808],    # Отдел ремонта СЗАО
    'ЗелАО': [809],   # Отдел ремонта Зеленоград
    'ТиНАО': [810],   # Отдел ремонта ТиНАО
    'НАО': [810],     # Новомосковский → ТиНАО
}


class TitulParser:
    """Парсит файл 'Титул по ДЭУ' и строит индекс адрес → номер ДЭУ."""

    def __init__(self, filepath: str = None):
        if filepath is None:
            filepath = self._find_file()
        self.filepath = filepath
        self._index: dict[str, int] = {}
        self._build_index()

    @staticmethod
    def _find_file() -> str:
        patterns = ['Титул*ДЭУ*.xlsx', 'титул*дэу*.xlsx', 'Титул*.xlsx']
        for pattern in patterns:
            files = glob(pattern)
            if files:
                return files[0]
        raise FileNotFoundError(
            'Не найден файл "Титул по ДЭУ...xlsx". '
            'Поместите его в папку с программой.'
        )

    def _build_index(self):
        wb = openpyxl.load_workbook(self.filepath, read_only=True, data_only=True)
        for sheet_name in wb.sheetnames:
            deu_num = self._extract_deu_number(sheet_name)
            if deu_num is None:
                continue
            ws = wb[sheet_name]
            for row in ws.iter_rows(min_col=2, max_col=2, values_only=True):
                cell_value = row[0]
                if cell_value and isinstance(cell_value, str):
                    if 'Наименование' in cell_value or 'ТИТУЛЬНЫЙ' in cell_value:
                        continue
                    normalized = self._normalize(cell_value)
                    if normalized and len(normalized) > 3:
                        self._index[normalized] = deu_num
        wb.close()
        print(f'Титул по ДЭУ: загружено {len(self._index)} адресов.')

    @staticmethod
    def _extract_deu_number(sheet_name: str) -> int | None:
        name = sheet_name.strip()
        try:
            return int(name)
        except ValueError:
            return None

    @staticmethod
    def _normalize(text: str) -> str:
        text = text.strip().replace('\xa0', ' ')
        text = re.sub(r'\s+', ' ', text)
        return text.lower()

    def find_deu(self, address: str) -> int | None:
        """Ищет номер ДЭУ по адресу. Возвращает номер или None (не наш ОДХ)."""
        if not address:
            return None

        parts = address.split(',')
        search_part = parts[-1].strip() if len(parts) > 1 else address.strip()
        search_normalized = self._normalize(search_part)

        if not search_normalized:
            return None

        for addr, deu_num in self._index.items():
            if search_normalized in addr or addr in search_normalized:
                return deu_num

        full_normalized = self._normalize(address)
        for addr, deu_num in self._index.items():
            if full_normalized in addr or addr in full_normalized:
                return deu_num

        return None


class ResponsibilityParser:
    """Парсит файл 'Распределение по ответственным' — маппинг ДЭУ → инспектор."""

    def __init__(self, filepath: str = None):
        if filepath is None:
            filepath = self._find_file()
        self.filepath = filepath
        self._deu_to_inspector: dict[int, int] = {}
        self._build_mapping()

    @staticmethod
    def _find_file() -> str:
        patterns = ['Распределение*.docx', 'распределение*.docx']
        for pattern in patterns:
            files = glob(pattern)
            if files:
                return files[0]
        raise FileNotFoundError(
            'Не найден файл "Распределение по ответств...docx". '
            'Поместите его в папку с программой.'
        )

    def _build_mapping(self):
        doc = Document(self.filepath)
        if not doc.tables:
            raise ValueError('В файле Распределение не найдено таблиц.')

        table = doc.tables[0]
        for row in table.rows[1:]:
            cells = [cell.text.strip() for cell in row.cells]
            if len(cells) < 3:
                continue

            inspector_name_raw = cells[0]
            deu_text = cells[2]

            if not deu_text or deu_text == '-':
                continue

            inspector_name = inspector_name_raw.split('\n')[0].strip()
            if not inspector_name:
                continue

            inspector_id = self._find_inspector_id(inspector_name)
            if inspector_id is None:
                continue

            deu_numbers = self._extract_deu_numbers(deu_text)
            for deu_num in deu_numbers:
                if deu_num not in self._deu_to_inspector:
                    self._deu_to_inspector[deu_num] = inspector_id

        print(f'Распределение: загружено {len(self._deu_to_inspector)} связей ДЭУ → инспектор.')

    @staticmethod
    def _find_inspector_id(name: str) -> int | None:
        for short_name, user_id in FIELD_INSPECTORS_SHORT.items():
            if short_name in name or name in short_name:
                return user_id
        surname = name.split()[0] if name.split() else ''
        if surname:
            for short_name, user_id in FIELD_INSPECTORS_SHORT.items():
                if short_name.startswith(surname):
                    return user_id
        return None

    @staticmethod
    def _extract_deu_numbers(text: str) -> list[int]:
        numbers = []
        for m in re.finditer(r'ДЭУ[- ]?(\d[\d,\s]*)', text):
            nums_text = m.group(1)
            for num_str in re.findall(r'\d+', nums_text):
                try:
                    numbers.append(int(num_str))
                except ValueError:
                    pass
        if not numbers:
            for m in re.finditer(r'(\d+)', text):
                try:
                    numbers.append(int(m.group(1)))
                except ValueError:
                    pass
        return numbers

    def get_inspector(self, deu_number: int) -> int | None:
        return self._deu_to_inspector.get(deu_number)


class AutoAssigner:
    """Основной класс автоназначения — 3 уровня логики."""

    DEU_TO_ORG_ID = {}

    def __init__(self):
        self._build_deu_org_mapping()

        try:
            self.titul = TitulParser()
        except FileNotFoundError as e:
            print(f'⚠ {e}')
            self.titul = None

        try:
            self.responsibility = ResponsibilityParser()
        except FileNotFoundError as e:
            print(f'⚠ {e}')
            self.responsibility = None

    def _build_deu_org_mapping(self):
        for name, org_id in EXECUTORS.items():
            match = re.search(r'ДЭУ\s*[№#]?\s*(\d+)', name)
            if match:
                deu_num = int(match.group(1))
                self.DEU_TO_ORG_ID[deu_num] = org_id

    def _is_our_odh(self, address: str) -> tuple[bool, int | None]:
        """Проверяет наш ли ОДХ. Возвращает (is_our, deu_number)."""
        if self.titul is None:
            return False, None
        deu = self.titul.find_deu(address)
        return (deu is not None), deu

    def _get_inspector_for_deu(self, deu_number: int) -> int | None:
        """Инспектор по номеру ДЭУ из файла Распределение."""
        if self.responsibility:
            return self.responsibility.get_inspector(deu_number)
        return None

    # ─────────────────────────────────────────────
    # Главный метод
    # ─────────────────────────────────────────────
    def get_assignment(self, address: str, issue_name: str, okrug: str = '') -> dict | None:
        """
        Определяет назначение.

        Возвращает dict:
            executor_org_ids: list[int]  — ID организаций-исполнителей
            inspector_user_id: int|None  — user_id инспектора
            info: str                     — описание для лога

        Или None если назначение не требуется.
        """
        is_our, deu_number = self._is_our_odh(address)
        okrug_clean = self._clean_okrug(okrug)

        # ── Уровень 1: Разметка/знаки ──
        if issue_name in RAZMETKA_ISSUES:
            if is_our:
                return {
                    'executor_org_ids': [GMS_ORG_ID],
                    'inspector_user_id': VDOVICHENKO_USER_ID,
                    'info': f'Разметка, наш ОДХ → Направление ГМС + Вдовиченко',
                }
            else:
                org_ids = RAZMETKA_EXECUTORS_BY_OKRUG.get(okrug_clean, [])
                if not org_ids:
                    return None
                return {
                    'executor_org_ids': org_ids,
                    'inspector_user_id': VDOVICHENKO_USER_ID,
                    'info': f'Разметка, не наш ОДХ, {okrug_clean} → {len(org_ids)} исп. + Вдовиченко',
                }

        # ── Уровень 2: 14 целевых тем ──
        if issue_name in AUTO_ASSIGN_14:
            if is_our and deu_number is not None:
                org_id = self.DEU_TO_ORG_ID.get(deu_number)
                if org_id is None:
                    return None
                inspector_id = self._get_inspector_for_deu(deu_number)
                return {
                    'executor_org_ids': [org_id],
                    'inspector_user_id': inspector_id,
                    'info': f'14 тем, наш ОДХ → ДЭУ №{deu_number} + инспектор {inspector_id}',
                }
            # Не наш ОДХ — без назначения
            return None

        # ── Уровень 3: Всё остальное ──
        if not is_our:
            org_ids = REMONT_BY_OKRUG.get(okrug_clean, [])
            if not org_ids:
                return None
            # Инспектор по Распределению — нужен по округу
            # Для отдела ремонта берём инспектора из Распределения
            # (по ДЭУ мы не можем, т.к. не наш ОДХ — используем None)
            inspector_id = None
            # TODO: маппинг округ → инспектор из Распределения
            return {
                'executor_org_ids': org_ids,
                'inspector_user_id': inspector_id,
                'info': f'Прочее, не наш ОДХ, {okrug_clean} → Отдел ремонта',
            }

        # Наш ОДХ + не разметка + не из 14 → без назначения
        return None

    @staticmethod
    def _clean_okrug(okrug: str) -> str:
        """Нормализует название округа."""
        if not okrug:
            return ''
        okrug = okrug.strip()
        # Убираем "административный округ" и прочее
        for suffix in ['административный округ', 'АО', 'адм. округ']:
            okrug = okrug.replace(suffix, '').strip()
        # Маппинг полных названий
        mapping = {
            'Центральный': 'ЦАО',
            'Северный': 'САО',
            'Северо-Восточный': 'СВАО',
            'Восточный': 'ВАО',
            'Юго-Восточный': 'ЮВАО',
            'Южный': 'ЮАО',
            'Юго-Западный': 'ЮЗАО',
            'Западный': 'ЗАО',
            'Северо-Западный': 'СЗАО',
            'Зеленоградский': 'ЗелАО',
            'Троицкий': 'ТиНАО',
            'Новомосковский': 'НАО',
        }
        for full, short in mapping.items():
            if full in okrug:
                return short
        # Уже короткое название
        if okrug in RAZMETKA_EXECUTORS_BY_OKRUG:
            return okrug
        return okrug

    def build_agent_field(self, assignment: dict, include_inspector: bool = True) -> list:
        """Формирует поле agent для API."""
        agent = []

        for org_id in assignment['executor_org_ids']:
            agent.append({
                'id': None,
                'user_id': None,
                'agent_role_alias': 'executor',
                'organization_id': org_id,
            })

        if include_inspector and assignment.get('inspector_user_id'):
            agent.append({
                'id': None,
                'user_id': assignment['inspector_user_id'],
                'agent_role_alias': 'field_inspector',
                'organization_id': None,
            })

        return agent


# ── Тест ──
if __name__ == '__main__':
    assigner = AutoAssigner()

    tests = [
        ('ул. Тверская, д. 1', 'Стертая дорожная разметка', 'ЦАО'),
        ('какой-то адрес', 'Стертая дорожная разметка', 'ЗАО'),
        ('ул. из Титула', 'Неубранная проезжая часть/тротуар', 'САО'),
        ('неизвестный адрес', 'Повреждение дорожного покрытия на проезжей части/тротуаре (ямы, выбоины, провалы)', 'ЮВАО'),
    ]

    for addr, issue, okrug in tests:
        result = assigner.get_assignment(addr, issue, okrug)
        if result:
            print(f'\n{issue} | {okrug} | {addr}')
            print(f'  {result["info"]}')
            agent = assigner.build_agent_field(result)
            print(f'  agent: {agent}')
        else:
            print(f'\n{issue} | {okrug} | {addr} → без назначения')
