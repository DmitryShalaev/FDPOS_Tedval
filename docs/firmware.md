# DPOS350P · Базовая прошивка и восстановление

[Plus T8d](plus-t8-ru.md) использует FDPOS_Tedval v0.2.7 и модули из комплекта PS R41. Текущая базовая версия задана в [firmware.json](../firmware.json). Для сборки T8d из готовых входных образов достаточно [инструкции Plus](plus-t8.md#reproduce-the-candidate).

## Build

Для воспроизведения заводского образа и Tedval на Windows x64 положите в `local/downloads/` два архива с исходными именами.

| Назначение | Архив |
|---|---|
| Заводские данные FNIRSI 20250619 | [DPOS350P_Firmware_file.zip](https://cdn.shopify.com/s/files/1/0694/8310/2426/files/DPOS350P_Firmware_file.zip) |
| Симулятор DPOS350P-JS 0.7.23 | [DPOS350P-PS-081226-R21-Full.zip](https://www.eevblog.com/forum/testgear/fnirsi-dpos350p-reverse-engineering-custom-firmware/?action=dlattach;attach=3000779) |

Из корня проекта запустите в PowerShell следующие команды. Сценарии подготовки проверяют хеши архивов, извлекают входные файлы и устанавливают инструменты в `local/`.

```powershell
.\tools\setup-inputs.ps1
.\tools\setup-build.ps1
.\local\tools\python-3.13.5\python.exe -B tools/build-stock.py
.\local\tools\python-3.13.5\python.exe -B tools/build-math.py
```

[Сборщик заводской версии](../tools/build-stock.py) сверяет результат побайтно с оригиналом. [Сборщик Tedval](../tools/build-math.py) проверяет основу и контрольную сумму контейнера. Для тестов в браузере выполните `.\tools\setup-simulator.ps1`. Подробности приведены в [описании симулятора](simulator.md).

| Образ | SHA-256 |
|---|---|
| [FNIRSI 20250619](https://github.com/ValitovTimur/FDPOS_Tedval/releases/download/v0.2.7/DPOS350P-FNIRSI-2025619.iso) · `local/stock/DPOS350P-FNIRSI-2025619.iso` | `6635ddd661fa6aa6a36672c1428e74d0f78913a24fd5a425cebedff0acefd58c` |
| [Tedval v0.2.7](https://github.com/ValitovTimur/FDPOS_Tedval/releases/download/v0.2.7/FDPOS_Tedval_v0_2_7.iso) · `build/math/flash/FDPOS_Tedval_v0_2_7.iso` | `3a72a6f4633c13ab66fdba9527701fa61d072678b50d4a5cb2552483dee43839` |

## Installation

Эти шаги относятся к штатному обновлению исправного DPOS350P. Сначала сохраните пользовательские файлы, убедитесь в совместимости образа и проверьте его SHA-256. У загрузчика расширение должно быть строчным `.iso` сразу после первой точки в имени. Для Tedval берите файл из `build/math/flash/`. У T8 используйте исходное имя из [комплекта Plus](../testing/plus-t8/).

1. Откройте **System → USB connect**. Если доступен выбор режима, нажмите **File Sharing**. Подключите прибор к ПК.
2. Сохраните имеющиеся файлы обновления на ПК. В корне диска прибора оставьте только один ISO для установки.
3. После завершения записи безопасно извлеките диск в Windows, закройте режим USB, отсоедините кабель и перезапустите прибор. Дождитесь окончания установки.
4. Проверьте версию в меню **System**. В оригинальной сборке Tedval интерфейс рассчитан на английский язык.

## Rollback

Для возврата на заводскую версию используйте проверенный `DPOS350P-FNIRSI-2025619.iso` из таблицы выше и ту же процедуру обновления. В заводском меню **Function** после **Color temperature** идёт **X-Y mode display**. Для прибора, который не загружается или не открывает накопитель, эта процедура неприменима.

## Math и USB

В **Function → Math** переключатель включает трассу M, стрелка открывает параметры. Доступны сумма и обе разности CH1 и CH2. Отключённый вход даёт 0 В. Скрытый включённый вход участвует в расчёте. Для смены масштаба M удерживайте правый переключатель канала одну секунду, затем используйте **+** и **−**. Повторное нажатие возвращает выбор физического канала.

[Модуль Math](../src/math_samples.c) использует синхронные пары отсчётов, независимые коэффициенты щупов, нулевые уровни и масштабы. При нескольких отсчётах в одном столбце сохраняются минимум и максимум результата.

Для трансляции выберите **Screen Mirroring and Control** и откройте [DPOS350P Studio](plus-t8-ru.md#dpos350p-studio). Для базовой прошивки также доступен [просмотр экрана](https://valitovtimur.github.io/FDPOS_Tedval/) в браузере с WebUSB. В нём нажмите **Connect → DPOS350P Screen Snapshot**. Кнопка **Get frame** получает один кадр. **Start stream** включает управление мышью. При ожидании триггера экран может оставаться неподвижным. Перед подключением Studio нажмите **Disconnect** в отдельном просмотрщике. Режим **File Sharing** на приборе прекращает трансляцию.

[Описание и иллюстрированные руководства базовой версии](https://github.com/ValitovTimur/FDPOS_Tedval/releases/tag/v0.2.7) · [Код USB](../src/usb_snapshot.c) · [Браузерный клиент](../web/usb-display.mjs)

## Источники

- [FDPOS_Tedval](https://github.com/ValitovTimur/FDPOS_Tedval) — базовая прошивка и инструменты проекта.
- [Marcos Rocha, dpos350p-decomp](https://github.com/dev-marcos/dpos350p-decomp/tree/14c4cbec6ed654df7c834a49539a4da9f4434f11) — код FNIRSI 20250619, карта функций и упаковщик ISO.
- [С. Н. Пацинко, Serhii74](https://www.eevblog.com/forum/testgear/fnirsi-dpos350p-reverse-engineering-custom-firmware/msg6421857/) — DPOS350P-JS, PS R21, расчёт заряда и исходные материалы дополнений PS R41.
- [mkubi](https://github.com/mkubi/FNIRSI-DPOS350P-Hack/blob/e9413b070eda216e69188222ca1be75646cf6b11/docs/checksum.md) и [pecostm32](https://github.com/pecostm32/FNIRSI-1013D-1014D-Hack) — исследования контрольной суммы обновлений.
