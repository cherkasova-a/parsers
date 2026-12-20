import json
from datetime import datetime
from pathlib import Path

CUTOFF_FIELDS = [
    ("cct", "CY"),
    ("dct", "DOC"),
    ("vgmCct", "VGM"),
]


def to_datetime(text):
    if not text:
        return None
    text = text.strip()
    if len(text) == 10:
        return {"local": text, "utcOffset": None, "precision": "date"}
    return {"local": text[:16].replace(" ", "T"), "utcOffset": None, "precision": "datetime"}


def days_between(dep, arr):
    d1 = datetime.fromisoformat(dep["local"])
    d2 = datetime.fromisoformat(arr["local"])
    return round((d2 - d1).total_seconds() / 86400)


def to_port(code, name, terminal):
    name = (name or code).split(",")[0].strip()
    return {"code": code, "name": name.title(), "country": code[:2], "terminal": terminal or None}


def to_mode(transfer_mode):
    text = (transfer_mode or "").upper()
    for word in ("TRUCK", "RAIL", "BARGE", "FEEDER"):
        if word in text:
            return word
    return "VESSEL"


def split_voyage(full_name, vessel_name):
    if full_name and vessel_name and full_name.startswith(vessel_name):
        return full_name[len(vessel_name):].strip() or None
    return full_name.rsplit(" ", 1)[-1] if full_name and " " in full_name else None


def to_leg(sequence, journey, sail_info):
    arrival_text = (sail_info or {}).get("arrivalDate") or journey.get("berthingDate")
    return {
        "sequence": sequence,
        "mode": to_mode(journey.get("transferMode")),
        "from": to_port(journey["polCode"], journey.get("polName"), journey.get("polYardName")),
        "to": to_port(journey["podCode"], journey.get("podName"), journey.get("podYardName")),
        "departure": to_datetime(journey.get("departureDate")),
        "arrival": to_datetime(arrival_text),
        "vessel": {"name": journey.get("vsslName"), "imo": None, "callSign": None, "operator": None},
        "voyage": split_voyage(journey.get("vesselName"), journey.get("vsslName")),
        "service": {"code": journey.get("serviceLane") or None,
                    "name": (sail_info or {}).get("serviceLaneName")},
    }


def is_supported(line):
    journeys = line.get("journeys") or []
    if not journeys:
        return "нет участков маршрута"
    for j in journeys:
        if not j.get("polCode") or not j.get("podCode"):
            return "у участка нет кода порта"
        if not j.get("departureDate"):
            return "у участка нет даты отхода"
    if not journeys[0].get("vsslName"):
        return "нет названия судна"
    return None


def to_common(line):
    journeys = line["journeys"]
    sail_infos = line.get("sailInfo") or []
    legs = []
    for i, journey in enumerate(journeys):
        sail_info = sail_infos[i] if i < len(sail_infos) else None
        legs.append(to_leg(i + 1, journey, sail_info))

    first, last = legs[0], legs[-1]
    cutoffs = []
    for field, cutoff_type in CUTOFF_FIELDS:
        at = to_datetime(line.get(field))
        if at:
            cutoffs.append({"type": cutoff_type, "at": at})

    return {
        "carrier": {"code": "ONE", "name": "ONE"},
        "origin": first["from"],
        "destination": last["to"],
        "departure": first["departure"],
        "arrival": last["arrival"],
        "transitDays": days_between(first["departure"], last["arrival"]),
        "transshipments": line.get("totalTransshipment") or 0,
        "vessel": first["vessel"],
        "voyage": first["voyage"],
        "service": first["service"],
        "legs": legs,
        "cutoffs": cutoffs,
    }


def convert_all(lines):
    sailings, skipped = [], []
    for line in lines:
        first = (line.get("journeys") or [{}])[0]
        label = first.get("vesselName") or "?"
        reason = is_supported(line)
        if reason:
            skipped.append(f"{label}: {reason}")
            continue
        try:
            sailings.append(to_common(line))
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            skipped.append(f"{label}: не удалось перевести ({error!r})")
    return sailings, skipped


def main():
    raw = json.loads(Path("raw/one_test.json").read_text(encoding="utf-8"))
    sailings, skipped = convert_all(raw.get("scheduleLines") or [])
    print(f"Переведено: {len(sailings)}, пропущено: {len(skipped)}")
    for line in skipped:
        print("  пропущен:", line)
    if sailings:
        print(json.dumps(sailings[0], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()