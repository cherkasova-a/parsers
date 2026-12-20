import json
import re
from datetime import datetime
from pathlib import Path

CUTOFF_FIELDS = [
    ("ContainerYardCutOffDate", "CY"),
    ("ShippingInstructionsCutOffDate", "SI"),
    ("VerifiedGrossMassCutOffDate", "VGM"),
    ("DangerousCargoCutOffDate", "DG"),
    ("ReeferCutOffDate", "REEFER"),
]


def to_port(un_code, name, terminal=None):
    return {
        "code": un_code,
        "name": name.title() if name else un_code,
        "country": un_code[:2],
        "terminal": terminal or None,
    }


def to_datetime(iso_text):
    if not iso_text:
        return None
    return {"local": iso_text[:16], "utcOffset": None, "precision": "datetime"}


def text_to_datetime(text):
    if not text:
        return None
    cleaned = re.sub(r"(\d+)(st|nd|rd|th)", r"\1", text.strip())
    for pattern, precision in (("%a %d %b %Y %H:%M", "datetime"), ("%a %d %b %Y", "date")):
        try:
            dt = datetime.strptime(cleaned, pattern)
        except ValueError:
            continue
        local = dt.strftime("%Y-%m-%dT%H:%M") if precision == "datetime" else dt.strftime("%Y-%m-%d")
        return {"local": local, "utcOffset": None, "precision": precision}
    return None


def days_between(dep, arr):
    d1 = datetime.fromisoformat(dep["local"])
    d2 = datetime.fromisoformat(arr["local"])
    return round((d2 - d1).total_seconds() / 86400)


def make_leg(sequence, dep, arr):
    vessel = dep.get("Vessel") or {}
    return {
        "sequence": sequence,
        "mode": "VESSEL",
        "from": to_port(dep["DeparturePortUNCode"], dep["DeparturePortName"],
                        dep.get("DepartureEquipmentHandlingFacilityName")),
        "to": to_port(arr["ArrivalPortUNCode"], arr["ArrivalPortName"],
                      arr.get("ArrivalEquipmentHandlingFacilityName")),
        "departure": to_datetime(dep.get("EstimatedDepartureTime")),
        "arrival": to_datetime(arr.get("EstimatedArrivalTime")),
        "vessel": {
            "name": vessel.get("VesselName"),
            "imo": vessel.get("VesselImoCode") or None,
            "callSign": None,
            "operator": None,
        },
        "voyage": dep.get("DepartureVoyageNo"),
        "service": {"code": None, "name": dep.get("MaritimeServiceName")},
    }


def raw_legs(route):
    return sorted(route.get("RouteScheduleLegDetails") or [], key=lambda l: l.get("LegSequence") or 0)


def to_legs(route):
    raw = raw_legs(route)
    if len(raw) == 1:
        return [make_leg(1, raw[0], raw[0])]
    return [make_leg(i + 1, raw[i], raw[i + 1]) for i in range(len(raw) - 1)]


def is_supported(route):
    raw = raw_legs(route)
    if not raw:
        return "нет участков маршрута"
    if not route.get("EstimatedDepartureDate") or not route.get("EstimatedArrivalDate"):
        return "нет даты отхода или прихода"
    departures = raw if len(raw) == 1 else raw[:-1]
    arrivals = raw if len(raw) == 1 else raw[1:]
    for r in departures:
        if not r.get("DeparturePortUNCode"):
            return f"у участка {r.get('LegSequence')} нет порта отправления"
        if not (r.get("Vessel") or {}).get("VesselName"):
            return f"у участка {r.get('LegSequence')} нет названия судна"
    for r in arrivals:
        if not r.get("ArrivalPortUNCode"):
            return f"у участка {r.get('LegSequence')} нет порта прибытия"
    return None


def to_common(route):
    legs = to_legs(route)
    first, last = legs[0], legs[-1]
    departure = to_datetime(route["EstimatedDepartureDate"])
    arrival = to_datetime(route["EstimatedArrivalDate"])

    cutoffs = []
    for field, cutoff_type in CUTOFF_FIELDS:
        at = text_to_datetime((route.get("CutOffs") or {}).get(field))
        if at:
            cutoffs.append({"type": cutoff_type, "at": at})

    return {
        "carrier": {"code": "MSC", "name": "MSC"},
        "origin": first["from"],
        "destination": last["to"],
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


def combine_arrival_options(sailings):
    by_schedule = {}
    result = []
    for sailing in sailings:
        last_leg = {**sailing["legs"][-1], "arrival": None}
        schedule = {
            **sailing,
            "arrival": None,
            "transitDays": None,
            "legs": [*sailing["legs"][:-1], last_leg],
        }
        key = json.dumps(schedule, sort_keys=True, ensure_ascii=False)
        if key not in by_schedule:
            by_schedule[key] = sailing
            result.append(sailing)
            continue

        first = by_schedule[key]
        option = {"arrival": sailing["arrival"], "transitDays": sailing["transitDays"]}
        first_option = {"arrival": first["arrival"], "transitDays": first["transitDays"]}
        if option == first_option:
            continue

        options = first.setdefault("arrivalOptions", [first_option])
        if option not in options:
            options.append(option)
    return result


def convert_all(data):
    sailings, skipped = [], []
    for group in data:
        for route in group.get("Routes") or []:
            reason = is_supported(route)
            if reason:
                skipped.append(f"{route.get('VesselName')} {route.get('DepartureVoyageNo')}: {reason}")
                continue
            try:
                sailings.append(to_common(route))
            except (KeyError, TypeError, ValueError, AttributeError) as error:
                skipped.append(f"{route.get('VesselName')} {route.get('DepartureVoyageNo')}: не удалось перевести ({error!r})")
    return combine_arrival_options(sailings), skipped


def main():
    raw = json.loads(Path("raw/msc_test.json").read_text(encoding="utf-8"))
    sailings, skipped = convert_all(raw["Data"])
    print(f"Переведено: {len(sailings)}, пропущено: {len(skipped)}")
    for line in skipped:
        print("  пропущен:", line)
    if sailings:
        print(json.dumps(sailings[0], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
