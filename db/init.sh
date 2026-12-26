#!/bin/sh
# Runs once, when the database volume is empty.
# Every service gets its own user with only the rights it needs.
set -eu

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v collector_pw="$COLLECTOR_DB_PASSWORD" \
  -v api_pw="$API_DB_PASSWORD" \
  -v detector_pw="$DETECTOR_DB_PASSWORD" <<'SQL'
CREATE TABLE metrics (
    id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ts       timestamptz NOT NULL DEFAULT now(),
    cpu      real NOT NULL,              -- percent
    ram      real NOT NULL,              -- percent
    disk     real NOT NULL,              -- percent of used space
    net_sent double precision NOT NULL,  -- bytes per second
    net_recv double precision NOT NULL   -- bytes per second
);
CREATE INDEX metrics_ts_idx ON metrics (ts);

-- One row is one incident, not one bad sample.
CREATE TABLE anomalies (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ts         timestamptz NOT NULL,     -- when it was confirmed
    started_at timestamptz NOT NULL,     -- first bad sample
    ended_at   timestamptz,              -- NULL while it is still going on
    score      real NOT NULL,            -- lower means stranger
    threshold  real NOT NULL,
    cpu        real NOT NULL,
    ram        real NOT NULL,
    disk       real NOT NULL,
    net_sent   double precision NOT NULL,
    net_recv   double precision NOT NULL,
    reason     text NOT NULL,
    notified   boolean NOT NULL DEFAULT false
);
CREATE INDEX anomalies_ts_idx ON anomalies (ts);

CREATE USER collector PASSWORD :'collector_pw';
CREATE USER api       PASSWORD :'api_pw';
CREATE USER detector  PASSWORD :'detector_pw';

GRANT INSERT ON metrics TO collector;
GRANT SELECT ON metrics, anomalies TO api;
GRANT SELECT ON metrics TO detector;
GRANT SELECT, INSERT, UPDATE ON anomalies TO detector;
SQL
