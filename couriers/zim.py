import json
import time
from datetime import datetime, timezone
from urllib.parse import urlencode

from playwright.sync_api import sync_playwright, Error as PlaywrightError, TimeoutError as PlaywrightTimeout

from translators.zim_parse import convert_all
from db import save_run

CARRIER = "ZIM"
SEARCH_PAGE = "https://www.zim.com/schedules/point-to-point"
API_PART = "PointToPoint/v2"

ROUTES = [
    {"origin": "CNSHA", "destination": "USLAX", "zimFrom": "CNSNH;10", "zimTo": "USLAX;10"},
]

WEEKS_AHEAD = 6
PAUSE_BETWEEN_ROUTES = 5


class PageResponse:
    def __init__(self, status_code, text):
        self.status_code = status_code
        self.text = text


class Challenge(Exception):
    def __init__(self, html):
        self.html = html


def is_challenge(page):
    try:
        return "Challenge Validation" in page.title()
    except PlaywrightError:
        return False


def now_utc():
    return datetime.now(timezone.utc)


def build_url(route):
    params = {
        "portcode": route["zimFrom"],
        "portdestinationcode": route["zimTo"],
        "direction": "true",
        "fromdate": "today",
        "weeksahead": WEEKS_AHEAD,
        "cargotype": "false",
        "emissionstype": "false",
        "toggleemission": "true",
    }
    return f"{SEARCH_PAGE}?{urlencode(params)}"


def open_and_catch(page, url):
    with page.expect_response(lambda r: API_PART in r.url and r.request.method == "GET",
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
            if is_challenge(page):
                raise Challenge(page.content())
            problem = "сайт не сделал запрос расписания за 60 секунд"
        except PlaywrightError as error:
            problem = f"ошибка браузера: {error}".splitlines()[0]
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


def run_route(page, route):
    print(f"{CARRIER} {route['origin']} → {route['destination']}")
    started = now_utc()
    try:
        response = fetch_with_retries(page, build_url(route))
    except Challenge as challenge:
        return finish(route, started, "BLOCKED", "Akamai показал проверку «Я не робот» (капчу не обходим)",
                      PageResponse(None, challenge.html))

    if response is None:
        return finish(route, started, "ERROR", "не удалось получить расписание после 3 попыток")
    if response.status_code in (403, 429):
        return finish(route, started, "BLOCKED", f"сайт ответил {response.status_code}", response)
    if response.status_code != 200:
        return finish(route, started, "ERROR", f"сайт ответил {response.status_code}", response)
    if response.text.lstrip().startswith("<"):
        return finish(route, started, "BLOCKED", "вместо JSON пришла HTML-страница", response)

    try:
        data = json.loads(response.text)
        routes = data.get("routes") or []
        result, skipped = convert_all(routes)
    except (ValueError, TypeError, AttributeError) as error:
        return finish(route, started, "ERROR", f"неожиданный формат ответа: {error!r}", response)

    for line in skipped:
        print("  Пропущен:", line)

    if not routes and data.get("isSuccess") is False:
        return finish(route, started, "ERROR", "линия ответила isSuccess: false (ответ сохранён)", response)
    if routes and not result:
        return finish(route, started, "ERROR", f"не удалось перевести ни один рейс из {len(routes)}", response)
    if not result:
        return finish(route, started, "EMPTY", "линия ответила, но рейсов нет", response)

    message = f"рейсов: {len(result)}"
    if skipped:
        message += f", пропущено: {len(skipped)}"
    return finish(route, started, "OK", message, response, result)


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