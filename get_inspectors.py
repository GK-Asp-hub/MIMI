from auth import get_token
import requests, json

headers = {'User-Agent': 'Mozilla/5.0', 'Authorization': get_token()}

# Берём данные из уже существующей заявки (там есть полный список)
r = requests.get('https://esmc.info/tickets-docs/api/v1/ticket/docs/659688', headers=headers)
data = r.json()

# Список инспекторов через field_inspector
try:
    fi = data['ticket']['meta']['agent']['field_inspector']
    print(f'field_inspector ключи: {list(fi.keys())}')
    if 'options' in fi:
        users = fi['options'].get('user', {})
        with open('inspectors.json', 'w', encoding='utf-8') as f:
            json.dump(users, f, ensure_ascii=False, indent=2)
        print(f'Найдено {len(users)} инспекторов')
    else:
        with open('inspectors_raw.json', 'w', encoding='utf-8') as f:
            json.dump(fi, f, ensure_ascii=False, indent=2)
        print('Options нет, смотри inspectors_raw.json')
except Exception as e:
    print(f'Ошибка: {e}')
    # Попробуем через executor — там точно есть users
    users = data['ticket']['meta']['agent']['executor']['options']['user']
    # Фильтруем только инспекторов (нужно знать какие)
    with open('all_users.json', 'w', encoding='utf-8') as f:
        json.dump(users, f, ensure_ascii=False, indent=2)
    print(f'Сохранены все пользователи ({len(users)}) в all_users.json')