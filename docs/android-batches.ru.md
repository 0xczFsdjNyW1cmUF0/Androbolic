# Проверки по версиям Android

[← Androbolic](../README.ru.md) · [English](android-batches.md)

В [матрице JSON](../android-batches.json) есть отдельная запись для каждого уровня API Android с 24 по 37. Близкие версии могут использовать одинаковые правила. Уровень API помогает выбрать проверки, а поддержку изменений подтверждают на конкретной прошивке. [Полный каталог](feature-catalogue.ru.md) содержит и пункты, которые не входят в выбранный набор.

## Команды

```text
python3 batch.py inspect
python3 batch.py plan --api-level 34
python3 batch.py plan --profile examples/device-profile.json
python3 batch.py simulate --api-level 24 --launcher-failure
```

В Windows используйте `py -3` или `python`. `inspect` читает возможности, замеры ресурсов и список пакетов, когда в списке ADB есть только одно авторизованное устройство. `plan` работает без подключения. `simulate` меняет только виртуальное устройство. [Подключение из терминала](setup.ru.md#команды-в-терминале)

| API | Android | Какие проверки добавляются |
| --- | --- | --- |
| 24–25 | 7.0–7.1 | Проверки старых вариантов ADB и dexopt. Беспроводная отладка и новые механизмы замораживания приложений требуют отдельного подтверждения. |
| 26–27 | 8.0–8.1 | Ограничения Android 8 на фоновую работу приложений. |
| 28–29 | 9–10 | App Standby и совместимость с частным DNS. В Android 10 добавляются зависящие от устройства сигналы нехватки ресурсов PSI. |
| 30–32 | 11–12L | Доступ к файлам через Scoped Storage, наличие cgroup v2 и поддержка замораживания кешированных приложений. В Android 12 — влияние гибернации неиспользуемых приложений. |
| 33 | 13 | Беспроводная отладка на Android TV и проверка прежнего варианта dexopt. |
| 34–36 | 14–16 | ART Service, правила замораживания кешированных приложений, тайм-ауты фоновых служб с уведомлением в Android 15 и квоты заданий в Android 16. |
| 37 | 17 | Чтение данных до проверки работы с памятью и фоновым звуком на оборудовании. |
| Другая или неизвестная | — | Инвентаризация в режиме чтения. Отдельный сценарий симуляции для версии недоступен. |

Тестовые профили используют два варианта исходного значения анимации. В старых оно отсутствует, в новых задано явно. Это проверяет оба способа восстановления. Значения по умолчанию на реальном устройстве зависят от прошивки. Для каждого синтетического API 24–36 проверяются успешный сценарий и восстановление после сбоя. Для API 37 и неизвестных версий тесты подтверждают режим чтения.

Изменения на реальном устройстве требуют точной модели и сборки, проверки защищённых функций, привязки к выбранному подключению ADB и одноразовой записи для испытанного отката. После обновления прошивки запустите диагностику заново. Для подтверждённых наблюдений используйте [шаблон отчёта](device-report.ru.md).

[Версии SDK и уровни API](https://developer.android.com/tools/releases/platforms) · [Беспроводная отладка](https://developer.android.com/tools/adb#connect-to-a-device-over-wi-fi) · [Ограничения фоновой работы](https://developer.android.com/about/versions/oreo/background) · [App Standby](https://developer.android.com/topic/performance/appstandby) · [Гибернация](https://developer.android.com/topic/performance/app-hibernation) · [Замораживание кешированных приложений](https://source.android.com/docs/core/perf/cached-apps-freezer) · [ART Service](https://source.android.com/docs/core/runtime/configure/art-service) · [Тайм-ауты служб Android 15](https://developer.android.com/about/versions/15/changes/foreground-service-types) · [Изменения в Android 17](https://developer.android.com/about/versions/17/release-notes)
