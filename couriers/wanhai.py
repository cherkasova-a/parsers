import time
from datetime import datetime, timezone

from playwright.sync_api import sync_playwright, Error as PlaywrightError

from translators.wanhai_parse import read_rows, convert_all
from db import save_run

CARRIER = "WANHAI"
FORM_URL = "https://www.wanhai.com/views/skd/SkdByPort.xhtml?file_num=64835&parent_id=64834&top_file_num=64735"

ROUTES = [
    {"origin": "CNSHA", "destination": "USLAX",
     "choices": [("from_nation", "CN"), ("pol", "CNSHA"), ("to_nation", "US"), ("pod", "USLAX")]},
]

PAUSE_BETWEEN_ROUTES = 5


class PageResponse:
    def __init__(self, status_code, text):
        self.status_code = status_code
        self.text = text


class NoServices(Exception):
    def __init__(self, html):
        self.html = html


class MissingDetails(Exception):
    def __init__(self, html):
        self.html = html


def now_utc():
    return datetime.now(timezone.utc)


def wait_option(page, select_id, value):
    page.wait_for_function(
        """([id, value]) => {
            const s = document.getElementById(id);
            return s && !s.disabled && [...s.options].some(o => o.value === value);
        }""",
        arg=[select_id, value],
        timeout=30_000,
    )


def settle(page):
    try:
        page.wait_for_load_state("networkidle", timeout=15_000)
    except PlaywrightError:
        pass
    page.wait_for_timeout(1_000)


def search(page, route):
    first = page.goto(FORM_URL, wait_until="domcontentloaded", timeout=60_000)
    if first is not None and first.status in (403, 429):
        return PageResponse(first.status, page.content())
    settle(page)

    for select_id, value in route["choices"]:
        wait_option(page, select_id, value)
        page.select_option(f"#{select_id}", value)
        settle(page)

    for select_id, value in route["choices"]:
        actual = page.eval_on_selector(f"#{select_id}", "s => s.value")
        if actual != value:
            raise RuntimeError(f"в списке {select_id} выбрано {actual!r} вместо {value!r}")

    messages = []

    def record_dialog(dialog):
        messages.append(dialog.message.strip().casefold().rstrip("."))
        dialog.dismiss()

    page.on("dialog", record_dialog)
    try:
        with page.expect_navigation(timeout=60_000):
            page.click("#subtn")
    finally:
        page.remove_listener("dialog", record_dialog)

    if page.locator("#skd_p2p_detail").count() == 0:
        page_html = page.content()
        if "data not found" in messages:
            raise NoServices(page_html)
        raise MissingDetails(page_html)

    with page.expect_navigation(timeout=60_000):
        page.click("#skd_p2p_detail")
    return PageResponse(200, page.content())


def search_with_retries(page, route, attempts=3):
    pauses = [5, 15]
    for attempt in range(1, attempts + 1):
        try:
            return search(page, route)
        except (NoServices, MissingDetails):
            raise
        except (PlaywrightError, RuntimeError) as error:
            problem = f"{error}".splitlines()[0]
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
        response = search_with_retries(page, route)
    except NoServices as empty:
        return finish(route, started, "EMPTY", "пустое расписание подтверждено",
                      PageResponse(200, empty.html))
    except MissingDetails as incomplete:
        return finish(route, started, "ERROR", "сайт не показал подробности рейсов",
                      PageResponse(200, incomplete.html))

    if response is None:
        return finish(route, started, "ERROR", "не удалось пройти поиск после 3 попыток")
    if response.status_code in (403, 429):
        return finish(route, started, "BLOCKED", f"сайт ответил {response.status_code}", response)

    try:
        rows = read_rows(response.text)
        if rows is None:
            return finish(route, started, "ERROR", "на странице нет таблицы с рейсами (ответ сохранён)", response)
        result, skipped = convert_all(rows)
    except (ValueError, TypeError, AttributeError) as error:
        return finish(route, started, "ERROR", f"не удалось разобрать страницу: {error!r}", response)

    for line in skipped:
        print("  Пропущен:", line)

    if rows and not result:
        return finish(route, started, "ERROR", f"не удалось перевести ни один рейс из {len(rows)}", response)
    if not result:
        return finish(route, started, "ERROR", "не удалось подтвердить пустое расписание", response)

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
