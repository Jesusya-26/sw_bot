import unittest

from sw_bot.modules.dossiers.parser import parse_dossier


class DossierParserTests(unittest.TestCase):
    def test_pasted_telegram_prefix_and_compact_technique_descriptions(self):
        snapshot = parse_dossier(
            "[31.10.2026 12:49] Автор: Имя: Тест\n"
            "## **Боевые техники**\n"
            "[31.10.2026 12:50] Автор: • Сердце гроз [С]—Описание\n"
            "• Замещение.- Другое описание\n"
            "• Закалка [В-А]—Несколько рангов"
        ).candidates[0]
        self.assertEqual("Тест", snapshot.profile["name"])
        self.assertEqual(["Сердце гроз", "Замещение", "Закалка"], [entry["name"] for entry in snapshot.techniques])
        self.assertEqual(["C", None, None], [entry["rank"] for entry in snapshot.techniques])
        self.assertIn("В-А", snapshot.techniques[2]["description"])
        self.assertEqual((), snapshot.unrecognized_blocks)

    def test_stat_headings_with_allocation_notes_end_social_techniques(self):
        snapshot = parse_dossier(
            "Имя: Тест\nСоциальные техники:\n• Провокация\n"
            "ТАЛАНТЫ (всего 40 очков на распределение)\n• Чакра: 7\n"
            "НАВЫКИ (доступно 2 очка на распределение):\n• Тайдзюцу: 1(+1)\n"
            "Контроль чакры:\n• Ян: 1"
        ).candidates[0]
        self.assertEqual(["Провокация"], [entry["name"] for entry in snapshot.techniques])
        self.assertEqual(3, len(snapshot.stats))

    def test_pasted_formatting_marks_do_not_hide_fields_or_section_headings(self):
        snapshot = parse_dossier(
            "\ufeff\u200eИМЯ: Тест\n\u200eДеревня: Коноха\n\u200fРанг: Генин\n"
            "\ufeff\u200eИнвентарь\nС собой:\n\ufeff\ufeff• Кунай ×2 (6)"
        ).candidates[0]
        self.assertEqual(snapshot.profile["name"], "Тест")
        self.assertEqual(snapshot.profile["village"], "konoha")
        self.assertEqual(snapshot.profile["rank"], "genin")
        self.assertEqual([(item["name"], item["quantity"]) for item in snapshot.inventory], [("Кунай", "2")])
        self.assertEqual(snapshot.unrecognized_blocks, ())

    def test_explicitly_empty_team_does_not_require_manual_review(self):
        for value in ("—", "–", "-", "нет", "отсутствует"):
            with self.subTest(value=value):
                result = parse_dossier(f"ИМЯ: Тест\nКоманда: {value}\nВозраст: 14")

                self.assertEqual(result.candidates[0].unrecognized_blocks, ())
                self.assertFalse(any(issue.code == "unrecognized_text" for issue in result.issues))
                self.assertEqual(result.candidates[0].profile["age"], 14)

    def test_named_team_is_retained_for_review_until_team_import_is_supported(self):
        result = parse_dossier("ИМЯ: Тест\nКоманда: Северный ветер")

        self.assertEqual(result.candidates[0].unrecognized_blocks, ("Команда: Северный ветер",))
        self.assertTrue(any(issue.code == "unrecognized_text" for issue in result.issues))

    def test_parses_multiple_candidates_without_inventing_omitted_values(self):
        result = parse_dossier(
            """ДОСЬЕ НИНДЗЯ
ИМЯ: Куби Номи
Рост: 170 см Вес: 58 кг
Ранг: Чунин
Возраст: 14 лет
Принадлежность: КОНОХАГАКУРЕ
Кошелёк: 0 рё
Стихия: Футон, Райтон
Класс: Мастер Фуиндзюцу, Мастер Фуиндзюцу
ТАЛАНТЫ
• Чакра: 60
• Ловкость: 60 (-5) [временно: +2]
НАВЫКИ
Контроль чакры:
• Ин: 3 (+1)
Репутация: 60 (8 ступень)
Статистика боёв: 5 побед — 0 поражений
Статистика миссий:
• D: выполнено 4 | провалено 0
УНИКАЛЬНЫЕ ТАЛАНТЫ И ТРАВМЫ
• Пустота в сердце — описание
Непонятный раздел: никогда не терять
ДОСЬЕ НИНДЗЯ
ИМЯ: Шираюки Бенико
Ранг: Чунин
Принадлежность: Коноха
"""
        )
        self.assertEqual(len(result.candidates), 2)
        first = result.candidates[0]
        self.assertEqual(first.profile["name"], "Куби Номи")
        self.assertEqual(first.profile["village"], "konoha")
        self.assertEqual(first.classes, ("Мастер Фуиндзюцу", "Мастер Фуиндзюцу"))
        stats = {row["code"]: row for row in first.stats}
        self.assertEqual(stats["agility"]["bonus"], "-5")
        self.assertEqual(stats["agility"]["temporary"], "2")
        self.assertIsNone(stats["chakra"]["temporary"])
        self.assertEqual(first.battle_statistics, {"wins": 5, "losses": 0, "draws": None})
        self.assertEqual(first.mission_statistics[0]["successes"], 4)
        self.assertEqual(first.features[0]["name"], "Пустота в сердце")
        self.assertIn("Непонятный раздел: никогда не терять", "\n".join(first.unrecognized_blocks))
        self.assertIsNone(result.candidates[1].wallet_ryo)

    def test_inventory_tree_modifications_and_techniques_preserved(self):
        result = parse_dossier(
            """ИМЯ: Тест
Принадлежность: Коноха
Ранг: Чунин
КОШЕЛЁК И СНАРЯЖЕНИЕ
С собой:
• Большой свиток ×1 (50)
В большом свитке (500/500):
• Техника «Присутствие Пустоты [S]» ×1 (500)
Автор: Куби
Надето:
• Катана с запечатанной техникой «Лазерный луч [B]» ×1 (10)
КО: 4
Владелец техники: Тэцу
Автор запечатывания: Куби
СПОСОБНОСТИ И КЛАСС
Боевые техники:
• Замещение [Е] — описание
Изучаемые боевые техники:
• Поток [D] — описание
Прогресс: 2 поста
Социальные техники:
• Лесть — (Защитная)
Подготовка: Нет
Эффект: описание
"""
        )
        snapshot = result.candidates[0]
        scroll, katana = snapshot.inventory
        self.assertTrue(scroll["is_container"])
        self.assertEqual(scroll["capacity"], "500")
        self.assertEqual(scroll["sealed_technique"]["technique"]["name"], "Присутствие Пустоты")
        self.assertEqual(scroll["sealed_technique"]["sealed_by"], "Куби")
        self.assertEqual(katana["modifications"][0]["modification_type"], "seal")
        self.assertEqual(katana["modifications"][0]["name"], "Лазерный луч [B]")
        self.assertEqual(katana["modifications"][0]["author"], "Куби")
        self.assertIn("КО: 4", katana["description"])
        known, learning, social = snapshot.techniques
        self.assertEqual(known["rank"], "E")
        self.assertEqual(known["status"], "known")
        self.assertEqual(learning["status"], "learning")
        self.assertEqual(learning["training_posts"], 2)
        self.assertEqual(social["category"], "defense")
        self.assertIn("Эффект: описание", social["description"])

    def test_unknown_text_and_ambiguous_parent_are_reported(self):
        result = parse_dossier(
            """ИМЯ: Тест
КОШЕЛЁК И СНАРЯЖЕНИЕ
С собой:
• Рюкзак ×1
• Рюкзак ×1
В рюкзаке (5/10):
• Кунай ×1
НЕИЗВЕСТНЫЙ РАЗДЕЛ
важный текст
"""
        )
        self.assertTrue(any(issue.code == "ambiguous_container" and issue.blocking for issue in result.issues))
        self.assertIn("важный текст", "\n".join(result.candidates[0].unrecognized_blocks))

    def test_unrecognized_document_returns_editable_candidate_and_warning(self):
        result = parse_dossier("Свободная анкета без стандартных заголовков")
        self.assertEqual(len(result.candidates), 1)
        self.assertIsNone(result.candidates[0].profile["name"])
        self.assertEqual(result.candidates[0].unrecognized_blocks, ("Свободная анкета без стандартных заголовков",))
        self.assertTrue(any(issue.blocking for issue in result.issues))

    def test_chakra_kind_is_preserved_as_text_and_only_explicit_numeric_requirement_is_parsed(self):
        result = parse_dossier(
            "ИМЯ: Тест\nБоевые техники:\n• Первая [E] — описание. Контроль чакры: Ян.\n• Вторая [D] — описание. Контроль чакры: 2.5."
        )
        first, second = result.candidates[0].techniques
        self.assertIsNone(first["chakra_control_required"])
        self.assertIn("Контроль чакры: Ян", first["description"])
        self.assertEqual(second["chakra_control_required"], "2.5")

    def test_slot_annotations_describe_one_item_without_defining_weight_or_capacity(self):
        for annotation in ("1 слот", "2 слота", "5 слотов"):
            with self.subTest(annotation=annotation):
                snapshot = parse_dossier(
                    f"ИМЯ: Тест\nИнвентарь\nС собой:\n• Пусковой механизм ({annotation})"
                ).candidates[0]
                item = snapshot.inventory[0]

                self.assertEqual(item["name"], "Пусковой механизм")
                self.assertEqual(item["quantity"], "1")
                self.assertIsNone(item["weight"])
                self.assertIsNone(item["capacity"])
                self.assertEqual(item["description"], f"Пусковой механизм ({annotation})")

    def test_slot_annotated_mechanism_can_contain_items_without_inheriting_equipped_location(self):
        snapshot = parse_dossier(
            """ИМЯ: Тест
Инвентарь
Надето:
• Усовершенствованный протез ×1 (10)
Усовершенствованный протез (2 слота):
• Пусковой механизм (1 слот)
• Телескопический механизм (1 слот)
В пусковом механизме (10/10):
• Сенбон ×50 (5)
С собой:
• Кунай ×1 (1)
"""
        ).candidates[0]
        prosthesis, launcher, telescope, ammo, kunai = snapshot.inventory

        self.assertEqual(prosthesis["location"], "equipped")
        self.assertIsNot(prosthesis["is_container"], True)
        self.assertEqual(prosthesis["mount_host"]["slot_capacity"], 2)
        self.assertIsNone(prosthesis["capacity"])
        self.assertEqual(launcher["parent_key"], prosthesis["key"])
        self.assertEqual(telescope["parent_key"], prosthesis["key"])
        self.assertIsNone(launcher["location"])
        self.assertIsNone(telescope["location"])
        self.assertTrue(launcher["is_container"])
        self.assertEqual(launcher["capacity"], "10")
        self.assertEqual(ammo["parent_key"], launcher["key"])
        self.assertIsNone(ammo["location"])
        self.assertEqual(ammo["quantity"], "50")
        self.assertIsNone(ammo["weight"])
        self.assertEqual(kunai["location"], "carried")
        self.assertIsNone(kunai["parent_key"])
        self.assertEqual(snapshot.unrecognized_blocks, ())

    def test_feature_narrative_colon_and_dash_subitems_remain_in_the_same_description(self):
        snapshot = parse_dossier(
            """ИМЯ: Тест
Особенности
• Особая печать — можно применять до боя.
На один предмет можно наложить не более одной печати, при этом сила техники зависит от веса объекта:
– техники C ранга в мелкие;
– техники B ранга в средние.
Метки можно накладывать на любые объекты.
• Другая особенность — отдельное описание.
"""
        ).candidates[0]

        self.assertEqual(len(snapshot.features), 2)
        self.assertEqual(
            snapshot.features[0]["description"],
            "можно применять до боя.\n"
            "На один предмет можно наложить не более одной печати, при этом сила техники зависит от веса объекта:\n"
            "– техники C ранга в мелкие;\n"
            "– техники B ранга в средние.\n"
            "Метки можно накладывать на любые объекты.",
        )
        self.assertEqual(snapshot.features[1]["name"], "Другая особенность")
        self.assertEqual(snapshot.unrecognized_blocks, ())

    def test_feature_limitations_and_cooldown_remain_in_description_before_unknown_heading(self):
        snapshot = parse_dossier(
            """ИМЯ: Тест
Особенности
• Необычный протез — запоминает технику.
Не работает: с техниками из свитков.
Откат: 3 хода.
НЕИЗВЕСТНЫЙ РАЗДЕЛ:
Нераспознанный текст.
"""
        ).candidates[0]

        self.assertEqual(
            snapshot.features[0]["description"],
            "запоминает технику.\nНе работает: с техниками из свитков.\nОткат: 3 хода.",
        )
        self.assertEqual(snapshot.unrecognized_blocks, ("НЕИЗВЕСТНЫЙ РАЗДЕЛ:", "Нераспознанный текст."))

    def test_unique_equipment_seal_selects_container_among_other_matching_items(self):
        result = parse_dossier(
            """ИМЯ: Тест
Инвентарь
С собой:
• Аэродинамический кунай ×10 (10)
• Аэродинамический кунай с техникой «Пылевая буря [C]» ×2 (2)
• Аэродинамический кунай с запечатанной техникой «Запечатывание снаряжения [A]» ×1 (1)
В аэродинамическом кунае (6/10):
• Взрывная печать ×1 (1)
"""
        )
        ordinary, attack_seal, equipment_seal, contents = result.candidates[0].inventory

        self.assertEqual(contents["parent_key"], equipment_seal["key"])
        self.assertIsNot(equipment_seal["is_container"], True)
        self.assertEqual(equipment_seal["sealing_profile"]["capacity"], "10")
        self.assertEqual(contents["placement_kind"], "sealed")
        self.assertIsNone(contents["location"])
        self.assertIsNone(ordinary["is_container"])
        self.assertIsNone(attack_seal["is_container"])
        self.assertFalse(any(issue.code == "ambiguous_container" for issue in result.issues))
        self.assertEqual(result.candidates[0].unrecognized_blocks, ())

    def test_multiple_equipment_seals_or_unrelated_seals_remain_ambiguous(self):
        for second_technique in ("Запечатывание снаряжения [B]", "Пылевая буря [C]"):
            with self.subTest(second_technique=second_technique):
                first_technique = (
                    "Запечатывание снаряжения [A]"
                    if second_technique == "Запечатывание снаряжения [B]"
                    else "Зыбучие пески [C]"
                )
                result = parse_dossier(
                    "ИМЯ: Тест\nИнвентарь\nС собой:\n"
                    f"• Кунай с запечатанной техникой «{first_technique}» ×1 (1)\n"
                    f"• Кунай с запечатанной техникой «{second_technique}» ×1 (1)\n"
                    "В кунае (1/10):\n• Взрывная печать ×1 (1)"
                )

                self.assertIsNone(result.candidates[0].inventory[2]["parent_key"])
                self.assertIn("В кунае (1/10):", result.candidates[0].unrecognized_blocks)
                self.assertTrue(any(issue.code == "ambiguous_container" and issue.blocking for issue in result.issues))

    def test_long_unfamiliar_feature_heading_is_still_reviewable(self):
        snapshot = parse_dossier(
            """ИМЯ: Тест
Особенности
• Особая печать — исходное описание.
История выполнения особых поручений за последние два года:
Текст неизвестного раздела.
"""
        ).candidates[0]

        self.assertEqual(snapshot.features[0]["description"], "исходное описание.")
        self.assertEqual(
            snapshot.unrecognized_blocks,
            ("История выполнения особых поручений за последние два года:", "Текст неизвестного раздела."),
        )

    def test_feature_dash_subitems_can_contain_colons(self):
        snapshot = parse_dossier(
            """ИМЯ: Тест
Особенности
• Особая печать — выбор предмета зависит от ранга.
– C ранг: мелкие предметы;
— B ранг: средние предметы.
"""
        ).candidates[0]

        self.assertEqual(
            snapshot.features[0]["description"],
            "выбор предмета зависит от ранга.\n– C ранг: мелкие предметы;\n— B ранг: средние предметы.",
        )
        self.assertEqual(snapshot.unrecognized_blocks, ())

    def test_explicit_item_quantity_before_slot_annotation_is_preserved(self):
        snapshot = parse_dossier("ИМЯ: Тест\nИнвентарь\nС собой:\n• Пусковой механизм ×2 (1 слот)").candidates[0]

        self.assertEqual(snapshot.inventory[0]["name"], "Пусковой механизм")
        self.assertEqual(snapshot.inventory[0]["quantity"], "2")
        self.assertIsNone(snapshot.inventory[0]["weight"])

    def test_known_poison_fillings_reference_base_equipment_and_keep_the_source(self):
        for filling in ("ядом", "обычным ядом", "смертельным ядом", "парализующим ядом"):
            with self.subTest(filling=filling):
                name = f"Сенбон с {filling}"
                line = f"{name} ×50 (5)"
                item = parse_dossier(f"ИМЯ: Тест\nИнвентарь\nС собой:\n• {line}").candidates[0].inventory[0]

                self.assertEqual(item["catalog_name"], "Сенбон")
                self.assertEqual(item["name"], name)
                self.assertEqual(item["description"], line)
                self.assertEqual(item["modifications"][0]["modification_type"], "poison")
                self.assertEqual(item["modifications"][0]["description"], name)

    def test_explosive_seal_abbreviation_references_base_equipment_and_keeps_unknown_payload(self):
        name = "Аэродинамический кунай с ВП"
        line = f"{name} ×2 (2)"
        item = parse_dossier(f"ИМЯ: Тест\nИнвентарь\nС собой:\n• {line}").candidates[0].inventory[0]

        self.assertEqual(item["catalog_name"], "Аэродинамический кунай")
        self.assertEqual(item["name"], name)
        self.assertEqual(item["description"], line)
        self.assertEqual(item["modifications"], [])

    def test_custom_variants_materials_and_unrelated_suffixes_keep_their_catalog_names(self):
        for name in (
            "Боевой кунай",
            "Кунай с чакропроводящей сталью",
            "Кунай с резной рукоятью",
            "Кунай с неизвестным ядом",
            "Кунай с ВП-украшением",
        ):
            with self.subTest(name=name):
                item = parse_dossier(f"ИМЯ: Тест\nИнвентарь\nС собой:\n• {name} ×1 (1)").candidates[0].inventory[0]

                self.assertEqual(item["catalog_name"], name)
                self.assertEqual(item["name"], name)


if __name__ == "__main__":
    unittest.main()
