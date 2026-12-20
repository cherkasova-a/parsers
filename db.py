import os
from datetime import datetime

import psycopg
from dotenv import load_dotenv
from psycopg.types.json import Jsonb
import schedule_window

load_dotenv()
DATABASE_URL = os.environ["DATABASE_URL"]

IMO_MATCH_MAX_DATE_DIFF_DAYS = 14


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


def upsert_sailing(cur, run, s):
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
        SELECT id
        FROM sailings
        WHERE carrier = %s
          AND origin = %s
          AND destination = %s
          AND vessel_name = %s
          AND voyage_key IS NOT DISTINCT FROM %s
          AND route_key IS NOT DISTINCT FROM %s
        """,
        (carrier, origin, destination, vessel_name, normalized_voyage, current_route_key),
    )
    exact_match = cur.fetchone()

    if exact_match:
        sailing_id = exact_match[0]
        cur.execute(
            """
            UPDATE sailings
            SET last_seen_at = %s, status = 'ACTIVE'
            WHERE id = %s
            RETURNING id
            """,
            (run["finishedAt"], sailing_id),
        )
        return cur.fetchone()[0]

    candidates = find_sailings_by_imo(
        cur, s, current_departure, current_arrival, current_route_key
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

    ambiguous = len(candidates) > 1
    review_candidate_id = candidates[0] if ambiguous else None
    cur.execute(
        """
        INSERT INTO sailings (carrier, origin, destination, vessel_name, voyage_key, route_key,
                              first_seen_at, last_seen_at, needs_review, review_candidate_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (carrier, origin, destination, vessel_name, voyage_key, route_key)
        DO UPDATE SET last_seen_at = EXCLUDED.last_seen_at, status = 'ACTIVE'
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
        print(f"  Неоднозначное совпадение: {s['vessel']['name']} {s['voyage']} — "
              f"кандидатов {len(candidates)}, рейс сохранён отдельно с пометкой needs_review")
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

            saved_ids = set()
            duplicates = []
            wrong_ports = set()
            for s in sailings:
                if (s["origin"]["code"], s["destination"]["code"]) != (run["origin"], run["destination"]):
                    wrong_ports.add(f"{s['origin']['code']} → {s['destination']['code']}")
                sailing_id = upsert_sailing(cur, run, s)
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
