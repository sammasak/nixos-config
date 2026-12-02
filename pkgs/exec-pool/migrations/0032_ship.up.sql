-- The pool shipper's ledger (#1137), beside the sessions it acts on: a queue-side action and its ledger transition
-- commit in one transaction. Additive: no binary before 32 reads or writes these tables.
CREATE TABLE ship_tasks (
  task_id text PRIMARY KEY REFERENCES tasks (id),
  repo text NOT NULL,
  issue integer CHECK (issue > 0),
  state text NOT NULL CHECK (state IN ('running', 'sent_back', 'review_queued', 'reviewing', 'merge_ready', 'merging',
    'merged', 'parked', 'exception', 'done')),
  round integer NOT NULL DEFAULT 0 CHECK (round BETWEEN 0 AND 10),
  pr integer CHECK (pr > 0),
  head text CHECK (head ~ '^[0-9a-f]{40}$'),
  epoch bigint CHECK (epoch >= 0),
  enrolled_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE ship_events (
  id bigserial PRIMARY KEY,
  at timestamptz NOT NULL DEFAULT now(),
  task_id text NOT NULL REFERENCES ship_tasks (task_id),
  stage text NOT NULL CHECK (stage IN ('enrolled', 'evidence_ok', 'sent_back', 'review_queued', 'review_started',
    'graded', 'posted', 'merge_ready', 'merged', 'issue_closed', 'owed', 'parked', 'exception', 'refill')),
  pr integer CHECK (pr > 0),
  head text CHECK (head ~ '^[0-9a-f]{40}$'),
  round integer CHECK (round BETWEEN 0 AND 10),
  grade integer CHECK (grade BETWEEN 0 AND 10),
  criteria jsonb,
  detail text CHECK (octet_length(detail) <= 4096),
  dry_run boolean NOT NULL,
  wait_ms bigint NOT NULL CHECK (wait_ms >= 0)
);
CREATE INDEX ship_events_task ON ship_events (task_id, id);

CREATE TABLE ship_reviews (
  review_task_id text PRIMARY KEY REFERENCES tasks (id),
  writer_task_id text NOT NULL REFERENCES ship_tasks (task_id),
  pr integer CHECK (pr > 0),
  head text CHECK (head ~ '^[0-9a-f]{40}$'),
  submitted_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ship_reviews_writer ON ship_reviews (writer_task_id, submitted_at);

CREATE TABLE ship_owed (
  id bigserial PRIMARY KEY,
  at timestamptz NOT NULL DEFAULT now(),
  task_id text NOT NULL REFERENCES ship_tasks (task_id),
  pr integer CHECK (pr > 0),
  head text CHECK (head ~ '^[0-9a-f]{40}$'),
  host text NOT NULL CHECK (host ~ '^[a-z][a-z0-9-]{0,62}$'),
  cleared_at timestamptz
);

CREATE TABLE ship_switches (
  stage text PRIMARY KEY CHECK (stage IN ('enrolled', 'evidence_ok', 'sent_back', 'review_queued', 'review_started',
    'graded', 'posted', 'merge_ready', 'merged', 'issue_closed', 'owed', 'parked', 'exception', 'refill')),
  mode text NOT NULL CHECK (mode IN ('off', 'dry-run')),
  set_at timestamptz NOT NULL DEFAULT now(),
  note text CHECK (octet_length(note) <= 4096)
);

-- NOLOGIN here: the Nix module gives the shipper unit's user this role
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'exec_pool_shipper') THEN
    CREATE ROLE exec_pool_shipper NOLOGIN;
  END IF;
END $$;
GRANT exec_pool_submit TO exec_pool_shipper;
GRANT SELECT ON tasks, attempts, events, results, slots, inbox TO exec_pool_shipper;
GRANT SELECT, INSERT, UPDATE ON ship_tasks, ship_events, ship_reviews, ship_owed, ship_switches TO exec_pool_shipper;
GRANT USAGE ON SEQUENCE ship_events_id_seq, ship_owed_id_seq TO exec_pool_shipper;
GRANT SELECT ON ship_events, ship_owed TO exec_pool_submit;
GRANT INSERT, DELETE ON ship_switches TO exec_pool_submit;

-- wakes the shipper when a session parks or settles; the payload is the task id alone
CREATE FUNCTION ship_notify() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  PERFORM pg_notify('exec_pool_ship', NEW.task_id);
  RETURN NULL;
END $$;
CREATE TRIGGER ship_notify AFTER INSERT ON events FOR EACH ROW
  WHEN (NEW.to_status IN ('waiting', 'succeeded', 'failed', 'needs_review', 'cancelled'))
  EXECUTE FUNCTION ship_notify();

INSERT INTO schema_migrations (version, floor) VALUES (32, 9);
