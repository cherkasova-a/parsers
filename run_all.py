import argparse
import importlib
import time
from datetime import datetime, timezone

import psycopg

from db import DATABASE_URL
import schedule_window

PARSERS = [
    "cosco", "evergreen", "one", "yangming",
    "msc", "hapag",
    "maersk", "oocl",
    "wanhai",
]



RETRY_AFTER_MINUTES = 20


def latest_runs(since):
    with psycopg.connect(DATABASE_URL) as conn:
        return conn.execute("""
            SELECT DISTINCT ON (carrier, origin, destination)
                   carrier, origin, destination, status, message
            FROM fetch_runs
            WHERE started_at >= %s
            ORDER BY carrier, origin, destination, id DESC
        """, (since,)).fetchall()


def failed_parsers(since):
    failed = {carrier.lower() for carrier, _, _, status, _ in latest_runs(since)
              if status in ("ERROR", "BLOCKED")}
    return [name for name in PARSERS if name in failed]


def summary(since):
    print("\n===== Сводка =====")
    for carrier, origin, destination, status, message in latest_runs(since):
        print(f"{carrier:<10} {origin} → {destination}  {status:<8} {message}")


def run_parser(name):
    print(f"\n===== {name} =====")
    t0 = time.time()
    try:
        module = importlib.import_module(f"couriers.{name}")
        module.run()
    except Exception as error:
        print(f"Парсер {name} упал: {error!r}")
    print(f"({time.time() - t0:.0f} сек)")


def main():
    started = datetime.now(timezone.utc)
    for name in PARSERS:
        run_parser(name)

    retry = failed_parsers(started)
    if retry:
        print(f"\nНе ответили: {', '.join(retry)}. Повтор через {RETRY_AFTER_MINUTES} мин...")
        time.sleep(RETRY_AFTER_MINUTES * 60)
        for name in retry:
            run_parser(name)

    summary(started)


def trial(names):
    print(f"Пробный сбор на {schedule_window.WEEKS_AHEAD} недель вперёд "
          "(у COSCO также 7 недель назад). Запись в базу отключена.")
    schedule_window.TRIAL_ENABLED = True
    try:
        for name in names:
            if name == "msc":
                print("Адаптер MSC передаёт дату начала. Глубину выдачи определяет сайт.")
            if name in ("oocl", "wanhai"):
                print("Сайт задаёт период для текущего адаптера. Смотрим фактические даты в ответе.")
            run_parser(name)
    finally:
        schedule_window.TRIAL_ENABLED = False


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Сбор расписаний морских линий")
    parser.add_argument("--window-trial", nargs="+", choices=[*PARSERS, "all"],
                        help="Пробный запрос расширенного окна без записи в PostgreSQL")
    args = parser.parse_args()
    if args.window_trial:
        selection = PARSERS if "all" in args.window_trial else dict.fromkeys(args.window_trial)
        trial(selection)
    else:
        main()
