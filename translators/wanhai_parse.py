import json
from datetime import datetime
from pathlib import Path

from bs4 import BeautifulSoup

PORTS = {
    "SHANGHAI": {"code": "CNSHA", "name": "Shanghai", "country": "CN"},
    "NINGBO": {"code": "CNNGB", "name": "Ningbo", "country": "CN"},
    "LOS ANGELES": {"code": "USLAX", "name": "Los Angeles", "country": "US"},
}


def to_port(text):
    text = (text or "").strip()
    key = text.split(",")[0].strip().upper()
    port = PORTS.get(key, {"code": key or "?", "name": key.title() or "?", "country": None})
    return {**port, "terminal": None}


def to_datetime(text):
    text = (text or "").strip()
    for pattern, precision in (("%Y/%m/%d %H:%M", "datetime"), ("%Y/%m/%d", "date")):
        try:
            dt = datetime.strptime(text, pattern)
        except ValueError:
            continue
        local = dt.strftime("%Y-%m-%dT%H:%M") if precision == "datetime" else dt.strftime("%Y-%m-%d")
        return {"local": local, "utcOffset": None, "precision": precision}
    return None


def days_between(dep, arr):
    d1 = datetime.fromisoformat(dep["local"])
    d2 = datetime.fromisoformat(arr["local"])
    return round((d2 - d1).total_seconds() / 86400)


def parts(cell):
    return list(cell.stripped_strings) if cell else []


def voyage_block(items):
    items = items + [None] * (4 - len(items))
    date_text, vessel, voyage, service = items[:4]
    service = service.strip("()") if service else None
    return date_text, vessel, voyage, service


def find_table(soup):
    for table in soup.find_all("table"):
        header = table.find("tr")
        if header and "Port of Loading" in header.get_text(" ", strip=True):
            return table
    return None


def read_rows(html):
    soup = BeautifulSoup(html, "html.parser")
    table = find_table(soup)
    if table is None:
        return None
    rows = []
    for tr in table.find_all("tr")[1:]:
        cells = tr.find_all("td", recursive=False)
        if len(cells) < 8:
            continue
        rows.append({
            "pol": " ".join(parts(cells[0])),
            "cutoff": " ".join(parts(cells[1])),
            "departure": parts(cells[2]),
            "transshipment": parts(cells[3]),
            "pod": " ".join(parts(cells[4])),
            "arrival": parts(cells[5]),
            "transit": " ".join(parts(cells[6])),
            "type": " ".join(parts(cells[7])),
        })
    return rows


def is_supported(raw):
    dep_date, dep_vessel, _, _ = voyage_block(raw["departure"])
    arr_date, _, _, _ = voyage_block(raw["arrival"])
    if not to_datetime(dep_date) or not to_datetime(arr_date):
        return "нет даты отхода или прихода"
    if not dep_vessel:
        return "нет названия судна"
    if not raw["pol"] or not raw["pod"]:
        return "нет порта"
    return None


def make_leg(sequence, origin, destination, departure, arrival, vessel, voyage, service):
    return {
        "sequence": sequence,
        "mode": "VESSEL",
        "from": origin,
        "to": destination,
        "departure": departure,
        "arrival": arrival,
        "vessel": {"name": vessel, "imo": None, "callSign": None, "operator": None},
        "voyage": voyage,
        "service": {"code": service, "name": None},
    }


def to_common(raw):
    dep_date, dep_vessel, dep_voyage, dep_service = voyage_block(raw["departure"])
    arr_date, arr_vessel, arr_voyage, arr_service = voyage_block(raw["arrival"])
    origin, destination = to_port(raw["pol"]), to_port(raw["pod"])
    departure, arrival = to_datetime(dep_date), to_datetime(arr_date)

    if raw["transshipment"]:
        ts_port = to_port(raw["transshipment"][0])
        ts_departure = to_datetime(raw["transshipment"][1]) if len(raw["transshipment"]) > 1 else None
        legs = [
            make_leg(1, origin, ts_port, departure, None, dep_vessel, dep_voyage, dep_service),
            make_leg(2, ts_port, destination, ts_departure, arrival, arr_vessel, arr_voyage, arr_service),
        ]
    else:
        legs = [make_leg(1, origin, destination, departure, arrival, dep_vessel, dep_voyage, dep_service)]

    cutoffs = []
    cutoff = to_datetime(raw["cutoff"])
    if cutoff:
        cutoffs.append({"type": "CY", "at": cutoff})

    first = legs[0]
    return {
        "carrier": {"code": "WANHAI", "name": "Wan Hai"},
        "origin": origin,
        "destination": destination,
        "departure": departure,
        "arrival": arrival,
        "transitDays": days_between(departure, arrival),
        "transshipments": len(legs) - 1,
        "vessel": first["vessel"],
        "voyage": first["voyage"],
        "service": first["service"],
        "legs": legs,
        "cutoffs": cutoffs,
    }


def convert_all(rows):
    sailings, skipped = [], []
    for raw in rows:
        label = " ".join(x for x in raw["departure"][1:3] if x) or "?"
        reason = is_supported(raw)
        if reason:
            skipped.append(f"{label}: {reason}")
            continue
        try:
            sailings.append(to_common(raw))
        except (KeyError, TypeError, ValueError, AttributeError, IndexError) as error:
            skipped.append(f"{label}: не удалось перевести ({error!r})")
    return sailings, skipped


def main():
    rows = read_rows(Path("raw/wanhai_test.html").read_text(encoding="utf-8", errors="replace"))
    if rows is None:
        print("Таблица с рейсами не найдена")
        return
    sailings, skipped = convert_all(rows)
    print(f"Переведено: {len(sailings)}, пропущено: {len(skipped)}")
    for line in skipped:
        print("  пропущен:", line)
    if sailings:
        print(json.dumps(sailings[0], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
