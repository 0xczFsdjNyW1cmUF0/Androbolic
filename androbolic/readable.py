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
    "payments": "платежи", "media": "медиа", "bluetooth-audio": "звук Bluetooth", "hdmi-input": "вход HDMI",
    "remote-buttons": "кнопки пульта", "casting": "трансляция", "navigation": "навигация", "camera": "камера",
    "steering-controls": "кнопки руля", "network": "сеть",
    "works": "работает", "unchecked": "не проверено", "fails": "сбой",
    "verify_home": "Не удалось определить Home. Проверьте домашний экран.",
    "record_baseline": "Сначала измерьте задачу с помощью trial-record before.",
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
    "do_not_repeat": "Оснований повторно применять изменение нет.",
    "repeated_in_records": "Результат повторился в предоставленных записях.",
    "inconclusive": "Устойчивого результата нет.", "no_clear_benefit": "Убедительного преимущества нет.",
    "review_with_owner": "Обсудите результат с владельцем. Требуется новая проверка на устройстве.",
    "review_conditions": "Проверьте сопоставимость условий.",
    "reference_drift": "Исходное время изменилось между циклами.",
    "no_matching_change": "Подходящего изменения для текущей нагрузки нет.",
    "check_restoration": "Перепроверьте восстановление.", "check_incomplete_trials": "Проверьте незавершённые циклы.",
    "investigate_failed_functions": "Разберитесь с отказом функций до любых других изменений.",
    "avoid_regression": "Измерено ухудшение. Не повторяйте изменение.",
    "function_failed": "сбой функции", "checks_incomplete": "функции проверены не полностью",
    "below_threshold": "порог в мс не достигнут", "below_percent_target": "процентный порог не достигнут",
    "conditions_unconfirmed": "условия не подтверждены", "missing_restored": "нет замера после отката",
    "incomplete_trial": "неполный цикл", "boot_unverified": "сеанс загрузки не подтверждён",
    "restored_timing_drift": "после отката время за пределами исходного диапазона",
    "regression": "ухудшение", "slower_observed": "дольше по замерам, причина неизвестна",
    "power_changed": "изменилось питание", "thermal_mitigation": "ограничение из-за нагрева",
    "conditions_partially_observed": "неполные данные об условиях",
    "thermal_differs_between_trials": "разные условия нагрева", "power_differs_between_trials": "разное питание",
    "memory_capacity_changed": "изменился объём ОЗУ", "capacity_differs_between_trials": "разный объём ОЗУ",
    "review_failed_functions": "Проверьте отказавшие функции.",
    "review_failed_functions_after_restore": "Проверьте отказавшие функции после отката.",
    "review_result": "Сверьте замеры и работу нужных функций.",
    "sustained_cpu": "фоновая нагрузка на CPU", "large_pss_under_pressure": "занимает значительную долю ОЗУ при дефиците",
    "cpu_wait_both_samples": "ожидание CPU в обоих замерах", "writable_powersave_policy": "доступен режим powersave",
}


_EN = {
    "reduce_background_cpu": "Expected effect — reduce background CPU work.",
    "stop_optional_work": "Expected effect — stop work by the optional app.",
    "respond_to_cpu_demand": "Expected effect — respond sooner to CPU demand.",
    "power_and_heat": "higher power use and temperature",
    "consider_keeping_with_owner": "Discuss keeping the change with the owner. Save the receipt.",
}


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


def render(result, language):
    ru = language == "ru"
    lines = []

    def label(key):
        return _RU.get(key, key) if ru else _EN.get(key, key.replace("_", " "))

    def names(values):
        return ", ".join(label(key) for key in values)

    def timing(row):
        values = row["timing"]
        phases = ("before", "after", "restored")
        if "control" in values:
            phases = ("before", "control", "after", "restored")
            lines.append("С контролем после перезагрузки" if ru else "Includes reboot control")
        ms = " → ".join(str(values[p]["median_ms"]) if p in values else "—" for p in phases)
        lines.append(ms + (" мс" if ru else " ms"))
        lines.extend(_readings(row, phases, ru))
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
    if result.get("keep_packages"):
        lines.append("Повторите каждый --keep-package при создании плана и применении." if ru else
                     "Repeat every --keep-package option when planning and applying the change.")
    if result.get("recovery"):
        lines.append(", ".join(result["recovery"]))
    if result.get("recommendation") and isinstance(result["recommendation"], dict):
        item = result["recommendation"]
        target = item.get("package") or f'{item["policy"]} {item["previous"]} → {item["value"]}'
        lines.extend([names(item["reasons"]), f'{target} · {item["next_plan"]} · {item["rollback"]}'])
        if "expected_effect" in item:
            lines.append(label(item["expected_effect"]))
            lines.append(("Риски — " if ru else "Risks — ") + names(item["risks"]))
            if result.get("recovery_check"):
                lines.append("Исходное состояние прочитано. Журнал проверен. Сам откат ещё не проверен." if ru
                             else "Original state read and journal checked. Actual restoration is still unverified.")
            else:
                lines.append("Для проверки восстановления нужен исходный замер." if ru else
                             "Recovery checks require a baseline first.")
            lines.append(("Порядок после согласования — " if ru else "Review sequence — ") +
                         " → ".join(label(step) if step == "owner_approval" else step for step in result["steps"]))
    if result.get("supporting_cycles"):
        lines.append(("Подтверждающих циклов в локальной истории — " if ru else "Supporting local cycles — ")
                     + str(result["supporting_cycles"]))
    if result.get("system", {}).get("defer"):
        lines.append(names(result["system"]["defer"]))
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
        if key in result:
            lines.append(label(result[key]))
    if "next_step" not in result and isinstance(result.get("recommendation"), str):
        lines.append(label(result["recommendation"]))
    if result.get("rollback_verified") is False:
        lines.append("Возврат по данным владельца. Состояние устройства не проверено." if ru else
                     "Owner-reported restoration. Device state was not verified.")
    if result.get("requires_owner_approval"):
        lines.append("Ускорение не подтверждено. Для изменения нужен новый план и подтверждение владельца." if ru else
                     "Speedup unconfirmed. Changes require a fresh plan and the owner's approval.")
    return "\n".join(lines)
