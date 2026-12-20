import time
from datetime import date, datetime, timezone

from playwright.sync_api import sync_playwright, Error as PlaywrightError

from db import save_run

CARRIER = "CMA CGM"
PAGE_URL = "https://www.cma-cgm.com/ebusiness/schedules"
FORM_URL = "/ebusiness/schedules/routing-finder"

ROUTES = [
    {"origin": "CNSHA", "destination": "NLRTM",
     "pol": "SHANGHAI ; CN ; CNSHA", "pod": "ROTTERDAM ; NL ; NLRTM"},
    {"origin": "CNNGB", "destination": "NLRTM",
     "pol": "NINGBO ; CN ; CNNGB", "pod": "ROTTERDAM ; NL ; NLRTM"},
]

PAUSE_BETWEEN_ROUTES = 5

POST_IN_PAGE = """
async ([url, fields]) => {
    const response = await fetch(url, {
        method: "POST",
        headers: {"Content-Type": "application/x-www-form-urlencoded"},
        body: new URLSearchParams(fields).toString(),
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


def looks_blocked(html):
    text = html.lower()
    return "captcha-delivery.com" in text or "please enable js" in text


def build_form(route, today):
    return {
        "ActualPOLDescription": route["pol"],
        "polDescription": route["pol"],
        "ActualPODDescription": route["pod"],
        "podDescription": route["pod"],
        "ActualPOLType": "Port",
        "ActualPODType": "Port",
        "equipmentType": "DRY",
        "containerSize": "40ST",
        "commodityHazardous": "false",
        "cargoDetailsExpanded": "false",
        "IsDeparture": "True",
        "SearchDate": today.strftime("%d-%b-%Y"),
        "searchRange": "5",
    }


def finish(route, started, status, message, response=None):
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
    )
    print(f"  Запуск №{run_id}: {status} — {message}")


def run_route(page, route):
    print(f"{CARRIER} {route['origin']} → {route['destination']}")
    started = now_utc()
    try:
        result = page.evaluate(POST_IN_PAGE, [FORM_URL, build_form(route, date.today())])
    except PlaywrightError as error:
        return finish(route, started, "ERROR", f"ошибка браузера: {error}")
    response = PageResponse(result["status"], result["text"])

    if response.status_code in (403, 429) or looks_blocked(response.text):
        return finish(route, started, "BLOCKED", "DataDome показал капчу", response)
    if response.status_code != 200:
        return finish(route, started, "ERROR", f"сайт ответил {response.status_code}", response)

    return finish(route, started, "ERROR",
                  "сайт отдал страницу, но переводчик HTML ещё не написан (ответ сохранён)", response)


def run():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        page = browser.new_page()
        try:
            print("Открываю страницу CMA CGM...")
            page.goto(PAGE_URL, wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_timeout(5_000)
        except PlaywrightError as error:
            for route in ROUTES:
                finish(route, now_utc(), "ERROR", f"страница CMA CGM не открылась: {error}")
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