import json
import re
from datetime import datetime
from pathlib import Path

from bs4 import BeautifulSoup

PORTS = {
    "SHANGHAI": {"code": "CNSHA", "name": "Shanghai", "country": "CN"},
    "NINGBO": {"code": "CNNGB", "name": "Ningbo", "country": "CN"},
    "ROTTERDAM": {"code": "NLRTM", "name": "Rotterdam", "country": "NL"},
}


def clean(text):
    text = (text or "").replace("\xa0", " ").strip()
    text = re.sub(r"\s+", " ", text)
    return None if not text or set(text) == {"-"} else text


def to_port(name):
    name = clean(name) or "?"
    key = name.split(",")[0].strip().upper()
    port = PORTS.get(key, {"code": key, "name": key.title(), "country": None})
    return {**port, "terminal": None}


def to_datetime(text):
    text = clean(text)
    if not text:
        return None
    for pattern, precision in (("%b-%d-%Y %H:%M", "datetime"), ("%b-%d-%Y", "date")):
        try:
            dt = datetime.strptime(text.title(), pattern)
        except ValueError:
            continue
        local = dt.strftime("%Y-%m-%dT%H:%M") if precision == "datetime" else dt.strftime("%Y-%m-%d")
        return {"local": local, "utcOffset": None, "precision": precision}
    return None


def days_between(dep, arr):
    d1 = datetime.fromisoformat(dep["local"])
    d2 = datetime.fromisoformat(arr["local"])
    return round((d2 - d1).total_seconds() / 86400)


def split_vessel_voyage(text):
    text = clean(text)
    if not text:
        return None, None
    if " " not in text:
        return text, None
    name, voyage = text.rsplit(" ", 1)
    return name, voyage


def cells(row):
    return [c.get_text(" ", strip=True) for c in row.find_all(["td", "th"], recursive=False)]


def find_main_table(soup):
    for table in soup.find_all("table"):
        if table.find("table"):
            continue
        if "Port of Loading" in table.get_text(" ", strip=True):
            return table
    return None


def parse_details(soup, seq):
    box = soup.find(id=f"detailSeq{seq}")
    if not box:
        return []
    legs = []
    for row in box.find_all("tr"):
        c = cells(row)
        if len(c) == 8 and c[0].isdigit():
            vessel, voyage = split_vessel_voyage(c[6])
            legs.append({
                "sequence": int(c[0]),
                "mode": "VESSEL",
                "from": to_port(c[1]),
                "to": to_port(c[2]),
                "departure": to_datetime(c[3]),
                "arrival": to_datetime(c[4]),
                "vessel": {"name": vessel, "imo": None, "callSign": None, "operator": None},
                "voyage": voyage,
                "service": {"code": clean(c[5]), "name": None},
            })
    return legs


def read_rows(html):
    soup = BeautifulSoup(html, "html.parser")
    table = find_main_table(soup)
    if table is None:
        return None, soup
    rows = table.find_all("tr")
    result = []
    for i, row in enumerate(rows):
        first = cells(row)
        if len(first) != 10 or not first[0].isdigit():
            continue
        second = cells(rows[i + 1]) if i + 1 < len(rows) else []
        third = cells(rows[i + 2]) if i + 2 < len(rows) else []
        seq_match = re.search(r"seq=(\d+)", str(row))
        result.append({
            "no": first[0], "pol": first[2], "portCutOff": first[3], "service": first[4],
            "pod": first[5], "transit": first[7],
            "departure": second[1] if len(second) == 6 else None,
            "vgmHardCopy": second[2] if len(second) == 6 else None,
            "vesselVoyage": second[3] if len(second) == 6 else None,
            "arrival": second[4] if len(second) == 6 else None,
            "vgmElectronic": third[0] if len(third) == 1 else None,
            "seq": seq_match.group(1) if seq_match else None,
        })
    return result, soup


def is_supported(raw):
    if not to_datetime(raw.get("departure")) or not to_datetime(raw.get("arrival")):
        return "нет даты отхода или прихода"
    vessel, _ = split_vessel_voyage(raw.get("vesselVoyage"))
    if not vessel:
        return "нет названия судна"
    return None


def to_common(raw, soup):
    vessel_name, voyage = split_vessel_voyage(raw["vesselVoyage"])
    origin, destination = to_port(raw["pol"]), to_port(raw["pod"])
    departure, arrival = to_datetime(raw["departure"]), to_datetime(raw["arrival"])
    service = {"code": clean(raw["service"]), "name": None}
    vessel = {"name": vessel_name, "imo": None, "callSign": None, "operator": None}

    legs = parse_details(soup, raw["seq"]) if raw.get("seq") else []
    if not legs:
        legs = [{"sequence": 1, "mode": "VESSEL", "from": origin, "to": destination,
                 "departure": departure, "arrival": arrival, "vessel": vessel,
                 "voyage": voyage, "service": service}]

    cutoffs = []
    for field, cutoff_type in (("portCutOff", "CY"), ("vgmElectronic", "VGM")):
        at = to_datetime(raw.get(field))
        if at:
            cutoffs.append({"type": cutoff_type, "at": at})

    return {
        "carrier": {"code": "EVERGREEN", "name": "Evergreen"},
        "origin": origin,
        "destination": destination,
        "departure": departure,
        "arrival": arrival,
        "transitDays": days_between(departure, arrival),
        "transshipments": len(legs) - 1,
        "vessel": vessel,
        "voyage": voyage,
        "service": service,
        "legs": legs,
        "cutoffs": cutoffs,
    }


def convert_all(rows, soup):
    sailings, skipped = [], []
    for raw in rows:
        label = f"№{raw.get('no')} {clean(raw.get('vesselVoyage')) or '?'}"
        reason = is_supported(raw)
        if reason:
            skipped.append(f"{label}: {reason}")
            continue
        try:
            sailings.append(to_common(raw, soup))
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            skipped.append(f"{label}: не удалось перевести ({error!r})")
    return sailings, skipped


def main():
    html = Path("raw/evergreen_test.html").read_text(encoding="utf-8", errors="replace")
    rows, soup = read_rows(html)
    if rows is None:
        print("Таблица с рейсами не найдена")
        return
    sailings, skipped = convert_all(rows, soup)
    print(f"Переведено: {len(sailings)}, пропущено: {len(skipped)}")
    for line in skipped:
        print("  пропущен:", line)
    if sailings:
        print(json.dumps(sailings[0], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()