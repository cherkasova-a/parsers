import time
from datetime import date, datetime, timezone

import requests

from translators.cosco_parse import convert_all
from db import save_run
from schedule_window import WEEKS_AHEAD, request_window

URL = "https://elines.coscoshipping.com/ebschedule/public/purpoShipmentWs"
HEADERS = {"Accept": "application/json", "sys": "eb", "language": "en_US"}
CARRIER = "COSCO"

ROUTES = [
    {
        "origin": "CNSHA",
        "destination": "NLRTM",
        "originCityUuid": "738872886232873",
        "originCity": "Shanghai,Shanghai,Shanghai,China,CNSHA",
        "destinationCityUuid": "738872886270322",
        "destinationCity": "Rotterdam, ,Zuid-Holland,Netherlands,NLROT",
    },
    {
        "origin": "CNNGB",
        "destination": "NLRTM",
        "originCityUuid": "738872886232879",
        "originCity": "Ningbo,Ningbo,Zhejiang,China,CNNBO",
        "destinationCityUuid": "738872886270322",
        "destinationCity": "Rotterdam, ,Zuid-Holland,Netherlands,NLROT",
    },
]

PAUSE_BETWEEN_ROUTES = 5


def now_utc():
    return datetime.now(timezone.utc)


def build_body(route, today):
    first, last = request_window(today, weeks_back=7, weeks_ahead=WEEKS_AHEAD)
    return {
        "fromDate": first.isoformat(),
        "toDate": last.isoformat(),
        "pickup": "B",
        "delivery": "B",
        "estimateDate": "D",
        "originCityUuid": route["originCityUuid"],
        "destinationCityUuid": route["destinationCityUuid"],
        "originCity": route["originCity"],
        "destinationCity": route["destinationCity"],
        "cargoNature": "All",
    }


def fetch_with_retries(body, attempts=3):
    pauses = [5, 15]
    for attempt in range(1, attempts + 1):
        try:
            response = requests.post(URL, json=body, headers=HEADERS, timeout=30)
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


def finish(route, started, status, message, response=None, sailings=(), *,
           complete_snapshot=True, checked_departures=None):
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
        checked_departures=checked_departures,
    )
    print(f"  Запуск №{run_id}: {status} — {message}")
    return run


def run_route(route):
    print(f"{CARRIER} {route['origin']} → {route['destination']}")
    started = now_utc()
    query = build_body(route, started.astimezone().date())
    response = fetch_with_retries(query)

    if response is None:
        return finish(route, started, "ERROR", "сайт не ответил после 3 попыток")
    if response.status_code in (403, 429):
        return finish(route, started, "BLOCKED", f"сайт ответил {response.status_code}", response)
    if response.status_code != 200:
        return finish(route, started, "ERROR", f"сайт ответил {response.status_code}", response)
    if response.text.lstrip().startswith("<"):
        return finish(route, started, "BLOCKED", "вместо JSON пришла HTML-страница", response)

    try:
        items = response.json()["data"]["content"]["data"]
        result, skipped = convert_all(items)
    except (ValueError, KeyError, TypeError) as error:
        return finish(route, started, "ERROR", f"неожиданный формат ответа: {error!r}", response)

    for line in skipped:
        print("  Пропущен:", line)

    if items and not result:
        return finish(route, started, "ERROR", f"не удалось перевести ни один рейс из {len(items)}", response)

    if not result:
        return finish(route, started, "EMPTY", "линия ответила, но рейсов нет", response)

    message = f"рейсов: {len(result)}"
    if skipped:
        message += f", пропущено: {len(skipped)}"
    checked_departures = (date.fromisoformat(query["fromDate"]), date.fromisoformat(query["toDate"]))
    return finish(route, started, "OK", message, response, result,
                  complete_snapshot=not skipped, checked_departures=checked_departures)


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
