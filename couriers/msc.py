import json
import time
from datetime import date, datetime, timezone

from playwright.sync_api import sync_playwright, Error as PlaywrightError

from translators.msc_parse import convert_all
from db import save_run
from schedule_window import request_window

CARRIER = "MSC"
PAGE_URL = "https://www.msc.com/en/search-a-schedule"
API_URL = "/api/feature/tools/SearchSailingRoutes"
DATA_SOURCE_ID = "{E9CCBD25-6FBA-4C5C-85F6-FC4F9E5A931F}"

ROUTES = [
    {"origin": "CNSHA", "destination": "NLRTM", "fromPortId": 444, "toPortId": 208},
    {"origin": "CNNGB", "destination": "NLRTM", "fromPortId": 441, "toPortId": 208},
]

PAUSE_BETWEEN_ROUTES = 5

FETCH_IN_PAGE = """
async ([url, body]) => {
    const response = await fetch(url, {
        method: "POST",
        headers: {
            "Content-Type": "application/json",
            "Accept": "application/json, text/plain, */*",
            "X-Requested-With": "XMLHttpRequest",
        },
        body: JSON.stringify(body),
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


def build_body(route, today):
    first, _ = request_window(today, weeks_back=0, weeks_ahead=0)
    return {
        "FromDate": first.isoformat(),
        "fromPortId": route["fromPortId"],
        "toPortId": route["toPortId"],
        "language": "en",
        "dataSourceId": DATA_SOURCE_ID,
    }


def fetch_with_retries(page, body, attempts=3):
    pauses = [5, 15]
    for attempt in range(1, attempts + 1):
        try:
            result = page.evaluate(FETCH_IN_PAGE, [API_URL, body])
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
    return run


def run_route(page, route):
    print(f"{CARRIER} {route['origin']} → {route['destination']}")
    started = now_utc()
    response = fetch_with_retries(page, build_body(route, date.today()))

    if response is None:
        return finish(route, started, "ERROR", "сайт не ответил после 3 попыток")
    if response.status_code in (403, 429):
        return finish(route, started, "BLOCKED", f"сайт ответил {response.status_code}", response)
    if response.status_code != 200:
        return finish(route, started, "ERROR", f"сайт ответил {response.status_code}", response)
    if response.text.lstrip().startswith("<"):
        return finish(route, started, "BLOCKED", "вместо JSON пришла HTML-страница", response)

    try:
        raw = json.loads(response.text)
        groups = raw.get("Data") or []
        if not raw.get("IsSuccess") and not groups:
            return finish(route, started, "ERROR", "MSC ответил IsSuccess=false", response)
        result, skipped = convert_all(groups)
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        return finish(route, started, "ERROR", f"неожиданный формат ответа: {error!r}", response)

    for line in skipped:
        print("  Пропущен:", line)

    total = sum(len(g.get("Routes") or []) for g in groups)
    if total and not result:
        return finish(route, started, "ERROR", f"не удалось перевести ни один рейс из {total}", response)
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
        try:
            print("Открываю страницу MSC...")
            page.goto(PAGE_URL, wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_timeout(5_000)
        except PlaywrightError as error:
            for route in ROUTES:
                finish(route, now_utc(), "ERROR", f"страница MSC не открылась: {error}")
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
