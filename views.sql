CREATE OR REPLACE VIEW latest_sailings AS
SELECT
    s.id,
    s.carrier,
    s.origin,
    s.destination,
    s.status,
    s.first_seen_at,
    s.last_seen_at,
    o.observed_at,
    o.departure_local,
    o.arrival_local,
    o.transit_days,
    o.transshipments,
    o.data || jsonb_build_object(
        'id', s.id::text,
        'status', s.status,
        'firstSeenAt', to_char(s.first_seen_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'),
        'lastSeenAt',  to_char(s.last_seen_at  AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')
    ) AS sailing
FROM sailings s
JOIN LATERAL (

    SELECT *
    FROM sailing_observations o
    WHERE o.sailing_id = s.id
    ORDER BY o.observed_at DESC, o.id DESC
    LIMIT 1
) o ON true;

CREATE OR REPLACE VIEW sailing_history AS
SELECT
    o.sailing_id,
    o.observed_at,
    o.fetch_run_id,
    o.departure_local,
    o.arrival_local,
    o.data -> 'departure' AS departure,
    o.data -> 'arrival'   AS arrival,
    o.data -> 'cutoffs'   AS cutoffs,
    LAG(o.departure_local) OVER w AS prev_departure_local,
    LAG(o.arrival_local)   OVER w AS prev_arrival_local,
    COALESCE(o.departure_local <> LAG(o.departure_local) OVER w, false) AS departure_changed,
    COALESCE(o.arrival_local   <> LAG(o.arrival_local)   OVER w, false) AS arrival_changed,

    LAG(o.data -> 'departure') OVER w AS prev_departure,
    LAG(o.data -> 'arrival')   OVER w AS prev_arrival
FROM sailing_observations o
WHERE o.sailing_id IS NOT NULL
WINDOW w AS (PARTITION BY o.sailing_id ORDER BY o.observed_at, o.id);

CREATE INDEX IF NOT EXISTS sailing_observations_fetch_run_id_idx
    ON sailing_observations (fetch_run_id);

CREATE OR REPLACE VIEW published_schedule_runs AS
SELECT DISTINCT ON (r.carrier, r.origin, r.destination)
    r.id, r.carrier, r.origin, r.destination, r.status, r.finished_at
FROM fetch_runs r
WHERE r.carrier IN ('OOCL', 'WANHAI')
  AND r.finished_at IS NOT NULL
  AND (
      (r.status = 'OK' AND COALESCE(r.message, '') NOT LIKE '%, пропущено:%')
      OR (r.status = 'EMPTY' AND r.message = 'пустое расписание подтверждено')
  )
  AND NOT EXISTS (
      SELECT 1
      FROM sailing_observations o
      WHERE o.fetch_run_id = r.id
        AND (o.carrier, o.origin, o.destination) <> (r.carrier, r.origin, r.destination)
  )
ORDER BY r.carrier, r.origin, r.destination, r.finished_at DESC, r.id DESC;

CREATE OR REPLACE VIEW searchable_sailings AS
SELECT l.*
FROM latest_sailings l
WHERE l.carrier NOT IN ('OOCL', 'WANHAI') AND l.status = 'ACTIVE'
UNION ALL
SELECT
    s.id, o.carrier, o.origin, o.destination, 'ACTIVE'::text,
    s.first_seen_at, o.observed_at AS last_seen_at, o.observed_at,
    o.departure_local, o.arrival_local, o.transit_days, o.transshipments,
    o.data || jsonb_build_object(
        'id', s.id::text,
        'status', 'ACTIVE',
        'firstSeenAt', to_char(s.first_seen_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"'),
        'lastSeenAt', to_char(o.observed_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"')
    ) AS sailing
FROM published_schedule_runs r
JOIN sailing_observations o ON o.fetch_run_id = r.id
JOIN sailings s ON s.id = o.sailing_id
WHERE r.status = 'OK';

CREATE OR REPLACE VIEW fetch_status AS
SELECT DISTINCT ON (r.carrier, r.origin, r.destination)
    r.carrier,
    r.origin,
    r.destination,
    r.finished_at AS last_attempt_at,
    CASE WHEN r.carrier IN ('OOCL', 'WANHAI')
              AND r.status IN ('OK', 'EMPTY')
              AND r.id IS DISTINCT FROM published.id
         THEN 'ERROR' ELSE r.status END AS last_status,
    r.message     AS last_message,
    CASE WHEN r.carrier IN ('OOCL', 'WANHAI') THEN published.finished_at ELSE (
    SELECT max(r2.finished_at)
     FROM fetch_runs r2
     WHERE r2.carrier = r.carrier
       AND r2.origin = r.origin
       AND r2.destination = r.destination
       AND r2.status IN ('OK', 'EMPTY')) END AS last_success_at
FROM fetch_runs r
LEFT JOIN published_schedule_runs published
    ON (published.carrier, published.origin, published.destination)
     = (r.carrier, r.origin, r.destination)
ORDER BY r.carrier, r.origin, r.destination,
         (CASE WHEN r.carrier IN ('OOCL', 'WANHAI') THEN r.finished_at END) DESC NULLS LAST,
         r.id DESC;

CREATE OR REPLACE VIEW ports AS
SELECT DISTINCT ON (code)
    code,
    name,
    country
FROM (
    SELECT sailing -> 'origin' ->> 'code'      AS code,
           sailing -> 'origin' ->> 'name'      AS name,
           sailing -> 'origin' ->> 'country'   AS country
    FROM latest_sailings
    UNION ALL
    SELECT sailing -> 'destination' ->> 'code',
           sailing -> 'destination' ->> 'name',
           sailing -> 'destination' ->> 'country'
    FROM latest_sailings
) p
WHERE code IS NOT NULL
ORDER BY code, (country IS NULL), name;
