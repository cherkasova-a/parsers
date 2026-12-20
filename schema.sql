CREATE TABLE fetch_runs (
  id BIGSERIAL PRIMARY KEY,
  carrier TEXT NOT NULL,
  origin TEXT NOT NULL,
  destination TEXT NOT NULL,
  started_at TIMESTAMPTZ NOT NULL,
  finished_at TIMESTAMPTZ,
  status TEXT NOT NULL CHECK (status IN ('OK','EMPTY','ERROR','BLOCKED')),
  message TEXT,
  sailings_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE raw_snapshots (
  id BIGSERIAL PRIMARY KEY,
  fetch_run_id BIGINT NOT NULL REFERENCES fetch_runs(id),
  http_status INTEGER,
  body TEXT NOT NULL,
  fetched_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE sailings (
  id BIGSERIAL PRIMARY KEY,
  carrier TEXT NOT NULL,
  origin TEXT NOT NULL,
  destination TEXT NOT NULL,
  vessel_name TEXT NOT NULL,
  voyage_key TEXT,
  route_key TEXT,
  first_seen_at TIMESTAMPTZ NOT NULL,
  last_seen_at TIMESTAMPTZ NOT NULL,
  status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','NOT_IN_LATEST')),
  needs_review BOOLEAN NOT NULL DEFAULT false,
  review_candidate_id BIGINT REFERENCES sailings(id),
  CONSTRAINT sailings_unique_key
    UNIQUE NULLS NOT DISTINCT (carrier, origin, destination, vessel_name, voyage_key, route_key)
);

CREATE TABLE sailing_observations (
  id BIGSERIAL PRIMARY KEY,
  fetch_run_id BIGINT NOT NULL REFERENCES fetch_runs(id),
  sailing_id BIGINT REFERENCES sailings(id),
  observed_at TIMESTAMPTZ NOT NULL,
  carrier TEXT NOT NULL,
  origin TEXT NOT NULL,
  destination TEXT NOT NULL,
  vessel_name TEXT NOT NULL,
  vessel_imo TEXT,
  voyage TEXT,
  voyage_key TEXT,
  service_code TEXT,
  departure_local TIMESTAMP NOT NULL,
  arrival_local TIMESTAMP NOT NULL,
  transit_days INTEGER,
  transshipments INTEGER NOT NULL DEFAULT 0,
  data JSONB NOT NULL
);

CREATE INDEX ON sailing_observations (carrier, vessel_name, voyage_key);
CREATE INDEX ON sailing_observations (origin, destination, departure_local);
CREATE INDEX ON sailing_observations (sailing_id);