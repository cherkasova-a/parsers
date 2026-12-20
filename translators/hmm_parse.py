import json
from datetime import datetime
from pathlib import Path

CUTOFF_FIELDS = [
    ("portCtofDt", "CY"),
    ("sigCtofDt", "SI"),
    ("vgmCtofDt", "VGM"),
    ("dgdCtofDt", "DG"),
]

MODES = {"VESSEL": "VESSEL", "FEEDER": "FEEDER", "BARGE": "BARGE", "RAIL": "RAIL", "TRUCK": "TRUCK"}
SEA_MODES = ("VESSEL", "FEEDER", "BARGE")


def to_datetime(text):
    if not text:
        return None
    return {"local": text[:16], "utcOffset": None, "precision": "datetime"}


def days_between(dep, arr):
    d1 = datetime.fromisoformat(dep["local"])
    d2 = datetime.fromisoformat(arr["local"])
    return round((d2 - d1).total_seconds() / 86400)


def to_port(code, name, terminal):
    name = (name or code).split(",")[0].strip()
    return {"code": code, "name": name.title(), "country": code[:2], "terminal": terminal or None}


def to_leg(sequence, t):
    return {
        "sequence": sequence,
        "mode": MODES.get((t.get("trsPtnModeNm") or "").upper(), "VESSEL"),
        "from": to_port(t["orgLocCd"], t.get("orgLocNm"), t.get("orgFcltyNm")),
        "to": to_port(t["destnLocCd"], t.get("destnLocNm"), t.get("destnFcltyNm")),
        "departure": to_datetime(t.get("arvlStDt")),
        "arrival": to_datetime(t.get("dpartFnshDt")),
        "vessel": {"name": t.get("vslNm"), "imo": None, "callSign": None,
                   "operator": t.get("vslCarrCd") or None},
        "voyage": t.get("cssmObVoyNo"),
        "service": {"code": t.get("vslSvcLoopCd"), "name": None},
    }


def is_supported(g):
    transit = g.get("transit") or []
    if not transit:
        return "нет участков маршрута"
    for t in transit:
        if not t.get("orgLocCd") or not t.get("destnLocCd"):
            return "у участка нет кода порта"
        if not t.get("arvlStDt") or not t.get("dpartFnshDt"):
            return "у участка нет даты отхода или прихода"
    if not g.get("mthVslNm"):
        return "нет названия судна"
    return None


def to_common(g):
    legs = [to_leg(i + 1, t) for i, t in enumerate(g["transit"])]
    sea = [l for l in legs if l["mode"] in SEA_MODES] or legs
    first, last = legs[0], legs[-1]

    vessel = dict(sea[0]["vessel"])
    vessel["callSign"] = g.get("callSgnNo") or None

    cutoffs = []
    for field, cutoff_type in CUTOFF_FIELDS:
        at = to_datetime(g.get(field))
        if at:
            cutoffs.append({"type": cutoff_type, "at": at})

    return {
        "carrier": {"code": "HMM", "name": "HMM"},
        "origin": first["from"],
        "destination": last["to"],
        "departure": first["departure"],
        "arrival": last["arrival"],
        "transitDays": days_between(first["departure"], last["arrival"]),
        "transshipments": len(sea) - 1,
        "vessel": vessel,
        "voyage": sea[0]["voyage"],
        "service": sea[0]["service"],
        "legs": legs,
        "cutoffs": cutoffs,
    }


def convert_all(grm_data):
    sailings, skipped = [], []
    for g in grm_data:
        label = f"{g.get('mthVslNm', '?')} {g.get('mthCssmObVoyNo', '')}"
        reason = is_supported(g)
        if reason:
            skipped.append(f"{label}: {reason}")
            continue
        try:
            sailings.append(to_common(g))
        except (KeyError, TypeError, ValueError, AttributeError) as error:
            skipped.append(f"{label}: не удалось перевести ({error!r})")
    return sailings, skipped


def main():
    raw = json.loads(Path("raw/hmm_test.json").read_text(encoding="utf-8"))
    sailings, skipped = convert_all(raw.get("grmData") or [])
    print(f"Переведено: {len(sailings)}, пропущено: {len(skipped)}")
    for line in skipped:
        print("  пропущен:", line)
    if sailings:
        print(json.dumps(sailings[0], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()