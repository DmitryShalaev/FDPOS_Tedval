# Симулятор и проверки DPOS350P

Для тестов [Plus T8d](plus-t8.md#reproduce-the-candidate) используются Unicorn и виртуальный USB-прибор. Браузерный симулятор DPOS350P-JS загружает базовую прошивку Tedval v0.2.7. Демонстрационные режимы [DPOS350P Studio](../testing/plus-t8/DPOS350P_Studio.html) работают самостоятельно.

## Подготовка

Выполните [сборку базы](firmware.md#build). В PowerShell из корня проекта запустите следующие команды.

```powershell
.\tools\setup-simulator.ps1
.\local\tools\python-3.13.5\python.exe -B tools/build-simulator.py
.\local\tools\python-3.13.5\python.exe -B tools/build-usb-viewer.py --pages
```

Сценарий подготовки проверяет архивы Node и Playwright и копирует Edge в `local/tools/simulator/`. Если подходящей копии нет, параметр `-EdgeApplication` принимает путь к каталогу с `msedge.exe` и папкой версии `158.0.4370.61`.

- Откройте `local/simulator/FDPOS_Tedval.html` для проверки меню и сигналов. Функция **Open ISO** позволяет загрузить собственный образ. Настройки сохраняются в профиле браузера, виртуальная карта SD — в IndexedDB.
- После изменения модели сигнала нажмите **Apply** и дождитесь подтверждения. Esc отменяет удерживаемое касание. Для выхода из полноэкранного режима предусмотрена отдельная кнопка.
- Откройте `build/usb-viewer/FDPOS_Tedval_USB_Viewer.html` для просмотра экрана по USB. Для локальной отладки можно запустить `.\tools\serve-usb-viewer.ps1` и открыть [localhost](http://127.0.0.1:8765/).
- В локальном просмотрщике **View only** блокирует управление и отменяет удерживаемое касание. **Fit to window** подгоняет кадр по окну. Нажмите Esc для возврата к исходному размеру.
- Для сборки версии Pages запустите `python -B tools/build-simulator.py --pages`. Список публикуемых образов и контрольные суммы находятся в [манифесте](../tools/simulator-releases.json). Первый образ встроен в HTML.

## Проверки

```powershell
$node = '.\local\tools\simulator\node\node.exe'
& $node tools/check-update-name.cjs
& $node tools/check-save-config.cjs
& $node tools/check-math-samples.cjs
& $node tools/check-usb-snapshot.cjs
& $node tools/compare-usb-screens.cjs
& $node tools/test-usb-viewer.cjs
& $node tools/test-simulator-ui.cjs
& $node tools/test-pages-simulator.cjs
```

Проверки читают локальные результаты сборки. Тест настроек восстанавливает контрольные секторы SPI и сверяет их SHA-256. Сравнение USB прогоняет [51 кадр прибора](evidence/hardware/) через оба варианта передачи RGB565 и сверяет декодированные пиксели.

## Руководства базовой версии

Команда `& $node tools/build-guide.cjs` формирует полные руководства на русском и английском языках в `build/guides/`. Для одного языка используйте `& $node tools/build-guide.cjs v0.2.7 ru` или `en`. Перед печатью проверяются порядок разделов, оглавление, изображения и границы страниц.
