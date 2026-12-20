import json
from datetime import datetime
from pathlib import Path

CUTOFF_TYPES = {
    "FCO": "CY",
    "SHI": "SI",
    "VCO": "VGM",
    "DGD": "DG",
    "REF": "REEFER",
    "DOC": "DOC",
}

SEA_MODES = ("VESSEL", "FEEDER", "BARGE")


def to_datetime(text):
    if not text:
        return None
    local, offset = text[:16], text[16:] or None
    return {"local": local, "utcOffset": offset, "precision": "datetime"}


def days_between(dep, arr):
    d1 = datetime.fromisoformat(dep["local"])
    d2 = datetime.fromisoformat(arr["local"])
    return round((d2 - d1).total_seconds() / 86400)


def to_port(location):
    code = location["unLocationCode"]
    return {
        "code": code,
        "name": (location.get("locationName") or code).title(),
        "country": code[:2],
        "terminal": location.get("name") or None,
    }


def to_leg(sequence, raw):
    vessel = raw.get("vesselDetails") or {}
    return {
        "sequence": sequence,
        "mode": raw.get("modeOfTransport") or "VESSEL",
        "from": to_port(raw["departureLocation"]),
        "to": to_port(raw["arrivalLocation"]),
        "departure": to_datetime(raw.get("departureDateTime")),
        "arrival": to_datetime(raw.get("arrivalDateTime")),
        "vessel": {
            "name": vessel.get("name"),
            "imo": vessel.get("imoNumber") or None,
            "callSign": vessel.get("callSign") or None,
            "operator": None,
        } if vessel else None,
        "voyage": raw.get("scheduleVoyageNumber"),
        "service": {"code": raw.get("serviceCode"), "name": raw.get("serviceName")},
    }


def is_supported(route):
    legs = route.get("legs") or []
    sea = [l for l in legs if l.get("modeOfTransport") in SEA_MODES]
    if not sea:
        return "нет морского участка"
    for leg in legs:
        if not (leg.get("departureLocation") or {}).get("unLocationCode") \
                or not (leg.get("arrivalLocation") or {}).get("unLocationCode"):
            return "у участка нет кода порта"
        if not leg.get("departureDateTime") or not leg.get("arrivalDateTime"):
            return "у участка нет даты отхода или прихода"
    if not (sea[0].get("vesselDetails") or {}).get("name"):
        return "нет названия судна"
    return None


def to_common(route):
    legs = [to_leg(i + 1, raw) for i, raw in enumerate(route["legs"])]
    sea = [l for l in legs if l["mode"] in SEA_MODES]
    first_sea = sea[0]
    departure, arrival = legs[0]["departure"], legs[-1]["arrival"]

    cutoffs = []
    for c in route.get("gateInCutOffDateTimes") or []:
        cutoff_type = CUTOFF_TYPES.get(c.get("cutOffDateTimeCode"))
        if cutoff_type and c.get("cutOffDateTime"):
            cutoffs.append({"type": cutoff_type, "at": to_datetime(c["cutOffDateTime"])})

    return {
        "carrier": {"code": "HAPAG", "name": "Hapag-Lloyd"},
        "origin": legs[0]["from"],
        "destination": legs[-1]["to"],
        "departure": departure,
        "arrival": arrival,
        "transitDays": days_between(departure, arrival),
        "transshipments": len(sea) - 1,
        "vessel": first_sea["vessel"],
        "voyage": first_sea["voyage"],
        "service": first_sea["service"],
        "legs": legs,
        "cutoffs": cutoffs,
    }


def convert_all(routes):
    sailings, skipped = [], []
    for route in routes:
        first = (route.get("legs") or [{}])[0]
        label = f"{(first.get('vesselDetails') or {}).get('name', '?')} {first.get('scheduleVoyageNumber', '')}"
        reason = is_supported(route)
        if reason:
            skipped.append(f"{label}: {reason}")
            continue
        try:
            sailings.append(to_common(route))
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            skipped.append(f"{label}: не удалось перевести ({error!r})")
    return sailings, skipped


def main():
    raw = json.loads(Path("raw/hapag_test.json").read_text(encoding="utf-8"))
    sailings, skipped = convert_all(raw.get("routes") or [])
    print(f"Переведено: {len(sailings)}, пропущено: {len(skipped)}")
    for line in skipped:
        print("  пропущен:", line)
    if sailings:
        print(json.dumps(sailings[0], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()