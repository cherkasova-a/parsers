import json
import time
from datetime import datetime, timedelta, timezone

import requests

from translators.yangming_parse import convert_all
from db import save_run
from schedule_window import forward_bounds

CARRIER = "YANGMING"
URL = "https://www.yangming.com/api/P2P/GetP2PRoutes"
CHUNK_DAYS = 14

ROUTES = [
    {"origin": "CNSHA", "destination": "NLRTM"},
    {"origin": "CNNGB", "destination": "NLRTM"},
]

PAUSE_BETWEEN_ROUTES = 5


def now_utc():
    return datetime.now(timezone.utc)


def build_params(route, start, end):
    return {
        "locationCodeFrom": route["origin"],
        "serviceTermFrom": "Y",
        "locationCodeTo": route["destination"],
        "serviceTermTo": "Y",
        "priorityWay": "ALL",
        "dateDefinition": "DEP",
        "startDate": start.strftime("%Y%m%d"),
        "endDate": end.strftime("%Y%m%d"),
    }


def chunks(today):
    start, stop = forward_bounds(today)
    while start < stop:
        end = min(start + timedelta(days=CHUNK_DAYS), stop) - timedelta(days=1)
        yield start, end
        start = end + timedelta(days=1)


class Combined:
    def __init__(self, status_code, routes):
        self.status_code = status_code
        self.text = json.dumps(routes, ensure_ascii=False)


def fetch_with_retries(params, attempts=3):
    pauses = [5, 15]
    for attempt in range(1, attempts + 1):
        try:
            response = requests.get(URL, params=params, headers={"Accept": "application/json"}, timeout=60)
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


def finish(route, started, status, message, response=None, sailings=()):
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
    )
    print(f"  Запуск №{run_id}: {status} — {message}")


def run_route(route):
    print(f"{CARRIER} {route['origin']} → {route['destination']}")
    started = now_utc()

    all_routes = []
    note = ""
    status = "OK"
    for i, (start, end) in enumerate(chunks(started.astimezone().date())):
        if i > 0:
            time.sleep(2)
        response = fetch_with_retries(build_params(route, start, end))

        problem = None
        if response is None:
            problem = ("ERROR", "сайт не ответил после 3 попыток")
        elif response.status_code in (403, 429):
            problem = ("BLOCKED", f"сайт ответил {response.status_code}")
        elif response.status_code != 200:
            problem = ("ERROR", f"сайт ответил {response.status_code}")
        elif response.text.lstrip().startswith("<"):
            problem = ("BLOCKED", "вместо JSON пришла HTML-страница")

        if problem:
            if i == 0:
                return finish(route, started, problem[0], problem[1], response)
            note = f", после {start:%d.%m} не получено ({problem[1]})"
            status = problem[0]
            break

        try:
            records = json.loads(response.text)
            if not isinstance(records, list):
                raise ValueError("ожидался список рейсов")
            all_routes.extend(records)
        except (ValueError, TypeError) as error:
            if i == 0:
                return finish(route, started, "ERROR", f"неожиданный формат ответа: {error!r}", response)
            note = f", после {start:%d.%m} не получено (неожиданный формат ответа)"
            status = "ERROR"
            break

    combined = Combined(200, all_routes)
    try:
        result, skipped = convert_all(all_routes)
    except (ValueError, TypeError, AttributeError) as error:
        return finish(route, started, "ERROR", f"неожиданный формат ответа: {error!r}", combined)

    for line in skipped:
        print("  Пропущен:", line)

    if all_routes and not result:
        return finish(route, started, "ERROR", f"не удалось перевести ни один рейс из {len(all_routes)}", combined)
    if not result:
        return finish(route, started, "EMPTY" if status == "OK" else status,
                      "в полученной части рейсов нет" + note, combined)

    message = f"рейсов: {len(result)}"
    if skipped:
        message += f", пропущено: {len(skipped)}"
        if status == "OK":
            status = "ERROR"
    return finish(route, started, status, message + note, combined, result)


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
