import os
from collections import defaultdict
from datetime import datetime, timedelta

import psycopg
from dotenv import load_dotenv
from psycopg.types.json import Jsonb
import schedule_window

load_dotenv()
DATABASE_URL = os.environ["DATABASE_URL"]

EXACT_MATCH_MAX_DATE_DIFF_DAYS = 21
IMO_MATCH_MAX_DATE_DIFF_DAYS = 14
VOYAGE_CHANGE_MAX_DEPARTURE_HOURS = 24
VOYAGE_CHANGE_MAX_ARRIVAL_DAYS = 3
REPLACEMENT_MAX_DEPARTURE_HOURS = 48
REPLACEMENT_MAX_ARRIVAL_DAYS = 7


def voyage_key(voyage):
    if not voyage:
        return None
    return voyage.replace("-", "").replace(" ", "").upper()


def vessel_key(name):
    return name.strip().upper() if name else name


def route_key(s):
    legs = s["legs"]
    if len(legs) <= 1:
        return None
    return " > ".join(((leg.get("from") or {}).get("code") or "?") for leg in legs[1:])


def find_sailings_by_imo(cur, s, current_departure, current_arrival, current_route_key):
    vessel_imo = s["vessel"].get("imo")
    if vessel_imo is None or str(vessel_imo).strip() == "":
        return []

    window = IMO_MATCH_MAX_DATE_DIFF_DAYS * 24 * 60 * 60
    cur.execute(
        """
        WITH latest_observation AS (
            SELECT DISTINCT ON (sailing_id)
                   sailing_id,
                   carrier,
                   origin,
                   destination,
                   vessel_imo,
                   voyage_key,
                   service_code,
                   departure_local,
                   arrival_local
            FROM sailing_observations
            WHERE sailing_id IS NOT NULL
            ORDER BY sailing_id, observed_at DESC, id DESC
        )
        SELECT lo.sailing_id
        FROM latest_observation lo
        JOIN sailings existing ON existing.id = lo.sailing_id
        WHERE lo.carrier = %s
          AND lo.origin = %s
          AND lo.destination = %s
          AND lo.vessel_imo = %s
          AND lo.voyage_key IS NOT DISTINCT FROM %s
          AND lo.service_code IS NOT DISTINCT FROM %s
          AND existing.route_key IS NOT DISTINCT FROM %s
          AND ABS(EXTRACT(EPOCH FROM (lo.departure_local - %s))) <= %s
          AND ABS(EXTRACT(EPOCH FROM (lo.arrival_local - %s))) <= %s
        ORDER BY ABS(EXTRACT(EPOCH FROM (lo.departure_local - %s)))
               + ABS(EXTRACT(EPOCH FROM (lo.arrival_local - %s))),
                 lo.sailing_id
        """,
        (
            s["carrier"]["code"],
            s["origin"]["code"],
            s["destination"]["code"],
            vessel_imo,
            voyage_key(s["voyage"]),
            s["service"]["code"],
            current_route_key,
            current_departure,
            window,
            current_arrival,
            window,
            current_departure,
            current_arrival,
        ),
    )
    return [row[0] for row in cur.fetchall()]


def find_sailings_with_changed_voyage(cur, s, departure, arrival, route):
    current_voyage = voyage_key(s["voyage"])
    if not current_voyage or not s["vessel"]["name"]:
        return []

    cur.execute(
        """
        SELECT existing.id
        FROM sailings existing
        JOIN LATERAL (
            SELECT vessel_name, vessel_imo, service_code, departure_local, arrival_local
            FROM sailing_observations
            WHERE sailing_id = existing.id
            ORDER BY observed_at DESC, id DESC
            LIMIT 1
        ) latest ON true
        WHERE existing.carrier = %s
          AND existing.origin = %s
          AND existing.destination = %s
          AND existing.voyage_key IS NOT NULL
          AND existing.voyage_key <> %s
          AND existing.route_key IS NOT DISTINCT FROM %s
          AND UPPER(BTRIM(latest.vessel_name)) = %s
          AND NULLIF(BTRIM(latest.vessel_imo), '') IS NOT DISTINCT FROM %s
          AND latest.service_code IS NOT DISTINCT FROM %s
          AND latest.departure_local = %s
          AND latest.arrival_local = %s
        ORDER BY existing.id
        """,
        (
            s["carrier"]["code"],
            s["origin"]["code"],
            s["destination"]["code"],
            current_voyage,
            route,
            vessel_key(s["vessel"]["name"]),
            str(s["vessel"].get("imo") or "").strip() or None,
            s["service"]["code"],
            departure,
            arrival,
        ),
    )
    return [row[0] for row in cur.fetchall()]


def voyage_change_route(s):
    vessel = s["vessel"]
    imo = str(vessel.get("imo") or "").strip() or None
    local_code = (str(vessel.get("carrierVesselCode") or "").strip() or None) if imo is None else None
    return (
        s["carrier"]["code"], s["origin"]["code"], s["destination"]["code"],
        imo, local_code, route_key(s),
    )


def find_renumbered_sailings_with_date_shift(cur, s, departure, arrival, fetch_run_id):
    carrier, origin, destination, imo, local_code, route = voyage_change_route(s)
    voyage = voyage_key(s["voyage"])
    origin_terminal = s["origin"].get("terminal")
    destination_terminal = s["destination"].get("terminal")
    if not all((voyage, imo or local_code, origin_terminal, destination_terminal)):
        return []

    cur.execute(
        """
        SELECT existing.id
        FROM sailings existing
        JOIN LATERAL (
            SELECT fetch_run_id, vessel_name, vessel_imo, voyage_key, service_code,
                   departure_local, arrival_local, data
            FROM sailing_observations
            WHERE sailing_id = existing.id
            ORDER BY observed_at DESC, id DESC
            LIMIT 1
        ) latest ON true
        WHERE existing.carrier = %s
          AND existing.origin = %s
          AND existing.destination = %s
          AND existing.route_key IS NOT DISTINCT FROM %s
          AND latest.fetch_run_id = (
              SELECT id FROM fetch_runs
              WHERE id < %s AND carrier = %s AND origin = %s AND destination = %s
                AND status = 'OK'
              ORDER BY id DESC
              LIMIT 1
          )
          AND latest.voyage_key IS NOT NULL
          AND (latest.voyage_key <> %s OR (
              %s::text IS NOT NULL AND existing.voyage_key <> %s
          ))
          AND UPPER(BTRIM(latest.vessel_name)) = %s
          AND NULLIF(BTRIM(latest.vessel_imo), '') IS NOT DISTINCT FROM %s
          AND (%s::text IS NULL OR BTRIM(latest.data -> 'vessel' ->> 'carrierVesselCode') = %s)
          AND latest.service_code IS NOT DISTINCT FROM %s
          AND latest.data -> 'origin' ->> 'terminal' = %s
          AND latest.data -> 'destination' ->> 'terminal' = %s
          AND ABS(EXTRACT(EPOCH FROM (latest.departure_local - %s))) <= %s
          AND ABS(EXTRACT(EPOCH FROM (latest.arrival_local - %s))) <= %s
        ORDER BY existing.id
        """,
        (
            carrier, origin, destination, route, fetch_run_id, carrier, origin, destination,
            voyage, local_code, voyage, vessel_key(s["vessel"]["name"]), imo,
            local_code, local_code, s["service"]["code"],
            origin_terminal, destination_terminal,
            departure, VOYAGE_CHANGE_MAX_DEPARTURE_HOURS * 3600,
            arrival, VOYAGE_CHANGE_MAX_ARRIVAL_DAYS * 86400,
        ),
    )
    return [row[0] for row in cur.fetchall()]


def replacement_route(s):
    return (
        s["carrier"]["code"], s["origin"]["code"], s["destination"]["code"],
        voyage_key(s["voyage"]), route_key(s),
    )


def find_sailings_with_replaced_vessel(cur, s, departure, arrival, fetch_run_id):
    carrier, origin, destination, voyage, route = replacement_route(s)
    imo = str(s["vessel"].get("imo") or "").strip()
    origin_terminal = s["origin"].get("terminal")
    destination_terminal = s["destination"].get("terminal")
    if not all((voyage, imo, origin_terminal, destination_terminal)):
        return []

    cur.execute(
        """
        SELECT existing.id
        FROM sailings existing
        JOIN LATERAL (
            SELECT fetch_run_id, vessel_imo, voyage_key, service_code, departure_local, arrival_local, data
            FROM sailing_observations
            WHERE sailing_id = existing.id
            ORDER BY observed_at DESC, id DESC
            LIMIT 1
        ) latest ON true
        WHERE existing.carrier = %s
          AND existing.origin = %s
          AND existing.destination = %s
          AND existing.route_key IS NOT DISTINCT FROM %s
          AND latest.fetch_run_id = (
              SELECT id
              FROM fetch_runs
              WHERE id < %s AND carrier = %s AND origin = %s AND destination = %s
                AND status = 'OK'
              ORDER BY id DESC
              LIMIT 1
          )
          AND latest.voyage_key = %s
          AND NULLIF(BTRIM(latest.vessel_imo), '') <> %s
          AND latest.service_code IS NOT DISTINCT FROM %s
          AND latest.data -> 'origin' ->> 'terminal' = %s
          AND latest.data -> 'destination' ->> 'terminal' = %s
          AND ABS(EXTRACT(EPOCH FROM (latest.departure_local - %s))) <= %s
          AND ABS(EXTRACT(EPOCH FROM (latest.arrival_local - %s))) <= %s
        ORDER BY existing.id
        """,
        (
            carrier, origin, destination, route, fetch_run_id, carrier, origin, destination,
            voyage, imo, s["service"]["code"],
            origin_terminal, destination_terminal,
            departure, REPLACEMENT_MAX_DEPARTURE_HOURS * 3600,
            arrival, REPLACEMENT_MAX_ARRIVAL_DAYS * 86400,
        ),
    )
    return [row[0] for row in cur.fetchall()]


def upsert_sailing(cur, run, s, *, vessels_by_route, fetch_run_id, voyages_by_route=None):
    carrier = s["carrier"]["code"]
    origin = s["origin"]["code"]
    destination = s["destination"]["code"]
    vessel_name = vessel_key(s["vessel"]["name"])
    normalized_voyage = voyage_key(s["voyage"])
    current_route_key = route_key(s)
    current_departure = datetime.fromisoformat(s["departure"]["local"])
    current_arrival = datetime.fromisoformat(s["arrival"]["local"])

    cur.execute(
        """
        SELECT s.id, latest.departure_local, latest.arrival_local, latest.fetch_run_id
        FROM sailings s
        JOIN LATERAL (
            SELECT departure_local, arrival_local, fetch_run_id
            FROM sailing_observations
            WHERE sailing_id = s.id
            ORDER BY observed_at DESC, id DESC
            LIMIT 1
        ) latest ON true
        WHERE s.carrier = %s
          AND s.origin = %s
          AND s.destination = %s
          AND s.vessel_name = %s
          AND s.voyage_key IS NOT DISTINCT FROM %s
          AND s.route_key IS NOT DISTINCT FROM %s
        ORDER BY s.last_seen_at DESC, s.id DESC
        """,
        (carrier, origin, destination, vessel_name, normalized_voyage, current_route_key),
    )
    matches = cur.fetchall()
    limit = timedelta(days=EXACT_MATCH_MAX_DATE_DIFF_DAYS)
    candidates = [
        sid for sid, departure, arrival, _ in matches
        if abs(departure - current_departure) <= limit
        and abs(arrival - current_arrival) <= limit
    ]
    if len(candidates) > 1:
        # A repeat of an already saved schedule must not create another ID.
        identical = [
            sid for sid, departure, arrival, _ in matches
            if departure == current_departure and arrival == current_arrival
        ]
        if len(identical) == 1:
            candidates = identical
        else:
            cur.execute(
                """
                SELECT id FROM fetch_runs
                WHERE carrier = %s AND origin = %s AND destination = %s
                  AND status = 'OK' AND id < %s
                ORDER BY id DESC LIMIT 1
                """,
                (carrier, origin, destination, fetch_run_id),
            )
            previous = cur.fetchone()
            if previous:
                recent = [
                    sid for sid, _, _, observed_run in matches
                    if sid in candidates and observed_run == previous[0]
                ]
                if len(recent) == 1:
                    candidates = recent

    if not candidates:
        candidates = find_sailings_by_imo(
            cur, s, current_departure, current_arrival, current_route_key
        )
    if not candidates:
        candidates = find_sailings_with_changed_voyage(
            cur, s, current_departure, current_arrival, current_route_key
        )
    if not candidates and voyages_by_route and len(voyages_by_route.get(voyage_change_route(s), ())) == 1:
        candidates = find_renumbered_sailings_with_date_shift(
            cur, s, current_departure, current_arrival, fetch_run_id
        )
    if not candidates and len(vessels_by_route.get(replacement_route(s), ())) == 1:
        candidates = find_sailings_with_replaced_vessel(
            cur, s, current_departure, current_arrival, fetch_run_id
        )
    if len(candidates) == 1:
        cur.execute(
            """
            UPDATE sailings
            SET last_seen_at = %s, status = 'ACTIVE'
            WHERE id = %s
            RETURNING id
            """,
            (run["finishedAt"], candidates[0]),
        )
        return cur.fetchone()[0]

    # A distant match can be a new departure with a reused voyage number.
    review_candidate_id = candidates[0] if candidates else (matches[0][0] if matches else None)
    ambiguous = review_candidate_id is not None
    cur.execute(
        """
        INSERT INTO sailings (carrier, origin, destination, vessel_name, voyage_key, route_key,
                              first_seen_at, last_seen_at, needs_review, review_candidate_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING id
        """,
        (
            carrier,
            origin,
            destination,
            vessel_name,
            normalized_voyage,
            current_route_key,
            run["finishedAt"],
            run["finishedAt"],
            ambiguous,
            review_candidate_id,
        ),
    )
    sailing_id = cur.fetchone()[0]
    if ambiguous:
        reason = f"кандидатов {len(candidates)}" if candidates else "сдвиг дат по точному ключу"
        print(f"  {s['vessel']['name']} {s['voyage']} — {reason}, "
              "рейс сохранён отдельно с пометкой needs_review")
    return sailing_id


def save_run(run, http_status=None, raw_body=None, sailings=(), *,
             complete_snapshot=True, checked_departures=None):
    if run["carrier"] in schedule_window.FORWARD_ONLY_CARRIERS:
        today = run["startedAt"].astimezone().date()
        range_start, range_stop = schedule_window.forward_bounds(today)
        sailings = [
            sailing for sailing in sailings
            if range_start <= datetime.fromisoformat(sailing["departure"]["local"]).date() < range_stop
        ]
        if run["carrier"] not in schedule_window.UNKNOWN_COVERAGE_CARRIERS:
            checked_departures = checked_departures or (range_start, range_stop)

    if schedule_window.TRIAL_ENABLED:
        dates = sorted(datetime.fromisoformat(sailing["departure"]["local"]).date()
                       for sailing in sailings)
        if dates:
            print(f"  Проба: получены отправления с {dates[0]} по {dates[-1]} ({len(dates)} рейсов)")
        else:
            print("  Проба: отправлений для сравнения нет")
        return "проба"

    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO fetch_runs
                   (carrier, origin, destination, started_at, finished_at,
                    status, message, sailings_count)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                   RETURNING id""",
                (run["carrier"], run["origin"], run["destination"],
                 run["startedAt"], run["finishedAt"],
                 run["status"], run["message"], len(sailings)),
            )
            run_id = cur.fetchone()[0]

            if raw_body is not None:
                cur.execute(
                    """INSERT INTO raw_snapshots (fetch_run_id, http_status, body, fetched_at)
                       VALUES (%s, %s, %s, %s)""",
                    (run_id, http_status, raw_body, run["finishedAt"]),
                )

            vessels_by_route = defaultdict(set)
            voyages_by_route = defaultdict(set)
            if complete_snapshot and run["status"] == "OK":
                for s in sailings:
                    vessels_by_route[replacement_route(s)].add(
                        (vessel_key(s["vessel"]["name"]), str(s["vessel"].get("imo") or "").strip())
                    )

                    voyages_by_route[voyage_change_route(s)].add(voyage_key(s["voyage"]))

            # Serialize matching and inserts when two collections run concurrently.
            if sailings:
                cur.execute("LOCK TABLE sailings IN SHARE ROW EXCLUSIVE MODE")

            saved_ids = set()
            duplicates = []
            wrong_ports = set()
            for s in sailings:
                if (s["origin"]["code"], s["destination"]["code"]) != (run["origin"], run["destination"]):
                    wrong_ports.add(f"{s['origin']['code']} → {s['destination']['code']}")
                sailing_id = upsert_sailing(
                    cur, run, s, vessels_by_route=vessels_by_route,
                    fetch_run_id=run_id, voyages_by_route=voyages_by_route
                )
                if sailing_id in saved_ids:
                    duplicates.append(f"{s['vessel']['name']} {s['voyage']}")
                    continue
                saved_ids.add(sailing_id)

                cur.execute(
                    """INSERT INTO sailing_observations
                       (fetch_run_id, sailing_id, observed_at, carrier, origin, destination,
                        vessel_name, vessel_imo, voyage, voyage_key, service_code,
                        departure_local, arrival_local, transit_days, transshipments, data)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (run_id, sailing_id, run["finishedAt"],
                     s["carrier"]["code"], s["origin"]["code"], s["destination"]["code"],
                     s["vessel"]["name"], s["vessel"]["imo"],
                     s["voyage"], voyage_key(s["voyage"]), s["service"]["code"],
                     datetime.fromisoformat(s["departure"]["local"]),
                     datetime.fromisoformat(s["arrival"]["local"]),
                     s["transitDays"], s["transshipments"], Jsonb(s)),
                )

            for ports in sorted(wrong_ports):
                print(f"  ВНИМАНИЕ: рейсы записаны как {ports}, а запуск {run['origin']} → {run['destination']}."
                      " Проверь словарь портов в переводчике")

            if duplicates:
                for d in duplicates:
                    print("  Повтор, не записан:", d)
                cur.execute(
                    """UPDATE fetch_runs
                       SET sailings_count = %s, message = message || %s
                       WHERE id = %s""",
                    (len(saved_ids), f", повторов отброшено: {len(duplicates)}", run_id),
                )

            if (run["status"] == "OK" and complete_snapshot and checked_departures
                    and saved_ids and not wrong_ports):
                cur.execute("""
                    UPDATE sailings s SET status = 'NOT_IN_LATEST'
                    WHERE carrier = %s AND origin = %s AND destination = %s
                      AND last_seen_at < %s
                      AND EXISTS (
                          SELECT 1
                          FROM (
                              SELECT departure_local
                              FROM sailing_observations
                              WHERE sailing_id = s.id
                              ORDER BY observed_at DESC, id DESC
                              LIMIT 1
                          ) latest
                          WHERE latest.departure_local >= %s
                            AND latest.departure_local < %s
                      )
                """, (run["carrier"], run["origin"], run["destination"], run["finishedAt"],
                      *checked_departures))

    return run_id
