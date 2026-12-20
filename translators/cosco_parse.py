import json
from datetime import datetime
from pathlib import Path

PORTS = {
    "SHA": {"code": "CNSHA", "name": "Shanghai", "country": "CN"},
    "NGB": {"code": "CNNGB", "name": "Ningbo", "country": "CN"},
    "RTM": {"code": "NLRTM", "name": "Rotterdam", "country": "NL"},
}

CUTOFF_FIELDS = [
    ("cutOff", "CY"),
    ("siCutoff", "SI"),
    ("vgmCutoffDt", "VGM"),
]


def to_datetime(text):
    if not text:
        return None
    return {"local": text.replace(" ", "T"), "utcOffset": None, "precision": "datetime"}


def days_between(dep, arr):
    d1 = datetime.fromisoformat(dep["local"])
    d2 = datetime.fromisoformat(arr["local"])
    return round((d2 - d1).total_seconds() / 86400)


def is_supported(s):
    if s.get("polPortCode") not in PORTS:
        return f"неизвестный порт отправления {s.get('polPortCode')}"
    if s.get("podPortCode") not in PORTS:
        return f"неизвестный порт прибытия {s.get('podPortCode')}"
    if s.get("legSequence") != 1 or s.get("deList1") or s.get("deList2"):
        return "похоже на рейс с пересадкой"
    if not s.get("etd") or not s.get("eta"):
        return "нет даты отхода или прихода"
    return None


def to_common(s):
    origin = {**PORTS[s["polPortCode"]], "terminal": s["outboundFacilityName"]}
    destination = {**PORTS[s["podPortCode"]], "terminal": s["inboundFacilityName"]}
    vessel = {"name": s["vessel"], "imo": None, "callSign": None, "operator": None}
    service = {"code": s["service"], "name": None}
    departure = to_datetime(s["etd"])
    arrival = to_datetime(s["eta"])

    leg = {
        "sequence": 1,
        "mode": "VESSEL",
        "from": origin,
        "to": destination,
        "departure": departure,
        "arrival": arrival,
        "vessel": vessel,
        "voyage": s["extVoyage"],
        "service": service,
    }

    cutoffs = []
    for field, cutoff_type in CUTOFF_FIELDS:
        if s.get(field):
            cutoffs.append({"type": cutoff_type, "at": to_datetime(s[field])})

    return {
        "carrier": {"code": "COSCO", "name": "COSCO"},
        "origin": origin,
        "destination": destination,
        "departure": departure,
        "arrival": arrival,
        "transitDays": days_between(departure, arrival),
        "transshipments": 0,
        "vessel": vessel,
        "voyage": s["extVoyage"],
        "service": service,
        "legs": [leg],
        "cutoffs": cutoffs,
    }


def convert_all(items):
    sailings = []
    skipped = []
    for s in items:
        label = f"{s.get('vessel')} {s.get('extVoyage')}"
        reason = is_supported(s)
        if reason:
            skipped.append(f"{label}: {reason}")
            continue
        try:
            sailings.append(to_common(s))
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            skipped.append(f"{label}: не удалось перевести ({error!r})")
    return sailings, skipped


def main():
    files = sorted(Path("raw").glob("cosco_*.json"))
    if not files:
        print("В папке raw нет файлов cosco_*.json")
        return
    data = json.loads(files[-1].read_text(encoding="utf-8"))
    items = data["data"]["content"]["data"]

    sailings, skipped = convert_all(items)
    print(f"Переведено: {len(sailings)}, пропущено: {len(skipped)}")
    for line in skipped:
        print("  пропущен:", line)
    if sailings:
        print(json.dumps(sailings[0], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()