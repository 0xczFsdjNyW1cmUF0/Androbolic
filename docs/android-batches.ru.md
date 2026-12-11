# Проверки по версиям Android

[← Androbolic](../README.ru.md) · [English](android-batches.md)

[Сценарии оптимизации по версиям Android](landscape.ru.md#сценарии-по-версиям-android) описывают будущие профили и проверки на реальных устройствах.

В [матрице версий](../androbolic/android-batches.json) есть отдельный план для каждого уровня API Android с 24 по 37. Диагностика читает профиль устройства, данные о ресурсах и список пакетов. В плане также перечислены темы для дальнейшей проверки на этой версии Android. [Полный каталог](feature-catalogue.ru.md)

## Команды

```text
python3 batch.py inspect
python3 batch.py plan --api-level 34
python3 batch.py plan --profile examples/device-profile.json
python3 batch.py simulate --api-level 24 --launcher-failure
```

В Windows используйте `py -3` или `python`. Если ADB ещё не готов, [начните с поиска устройств](setup.ru.md#команды-в-терминале). Для отдельного запуска `batch.py inspect` нужно одно авторизованное устройство и версия ADB с поддержкой идентификаторов подключений. `plan` работает без подключения, а `simulate` меняет только виртуальное устройство.

| API | Android | Темы для дальнейшей проверки |
| --- | --- | --- |
| 24–25 | 7.0–7.1 | Проверки старых вариантов ADB и dexopt. Беспроводная отладка и новые механизмы замораживания приложений требуют отдельного подтверждения. |
| 26–27 | 8.0–8.1 | Ограничения Android 8 на фоновую работу приложений. |
| 28–29 | 9–10 | App Standby и совместимость с частным DNS. В Android 10 добавляются зависящие от устройства сигналы нехватки ресурсов PSI. |
| 30–32 | 11–12L | Доступ к файлам через Scoped Storage, наличие cgroup v2 и поддержка замораживания кешированных приложений. В Android 12 — влияние гибернации неиспользуемых приложений. |
| 33 | 13 | Беспроводная отладка на Android TV и проверка прежнего варианта dexopt. |
| 34–36 | 14–16 | ART Service, правила замораживания кешированных приложений, тайм-ауты фоновых служб с уведомлением в Android 15 и квоты заданий в Android 16. |
| 37 | 17 | Режим чтения. Работа с памятью и фоновым звуком требует проверки на оборудовании. |
| Другая или неизвестная | — | Инвентаризация в режиме чтения. |

Тестовые профили используют два варианта исходного значения анимации. В старых оно отсутствует, в новых задано явно. Это проверяет оба способа восстановления. Значения по умолчанию на реальном устройстве зависят от прошивки. Для каждого синтетического API 24–36 проверяются успешный сценарий и восстановление после сбоя. Для API 37 и неизвестных версий тесты подтверждают режим чтения.

[Очистка на реальном устройстве](maintenance.ru.md) доступна для одного подходящего стороннего приложения на API 24–36 при активном пользователе Android с ID 0. Программа должна также подтвердить идентичность устройства и сборку. Диапазон API задаёт версии, которые принимает команда. Результат на конкретной прошивке можно записать в [отчёт](device-report.ru.md).

[Версии SDK и уровни API](https://developer.android.com/tools/releases/platforms) · [Беспроводная отладка](https://developer.android.com/tools/adb#connect-to-a-device-over-wi-fi) · [Ограничения фоновой работы](https://developer.android.com/about/versions/oreo/background) · [App Standby](https://developer.android.com/topic/performance/appstandby) · [Гибернация](https://developer.android.com/topic/performance/app-hibernation) · [Замораживание кешированных приложений](https://source.android.com/docs/core/perf/cached-apps-freezer) · [ART Service](https://source.android.com/docs/core/runtime/configure/art-service) · [Тайм-ауты служб Android 15](https://developer.android.com/about/versions/15/changes/foreground-service-types) · [Изменения в Android 17](https://developer.android.com/about/versions/17/release-notes)
