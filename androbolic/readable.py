"""Small text summaries for the local terminal. JSON remains the machine interface."""

_RU = {
    "hdmi-output": "выход HDMI",
    "reduce_background_cpu": "Ожидаемый эффект — меньше фоновой нагрузки на процессор.",
    "stop_optional_work": "Ожидаемый эффект — остановка работы ненужного приложения.",
    "respond_to_cpu_demand": "Ожидаемый эффект — более быстрая реакция частоты процессора на нагрузку.",
    "delayed_notifications": "задержка уведомлений", "delayed_sync": "задержка синхронизации",
    "app_unavailable": "приложение недоступно до возврата", "power_and_heat": "рост расхода энергии и нагрев",
    "owner_approval": "подтверждение владельца",
    "consider_keeping_with_owner": "Обсудите с владельцем, оставить ли изменение. Сохраните квитанцию.",
    "interval_start_drift": "условия начала измерений расходятся",
    "interval_power_mismatch": "смена питания после измерения",
    "storage_observation_changed": "изменился источник данных о накопителе",
    "more_low_memory_reports": "больше завершений при нехватке памяти",
    "incomplete_exit_observations": "неполные данные о завершении процессов",
    "higher_observed_charge_use": "измерен больший расход заряда",
    "larger_observed_temperature_rise": "более сильный нагрев за интервал",
    "different_observation_conditions": "условия интервалов различаются",
    "home": "Home", "notifications": "уведомления", "alarm": "будильник", "calls": "звонки",
    "sync": "синхронизация",
    "review_retention_cause": "Нехватка ОЗУ не подтверждена для всех перезапусков. Проверьте причины.",
    "payments": "платежи", "media": "медиа", "bluetooth-audio": "звук Bluetooth", "hdmi-input": "вход HDMI",
    "remote-buttons": "кнопки пульта", "casting": "трансляция", "navigation": "навигация", "camera": "камера",
    "steering-controls": "кнопки руля", "network": "сеть",
    "works": "работает", "unchecked": "не проверено", "fails": "сбой",
    "verify_home": "Не удалось определить Home. Проверьте домашний экран.",
    "record_baseline": "Сначала измерьте задачу с помощью trial-record before.",
    "record_joint_baseline": "Нужны новые исходные замеры запуска, работы и переключения.",
    "common_process": "хотя бы один процесс виден во всех снимках",
    "different_processes": "в конце видны только другие процессы",
    "no_longer_visible": "к концу наблюдения процессы не видны",
    "protect_switch_apps": "Укажите оба приложения через --keep-package, каждое отдельно.",
    "record_return_baseline": "Замерьте возврат после выгрузки и первое действие в приложении.",
    "review_memory_app": "Уточните, нужно ли это приложение и что должно продолжать работать. Изменений нет.",
    "review_reload_pressure": "Не найдено ненужное приложение, которое устойчиво занимает много дефицитной ОЗУ.",
    "review_joint_pressure": "Проверьте фоновую нагрузку и дефицит ОЗУ во время задержки. "
                             "Уточните, какое приложение можно временно отключить.",
    "record_matching_baseline": "Повторите исходное измерение по прежним правилам, сохраните его вне истории.",
    "review_fresh_plan": "Проверьте новый план вместе с владельцем.",
    "review_controlled_trials": "Сравните контрольные замеры после перезагрузки отдельно.",
    "check_active_change": "Сначала проверьте незавершённое изменение и возможность отката.",
    "check_emulator_status": "Проверьте состояние отдельного эмулятора.",
    "check_required_functions": "Проверьте все необходимые функции.",
    "review_observations": "Данных для изменения недостаточно. Повторите замер при появлении задержки.",
    "workload-check": "Сравните варианты задачи без изменения системы через workload-check.",
    "review_memory": "Проверьте перезагрузку приложений при переключении и повторите замер памяти.",
    "review_storage": "Проверьте место в хранилище и резервные копии.",
    "compare_local_copy": "Сравните с воспроизведением локальной копии.",
    "repeat_when_stable": "Дождитесь стабильных условий по питанию и нагреву, затем повторите измерение.",
    "offer_rollback": "Преимущество не подтверждено. Предложите владельцу откат.",
    "offer_rollback_now": "Отказ нужной функции. Остановите изменения и предложите откат сейчас.",
    "measure_after_rollback": "Согласуйте откат и повторите измерение после восстановления.",
    "repeat_independently": "Повторите независимый цикл с проверкой отката.",
    "repeat_manual_comparison": "Повторите ручное сравнение.",
    "repeated_manual_reduction": "По вашим данным, порог снижения достигнут в обоих циклах. Скорость не измерялась.",
    "do_not_repeat": "Оснований повторно применять изменение нет.",
    "repeated_in_records": "Результат повторился в предоставленных записях.",
    "inconclusive": "Устойчивого результата нет.", "no_clear_benefit": "Убедительного преимущества нет.",
    "review_with_owner": "Обсудите результат с владельцем. Требуется новая проверка на устройстве.",
    "review_conditions": "Проверьте сопоставимость условий.",
    "reference_drift": "Исходное время изменилось между циклами.",
    "duplicate_activity_samples": "измерения разных задач полностью совпадают, повторите их независимо",
    "no_matching_change": "Подходящего изменения для текущей нагрузки нет.",
    "check_restoration": "Перепроверьте восстановление.", "check_incomplete_trials": "Проверьте незавершённые циклы.",
    "investigate_failed_functions": "Разберитесь с отказом функций до любых других изменений.",
    "avoid_regression": "Измерено ухудшение. Не повторяйте изменение.",
    "function_failed": "сбой функции", "checks_incomplete": "функции проверены не полностью",
    "below_threshold": "порог в мс не достигнут", "below_percent_target": "процентный порог не достигнут",
    "conditions_unconfirmed": "условия не подтверждены", "missing_restored": "нет замера после отката",
    "incomplete_trial": "неполный цикл", "boot_unverified": "сеанс загрузки не подтверждён",
    "restored_timing_drift": "после отката время за пределами исходного диапазона",
    "controlled_reload": "контрольная выгрузка процесса, только для диагностики",
    "regression": "ухудшение", "slower_observed": "дольше по замерам, причина неизвестна",
    "power_changed": "изменилось питание", "thermal_mitigation": "ограничение из-за нагрева",
    "conditions_partially_observed": "неполные данные об условиях",
    "conditions_unavailable": "не удалось проверить питание или нагрев",
    "low_storage": "на разделе данных осталось меньше 10% места",
    "unverified_memory_cause": "есть другие или неизвестные причины завершения",
    "missing_reference_exits": "в одной из опорных фаз выгрузок не было",
    "missing_reference_reloads": "хотя бы в одной опорной фазе не замечено перезагрузок экрана",
    "insufficient_reduction": "сокращение меньше 30%",
    "thermal_differs_between_trials": "разные условия нагрева", "power_differs_between_trials": "разное питание",
    "memory_capacity_changed": "изменился объём ОЗУ", "capacity_differs_between_trials": "разный объём ОЗУ",
    "review_failed_functions": "Проверьте отказавшие функции.",
    "review_failed_functions_after_restore": "Проверьте отказавшие функции после отката.",
    "review_result": "Сверьте замеры и работу нужных функций.",
    "sustained_cpu": "фоновая нагрузка на CPU", "large_pss_under_pressure": "занимает значительную долю ОЗУ при дефиците",
    "large_pss_low_file_headroom": "большая доля ОЗУ при малом запасе по оценке старого ядра",
    "cpu_wait_both_samples": "ожидание CPU в обоих замерах", "writable_powersave_policy": "доступен режим powersave",
}


_EN = {
    "common_process": "at least one process visible throughout",
    "different_processes": "only different processes visible at the end",
    "no_longer_visible": "no processes visible at the end",
    "hdmi-input": "HDMI input", "hdmi-output": "HDMI output",
    "workload-check": "Compare these tasks manually with workload-check. No changes to Android.",
    "record_joint_baseline": "Record a fresh launch, work and switch baseline.",
    "protect_switch_apps": "Protect both apps with one --keep-package per app.",
    "record_return_baseline": "Record an observed return after process loss and the first in-app action.",
    "review_retention_cause": "Memory pressure did not explain all restarts. Review the causes.",
    "conditions_unavailable": "power or thermal readings unavailable",
    "low_storage": "less than 10% of data storage available",
    "unverified_memory_cause": "unrelated or unexplained exits",
    "missing_reference_exits": "no restarts in at least one reference",
    "missing_reference_reloads": "no visible reloads in at least one reference",
    "repeated_manual_reduction": "Your counts met the reduction threshold in both cycles. Speed was not measured.",
    "insufficient_reduction": "reduction below 30%",
    "review_memory_app": "Check whether you need this app and which functions must keep working. No changes made.",
    "review_reload_pressure": "No confirmed unused app consistently occupied a large share of RAM under pressure.",
    "controlled_reload": "controlled process removal for diagnosis only",
    "review_joint_pressure": "Check background CPU load and memory pressure during the delay. "
                             "Review which optional app could be disabled temporarily.",
    "offer_rollback_now": "A required function failed. Stop changes and offer rollback now.",
    "offer_rollback": "Benefit unconfirmed. Offer rollback to the owner.",
    "check_active_change": "Check the unfinished operation and its recovery first.",
    "reduce_background_cpu": "Expected effect — reduce background CPU work.",
    "stop_optional_work": "Expected effect — stop work by the optional app.",
    "respond_to_cpu_demand": "Expected effect — respond sooner to CPU demand.",
    "power_and_heat": "higher power use and temperature",
    "consider_keeping_with_owner": "Discuss keeping the change with the owner. Save the receipt.",
}


_TASKS_RU = {
    "everyday": ("Переключайтесь между двумя приложениями до отклика на ввод.",
                 "Сохраните и закройте один ненужный документ. Повторите и отметьте перезагрузки.",
                 "Откройте документ на прежнем месте и повторите переключение."),
    "music": ("Замерьте время до первого звука привычной записи.",
              "Включите локальную копию на той же громкости. Проверьте звук при выключенном экране.",
              "Вернитесь к исходному источнику, проверьте управление и переключение звука."),
    "reading": ("Откройте страницу с иллюстрациями и замерьте перелистывание.",
                "Возьмите текстовую копию той же главы. Проверьте кнопки и сохранение позиции.",
                "Откройте оригинал на прежнем месте и снова перелистните страницу."),
    "photo-frame": ("Замерьте время до полного появления следующего снимка.",
                    "Возьмите отдельные копии по размеру экрана в том же порядке и с тем же интервалом.",
                    "Выберите исходные фотографии. Проверьте качество и интервал."),
    "navigation": ("На стоянке замерьте расчёт одного маршрута между двумя точками.",
                   "На стоянке повторите с имеющейся офлайн-картой и проверьте голосовые подсказки.",
                   "На стоянке верните исходную карту и параметры маршрута. Проверьте указания."),
    "dashboard": ("Обновите все панели и замерьте время до отклика на ввод.",
                  "Просмотрите одну панель отдельно, сохраните оповещения и обновления.",
                  "Верните исходное расположение и проверьте все источники и оповещения."),
    "playback": ("Замерьте время до первого кадра местного видео.",
                 "Попробуйте копию меньшего разрешения. Проверьте пропуски кадров и синхронность звука.",
                 "Запустите оригинал. Проверьте звук и управление с пульта."),
    "reference": ("Найдите пять выбранных слов в локальном словаре.",
                  "Повторите поиск по меньшему текстовому индексу. Сверьте результаты.",
                  "Верните исходный словарь и повторите пять запросов."),
    "resume": ("Сохраните документ. Откройте обычным способом и замерьте время до первого ввода.",
               "Выйдите через Home и вернитесь к задаче из недавних приложений. Отметьте перезагрузки.",
               "Откройте как обычно. Проверьте сохранённое место и ввод."),
    "kiosk": ("С администратором замерьте операцию на тестовых данных.",
              "Попробуйте меньший тестовый набор. Сохраните управление и доступ к периферии.",
              "Верните тестовые данные. С администратором проверьте восстановление без сети."),
}

_RAM_RU = {
    "up_to_256": "Начните с одного небольшого файла. Проверьте перезапуск после выхода через Home.",
    "up_to_512": "Перейдите в одно другое приложение и обратно. Проверьте сохранение позиции.",
    "up_to_1024": "Переключайтесь между двумя приложениями. Проверьте перезагрузки и фоновый звук.",
    "above_1024": "Оцените дефицит памяти в привычной задаче до ограничения фоновой работы.",
    "unknown": "Объём неизвестен. Повторите одну задачу и отметьте перезагрузки.",
}


def _manual_steps(result, ru):
    work = result["workload"]
    labels = ("До", "Проба", "Вернуть") if ru else ("Before", "Trial", "Restore")
    steps = _TASKS_RU[result["purpose"]] if ru else (work["baseline"], work["alternative"], work["restore"])
    memory = "ОЗУ — " + _RAM_RU[work["memory_band_mib"]] if ru else "RAM — " + work["memory_test"]
    return [memory, *(f"{name} — {step}" for name, step in zip(labels, steps))]


def _readings(row, phases, ru):
    readings = []

    def field(states, key, title, scale=1):
        samples = [states[p].get(key) for p in phases if p in states]
        if any(value is not None for value in samples):
            def value(n):
                if n is None:
                    return "?"
                return str(n if scale == 1 else round(n / scale, 1))
            readings.append(title + " — " + " → ".join(value(n) for n in samples))

    resources = row.get("resource_snapshots", {})
    field(resources, "available_kib", "Доступно ОЗУ, МиБ" if ru else "Available RAM, MiB", 1024)
    field(resources, "free_plus_file_kib", "Свободно и занято файловыми страницами, МиБ" if ru
          else "Free memory plus file pages, MiB", 1024)
    field(resources, "cpu_some_avg10_percent", "Ожидание CPU, %" if ru else "CPU wait, %")
    systems = row.get("system", {}).get("snapshots", {})
    field(systems, "battery_temperature_deci_c", "Температура батареи, °C" if ru else "Battery temperature, °C", 10)
    field(systems, "zram_used_kib", "Использовано zRAM, МиБ" if ru else "zRAM in use, MiB", 1024)
    windows = row.get("intervals", {}).get("phases", {})
    if windows:
        seconds = windows["before"]["seconds"]
        readings.append(f"Дополнительный интервал, с — {seconds}" if ru else f"Additional window, s — {seconds}")
        field(windows, "mean_read_ms", "Среднее чтение, мс" if ru else "Mean read, ms")
        field(windows, "mean_write_ms", "Средняя запись, мс" if ru else "Mean write, ms")
        field(windows, "swap_out_pages", "Выгружено страниц" if ru else "Pages swapped out")
        field(windows, "new_low_memory_reports", "Новые завершения при нехватке ОЗУ" if ru else "New low-memory exits")
        field(windows, "charge_used_uah", "Расход заряда, мкА·ч" if ru else "Charge used, µAh")
        readings.append("Экономия заряда не доказана." if ru else "Charge savings remain unproven.")
    return readings


def _retention(result, ru):
    count = result["returns_per_phase"]

    def reason_text(key):
        return (_RU if ru else _EN).get(key, key.replace("_", " "))

    lines = [f"По {count} возвратов в каждой фазе. Исходная нагрузка → проба → откат." if ru else
             f"{count} returns each before, after and following rollback."]
    for number, row in enumerate(result["cycles"], 1):
        for key, title in (("restarts", "Перезапуски" if ru else "Restarts"),
                           ("low_memory", "Из-за нехватки ОЗУ" if ru else "Confirmed low memory"),
                           ("other", "Другие причины" if ru else "Other causes"),
                           ("unknown", "Без подтверждённой причины" if ru else "Unknown cause"),
                           ("pressure_samples", "Дефицит ОЗУ" if ru else "Memory pressure"),
                           ("missing_pressure_samples", "Нет данных о дефиците ОЗУ" if ru else "Missing pressure readings")):
            values = " → ".join(str(row["phases"][phase][key]) for phase in ("before", "after", "restored"))
            lines.append(f"{number} · {title} — {values}")
        for key, title in (("available_kib_median", "Доступно ОЗУ, КиБ" if ru else "Available RAM, KiB"),
                           ("swap_used_kib_median", "Занято в swap, КиБ" if ru else "Swap used, KiB"),
                           ("cpu_busy_percent_median", "Загрузка CPU, %" if ru else "CPU busy, %")):
            values = [row["phases"][phase][key] for phase in ("before", "after", "restored")]
            shown = " → ".join("?" if v is None else str(v) for v in values)
            lines.append(f"{number} · {title}, {'медиана' if ru else 'median'} — {shown}")
        if any(phase["low_storage"] is None for phase in row["phases"].values()):
            lines.append("Не во всех фазах удалось проверить накопитель." if ru else
                         "Storage could not be checked in every phase.")
        if row["reduction_percent"] is not None:
            value = row["reduction_percent"]
            lines.append(f"Сокращение относительно меньшего исходного числа — {value}%" if ru else
                         f"Reduction against the lower reference count — {value}%")
        if row["issues"]:
            lines.append(", ".join(reason_text(key) for key in row["issues"]))
    for reason in result["series_issues"]:
        if not any(reason in row["issues"] for row in result["cycles"]):
            lines.append(reason_text(reason))
    if result["all_reference_returns_under_pressure"]:
        lines.append("До изменения и после отката дефицит ОЗУ отмечен при каждом возврате." if ru else
                     "Every return before the change and after rollback showed memory pressure.")
    else:
        lines.append("Дефицит ОЗУ подтверждён не во всех замерах до изменения и после отката." if ru else
                     "Before the change and after rollback, not every return had confirmed memory pressure.")
    if result["goal_met"]:
        lines.append("В каждом цикле выгрузок стало меньше минимум на 30%." if ru else
                     "At least 30% fewer low-memory exits in every cycle.")
    else:
        lines.append("Снижение на 30% в двух полных циклах не подтверждено." if ru else
                     "A 30% reduction in two complete cycles was not established.")
    for key, label in (("failed", "Не работают" if ru else "Failed"),
                       ("unchecked", "Не проверены" if ru else "Unchecked")):
        if result[key]:
            names = [_RU.get(name, name) if ru else name for name in result[key]]
            lines.append(label + " — " + ", ".join(names))
    if result["failed"]:
        lines.append("Сохраните исходное состояние. Проверьте отказавшие функции после отката." if ru else
                     "Keep the original state. Recheck the failed functions after rollback.")
    elif result["unchecked"]:
        lines.append("Прежде чем повторять изменение, проверьте все нужные функции." if ru else
                     "Check all required functions before repeating the change.")
    lines.append("Скорость работы приложений не измерялась." if ru else "App speed was not measured.")
    return "\n".join(lines)


def render(result, language):
    ru = language == "ru"
    if result.get("kind") == "app-retention-v1":
        return _retention(result, ru)
    lines = []

    def label(key):
        return _RU.get(key, key) if ru else _EN.get(key, key.replace("_", " "))

    def names(values):
        return ", ".join(label(key) for key in values)

    def measurements(item):
        for key, title, scale in (("cpu_percent", "CPU, %", 1), ("pss_kib", "PSS, МиБ" if ru else "PSS, MiB", 1024)):
            samples = item.get(key) or []
            if any(value is not None for value in samples):
                values = ["?" if value is None else str(round(value / scale, 1)) for value in samples]
                lines.append(title + " — " + " → ".join(values))

    def timing(row):
        values = row["timing"]
        phases = ("before", "after", "restored")
        if "control" in values:
            phases = ("before", "control", "after", "restored")
            lines.append("С контролем после перезагрузки" if ru else "Includes reboot control")
        ms = " → ".join(str(values[p]["median_ms"]) if p in values else "—" for p in phases)
        reloaded = result.get("mode") == "reloaded"
        primary = "Запуск" if ru else "Launch"
        if reloaded:
            primary = "После выгрузки" if ru else "Reloaded return"
        elif result.get("mode") in ("resident", "observed-pair", "controlled-pair"):
            primary = "Возврат в памяти" if ru else "Resident return"
        prefix = primary + " · " if "activities" in row else ""
        lines.append(prefix + ms + (" мс" if ru else " ms"))
        lines.extend(_readings(row, phases, ru))
        lower = row.get("criterion", row).get("lower_bound_ms")
        if lower is not None:
            lines.append(f"Нижняя граница выигрыша — {lower} мс" if ru else f"Lower bound on gain — {lower} ms")
        for name, detail in row.get("activities", {}).items():
            title = {"work": "Работа в приложении" if ru else "In-app task",
                     "switch": "Переключение" if ru else "Task switch",
                     "reload": "После выгрузки" if ru else "Reloaded return",
                     "reload_work": "Действие после выгрузки" if ru else "Work after reload"}[
                         "reload_work" if reloaded and name == "work" else name]
            timings = detail["timing"]
            medians = " → ".join(str(timings[p]["median_ms"]) if p in timings else "—" for p in phases)
            lines.append(title + " · " + medians + (" мс" if ru else " ms"))
            bound = detail.get("lower_bound_ms")
            if bound is not None:
                lines.append(f"Нижняя граница выигрыша — {bound} мс" if ru else f"Lower bound on gain — {bound} ms")
            if detail.get("issues"):
                lines.append(names(detail["issues"]))
        issues = row.get("criterion", row).get("issues", row.get("environment_issues", ()))
        if issues:
            lines.append(names(issues))

    if result.get("synthetic"):
        lines.append("Синтетический пример. Реальное устройство не проверялось." if ru else
                     "Synthetic example. No device was tested.")
    if "api_level" in result:
        lines.append("Android API " + str(result["api_level"] or "?"))
    if result.get("workload", {}).get("parked_only"):
        lines.append("Только на стоянке." if ru else "Park before working on a vehicle.")
    if "keep_functions" in result:
        lines.append(("Сохранить и проверить — " if ru else "Keep and test — ") + names(result["keep_functions"]))
    if result.get("next_step") == "workload-check" and result.get("workload", {}).get("manual_only"):
        lines.extend(_manual_steps(result, ru))
        if result.get("manual_returns"):
            count = result["manual_returns"]["returns_per_phase"]
            lines.append(f"В каждой фазе вернитесь к той же задаче из второго приложения {count} раз. "
                         "Сохраните данные, оставьте обе задачи открытыми. Считайте видимые перезагрузки экрана. "
                         "Введите три числа в workload-check --reload-counts ДО ПРОБА ВОЗВРАТ. Причина неизвестна."
                         if ru else f"Make {count} returns from the same second app in each phase. Save your work "
                         "and keep both tasks open. Count visible screen reloads. Enter the three totals with "
                         "workload-check --reload-counts BEFORE AFTER RESTORED. The cause is unknown.")
    if "visible_reloads" in result or "visible_reload_cycles" in result:
        cycles = result.get("visible_reload_cycles", [result])
        count = result["returns_per_phase"]
        lines.append(f"По наблюдениям владельца, по {count} возвратов в каждой фазе. Причина перезагрузок неизвестна."
                     if ru else f"Owner observations, {count} returns per phase. Cause of reloads unknown.")
        for index, row in enumerate(cycles, 1):
            totals = " → ".join(str(row["visible_reloads"][k]) for k in ("before", "after", "restored"))
            lines.append(f"Цикл {index}. Перезагрузки экрана — {totals}." if ru else
                         f"Cycle {index}. Screen reloads — {totals}.")
            gain = row["reduction_percent"]
            if gain is not None:
                change = ("Снижение" if ru else "Reduction") if gain >= 0 else ("Рост" if ru else "Increase")
                lines.append(change + (" относительно меньшего из двух опорных значений" if ru else
                                       " against the smaller reference count") + f" — {abs(gain):g}%.")
            if row["issues"]:
                lines.append(names(row["issues"]))
        if len(cycles) == 2:
            local = {issue for row in cycles for issue in row["issues"]}
            shared = [issue for issue in result["issues"] if issue not in local]
            if shared:
                lines.append(names(shared))
        elif result["verdict"] == "repeat_manual_comparison":
            lines.append("Повторите все три фазы и добавьте новые числа через --repeat-reload-counts ДО ПРОБА ВОЗВРАТ."
                         if ru else "Repeat all three phases and add --repeat-reload-counts BEFORE AFTER RESTORED.")
    if isinstance(result.get("resource_snapshots"), list):
        sample = {"resource_snapshots": dict(enumerate(result["resource_snapshots"])),
                  "system": {"snapshots": dict(enumerate(result.get("system", {}).get("snapshots", [])))}}
        lines.extend(_readings(sample, range(len(result["resource_snapshots"])), ru))
    routes = result.get("measurement_routes")
    if result.get("retention_protocol") and not result.get("retention_baseline"):
        if routes:
            lines.append("Выберите один вид замера. Продолжайте только при повторной рекомендации с исходным замером."
                         if ru else "Choose one measurement. Proceed only if the guide recommends it again with the baseline.")
        lines.append("Для подсчёта перезапусков сделайте 20 возвратов без закрытия задач." if ru else
                     "Count process restarts across 20 returns without closing tasks.")
        if not result["retention_protocol"].get("exit_history_supported", True):
            lines.append("На этой версии причина перезапуска недоступна. Для подсчёта достаточно исходного замера."
                         if ru else "The restart reason is unavailable on this version. Record the initial count only.")
    if result.get("retention_baseline"):
        counts = result["retention_baseline"]
        lines.append(("Перезапуски / подтверждённая нехватка ОЗУ" if ru else "Restarts / confirmed low memory")
                     + f' — {counts["restarts"]} / {counts["low_memory"]}')
        measured = counts["pressure_samples"]
        total = result["retention_protocol"]["returns"]
        missing = counts["missing_pressure_samples"]
        lines.append(f"Дефицит ОЗУ при возвратах — {measured}/{total}. Без данных — {missing}." if ru else
                     f"Memory pressure during returns — {measured}/{total}. Missing readings — {missing}.")
    if result.get("measurement_tasks"):
        if "reload" in result["measurement_tasks"]:
            lines.append("В режиме reloaded замерьте возврат и первое действие после выгрузки "
                         "(--samples-ms, --work-ms). В observed-pair эти два списка относятся к живому процессу, "
                         "а --reload-ms и --reload-work-ms к восстановлению." if ru else
                         "Use reloaded for a return and first action after process loss (--samples-ms, --work-ms). "
                         "In observed-pair these two lists are for a resident app. Record --reload-ms and "
                         "--reload-work-ms for the restored app.")
        else:
            lines.append("Холодный запуск, действие в приложении и возврат к открытой задаче. "
                         "Запишите --samples-ms, --work-ms и --switch-ms в каждой фазе." if ru else
                         "Time a cold launch, an in-app action and a return to the existing task. "
                         "Record --samples-ms, --work-ms and --switch-ms in each phase.")
    signal = result.get("memory_signal")
    if signal == "estimated_low":
        lines.append("Запас ОЗУ мал по приблизительной оценке. Учтены свободная память и файловые страницы. "
                     "MemAvailable недоступен." if ru else
                     "Low memory estimate from free memory and file pages. MemAvailable is unavailable.")
    elif signal and (result.get("symptom") == "reload" or result.get("workload", {}).get("manual_only")):
        seen = {"observed": 2, "transient": 1, "not_observed": 0}.get(signal, "?")
        lines.append(f"Дефицит ОЗУ в текущих замерах — {seen}/2." if ru else
                     f"Memory pressure in the current scan — {seen}/2.")
        if signal in ("transient", "not_observed") and result.get("next_step") == "review_reload_pressure":
            lines.append("Повторите диагностику во время медленного переключения с той же фоновой нагрузкой." if ru else
                         "Repeat the scan during a slow switch with the same background workload.")
    if signal in ("estimated_low", "observed") and result.get("workload", {}).get("manual_only"):
        lines.append("Оба замера показывают малый запас ОЗУ. Сначала сравните более лёгкий вариант той же задачи."
                     if ru else "Both readings suggest little memory headroom. Compare the lighter workload first.")
    if signal == "unavailable":
        lines.append("Недостаточно данных о дефиците ОЗУ." if ru else "Insufficient memory pressure data.")
    if result.get("incomplete_memory_apps"):
        count = result["incomplete_memory_apps"]
        lines.append(f"При нехватке памяти не удалось измерить PSS. Приложений без полной оценки — {count}. Повторите замер."
                     if ru else f"Androbolic could not measure PSS under memory pressure. Affected apps — {count}. Repeat the scan.")
    if result.get("keep_packages"):
        lines.append("Повторите каждый --keep-package при создании плана и применении." if ru else
                     "Repeat every --keep-package option when planning and applying the change.")
    for target in result.get("target_observations", ()):
        count = target["new_low_memory_reports"]
        exits = "новые завершения при нехватке ОЗУ" if ru else "new low-memory exits"
        status = label(target["processes"]) if target["processes"] != "unknown" else ("нет данных" if ru else "unknown")
        lines.append(f'{target["package"]} · {status} · {exits} — {count if count is not None else "?"}')
    if result.get("recovery"):
        lines.append(", ".join(result["recovery"]))
    if result.get("memory_review"):
        review = result["memory_review"]
        lines.append(("Только для проверки" if ru else "Review only") + " — " + review["package"])
        lines.append(names(review["reasons"]))
        measurements(review)
    if result.get("recommendation") and isinstance(result["recommendation"], dict):
        item = result["recommendation"]
        target = item.get("package") or f'{item["policy"]} {item["previous"]} → {item["value"]}'
        lines.extend([names(item["reasons"]), f'{target} · {item["next_plan"]} · {item["rollback"]}'])
        measurements(item)
        if "expected_effect" in item:
            lines.append(label(item["expected_effect"]))
            lines.append(("Риски — " if ru else "Risks — ") + names(item["risks"]))
            if result.get("recovery_check"):
                lines.append("Исходное состояние прочитано. Журнал проверен. Сам откат ещё не проверен." if ru
                             else "Original state read and journal checked. Actual restoration is still unverified.")
            else:
                lines.append("Для проверки восстановления нужен исходный замер." if ru else
                             "Recovery checks require a baseline first.")
            def sequence(steps):
                return " → ".join(label(step) if step == "owner_approval" else step for step in steps)

            if routes:
                lines.append(("Перезапуски — " if ru else "Restarts — ") + sequence(routes["retention"]))
                lines.append(("Время отклика — " if ru else "Response time — ") + sequence(routes["timing"]))
            else:
                lines.append(("Порядок после согласования — " if ru else "Review sequence — ") +
                             sequence(result["steps"]))
    if result.get("supporting_cycles"):
        lines.append(("Подтверждающих циклов в локальной истории — " if ru else "Supporting local cycles — ")
                     + str(result["supporting_cycles"]))
    if result.get("system", {}).get("defer"):
        lines.append(names(result["system"]["defer"]))
    limits = result.get("threshold")
    if limits:
        unit = " мс" if ru else " ms"
        minimum = str(limits["min_gain_ms"]) + unit
        if "min_gain_percent" in limits:
            minimum += (" и " if ru else " and ") + str(limits["min_gain_percent"]) + "%"
        lines.append(("Минимальный выигрыш — " if ru else "Minimum gain — ") + minimum)
        lines.append(("Погрешность — ±" if ru else "Timing uncertainty — ±") + str(limits["timing_error_ms"]) + unit)
    if "timing" in result or "timeline" in result or "cycles" in result:
        lines.append("Медианы до → после → после возврата" if ru else "Medians before → after → restored")
    if "timing" in result:
        timing(result)
    for n, row in enumerate(result.get("timeline", result.get("cycles", [])), 1):
        variant = row.get("variant")
        heading = ("Цикл " if ru else "Cycle ") + str(n)
        if variant:
            heading += (" · Вариант " if ru else " · Variant ") + str(variant)
        lines.append(heading)
        timing(row)
    for key, status in result.get("functional_checks", {}).items():
        if isinstance(status, dict):
            status = "fails" if "fails" in status.values() else "unchecked" if "unchecked" in status.values() else "works"
        lines.append(label(key) + " — " + label(status))
    if result.get("preferred_variant"):
        lines.append(("Вариант для проверки " if ru else "Variant for review ") + str(result["preferred_variant"]))
    for key in ("verdict", "decision", "next_step"):
        if key in result and not (key == "next_step" and routes):
            lines.append(label(result[key]))
    if "next_step" not in result and isinstance(result.get("recommendation"), str):
        lines.append(label(result["recommendation"]))
    if result.get("rollback_verified") is False:
        lines.append("Возврат по данным владельца. Состояние устройства не проверено." if ru else
                     "Owner-reported restoration. Device state was not verified.")
    if result.get("requires_owner_approval") and result.get("recommendation"):
        if result.get("symptom") == "reload":
            lines.append("Согласуйте откат отдельно. После него повторите исходную нагрузку."
                         if ru else "Ask separately before rollback. Replay the original workload afterwards.")
        lines.append("Ускорение не подтверждено. Для изменения нужен новый план и подтверждение владельца." if ru else
                     "Speedup unconfirmed. Changes require a fresh plan and the owner's approval.")
    return "\n".join(lines)
