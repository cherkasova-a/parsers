import json
import time
from datetime import date, datetime, timezone

from playwright.sync_api import sync_playwright, Error as PlaywrightError

from translators.hmm_parse import convert_all
from db import save_run

CARRIER = "HMM"
PAGE_URL = "https://www.hmm21.com/e-service/general/schedule/ScheduleMain.do"
CREATE_URL = "/e-service/general/schedule/apiPointToPointList.do"
LIST_URL = "/e-service/general/schedule/selectPointToPointList.do"
WEEKS_AHEAD = 8

ROUTES = [
    {"origin": "CNSHA", "destination": "NLRTM"},
    {"origin": "CNNGB", "destination": "NLRTM"},
]

PAUSE_BETWEEN_ROUTES = 5

POST_IN_PAGE = """
async ([url, body]) => {
    // Те же заголовки, что отправляет сам сайт (сверено с DevTools)
    const headers = {
        "Content-Type": "application/json; charset=UTF-8",
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "X-Requested-With": "XMLHttpRequest",
    };
    // CSRF-токен: сайт кладёт его в <meta name="_csrf">, в скрытое поле формы <input name="_csrf">
    // или в cookie XSRF-TOKEN — смотрим все три места
    const meta = document.querySelector('meta[name="_csrf"]');
    const metaHeader = document.querySelector('meta[name="_csrf_header"]');
    const input = document.querySelector('input[name="_csrf"]');
    const cookie = document.cookie.split("; ").find(c => c.startsWith("XSRF-TOKEN="));
    const token = meta ? meta.content
                : input ? input.value
                : cookie ? decodeURIComponent(cookie.split("=")[1]) : null;
    if (token) headers[metaHeader ? metaHeader.content : "X-CSRF-TOKEN"] = token;
    const response = await fetch(url, {method: "POST", headers: headers, body: JSON.stringify(body)});
    return {status: response.status, text: await response.text(), hasToken: !!token};
}
"""


class PageResponse:
    def __init__(self, status_code, text):
        self.status_code = status_code
        self.text = text


def now_utc():
    return datetime.now(timezone.utc)


def build_create_body(route, today):
    day = today.strftime("%Y%m%d")
    return {
        "srchPointFromCd": route["origin"], "srchCityFrom": "CY",
        "srchPointToCd": route["destination"], "srchCityTo": "CY",
        "srchSelPriority": "A", "srchPorFcltyCd": "", "srchPvyFcltyCd": "",
        "paramToday": day, "srchViewType": "L", "srchSailDate": day,
        "srchSelWeeks": str(WEEKS_AHEAD), "srchSelSortBy": "D",
        "itemPolCd": "", "itemPodCd": "",
    }


def build_list_body(grm_no):
    return {"srchViewType": "L", "srchGrmNo": grm_no, "isNew": True,
            "srchSelPriority": "A", "srchSelSortBy": "D", "grmSeqs": ""}


def post_with_retries(page, url, body, attempts=4):
    pauses = [10, 20, 30]
    for attempt in range(1, attempts + 1):
        try:
            result = page.evaluate(POST_IN_PAGE, [url, body])
            if not result.get("hasToken"):
                print("  (CSRF-токен на странице не найден — запрос ушёл без него)")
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


def check(response):
    if response is None:
        return "ERROR", "сайт не ответил после 4 попыток (соединение обрывается — вероятно, защита Akamai)"
    if response.status_code in (403, 429):
        return "BLOCKED", f"сайт ответил {response.status_code}"
    if response.status_code != 200:
        return "ERROR", f"сайт ответил {response.status_code}"
    if response.text.lstrip().startswith("<"):
        return "BLOCKED", "вместо JSON пришла HTML-страница"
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

    created = post_with_retries(page, CREATE_URL, build_create_body(route, date.today()))
    problem = check(created)
    if problem:
        return finish(route, started, problem[0], "шаг 1 (создать поиск): " + problem[1], created)
    try:
        grm_no = json.loads(created.text)["RTN_DATA"]["resultData"]["GrmNo"]
    except (ValueError, KeyError, TypeError) as error:
        return finish(route, started, "ERROR", f"шаг 1: нет номера поиска в ответе ({error!r})", created)
    if not grm_no:
        return finish(route, started, "ERROR", "шаг 1: сайт не выдал номер поиска", created)

    response = post_with_retries(page, LIST_URL, build_list_body(grm_no))
    problem = check(response)
    if problem:
        return finish(route, started, problem[0], "шаг 2 (список рейсов): " + problem[1], response)

    try:
        grm_data = json.loads(response.text).get("grmData") or []
        result, skipped = convert_all(grm_data)
    except (ValueError, TypeError, AttributeError) as error:
        return finish(route, started, "ERROR", f"неожиданный формат ответа: {error!r}", response)

    for line in skipped:
        print("  Пропущен:", line)

    if grm_data and not result:
        return finish(route, started, "ERROR", f"не удалось перевести ни один рейс из {len(grm_data)}", response)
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
        try:
            print("Открываю страницу расписаний HMM...")
            page.goto(PAGE_URL, wait_until="domcontentloaded", timeout=60_000)
            try:
                page.wait_for_load_state("networkidle", timeout=30_000)
            except PlaywrightError:
                pass
            page.wait_for_timeout(10_000)
        except PlaywrightError as error:
            for route in ROUTES:
                finish(route, now_utc(), "ERROR", f"сайт HMM не открылся: {error}")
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