import json
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from playwright.sync_api import sync_playwright, Error as PlaywrightError

from translators.hapag_parse import convert_all
from db import save_run
from schedule_window import request_window

CARRIER = "HAPAG"
PAGE_URL = "https://www.hapag-lloyd.com/solutions/schedule/"
API_URL = "https://schedule.api.hlag.cloud/api/routes"

ROUTES = [
    {"origin": "CNSHA", "destination": "NLRTM"},
    {"origin": "CNNGB", "destination": "NLRTM"},
]

PAUSE_BETWEEN_ROUTES = 5
NEXT_REQUEST_AFTER = timedelta(weeks=6)

FETCH_IN_PAGE = """
async (url) => {
    const response = await fetch(url, {
        method: "GET",
        headers: {"Accept": "application/json", "x-token": "public"},
    });
    return {status: response.status, text: await response.text()};
}
"""


class PageResponse:
    def __init__(self, status_code, text):
        self.status_code = status_code
        self.text = text


def now_utc():
    return datetime.now(timezone.utc)


def build_url(route, today):
    first, _ = request_window(today, weeks_back=0, weeks_ahead=0)
    params = {
        "startLocation": route["origin"],
        "endLocation": route["destination"],
        "startDate": first.isoformat(),
        "startHaulage": "MERCHANT",
        "endHaulage": "MERCHANT",
        "containerType": "45GP",
    }
    return f"{API_URL}?{urlencode(params)}"


def fetch_with_retries(page, url, attempts=3):
    pauses = [5, 15]
    for attempt in range(1, attempts + 1):
        try:
            result = page.evaluate(FETCH_IN_PAGE, url)
        except PlaywrightError as error:
            problem = f"ошибка браузера: {error}"
        else:
            if result["status"] < 500:
                return PageResponse(result["status"], result["text"])
            problem = f"сервер ответил {result['status']}"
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


def decode_schedule(response):
    if response is None:
        return [], ("ERROR", "сайт не ответил после 3 попыток")
    if response.status_code in (403, 429):
        return [], ("BLOCKED", f"сайт ответил {response.status_code}")
    if response.status_code != 200:
        return [], ("ERROR", f"сайт ответил {response.status_code}")
    if response.text.lstrip().startswith("<"):
        return [], ("BLOCKED", "вместо JSON пришла HTML-страница")

    try:
        routes = json.loads(response.text)["routes"]
        if not isinstance(routes, list):
            raise ValueError("ожидался список маршрутов")
        result, skipped = convert_all(routes)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        return [], ("ERROR", f"неожиданный формат ответа: {error!r}")

    for line in skipped:
        print("  Пропущен:", line)
    if skipped or (routes and not result):
        return result, ("ERROR", f"расписание разобрано частично, пропущено: {len(skipped)}")
    return result, None


def run_route(page, route):
    print(f"{CARRIER} {route['origin']} → {route['destination']}")
    started = now_utc()
    today = started.astimezone().date()
    snapshots = []
    sailings = []
    failure = None
    for first in (today, today + NEXT_REQUEST_AFTER):
        if snapshots:
            time.sleep(PAUSE_BETWEEN_ROUTES)
        response = fetch_with_retries(page, build_url(route, first))
        snapshots.append({
            "dateFrom": first.isoformat(),
            "httpStatus": response.status_code if response is not None else None,
            "body": response.text if response is not None else None,
        })
        result, problem = decode_schedule(response)
        sailings.extend(result)
        if problem:
            failure = (problem[0], f"с {first}: {problem[1]}")
            break

    combined = PageResponse(snapshots[-1]["httpStatus"], json.dumps(snapshots, ensure_ascii=False))
    status, message = failure or ("OK" if sailings else "EMPTY", f"рейсов: {len(sailings)}")
    return finish(route, started, status, message, combined, sailings)


def run():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        page = browser.new_page()
        try:
            print("Открываю страницу Hapag-Lloyd...")
            page.goto(PAGE_URL, wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_timeout(5_000)
        except PlaywrightError as error:
            for route in ROUTES:
                finish(route, now_utc(), "ERROR", f"страница Hapag-Lloyd не открылась: {error}")
            browser.close()
            return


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
