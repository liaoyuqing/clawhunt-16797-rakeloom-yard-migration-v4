CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE TABLE IF NOT EXISTS arrivals (
  id TEXT PRIMARY KEY,
  train_no TEXT NOT NULL,
  arrive_seq BIGINT NOT NULL,
  arrived_at TIMESTAMPTZ NOT NULL,
  status TEXT NOT NULL DEFAULT 'registered',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT arrival_seq_unique UNIQUE (arrive_seq)
);

CREATE TABLE IF NOT EXISTS wagons (
  id TEXT PRIMARY KEY,
  arrival_id TEXT NOT NULL REFERENCES arrivals(id),
  seq INT NOT NULL,
  no_hump BOOLEAN NOT NULL DEFAULT FALSE,
  length_mm BIGINT NOT NULL CHECK (length_mm > 0),
  weight_kg BIGINT NOT NULL CHECK (weight_kg > 0),
  dest TEXT NOT NULL,
  CONSTRAINT wagon_seq_unique UNIQUE (arrival_id, seq)
);

CREATE TABLE IF NOT EXISTS hump_plans (
  id TEXT PRIMARY KEY,
  arrival_id TEXT NOT NULL REFERENCES arrivals(id),
  hump_id TEXT NOT NULL,
  version INT NOT NULL,
  status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'issued')),
  plan_hash TEXT,
  issued_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT plan_version_unique UNIQUE (arrival_id, version)
);

CREATE TABLE IF NOT EXISTS hump_plan_items (
  plan_id TEXT NOT NULL REFERENCES hump_plans(id),
  wagon_id TEXT NOT NULL REFERENCES wagons(id),
  seq INT NOT NULL,
  mode TEXT NOT NULL CHECK (mode IN ('hump', 'push')),
  track_id TEXT NOT NULL,
  PRIMARY KEY (plan_id, wagon_id)
);

CREATE TABLE IF NOT EXISTS hump_runs (
  id BIGSERIAL PRIMARY KEY,
  hump_id TEXT NOT NULL,
  arrival_id TEXT NOT NULL,
  plan_id TEXT NOT NULL,
  run_second TIMESTAMPTZ NOT NULL,
  CONSTRAINT hump_run_unique UNIQUE (hump_id, run_second)
);

CREATE TABLE IF NOT EXISTS tracks (
  id TEXT PRIMARY KEY,
  length_mm BIGINT NOT NULL CHECK (length_mm > 0),
  weight_kg BIGINT NOT NULL CHECK (weight_kg > 0)
);

CREATE TABLE IF NOT EXISTS track_occupancy (
  wagon_id TEXT PRIMARY KEY,
  track_id TEXT NOT NULL REFERENCES tracks(id),
  length_mm BIGINT NOT NULL CHECK (length_mm > 0),
  weight_kg BIGINT NOT NULL CHECK (weight_kg > 0),
  placed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  released_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS locos (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS shifts (
  id TEXT PRIMARY KEY,
  loco_id TEXT NOT NULL REFERENCES locos(id),
  starts_at TIMESTAMPTZ NOT NULL,
  ends_at TIMESTAMPTZ NOT NULL,
  CHECK (ends_at > starts_at),
  CONSTRAINT shifts_no_overlap EXCLUDE USING gist (loco_id WITH =, tstzrange(starts_at, ends_at, '[)') WITH &&)
);

CREATE TABLE IF NOT EXISTS shunt_tasks (
  id TEXT PRIMARY KEY,
  loco_id TEXT NOT NULL REFERENCES locos(id),
  shift_id TEXT NOT NULL REFERENCES shifts(id),
  kind TEXT NOT NULL CHECK (kind IN ('hump', 'push', 'transfer')),
  track_id TEXT NOT NULL,
  starts_at TIMESTAMPTZ NOT NULL,
  ends_at TIMESTAMPTZ NOT NULL,
  status TEXT NOT NULL DEFAULT 'planned' CHECK (status IN ('planned', 'active', 'done', 'cancelled')),
  depends_on TEXT REFERENCES shunt_tasks(id),
  CHECK (ends_at > starts_at),
  CONSTRAINT tasks_no_overlap EXCLUDE USING gist (loco_id WITH =, tstzrange(starts_at, ends_at, '[)') WITH &&) WHERE (status <> 'cancelled')
);

CREATE TABLE IF NOT EXISTS plan_compensations (
  id BIGSERIAL PRIMARY KEY,
  plan_id TEXT NOT NULL REFERENCES hump_plans(id),
  wagon_id TEXT NOT NULL,
  action TEXT NOT NULL,
  to_track_id TEXT,
  reason TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS outbox (
  id BIGSERIAL PRIMARY KEY,
  topic TEXT NOT NULL,
  aggregate_id TEXT NOT NULL,
  payload JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS idempotency (
  scope TEXT NOT NULL,
  key TEXT NOT NULL,
  request_hash TEXT NOT NULL,
  status_code INT NOT NULL,
  response JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT idempotency_pkey PRIMARY KEY (scope, key)
);

CREATE TABLE IF NOT EXISTS ledger_entries (
  entry_key TEXT PRIMARY KEY,
  entry_version BIGINT NOT NULL,
  wagon_id TEXT NOT NULL,
  track_id TEXT NOT NULL,
  amount_mm BIGINT NOT NULL,
  amount_kg BIGINT NOT NULL,
  source_hash TEXT NOT NULL,
  replayed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS cutover_state (
  id INT PRIMARY KEY CHECK (id = 1),
  state TEXT NOT NULL DEFAULT 'not_started',
  legacy_hash TEXT,
  target_hash TEXT,
  entry_count BIGINT,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO cutover_state(id, state) VALUES (1, 'not_started') ON CONFLICT (id) DO NOTHING;
