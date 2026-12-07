-- A pi task may carry a check (`exec-pool submit --agent pi --check CMD`): agent::argv runs pi-offload's loop on it,
-- and results keep pi-offload's verdict (agent::Offload). A runner before 36 cannot parse such a task, and its claim
-- fails on any queued one, on every slot: a runner at 36 marks its slot reads_check after each claim's upsert, any
-- upsert that does not (a runner before 36, one rolled back included) clears it, and submit refuses a check while a
-- slot seen in the last 30 days is unmarked. Cancel queued check tasks before rolling a runner back below 36.
ALTER TABLE results ADD COLUMN offload jsonb CHECK (jsonb_typeof(offload) = 'object');
GRANT UPDATE (offload) ON results TO exec_pool_runner;
ALTER TABLE slots ADD COLUMN reads_check boolean NOT NULL DEFAULT false;
GRANT UPDATE (reads_check) ON slots TO exec_pool_runner;
CREATE FUNCTION slots_reads_check() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.seen_at IS DISTINCT FROM OLD.seen_at THEN
    NEW.reads_check := false;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER slots_reads_check BEFORE UPDATE ON slots FOR EACH ROW EXECUTE FUNCTION slots_reads_check();

CREATE OR REPLACE FUNCTION submit_task_shaped(p_spec jsonb, OUT o_task text, OUT o_attempt text,
  OUT o_duplicate boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  cmd jsonb := p_spec->'command';
  src jsonb := p_spec->'source';
  argv jsonb := cmd->'argv';
  caps jsonb := p_spec->'capabilities';
  known jsonb;
  quota jsonb := p_spec->'quota';
  unready text;
BEGIN
  IF jsonb_typeof(p_spec) IS DISTINCT FROM 'object' OR jsonb_typeof(cmd) IS DISTINCT FROM 'object'
     OR jsonb_typeof(src) IS DISTINCT FROM 'object' OR jsonb_typeof(argv) IS DISTINCT FROM 'array'
     OR jsonb_typeof(caps) IS DISTINCT FROM 'array' THEN
    RAISE EXCEPTION 'submit_task: not a task' USING ERRCODE = '22023';
  END IF;
  IF (
    (SELECT array_agg(k) FROM jsonb_object_keys(p_spec) k) <@ ARRAY['schema_version', 'idempotency_key', 'source',
      'command', 'capabilities', 'resource_class', 'credential_class', 'retry', 'pins', 'quota']
    AND (SELECT array_agg(k) FROM jsonb_object_keys(p_spec) k) @> ARRAY['schema_version', 'idempotency_key',
      'source', 'command', 'capabilities', 'resource_class', 'credential_class', 'retry', 'pins']
    AND (SELECT array_agg(k) FROM jsonb_object_keys(src) k) <@ ARRAY['repo', 'rev']
    AND (SELECT array_agg(k) FROM jsonb_object_keys(src) k) @> ARRAY['repo', 'rev']
    AND (SELECT array_agg(k) FROM jsonb_object_keys(cmd) k) <@ ARRAY['agent', 'argv', 'workdir', 'check']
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
  IF p_spec ? 'quota' THEN
    IF jsonb_typeof(quota) IS DISTINCT FROM 'object' THEN
      RAISE EXCEPTION 'submit_task: quota is not an object' USING ERRCODE = '22023';
    END IF;
    IF (
      (SELECT array_agg(k) FROM jsonb_object_keys(quota) k)
        <@ ARRAY['account', 'class', 'estimatedTokens', 'risk', 'round']
      AND (SELECT array_agg(k) FROM jsonb_object_keys(quota) k)
        @> ARRAY['account', 'class', 'estimatedTokens']
      AND jsonb_typeof(quota->'account') = 'string'
      AND octet_length(quota->>'account') BETWEEN 1 AND 128
      AND jsonb_typeof(quota->'class') = 'string'
      AND octet_length(quota->>'class') BETWEEN 1 AND 128
      AND jsonb_typeof(quota->'estimatedTokens') = 'number'
      AND quota->>'estimatedTokens' ~ '^[0-9]+$'
      AND (NOT quota ? 'risk' OR quota->'risk' IN ('null', '"low"', '"high"'))
      AND (NOT quota ? 'round' OR (jsonb_typeof(quota->'round') = 'number'
        AND quota->>'round' ~ '^[0-9]+$'))
      AND jsonb_array_length(argv) = 2
    ) IS NOT TRUE THEN
      RAISE EXCEPTION 'submit_task: invalid quota assignment' USING ERRCODE = '22023';
    END IF;
    IF (quota->>'estimatedTokens')::numeric > 18446744073709551615
       OR (quota ? 'round' AND (quota->>'round')::numeric > 4294967295) THEN
      RAISE EXCEPTION 'submit_task: quota integer overflow' USING ERRCODE = '22023';
    END IF;
  END IF;
  IF cmd ? 'check' THEN
    IF (
      cmd->'agent' = '"pi"' AND jsonb_typeof(cmd->'check') = 'object' AND jsonb_array_length(argv) = 1
      AND (SELECT array_agg(k) FROM jsonb_object_keys(cmd->'check') k) <@ ARRAY['cmd', 'rounds', 'timeout_secs']
      AND (SELECT array_agg(k) FROM jsonb_object_keys(cmd->'check') k) @> ARRAY['cmd', 'rounds', 'timeout_secs']
      AND jsonb_typeof(cmd->'check'->'cmd') = 'string' AND btrim(cmd->'check'->>'cmd') <> ''
      AND octet_length(cmd->'check'->>'cmd') <= 4096
      AND jsonb_typeof(cmd->'check'->'rounds') = 'number' AND cmd->'check'->>'rounds' ~ '^[1-8]$'
      AND jsonb_typeof(cmd->'check'->'timeout_secs') = 'number'
      AND cmd->'check'->>'timeout_secs' ~ '^[1-9][0-9]{0,3}$'
      AND (cmd->'check'->>'timeout_secs')::integer <= 3600
    ) IS NOT TRUE THEN
      RAISE EXCEPTION 'submit_task: a check is a pi task''s {cmd, rounds 1-8, timeout_secs 1-3600}, with no model'
        USING ERRCODE = '22023';
    END IF;
    SELECT string_agg(s.host || '/' || s.id, ', ' ORDER BY s.host, s.id) INTO unready FROM slots s
      WHERE NOT s.reads_check AND s.seen_at > now() - interval '30 days';
    IF unready IS NOT NULL THEN
      RAISE EXCEPTION 'submit_task: the runners of % cannot read a task with a check yet; deploy them first', unready
        USING ERRCODE = 'XP412';
    END IF;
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

-- additive: a binary at 9 to 35 submits no check, and none is queued while its runner is seen
INSERT INTO schema_migrations (version, floor) VALUES (36, 9);
