import json
import time
import uuid
from datetime import date, datetime, timezone

import requests

from translators.one_parse import convert_all
from db import save_run
from schedule_window import WEEKS_AHEAD, request_window

CARRIER = "ONE"
URL = "https://ecomm.one-line.com/api/v1/schedule/point-to-point"

ROUTES = [
    {"origin": "CNSHA", "destination": "NLRTM"},
    {"origin": "CNNGB", "destination": "NLRTM"},
]

PAUSE_BETWEEN_ROUTES = 5


def now_utc():
    return datetime.now(timezone.utc)


def build_params(route, today):
    first, last = request_window(today, weeks_back=0, weeks_ahead=WEEKS_AHEAD)
    return {
        "porCode": route["origin"],
        "delCode": route["destination"],
        "rcvTermCode": "Y",
        "deTermCode": "Y",
        "tsFlag": "",
        "fromDate": first.isoformat(),
        "toDate": last.isoformat(),
        "cargoNature": "GP",
        "searchType": "List",
        "sourcePage": "schedule",
    }


def fetch_with_retries(params, attempts=3):
    pauses = [5, 15]
    for attempt in range(1, attempts + 1):
        headers = {
            "Accept": "application/json",
            "x-correlation-id": str(uuid.uuid4()),
        }
        try:
            response = requests.get(URL, params=params, headers=headers, timeout=60)
        except requests.RequestException as error:
            problem = f"сетевая ошибка: {error}"
        else:
            if response.status_code < 500:
                return response
            problem = f"сервер ответил {response.status_code}"
        print(f"  Попытка {attempt}: {problem}")
        if attempt < attempts:
            time.sleep(pauses[attempt - 1])
    return None


def finish(route, started, status, message, response=None, sailings=(), *, complete_snapshot=True):
    run = {
        "carrier": CARRIER,
        "origin": route["origin"],
        "destination": route["destination"],
        "startedAt": started,
        "finishedAt": now_utc(),
        "status": status,
        "message": message,
    }
    run_id = save_run(
        run,
        http_status=response.status_code if response is not None else None,
        raw_body=response.text if response is not None else None,
        sailings=sailings,
        complete_snapshot=complete_snapshot,
    )
    print(f"  Запуск №{run_id}: {status} — {message}")


def run_route(route):
    print(f"{CARRIER} {route['origin']} → {route['destination']}")
    started = now_utc()
    response = fetch_with_retries(build_params(route, date.today()))

    if response is None:
        return finish(route, started, "ERROR", "сайт не ответил после 3 попыток")
    if response.status_code in (403, 429):
        return finish(route, started, "BLOCKED", f"сайт ответил {response.status_code}", response)
    if response.status_code != 200:
        return finish(route, started, "ERROR", f"сайт ответил {response.status_code}", response)
    if response.text.lstrip().startswith("<"):
        return finish(route, started, "BLOCKED", "вместо JSON пришла HTML-страница", response)

    try:
        lines = json.loads(response.text).get("scheduleLines") or []
        result, skipped = convert_all(lines)
    except (ValueError, TypeError, AttributeError) as error:
        return finish(route, started, "ERROR", f"неожиданный формат ответа: {error!r}", response)

    for line in skipped:
        print("  Пропущен:", line)

    if lines and not result:
        return finish(route, started, "ERROR", f"не удалось перевести ни один рейс из {len(lines)}", response)
    if not result:
        return finish(route, started, "EMPTY", "линия ответила, но рейсов нет", response)

    message = f"рейсов: {len(result)}"
    if skipped:
        message += f", пропущено: {len(skipped)}"
    return finish(route, started, "OK", message, response, result, complete_snapshot=not skipped)


def run():
    for i, route in enumerate(ROUTES):
        if i > 0:
            time.sleep(PAUSE_BETWEEN_ROUTES)
        try:
            run_route(route)
        except Exception as error:
            print(f"  Направление не обработано: {error!r}")


if __name__ == "__main__":
    run()
