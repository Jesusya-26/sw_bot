"""One-off curation of the supplied source; outputs retain every source occurrence."""
from pathlib import Path
import hashlib
import json
import re
import sys
import unicodedata

OUT = Path(__file__).resolve().parent
SOURCE = Path(sys.argv[1]) if len(sys.argv) > 1 else OUT / 'source.txt'
COSTS = {'E': 5, 'D': 7, 'C': 8, 'B': 10, 'A': 15, 'S': 20}
RANKS = str.maketrans({'А': 'A', 'В': 'B', 'С': 'C', 'Е': 'E'})

def key(value):
    return ' '.join(unicodedata.normalize('NFKC', value).replace('\u200e', '').casefold().replace('ё', 'е').split())

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')

def main():
    OUT.mkdir(parents=True, exist_ok=True)
    raw = SOURCE.read_bytes()
    text = raw.decode('utf-8-sig')
    pattern = re.compile(
        r'(?:^[ \t\u200e\u200f]*(?:•[ \t]*)?(?:\d+\.[ \t]*)?|(?<=\S)•[ \t]*)'
        r'(?P<name>[^\n\[•]{1,120}?)\s*\[(?P<rank>[SABСАВCDEЕ])(?:\s+ранг)?\][ \t]*[—–-][ \t]*', re.M)
    matches = list(pattern.finditer(text))
    occurrences = []
    groups = {}
    aliases = {'Перевоплощение': 'Техника перевоплощения', 'Замещение': 'Техника замещения'}
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        name = re.sub(r'^\d+\.\s*', '', match['name']).strip()
        body = text[match.end():end].strip()
        body = '\n'.join(line.strip().replace('\u200e', '').replace('\u200f', '') for line in body.splitlines())
        occurrence = {
            'occurrence_id': f'occ_{index + 1:03}', 'name': name,
            'rank': match['rank'].translate(RANKS),
            'line_start': text[:match.start()].count('\n') + 1,
            'line_end': text[:end].rstrip().count('\n') + 1,
            'char_start': match.start(), 'char_end': end,
            'raw_text': text[match.start():end], 'description': body,
        }
        occurrences.append(occurrence)
        canonical = aliases.get(name, name)
        groups.setdefault((key(canonical), occurrence['rank']), []).append(occurrence)

    # Classification is curation from the mechanics, not an assertion that the source supplies a type field.
    categories = {
        'medical': 'Исцеление повреждений|Реанимация трупа|Имплант: Регенерация|Пластическая операция|Реверсивная техника|Заживляющая паутина',
        'summon': 'Стальной паук Кенсей: Экзоскелет|Призыв: воитель Акон|Призыв: Наследие Великой Обезьяны|Призыв: Кайя|Призыв: Сора|Призыв: лисица Каригама|Призыв Белого Демона|Рой паучков',
        'sealing': 'Печать Железной Паутины|Сковывающая печать|Печать рассеивания',
        'concealment': 'Сокрытие в грязи|Плащ-Невидимка|Режим охотника|Скрытый камуфляж|Древесное превращение',
        'mode': 'Каменное копьё|Режим реактивного маневрирования|Изменение отшельника|Сила Земли|Хрупкий доспех|Покров Молнии|Громоотвод|Паутина Чакропровода|Каменная Кожа',
        'maneuver': 'Телесное мерцание|Чистый разум|Техника замещения|Лёгкий шаг|Рассекающий удар|Защитная стойка|Каменный удар|Разрушительный бросок|Сокрушающая ладонь|Удар плечом|Мусаши Крушить!|Крушитель Суставов|Импульсный удар|Смещение|Освобождение от верёвок|Звериное чутьё|Скользящий шаг|Молниеносный выпад|Голос из глубины',
        'cloning': 'Иллюзорное клонирование|Воздушные клоны|Теневое клонирование|Древесное клонирование|Эбукурон',
        'sensory': 'Зондирование|Техника сканирования территории|Чакровое осязание (Чакра Сокусацу)|Паучье чутьё',
        'terrain': 'Тумано-генератор|Семечко|Рождение великого леса|Цветение великого леса|Терракотовый лес',
        'craft': 'Паучье липкое золото|Древесные инструменты|Кровь кузнеца: Саморазрушение|Создание артефакта: Многоликий',
        'attack': 'Клык молнии|Рельсотрон|FPV-дрон|Поршневый кулак|Паучий кокон|Разворачивающася паутина|Цветок паутины|Ограничение паука|Разрушение земли|Клык ветра|Искры грома|Когти молнии|Танец пыли|Сияние|Ионный Резак|Лазерный луч|Паутина молнии|Расенган|Атакующие деревянные колья|Удушающий захват|Клыки вампира|Хаэторигумо|Зыбучие пески|Глиняный клинок|Копье Бога Грома',
        'defense': 'Каменный кулак|Земляная темница небытия|Сияющий заслон|Земляной купол|Глиняный саван',
        'support': 'Техника перевоплощения|Сердце гроз|Манипуляция сюрикеном с помощью лески',
    }
    classification = {key(name): category for category, names in categories.items() for name in names.split('|')}
    # Generic helpers remove only clauses represented by scalar fields. Conditional mechanics stay intact.
    ordinary = {
        'Стальной паук Кенсей: Экзоскелет': (20, 10, ['Призыв — 20 чакры.', 'Поддержание — 10 чакры.']),
        'Сокрытие в грязи': (15, 8, ['Активация 15 чакры, поддержание 8.']),
        'Каменное копьё': (10, 5, ['10 чакры активация, 5 поддержание.']),
        'Техника перевоплощения': (5, 1, ['Тратит 1 чакру за каждый следующий ход использования.']),
        'Сила Земли': (10, 5, ['Затраты:', '10 чакры — активация;', '5 чакры за пост — поддержание.']),
        'Режим охотника': (20, 10, ['Активация — 20 чакры, поддержание — 10.']),
        'Громоотвод': (15, 8, ['Активация — 15, поддержание — 8.']),
        'Скрытый камуфляж': (15, 8, ['Активация — 15 чакры, поддержание — 8 чакры.']),
        'Рой паучков': (10, 5, ['Призыв — 10', 'Поддержание — 5']),
        'Хрупкий доспех': (10, 5, ['Затрачивает 10 чакры на активацию и 5 – на поддержание (без учета контроля чакры).']),
        'Покров Молнии': (10, 5, ['Затрачивает 10 чакры на активацию и 5 – на поддержание (без учета контроля чакры).']),
        'Каменная Кожа': (10, 5, ['Затрачивает 10 чакры на активацию и 5 – на поддержание (без учета контроля чакры).']),
        'Поршневый кулак': (7, 0, ['Не требует чакры на поддержание.']),
        'Изменение отшельника': (0, 0, ['Сама техника чакру не тратит ни на активацию, ни на поддержание!']),
        'Печать Железной Паутины': (0, None, ['На распечатывание и запечатывание чакра не тратится.']),
        'Плащ-Невидимка': (5, 0, ['Требует чакры только на активацию.']),
        'Древесное превращение': (7, 0, []),
        'Режим реактивного маневрирования': (10, 5, []),
        'Воздушные клоны': (0, None, []),
        'Теневое клонирование': (0, None, []),
        'Иллюзорное клонирование': (5, None, ['Создание одного клона затрачивает 5 чакры.']),
        'Древесное клонирование': (10, None, []),
    }
    speed_clauses = {
        'FPV-дрон': ('medium', 'Средняя скорость полёта.'),
        'Паучий кокон': ('medium', 'Скорость средняя.'),
        'Разворачивающася паутина': ('medium', 'Скорость полёта снижена до средней.'),
        'Цветок паутины': ('fast', 'Скорость снарядов быстрая.'),
        'Ограничение паука': ('fast', 'Скорость быстрая.'),
        'Разрушение земли': ('fast', 'с быстрой скоростью'),
        'Лазерный луч': ('superfast', 'Скорость сверхбыстрая (с учётом бонуса ккг), т.е. считается как НИНх20.'),
        'Паутина молнии': ('medium', 'Средняя скорость (Нин х10).'),
        'Атакующие деревянные колья': ('medium', 'Скорость: средняя.'),
        'Удушающий захват': ('low', 'Скорость: низкая.'),
        'Копье Бога Грома': ('fast', 'Скорость: быстрая.'),
    }
    control_clauses = {
        'Сокрытие в грязи': ('Ян', 'Привязана к Ян.'),
        'Каменное копьё': ('Ян', 'Привязан к контролю Ян.'),
        'Чистый разум': ('Ян', 'Привязан к контролю Ян.'),
        'Режим охотника': ('Ян', 'Контроль чакры: Ян.'),
        'Покров Молнии': ('Ян', 'Контроль чакры: Ян.'),
        'Громоотвод': ('Ян', 'Привязан к чакре Ян, но также требует наличия стихии Молнии'),
        'Скрытый камуфляж': ('Ян', 'Контроль чакры: Ян.'),
        'Расенган': ('Простая чакра', 'Стандартный Расенган привязан к контролю простой чакры.'),
        'Призыв Белого Демона': ('Ян', 'Привязан к контролю чакры Ян.'),
        'Паутина Чакропровода': ('Ин', 'Контроль чакры: Ин.'),
        'Голос из глубины': ('Ян', 'Привязан к контролю Ян.'),
        'Кровь кузнеца: Саморазрушение': ('Ян', 'Контроль чакры: Ян.'),
        'Создание артефакта: Многоликий': ('Ян', 'Контроль чакры: Ян.'),
    }
    entries = []
    for (_, rank), group in groups.items():
        name = aliases.get(group[0]['name'], group[0]['name'])
        chosen = max(group, key=lambda occurrence: len(occurrence['description']))
        body = chosen['description']
        edits = []

        def replace(old, new='', reason='scalar_field'):
            nonlocal body
            if old not in body:
                raise ValueError(f'Missing curation clause for {name}: {old}')
            body = body.replace(old, new)
            edits.append({'original': old, 'replacement': new, 'reason': reason})

        category = classification[key(name)]
        parent = category if category in ('attack', 'defense', 'support') else (
            'special' if category in ('medical', 'sealing', 'sensory', 'craft') else 'support')
        subtype = None if category in ('attack', 'defense', 'support') else category
        activation = COSTS[rank]
        maintenance = (activation + 1) // 2 if subtype in ('mode', 'concealment', 'sensory') else None
        cost_basis = 'rank_rule'
        if name in ordinary:
            activation, maintenance, clauses = ordinary[name]
            cost_basis = 'source_explicit'
            for clause in clauses:
                replace(clause)
        if name == 'Стальной паук Кенсей: Экзоскелет':
            replace('12 (?) ОП', '12 ОП', 'user_confirmed')
        if name == 'Паутина Чакропровода':
            replace('Если союзник выходит за пределы 30 метров, нить разрывается, и её нужно прикреплять заново.',
                    'Если союзник выходит за пределы 20 метров + 10 метров за каждую единицу Нин выше 1, нить разрывается, и её нужно прикреплять заново.', 'user_confirmed')
        if name == 'Режим реактивного маневрирования':
            replace('В базе тратит 10 обычной чакры и 10 природной на активацию, в два раза меньше на поддержание.',
                    'Дополнительно расходует 10 природной чакры на активацию и 5 природной чакры на поддержание.', 'natural_chakra_in_description')
        if name == 'Поршневый кулак':
            replace('В базе тратит 7 обычной чакры и 7 природной.', 'Дополнительно расходует 7 природной чакры.', 'natural_chakra_in_description')
        if name == 'Древесное превращение':
            replace('не требует поддержания и не сбрасывается при получении урона', 'не сбрасывается при получении урона')
        if name == 'Иллюзорное клонирование':
            body = 'Стоимость создания оплачивается за каждого клона. ' + body
            edits.append({'original': '', 'replacement': 'Стоимость создания оплачивается за каждого клона.',
                          'reason': 'preserve_per_clone_condition_after_extracting_cost'})
        speed = None
        if name in speed_clauses:
            speed, clause = speed_clauses[name]
            replacement = 'При расчёте скорости учитывается бонус ККГ.' if name == 'Лазерный луч' else ''
            replace(clause, replacement)
        control = None
        if name in control_clauses:
            control, clause = control_clauses[name]
            replace(clause, 'Требует наличия стихии Молнии.' if name == 'Громоотвод' else '')
        # A named control of KKG is source data; the concrete lineage is not guessed.
        if name in ('Режим реактивного маневрирования', 'Поршневый кулак'):
            control = 'ККГ'
        body = re.sub(r'[ \t]+', ' ', body)
        body = '\n'.join(line.strip() for line in body.splitlines() if line.strip())
        body = body[:1].upper() + body[1:]
        fields = {
            'name': name, 'rank': rank, 'technique_type': parent, 'technique_subtype': subtype,
            'activation_chakra_cost': activation,
            'activation_cost_override': activation if activation != COSTS[rank] else None,
            'maintenance_chakra_cost': maintenance, 'maintenance_enabled': maintenance is not None and maintenance > 0,
            'maintenance_cost_override': maintenance if name in ordinary else None,
            'attack_speed': speed, 'chakra_control_required': None, 'chakra_control_name': control,
            'description': body, 'author_character_id': None,
            'clan_id': None, 'owner_character_id': None,
        }
        entry = {
            'source_key': 'combat_' + sha((key(name) + '|' + rank).encode())[:24],
            'fields': fields,
            'references': {'clan_key': None, 'character_key': None},
            'source_occurrences': [occurrence['occurrence_id'] for occurrence in group],
            'selected_occurrence': chosen['occurrence_id'],
            'aliases': sorted({occurrence['name'] for occurrence in group} - {name}),
            'normalization': {'activation_cost_basis': cost_basis, 'classification_basis': 'curated_from_description',
                              'edits': edits},
            'unknown_fields': ['chakra_control_required'] + ([] if control else ['chakra_control_name']),
            'issues': [],
        }
        if control == 'ККГ':
            entry['issues'].append({'code': 'lineage_control_unspecified', 'message': 'Источник указывает ККГ без конкретного справочника контроля; название сохранено, ID не выдуман.'})
        entries.append(entry)
    assert len(occurrences) == 107, len(occurrences)
    assert len(entries) == 101, len(entries)
    bundle = {
        'schema_version': 1,
        'source': {'file': 'source.txt', 'original_filename': 'техники.txt' if SOURCE == OUT / 'source.txt' else SOURCE.name, 'sha256': sha(raw), 'encoding': 'utf-8', 'occurrence_count': len(occurrences)},
        'decisions': {
            'all_access_public': True, 'explicit_costs_take_precedence': True, 'natural_chakra_in_description': True,
            'merge_replacement_100m': True, 'chakra_web_break_uses_scaling_range': True, 'kensei_armor_points': 12,
            'transformation_alias_merge': 'curator: the same mechanics; leading illustrative abbreviation differs',
            'body_flicker_merge': 'curator: preserve the longer text including minimum distance of 1m',
        },
        'entries': entries,
    }
    (OUT / 'source.txt').write_bytes(raw)
    dump(OUT / 'occurrences.json', {'source_sha256': sha(raw), 'occurrences': occurrences})
    dump(OUT / 'normalized.json', bundle)
    print(f'{len(occurrences)} source occurrences -> {len(entries)} normalized entries')

if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()
