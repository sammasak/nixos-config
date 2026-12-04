CREATE OR REPLACE FUNCTION submit_task_shaped(p_spec jsonb, OUT o_task text, OUT o_attempt text,
  OUT o_duplicate boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  cmd jsonb := p_spec->'command';
  src jsonb := p_spec->'source';
  argv jsonb := cmd->'argv';
  caps jsonb := p_spec->'capabilities';
  known jsonb;
BEGIN
  IF jsonb_typeof(p_spec) IS DISTINCT FROM 'object' OR jsonb_typeof(cmd) IS DISTINCT FROM 'object'
     OR jsonb_typeof(src) IS DISTINCT FROM 'object' OR jsonb_typeof(argv) IS DISTINCT FROM 'array'
     OR jsonb_typeof(caps) IS DISTINCT FROM 'array' THEN
    RAISE EXCEPTION 'submit_task: not a task' USING ERRCODE = '22023';
  END IF;
  IF (
    (SELECT array_agg(k) FROM jsonb_object_keys(p_spec) k) <@ ARRAY['schema_version', 'idempotency_key', 'source',
      'command', 'capabilities', 'resource_class', 'credential_class', 'retry', 'pins']
    AND (SELECT array_agg(k) FROM jsonb_object_keys(p_spec) k) @> ARRAY['schema_version', 'idempotency_key',
      'source', 'command', 'capabilities', 'resource_class', 'credential_class', 'retry', 'pins']
    AND (SELECT array_agg(k) FROM jsonb_object_keys(src) k) <@ ARRAY['repo', 'rev']
    AND (SELECT array_agg(k) FROM jsonb_object_keys(src) k) @> ARRAY['repo', 'rev']
    AND (SELECT array_agg(k) FROM jsonb_object_keys(cmd) k) <@ ARRAY['agent', 'argv', 'workdir']
    AND (SELECT array_agg(k) FROM jsonb_object_keys(cmd) k) @> ARRAY['agent', 'argv', 'workdir']
    AND p_spec->'schema_version' = '1' AND p_spec->'pins' = '{}'
    AND jsonb_array_length(caps) <= 8
    AND NOT EXISTS (SELECT FROM jsonb_array_elements(caps) c
      WHERE jsonb_typeof(c) <> 'string' OR c #>> '{}' !~ '^[a-z][a-z0-9-]{0,31}$')
    AND caps = coalesce((SELECT jsonb_agg(DISTINCT c COLLATE "C" ORDER BY c COLLATE "C")
      FROM jsonb_array_elements_text(caps) c), '[]')
    AND p_spec->'retry' = '{"max_attempts": 1}' AND p_spec->'resource_class' = '"small"'
    AND p_spec->'credential_class' = '"slot"'
    AND jsonb_typeof(p_spec->'idempotency_key') = 'string' AND p_spec->>'idempotency_key' <> ''
    AND jsonb_typeof(src->'repo') = 'string' AND src->>'repo' LIKE 'https://_%'
    AND jsonb_typeof(src->'rev') = 'string' AND src->>'rev' <> '' AND src->>'rev' NOT LIKE '-%'
    AND cmd->'agent' IN ('"claude"', '"codex"', '"pi"')
    AND jsonb_typeof(cmd->'workdir') = 'string' AND cmd->>'workdir' <> '' AND cmd->>'workdir' NOT LIKE '/%'
    AND cmd->>'workdir' !~ '(^|/)\.\.(/|$)'
    AND jsonb_array_length(argv) IN (1, 2)
    AND NOT EXISTS (SELECT FROM jsonb_array_elements(argv) a WHERE jsonb_typeof(a) <> 'string')
    AND argv->>0 <> '' AND (jsonb_array_length(argv) = 1 OR (argv->>1 <> '' AND argv->>1 NOT LIKE '-%'))
  ) IS NOT TRUE THEN
    RAISE EXCEPTION 'submit_task: not a task exec-pool submit makes' USING ERRCODE = '22023';
  END IF;
  o_task := 'cli-' || left(encode(sha256(convert_to(p_spec->>'idempotency_key', 'UTF8')), 'hex'), 16);
  o_attempt := o_task || '.a';
  p_spec := p_spec || jsonb_build_object('id', o_task);
  INSERT INTO tasks (id, idempotency_key, spec, max_attempts)
    VALUES (o_task, p_spec->>'idempotency_key', p_spec, 1) ON CONFLICT DO NOTHING;
  IF NOT FOUND THEN
    SELECT t.spec INTO known FROM tasks t WHERE t.idempotency_key = p_spec->>'idempotency_key';
    IF known IS DISTINCT FROM p_spec THEN
      RAISE EXCEPTION 'idempotency key % already names a different task', p_spec->>'idempotency_key'
        USING ERRCODE = '23505';
    END IF;
    SELECT a.id INTO o_attempt FROM attempts a WHERE a.task_id = o_task;
    o_duplicate := true;
    RETURN;
  END IF;
  INSERT INTO attempts (id, task_id) VALUES (o_attempt, o_task);
  INSERT INTO events (task_id, attempt_id, lease_epoch, from_status, to_status, reason, in_state_ms, since_submit_ms)
    VALUES (o_task, o_attempt, 0, NULL, 'queued', 'submit', 0, 0);
  o_duplicate := false;
END $$;

DROP TRIGGER IF EXISTS quota_require_reservation ON attempts;
DROP FUNCTION IF EXISTS quota_require_reservation();
DROP FUNCTION IF EXISTS quota_install_policy(text, text, jsonb);
DROP FUNCTION IF EXISTS quota_snapshot();
DROP FUNCTION IF EXISTS quota_account_state(text);
DROP FUNCTION IF EXISTS quota_settle(text, bigint, jsonb);
DROP FUNCTION IF EXISTS quota_add_reservation(text, bigint, text, text, text, text, integer, bigint, timestamptz, timestamptz);
DROP FUNCTION IF EXISTS quota_pause_account(text, text);
DROP FUNCTION IF EXISTS quota_lock_account(text);
DROP FUNCTION IF EXISTS quota_lock_policy();
DROP TABLE IF EXISTS quota_decisions;
DROP TABLE IF EXISTS quota_reservations;
DROP TABLE IF EXISTS quota_account_locks;
DROP TABLE IF EXISTS quota_policy_audit;
DROP TABLE IF EXISTS quota_policy;
DELETE FROM schema_migrations WHERE version = 34;
