# Сторонние компоненты / Third-party components

## LibreHardwareMonitor

- Файлы: `LibreHardwareMonitor.exe`, `LibreHardwareMonitorLib.dll` и сопутствующие
  DLL из папки `vendor/LibreHardwareMonitor/`.
- Версия: **0.9.6** (официальный релиз).
- Проект: https://github.com/LibreHardwareMonitor/LibreHardwareMonitor
- Лицензия: **Mozilla Public License 2.0 (MPL-2.0)**.
  Исходный код доступен в репозитории проекта по ссылке выше.

Файлы используются как есть, без изменений, кроме `LibreHardwareMonitor.exe.config`,
в который добавлены настройки веб-сервера (необязательно для работы программы).

## PawnIO

- В репозиторий **не входит**.
- Драйвер устанавливается отдельно (обычно установщиком LibreHardwareMonitor или
  с https://pawnio.eu/). Без него библиотека не получает доступ к части датчиков
  и контроллеру вентиляторов.

## lhm_bridge.exe

- Собран из `app/hardware/lhm_bridge/Bridge.cs` (исходник в этом репозитории).
- Лицензия: MIT (как и весь проект).
- Пересборка: `tools/build_bridge.bat` (использует `csc.exe` из .NET Framework,
  который уже есть в Windows).
