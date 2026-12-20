import time
from datetime import date, datetime, timezone

import requests

from translators.evergreen_parse import read_rows, convert_all
from db import save_run
from schedule_window import WEEKS_AHEAD, request_window

CARRIER = "EVERGREEN"
URL = "https://ss.shipmentlink.com/tvs2/jsp/TVS2_InteractiveScheduleRouting.jsp"

ROUTES = [
    {"origin": "CNSHA", "destination": "NLRTM",
     "oriLocation": "CNSHG", "oriLocationName": "SHANGHAI (CNSHA) [ZIP:200001]",
     "desLocation": "NLRDM", "desLocationName": "ROTTERDAM (NLRTM) [ZIP:3012]"},
    {"origin": "CNNGB", "destination": "NLRTM",
     "oriLocation": "CNNBO", "oriLocationName": "NINGBO, CHINA (CNNGB) [ZIP:315000]",
     "desLocation": "NLRDM", "desLocationName": "ROTTERDAM (NLRTM) [ZIP:3012]"},
]

PAUSE_BETWEEN_ROUTES = 5


def now_utc():
    return datetime.now(timezone.utc)


def build_form(route, today):
    first, last = request_window(today, weeks_back=0, weeks_ahead=WEEKS_AHEAD)
    weeks = (last - first).days // 7
    return {
        "oriCountry": "", "groupRadioOri": "ALL", "desCountry": "", "groupRadioDes": "ALL",
        "departureMonth": str(first.month), "departureDay": str(first.day),
        "departureYear": str(first.year), "departureDate": "",
        "arrivalMonth": "", "arrivalDay": "", "arrivalYear": "",
        "arrivalDate": first.strftime("%m%d"),
        "durationWeek": str(weeks), "reeferCargo": "N",
        "oriLocation": route["oriLocation"], "oriLocationName": route["oriLocationName"],
        "desLocation": route["desLocation"], "desLocationName": route["desLocationName"],
        "carrier": "V", "serviceMode": "", "isReefer": "N", "func": "getSearchResult",
        "oriUSCA": "", "desUSCA": "", "oriEastWest": "", "desEastWest": "",
        "oriUseMode": "I", "desUseMode": "I",
        "departureDateShow": first.strftime("%b-%d-%Y").upper(),
    }


def fetch_with_retries(form, attempts=3):
    pauses = [5, 15]
    for attempt in range(1, attempts + 1):
        try:
            response = requests.post(URL, data=form, timeout=60)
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
    response = fetch_with_retries(build_form(route, date.today()))

    if response is None:
        return finish(route, started, "ERROR", "сайт не ответил после 3 попыток")
    if response.status_code in (403, 429):
        return finish(route, started, "BLOCKED", f"сайт ответил {response.status_code}", response)
    if response.status_code != 200:
        return finish(route, started, "ERROR", f"сайт ответил {response.status_code}", response)

    try:
        rows, soup = read_rows(response.text)
        if rows is None:
            return finish(route, started, "ERROR", "на странице нет таблицы с рейсами (ответ сохранён)", response)
        result, skipped = convert_all(rows, soup)
    except (ValueError, TypeError, AttributeError) as error:
        return finish(route, started, "ERROR", f"не удалось разобрать страницу: {error!r}", response)

    for line in skipped:
        print("  Пропущен:", line)

    if rows and not result:
        return finish(route, started, "ERROR", f"не удалось перевести ни один рейс из {len(rows)}", response)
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
