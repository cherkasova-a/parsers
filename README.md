# Сбор расписаний морских перевозок

Модуль собирает расписания морских линий, приводит ответы перевозчиков к общему формату и сохраняет их в PostgreSQL. При каждом обновлении сохраняется новый снимок рейса. По этим снимкам можно посмотреть, как менялись плановые даты отправления и прибытия.

Основные направления сбора: Шанхай → Роттердам (`CNSHA → NLRTM`) и Нинбо → Роттердам (`CNNGB → NLRTM`). Для Wan Hai настроено отдельное направление Шанхай → Лос-Анджелес (`CNSHA → USLAX`).

## Подготовка к запуску

Команды ниже рассчитаны на Windows PowerShell. Выполняйте их из папки проекта. Понадобятся Python 3.13 и запущенный PostgreSQL версии 15 или выше. Утилиты `createdb` и `psql` должны быть доступны в `PATH`.

Создайте виртуальное окружение и установите зависимости. Часть парсеров открывает страницы перевозчиков в Chromium.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
```

Создайте пустую базу `schedules`. В примере подключение выполняется к локальному PostgreSQL под пользователем `postgres`.

```powershell
createdb -h localhost -p 5432 -U postgres schedules
psql -h localhost -p 5432 -U postgres -d schedules -v ON_ERROR_STOP=1 -f schema.sql -f views.sql
```

Создайте в корне проекта файл `.env` и укажите адрес базы. Вместо `YOUR_PASSWORD` подставьте пароль пользователя PostgreSQL. При необходимости измените пользователя, хост или порт.

```dotenv
DATABASE_URL=postgresql://postgres:YOUR_PASSWORD@localhost:5432/schedules
```

Для базы, созданной до появления проверки дат по точному ключу, один раз выполните миграцию перед запуском сборщика. Она сохраняет существующие рейсы и наблюдения.

```powershell
psql -h localhost -p 5432 -U postgres -d schedules -v ON_ERROR_STOP=1 -f migrate_sailing_dates.sql
```

При совпадении точного ключа модуль сравнивает даты с последним наблюдением рейса. Если отправление или прибытие сдвинулось более чем на 21 сутки и подходящего рейса нет, модуль создаёт отдельную запись с пометкой для проверки.

## Сбор расписаний

```powershell
.\.venv\Scripts\python.exe run_all.py
```

Команда запускает один цикл сбора. В него входят COSCO, Evergreen, ONE, Yang Ming, MSC, Hapag-Lloyd, Maersk, OOCL и Wan Hai. CMA CGM, HMM и ZIM исключены из общего запуска из-за ограничений доступа к расписаниям.

Для регулярного запуска в Windows можно добавить `run_all.bat` в Планировщик заданий. Скрипт рассчитан на папку `C:\parsers` и записывает вывод в `logs\run_all.log`. Если проект находится в другой папке, укажите её в скрипте.

## Как проверить результат

Команда с `--help` проверяет, что скрипт запускается и читает аргументы. Для проверки выдачи одного источника можно выполнить пробный запрос. Он обращается к сайту перевозчика без записи в базу.

```powershell
.\.venv\Scripts\python.exe run_all.py --help
.\.venv\Scripts\python.exe run_all.py --window-trial cosco
```

После обычного сбора выполните запрос в DBeaver или `psql`. Он покажет результат последней попытки и время последнего успешного обновления по каждой линии и направлению.

```sql
SELECT carrier, origin, destination, last_status, last_attempt_at, last_success_at
FROM fetch_status
ORDER BY carrier, origin, destination;
```

## Файлы проекта

- [`couriers/`](couriers/) получает исходные ответы перевозчиков.
- [`translators/`](translators/) приводит расписания к общей структуре.
- [`db.py`](db.py) сохраняет результаты сбора и сопоставляет рейсы между обновлениями.
- [`schema.sql`](schema.sql) создаёт таблицы, а [`views.sql`](views.sql) содержит представления для поиска, истории рейсов и статусов обновления.
- [`examples.json`](examples.json) содержит примеры нормализованных данных.
