import json
from datetime import datetime
from pathlib import Path

PORTS = {
    "SHA": {"code": "CNSHA", "name": "Shanghai", "country": "CN"},
    "NIN": {"code": "CNNGB", "name": "Ningbo", "country": "CN"},
    "RTM": {"code": "NLRTM", "name": "Rotterdam", "country": "NL"},
}


def parse_stamp(obj):
    text = (obj or {}).get("dateStr")
    if not text:
        return None
    return datetime.strptime(text[:14], "%Y%m%d%H%M%S")


def offset_text(local, gmt):
    if not local or not gmt:
        return None
    minutes = round((local - gmt).total_seconds() / 60)
    sign = "+" if minutes >= 0 else "-"
    minutes = abs(minutes)
    return f"{sign}{minutes // 60:02d}:{minutes % 60:02d}"


def to_datetime(local_obj, gmt_obj=None):
    local = parse_stamp(local_obj)
    if not local:
        return None
    return {"local": local.strftime("%Y-%m-%dT%H:%M"),
            "utcOffset": offset_text(local, parse_stamp(gmt_obj)),
            "precision": "datetime"}


def days_between(dep, arr):
    d1 = datetime.fromisoformat(dep["local"])
    d2 = datetime.fromisoformat(arr["local"])
    return round((d2 - d1).total_seconds() / 86400)


def to_port(port, facility):
    code = (port or {}).get("Code") or "?"
    known = PORTS.get(code, {"code": code, "name": (port or {}).get("Name") or code, "country": None})
    return {**known, "terminal": (facility or {}).get("Name")}


def voyage_legs(route):
    return [l for l in route.get("Legs") or [] if l.get("Type") == "Voyage"]


def to_leg(sequence, raw):
    return {
        "sequence": sequence,
        "mode": "VESSEL",
        "from": to_port(raw.get("LoadingPort"), raw.get("OriginFacility")),
        "to": to_port(raw.get("DischargePort"), raw.get("DestinationFacility")),
        "departure": to_datetime(raw.get("FromETDLocalDateTime"), raw.get("FromETDGmtDateTime")),
        "arrival": to_datetime(raw.get("ToETALocalDateTime"), raw.get("ToETAGmtDateTime")),
        "vessel": {"name": raw.get("VesselName"), "imo": None, "callSign": None, "operator": None},
        "voyage": raw.get("ExternalVoyageReference"),
        "service": {"code": raw.get("Service"), "name": None},
    }


def is_supported(route):
    legs = voyage_legs(route)
    if not legs:
        return "нет морского участка"
    for leg in legs:
        if not (leg.get("LoadingPort") or {}).get("Code") or not (leg.get("DischargePort") or {}).get("Code"):
            return "у участка нет кода порта"
        if not parse_stamp(leg.get("FromETDLocalDateTime")) or not parse_stamp(leg.get("ToETALocalDateTime")):
            return "у участка нет даты отхода или прихода"
    if not legs[0].get("VesselName"):
        return "нет названия судна"
    return None


def to_common(route):
    legs = [to_leg(i + 1, raw) for i, raw in enumerate(voyage_legs(route))]
    first, last = legs[0], legs[-1]

    cutoffs = []
    cy = to_datetime(route.get("CargoCutoffLocalDateTime"), route.get("CargoCutoffGmtDateTime"))
    if cy:
        cutoffs.append({"type": "CY", "at": cy})
    for dim in route.get("RouteTimeDimensionByCargoNature") or []:
        if dim.get("CargoNature") == "GC":
            si = to_datetime(dim.get("SiCutoffLocalDateTime"), dim.get("SiCutoffGmtDateTime"))
            if si:
                cutoffs.append({"type": "SI", "at": si})

    return {
        "carrier": {"code": "OOCL", "name": "OOCL"},
        "origin": first["from"],
        "destination": last["to"],
        "departure": first["departure"],
        "arrival": last["arrival"],
        "transitDays": days_between(first["departure"], last["arrival"]),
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
        first = (voyage_legs(route) or [{}])[0]
        label = f"{first.get('VesselName', '?')} {first.get('ExternalVoyageReference', '')}"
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
    raw = json.loads(Path("raw/oocl_test.json").read_text(encoding="utf-8"))
    sailings, skipped = convert_all((raw.get("data") or {}).get("standardRoutes") or [])
    print(f"Переведено: {len(sailings)}, пропущено: {len(skipped)}")
    for line in skipped:
        print("  пропущен:", line)
    if sailings:
        print(json.dumps(sailings[0], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()