import json
from datetime import datetime
from pathlib import Path

PORTS = {
    "CNSNH": {"code": "CNSHA", "name": "Shanghai", "country": "CN"},
    "CNNGB": {"code": "CNNGB", "name": "Ningbo", "country": "CN"},
    "USLAX": {"code": "USLAX", "name": "Los Angeles", "country": "US"},
}

CUTOFF_FIELDS = [
    ("containerClosingDate", "CY"),
    ("docClosingDate", "SI"),
    ("vgmClosingDate", "VGM"),
]


def to_port(code, name, terminal):
    code = (code or "").strip().upper()
    port = PORTS.get(code, {"code": code or "?", "name": name, "country": code[:2] or None})
    return {**port, "terminal": terminal}


def to_datetime(text):
    if not text:
        return None
    dt = datetime.fromisoformat(text)
    offset = dt.strftime("%z")
    utc_offset = f"{offset[:3]}:{offset[3:]}" if offset else None
    return {"local": dt.strftime("%Y-%m-%dT%H:%M"), "utcOffset": utc_offset, "precision": "datetime"}


def days_between(dep_text, arr_text):
    d1 = datetime.fromisoformat(dep_text)
    d2 = datetime.fromisoformat(arr_text)
    return round((d2 - d1).total_seconds() / 86400)


def is_supported(route):
    if not route:
        return "пустой вариант без участков"
    for leg in route:
        if not leg.get("departureDate") or not leg.get("arrivalDate"):
            return "нет даты отхода или прихода"
        if not leg.get("vesselName"):
            return "нет названия судна"
    return None


def make_leg(sequence, leg):
    voyage = f"{leg.get('voyageNumber') or ''}{leg.get('leg') or ''}" or None
    return {
        "sequence": sequence,
        "mode": "VESSEL",
        "from": to_port(leg.get("portDepartureCode"), leg.get("portDepartureName"), leg.get("depotFromName")),
        "to": to_port(leg.get("portArrivalCode"), leg.get("portArrivalName"), leg.get("depotToName")),
        "departure": to_datetime(leg["departureDate"]),
        "arrival": to_datetime(leg["arrivalDate"]),
        "vessel": {"name": leg["vesselName"], "imo": None, "callSign": None, "operator": None},
        "voyage": voyage,
        "service": {"code": leg.get("line"), "name": None},
    }


def to_common(route):
    route = sorted(route, key=lambda leg: leg.get("ptPOrder") or 0)
    legs = [make_leg(i + 1, leg) for i, leg in enumerate(route)]
    first, last = legs[0], legs[-1]

    cutoffs = []
    for field, cutoff_type in CUTOFF_FIELDS:
        at = to_datetime(route[0].get(field))
        if at:
            cutoffs.append({"type": cutoff_type, "at": at})

    return {
        "carrier": {"code": "ZIM", "name": "ZIM"},
        "origin": first["from"],
        "destination": last["to"],
        "departure": first["departure"],
        "arrival": last["arrival"],
        "transitDays": days_between(route[0]["departureDate"], route[-1]["arrivalDate"]),
        "transshipments": len(legs) - 1,
        "vessel": first["vessel"],
        "voyage": first["voyage"],
        "service": first["service"],
        "legs": legs,
        "cutoffs": cutoffs,
    }


def convert_all(routes):
    sailings, skipped = [], []
    for route in routes:
        first = route[0] if route else {}
        label = f"{first.get('vesselName') or '?'} {first.get('voyageNumber') or ''}".strip()
        reason = is_supported(route)
        if reason:
            skipped.append(f"{label}: {reason}")
            continue
        try:
            sailings.append(to_common(route))
        except (KeyError, TypeError, ValueError, AttributeError, IndexError) as error:
            skipped.append(f"{label}: не удалось перевести ({error!r})")
    return sailings, skipped


def main():
    data = json.loads(Path("raw/zim_test.json").read_text(encoding="utf-8"))
    sailings, skipped = convert_all(data.get("routes") or [])
    print(f"Переведено: {len(sailings)}, пропущено: {len(skipped)}")
    for line in skipped:
        print("  пропущен:", line)
    if sailings:
        print(json.dumps(sailings[0], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
