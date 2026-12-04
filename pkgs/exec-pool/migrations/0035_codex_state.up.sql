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
GRANT SELECT ON codex_states TO exec_pool_runner;

CREATE FUNCTION codex_states_identity() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.task_id <> OLD.task_id OR NEW.native_session <> OLD.native_session
      OR NEW.format_version <> OLD.format_version OR NEW.harness_version <> OLD.harness_version THEN
    RAISE EXCEPTION 'Codex native identity and format are immutable' USING ERRCODE = 'XP409';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER codex_states_identity BEFORE UPDATE ON codex_states
  FOR EACH ROW EXECUTE FUNCTION codex_states_identity();

-- Only a live lease's park transition can publish state. The payload is transaction-local;
-- this trigger writes it in the same transaction as checkpoint, turn and inbox acknowledgement.
CREATE FUNCTION codex_states_park() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  native text := current_setting('exec_pool.codex_native_session', true);
  payload text := current_setting('exec_pool.codex_state', true);
BEGIN
  IF native IS NULL OR native = '' OR NEW.status = 'cancelled' THEN RETURN NULL; END IF;
  IF OLD.status NOT IN ('running', 'checkpointing') OR NEW.status <> 'waiting'
      OR OLD.lease_epoch <> NEW.lease_epoch OR OLD.lease_deadline <= clock_timestamp()
      OR NOT EXISTS (SELECT FROM tasks WHERE id = OLD.task_id AND session
          AND spec->'command'->>'agent' = 'codex') THEN
    RAISE EXCEPTION 'Codex state requires an unexpired live park' USING ERRCODE = 'XP409';
  END IF;
  INSERT INTO codex_states (task_id, native_session, lease_epoch, format_version, harness_version, body)
  VALUES (OLD.task_id, native::uuid, OLD.lease_epoch, 1, '0.162.1', decode(payload, 'base64'))
  ON CONFLICT (task_id) DO UPDATE SET lease_epoch = EXCLUDED.lease_epoch, body = EXCLUDED.body, updated_at = now()
  WHERE codex_states.native_session = EXCLUDED.native_session AND codex_states.lease_epoch < EXCLUDED.lease_epoch;
  IF NOT FOUND THEN RAISE EXCEPTION 'Codex native identity or epoch changed' USING ERRCODE = 'XP409'; END IF;
  PERFORM set_config('exec_pool.codex_native_session', '', true);
  PERFORM set_config('exec_pool.codex_state', '', true);
  RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION codex_states_park() FROM PUBLIC;
CREATE TRIGGER codex_states_park AFTER UPDATE OF status ON attempts
  FOR EACH ROW EXECUTE FUNCTION codex_states_park();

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

-- Old runners must neither claim nor reconcile Codex sessions. Hide them from that
-- role, including on connections established before migration.
ALTER TABLE attempts ENABLE ROW LEVEL SECURITY;
CREATE POLICY attempts_runner_read ON attempts FOR SELECT TO exec_pool_runner USING (
  current_setting('exec_pool.codex_session_protocol', true) = '1'
  OR NOT EXISTS (SELECT FROM tasks WHERE id = task_id AND session
      AND spec->'command'->>'agent' = 'codex')
);
CREATE POLICY attempts_submit_read ON attempts FOR SELECT TO exec_pool_submit USING (true);
CREATE POLICY attempts_shipper_read ON attempts FOR SELECT TO exec_pool_shipper USING (true);
CREATE POLICY attempts_update ON attempts FOR UPDATE TO PUBLIC USING (true) WITH CHECK (true);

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
INSERT INTO schema_migrations (version, floor) VALUES (35, 9);
