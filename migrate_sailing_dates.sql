BEGIN;
CREATE INDEX IF NOT EXISTS sailings_match_key_idx
    ON sailings (carrier, origin, destination, vessel_name, voyage_key, route_key);
ALTER TABLE sailings DROP CONSTRAINT IF EXISTS sailings_unique_key;
COMMIT;
