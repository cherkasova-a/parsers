import json
from datetime import datetime
from pathlib import Path

CUTOFF_FIELDS = [("cutoffCY", "CY"), ("cutoffSI", "SI"), ("cutoffVGM", "VGM")]
SEA_MODES = ("VESSEL", "FEEDER", "BARGE")


def to_datetime(text):
    if not text:
        return None
    text = text.strip()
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


def to_port(code, name, terminal):
    return {"code": code, "name": (name or code).title(), "country": code[:2], "terminal": terminal or None}


def to_leg(raw):
    mode = (raw.get("transitMode") or "VESSEL").upper()
    return {
        "sequence": raw.get("detailSeq") or 1,
        "mode": mode if mode in ("VESSEL", "FEEDER", "BARGE", "RAIL", "TRUCK") else "VESSEL",
        "from": to_port(raw["locationCodeFrom"], raw.get("locationNameFrom"), raw.get("terminalNameFrom")),
        "to": to_port(raw["locationCodeTo"], raw.get("locationNameTo"), raw.get("terminalNameTo")),
        "departure": to_datetime(raw.get("etd")),
        "arrival": to_datetime(raw.get("eta")),
        "vessel": {
            "name": raw.get("vesselName"),
            "imo": None,
            "carrierVesselCode": raw.get("vesselCode"),
            "callSign": None,
            "operator": None,
        },
        "voyage": raw.get("comnVoyage"),
        "service": {"code": raw.get("serviceCode"), "name": None},
    }


def is_supported(route):
    details = route.get("routeDetails") or []
    if not details:
        return "нет участков маршрута"
    for d in details:
        if not d.get("locationCodeFrom") or not d.get("locationCodeTo"):
            return "у участка нет кода порта"
    if not to_datetime(route.get("masterETD")) or not to_datetime(route.get("masterETA")):
        return "нет даты отхода или прихода"
    if not route.get("masterVesselName"):
        return "нет названия судна"
    return None


def to_common(route):
    legs = sorted((to_leg(d) for d in route["routeDetails"]), key=lambda l: l["sequence"])
    sea = [l for l in legs if l["mode"] in SEA_MODES] or legs
    departure, arrival = to_datetime(route["masterETD"]), to_datetime(route["masterETA"])

    cutoffs = []
    for field, cutoff_type in CUTOFF_FIELDS:
        at = to_datetime(route.get(field))
        if at:
            cutoffs.append({"type": cutoff_type, "at": at})

    return {
        "carrier": {"code": "YANGMING", "name": "Yang Ming"},
        "origin": legs[0]["from"],
        "destination": legs[-1]["to"],
        "departure": departure,
        "arrival": arrival,
        "transitDays": days_between(departure, arrival),
        "transshipments": len(sea) - 1,
        "vessel": sea[0]["vessel"],
        "voyage": sea[0]["voyage"],
        "service": sea[0]["service"],
        "legs": legs,
        "cutoffs": cutoffs,
    }


def convert_all(routes):
    sailings, skipped = [], []
    for route in routes:
        label = f"{route.get('masterVesselName', '?')} {route.get('masterComnVoyage', '')}"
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
    raw = json.loads(Path("raw/yangming_test.json").read_text(encoding="utf-8"))
    sailings, skipped = convert_all(raw or [])
    print(f"Переведено: {len(sailings)}, пропущено: {len(skipped)}")
    for line in skipped:
        print("  пропущен:", line)
    if sailings:
        print(json.dumps(sailings[0], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()