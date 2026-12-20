import json
import time
from datetime import datetime, timezone
from urllib.parse import urlencode

from playwright.sync_api import sync_playwright, Error as PlaywrightError, TimeoutError as PlaywrightTimeout

from translators.oocl_parse import convert_all
from db import save_run

CARRIER = "OOCL"
SEARCH_PAGE = "https://moc.oocl.com/nj_prs_wss/#/sailing_schedules/search"
API_PART = "searchHubToHubRoute"

ROUTES = [
    {"origin": "CNSHA", "destination": "NLRTM", "originId": "461802935876374", "destinationId": "461802935874575"},
    {"origin": "CNNGB", "destination": "NLRTM", "originId": "461802935876564", "destinationId": "461802935874575"},
]

PAUSE_BETWEEN_ROUTES = 5


class PageResponse:
    def __init__(self, status_code, text):
        self.status_code = status_code
        self.text = text


def now_utc():
    return datetime.now(timezone.utc)


def build_url(route):
    params = {"PREFER_LANGUAGE": "en-US", "originId": route["originId"], "destinationId": route["destinationId"]}
    return f"{SEARCH_PAGE}?{urlencode(params)}"


def open_and_catch(page, url):
    page.goto("about:blank")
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
            problem = "сайт не сделал поиск за 60 секунд"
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
    response = fetch_with_retries(page, build_url(route))

    if response is None:
        return finish(route, started, "ERROR", "не удалось получить расписание после 3 попыток")
    if response.status_code in (403, 429):
        return finish(route, started, "BLOCKED", f"сайт ответил {response.status_code}", response)
    if response.status_code != 200:
        return finish(route, started, "ERROR", f"сайт ответил {response.status_code}", response)
    if response.text.lstrip().startswith("<"):
        return finish(route, started, "BLOCKED", "вместо JSON пришла HTML-страница", response)

    try:
        raw = json.loads(response.text)
        if not raw.get("success"):
            return finish(route, started, "BLOCKED", f"сайт отказал: {raw.get('errorInfo')}", response)
        routes = (raw.get("data") or {}).get("standardRoutes")
        if not isinstance(routes, list):
            raise ValueError("нет списка standardRoutes")
        result, skipped = convert_all(routes)
    except (ValueError, TypeError, AttributeError) as error:
        return finish(route, started, "ERROR", f"неожиданный формат ответа: {error!r}", response)

    for line in skipped:
        print("  Пропущен:", line)

    if routes and not result:
        return finish(route, started, "ERROR", f"не удалось перевести ни один рейс из {len(routes)}", response)
    if not result:
        return finish(route, started, "EMPTY", "пустое расписание подтверждено", response)

    message = f"рейсов: {len(result)}"
    if skipped:
        message += f", пропущено: {len(skipped)}"
        return finish(route, started, "ERROR", message, response, result)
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
