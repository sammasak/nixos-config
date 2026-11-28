-- Native state stays beside the existing Claude transcript, inside the park transaction. Admission remains
-- Claude-only until the harness adapter and native runtime acceptance are complete.
CREATE TABLE codex_states (
  task_id text PRIMARY KEY REFERENCES tasks (id),
  native_session uuid NOT NULL UNIQUE,
  lease_epoch bigint NOT NULL CHECK (lease_epoch > 0),
  format_version integer NOT NULL CHECK (format_version = 1),
  harness_version text NOT NULL CHECK (harness_version = '0.162.1'),
  body bytea NOT NULL CHECK (octet_length(body) BETWEEN 1 AND 33554432),
  updated_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE codex_states ALTER COLUMN body SET COMPRESSION lz4;
GRANT SELECT, INSERT, UPDATE (lease_epoch, body, updated_at) ON codex_states TO exec_pool_runner;

CREATE FUNCTION codex_states_fence() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'UPDATE' AND (NEW.task_id <> OLD.task_id OR NEW.native_session <> OLD.native_session
      OR NEW.format_version <> OLD.format_version OR NEW.harness_version <> OLD.harness_version) THEN
    RAISE EXCEPTION 'Codex native identity and format are immutable' USING ERRCODE = 'XP409';
  END IF;
  PERFORM 1 FROM attempts a JOIN tasks t ON t.id = a.task_id WHERE a.task_id = NEW.task_id
    AND t.session AND t.spec->'command'->>'agent' = 'codex'
    AND a.lease_epoch = NEW.lease_epoch AND a.status IN ('waiting', 'queued') FOR UPDATE OF a;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'Codex state does not belong to this parked epoch' USING ERRCODE = 'XP409';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER codex_states_fence BEFORE INSERT OR UPDATE ON codex_states
  FOR EACH ROW EXECUTE FUNCTION codex_states_fence();

CREATE FUNCTION codex_states_drop_final() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  DELETE FROM codex_states WHERE task_id = NEW.task_id;
  RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION codex_states_drop_final() FROM PUBLIC;
CREATE TRIGGER codex_states_drop_final AFTER UPDATE OF status ON attempts
  FOR EACH ROW WHEN (NEW.status IN ('succeeded', 'failed', 'cancelled'))
  EXECUTE FUNCTION codex_states_drop_final();

-- An already-connected old runner also hits this fence: a migration floor alone cannot protect a live connection.
-- SET LOCAL is transaction-scoped, so a newer claim never enables an unrelated old claim on that connection.
CREATE FUNCTION codex_claim_protocol() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.status = 'leased' AND EXISTS (SELECT FROM tasks WHERE id = NEW.task_id AND session
      AND spec->'command'->>'agent' = 'codex')
      AND current_setting('exec_pool.codex_session_protocol', true) IS DISTINCT FROM '1' THEN
    RAISE EXCEPTION 'Codex sessions require native-state protocol 1' USING ERRCODE = 'XP409';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER codex_claim_protocol BEFORE UPDATE OF status ON attempts
  FOR EACH ROW EXECUTE FUNCTION codex_claim_protocol();

-- Other agents and one-shot work retain compatibility; the targeted database fence protects Codex sessions.
INSERT INTO schema_migrations (version, floor) VALUES (31, 9);
