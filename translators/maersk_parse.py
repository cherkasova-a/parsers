import json
from datetime import datetime
from pathlib import Path

PORTS = {
    "CNSGH": {"code": "CNSHA", "name": "Shanghai", "country": "CN"},
    "CNNPO": {"code": "CNNGB", "name": "Ningbo", "country": "CN"},
    "NLROT": {"code": "NLRTM", "name": "Rotterdam", "country": "NL"},
    "MYTPP": {"code": "MYTPP", "name": "Tanjung Pelepas", "country": "MY"},
}

MODES = {
    "MVS": "VESSEL",
    "FEO": "FEEDER",
    "BAR": "BARGE",
    "RCO": "RAIL",
    "TRK": "TRUCK",
}


def to_port(facility_code):
    city = facility_code[:5]
    port = PORTS.get(city, {"code": city, "name": city, "country": city[:2]})
    return {**port, "terminal": facility_code}


def to_datetime(iso_text):
    if not iso_text:
        return None
    return {"local": iso_text[:16], "utcOffset": None, "precision": "datetime"}


def days_between(dep, arr):
    d1 = datetime.fromisoformat(dep["local"])
    d2 = datetime.fromisoformat(arr["local"])
    return round((d2 - d1).total_seconds() / 86400)


def port_call_code(call):
    return (((call or {}).get("location") or {}).get("facility") or {}).get("facilityCode")


def is_supported(routing):
    legs = routing.get("routingLegs") or []
    if not legs:
        return "нет участков маршрута"
    for leg in legs:
        carriage = leg.get("carriage") or {}
        start, end = carriage.get("vesselPortCallStart"), carriage.get("vesselPortCallEnd")
        if not start or not end:
            return "есть не морской участок (грузовик/поезд) — пока не умеем"
        if not port_call_code(start) or not port_call_code(end):
            return "у участка нет кода порта"
        if not start.get("estimatedTimeOfDeparture") or not end.get("estimatedTimeOfArrival"):
            return "у участка нет даты отхода или прихода"
        if not (carriage.get("vessel") or {}).get("vesselName"):
            return "у участка нет названия судна"
    return None


def to_leg(sequence, raw_leg):
    carriage = raw_leg["carriage"]
    start, end = carriage["vesselPortCallStart"], carriage["vesselPortCallEnd"]
    service = start.get("departureService") or {}
    mode_code = (raw_leg.get("transportMode") or {}).get("transportModeCode")
    return {
        "sequence": sequence,
        "mode": MODES.get(mode_code, "VESSEL"),
        "from": to_port(port_call_code(start)),
        "to": to_port(port_call_code(end)),
        "departure": to_datetime(start["estimatedTimeOfDeparture"]),
        "arrival": to_datetime(end["estimatedTimeOfArrival"]),
        "vessel": {
            "name": carriage["vessel"]["vesselName"],
            "imo": None,
            "carrierVesselCode": carriage["vessel"].get("vesselMaerskCode"),
            "callSign": None,
            "operator": None,
        },
        "voyage": start.get("departureVoyageNumber"),
        "service": {"code": service.get("serviceCode"), "name": service.get("serviceName")},
    }


def to_common(routing):
    legs = [to_leg(i + 1, raw) for i, raw in enumerate(routing["routingLegs"])]
    first, last = legs[0], legs[-1]
    vessel_legs = [l for l in legs if l["mode"] in ("VESSEL", "FEEDER", "BARGE")]
    return {
        "carrier": {"code": "MAERSK", "name": "Maersk"},
        "origin": first["from"],
        "destination": last["to"],
        "departure": first["departure"],
        "arrival": last["arrival"],
        "transitDays": days_between(first["departure"], last["arrival"]),
        "transshipments": max(len(vessel_legs) - 1, 0),
        "vessel": first["vessel"],
        "voyage": first["voyage"],
        "service": first["service"],
        "legs": legs,
        "cutoffs": [],
    }


def convert_all(routings):
    sailings, skipped = [], []
    for routing in routings:
        first_leg = (routing.get("routingLegs") or [{}])[0]
        label = ((first_leg.get("carriage") or {}).get("vessel") or {}).get("vesselName", "?")
        reason = is_supported(routing)
        if reason:
            skipped.append(f"{label}: {reason}")
            continue
        try:
            sailings.append(to_common(routing))
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            skipped.append(f"{label}: не удалось перевести ({error!r})")
    return sailings, skipped


def main():
    raw = json.loads(Path("raw/maersk_test.json").read_text(encoding="utf-8"))
    sailings, skipped = convert_all(raw.get("routings") or [])
    print(f"Переведено: {len(sailings)}, пропущено: {len(skipped)}")
    for line in skipped:
        print("  пропущен:", line)
    if sailings:
        print(json.dumps(sailings[0], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()