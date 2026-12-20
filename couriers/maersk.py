import json
import time
from datetime import date, datetime, timezone
from urllib.parse import urlencode

from playwright.sync_api import sync_playwright, Error as PlaywrightError, TimeoutError as PlaywrightTimeout

from translators.maersk_parse import convert_all
from db import save_run
from schedule_window import WEEKS_AHEAD, request_window

CARRIER = "MAERSK"
SEARCH_PAGE = "https://www.maersk.com/schedules/pointToPoint"
API_PART = "routings-queries"

ROUTES = [
    {"origin": "CNSHA", "destination": "NLRTM",
     "fromGeo": "2IW9P6J7XAW72", "fromRkst": "CNSGH", "toGeo": "1JUKNJGWHQBNJ", "toRkst": "NLROT"},
    {"origin": "CNNGB", "destination": "NLRTM",
     "fromGeo": "104T898SJZ6GU", "fromRkst": "CNNPO", "toGeo": "1JUKNJGWHQBNJ", "toRkst": "NLROT"},
]

PAUSE_BETWEEN_ROUTES = 5


class PageResponse:
    def __init__(self, status_code, text):
        self.status_code = status_code
        self.text = text


def now_utc():
    return datetime.now(timezone.utc)


def build_url(route, today):
    first, last = request_window(today, weeks_back=0, weeks_ahead=WEEKS_AHEAD)
    params = {
        "from": route["fromGeo"],
        "to": route["toGeo"],
        "fromRkstCode": route["fromRkst"],
        "toRkstCode": route["toRkst"],
        "containerIsoCode": "45G1",
        "fromServiceMode": "CY",
        "toServiceMode": "CY",
        "numberOfWeeks": (last - first).days // 7,
        "dateType": "D",
        "date": first.isoformat(),
        "dateTo": last.isoformat(),
        "vesselFlag": "",
    }
    return f"{SEARCH_PAGE}?{urlencode(params)}"


def open_and_catch(page, url):
    with page.expect_response(lambda r: API_PART in r.url and r.request.method == "POST",
                              timeout=60_000) as caught:
        page.goto(url, wait_until="domcontentloaded", timeout=60_000)
    response = caught.value
    return PageResponse(response.status, response.text())


def fetch_with_retries(page, url, attempts=3):
    pauses = [5, 15]
    for attempt in range(1, attempts + 1):
        try:
            response = open_and_catch(page, url)
        except PlaywrightTimeout:
            problem = "сайт не сделал запрос расписания за 60 секунд"
        except PlaywrightError as error:
            problem = f"ошибка браузера: {error}"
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


def run_route(page, route):
    print(f"{CARRIER} {route['origin']} → {route['destination']}")
    started = now_utc()
    response = fetch_with_retries(page, build_url(route, date.today()))

    if response is None:
        return finish(route, started, "ERROR", "не удалось получить расписание после 3 попыток")
    if response.status_code in (403, 429):
        return finish(route, started, "BLOCKED", f"сайт ответил {response.status_code}", response)
    if response.status_code != 200:
        return finish(route, started, "ERROR", f"сайт ответил {response.status_code}", response)
    if response.text.lstrip().startswith("<"):
        return finish(route, started, "BLOCKED", "вместо JSON пришла HTML-страница", response)

    try:
        routings = json.loads(response.text).get("routings") or []
        result, skipped = convert_all(routings)
    except (ValueError, TypeError, AttributeError) as error:
        return finish(route, started, "ERROR", f"неожиданный формат ответа: {error!r}", response)

    for line in skipped:
        print("  Пропущен:", line)

    if routings and not result:
        return finish(route, started, "ERROR", f"не удалось перевести ни один рейс из {len(routings)}", response)
    if not result:
        return finish(route, started, "EMPTY", "линия ответила, но рейсов нет", response)

    message = f"рейсов: {len(result)}"
    if skipped:
        message += f", пропущено: {len(skipped)}"
    return finish(route, started, "OK", message, response, result, complete_snapshot=not skipped)


def run():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        page = browser.new_page()
        for i, route in enumerate(ROUTES):
            if i > 0:
                time.sleep(PAUSE_BETWEEN_ROUTES)
            try:
                run_route(page, route)
            except Exception as error:
                print(f"  Направление не обработано: {error!r}")
        browser.close()


if __name__ == "__main__":
    run()
