-- exec-pool check (#1208): the submitter may also queue an agentless command, only as `check` shapes it, under
-- coreutils timeout and with no quota; an agent task keeps 0034's shape.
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
    AND jsonb_typeof(cmd->'workdir') = 'string' AND cmd->>'workdir' <> '' AND cmd->>'workdir' NOT LIKE '/%'
    AND cmd->>'workdir' !~ '(^|/)\.\.(/|$)'
    AND NOT EXISTS (SELECT FROM jsonb_array_elements(argv) a WHERE jsonb_typeof(a) <> 'string')
    AND ((cmd->'agent' IN ('"claude"', '"codex"', '"pi"') AND jsonb_array_length(argv) IN (1, 2)
        AND argv->>0 <> '' AND (jsonb_array_length(argv) = 1 OR (argv->>1 <> '' AND argv->>1 NOT LIKE '-%')))
      OR (cmd->'agent' = '"none"' AND NOT p_spec ? 'quota' AND jsonb_array_length(argv) BETWEEN 4 AND 64
        AND argv->0 = '"timeout"' AND argv->1 = '"--kill-after=30"'
        AND CASE WHEN argv->>2 ~ '^[1-9][0-9]{0,4}$' THEN (argv->>2)::int <= 86400 ELSE false END
        AND argv->>3 <> '' AND src->>'rev' ~ '^[0-9a-f]{40}$'))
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

-- 0028's agent checks, and for an agentless task the capabilities against the slots seen in the last week, which a
-- host off over a weekend still is
CREATE OR REPLACE FUNCTION submit_task(p_spec jsonb, OUT o_task text, OUT o_attempt text, OUT o_duplicate boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  -- NULL for what is not a task: submit_task_shaped refuses that, and an agent it does not take
  agent text := CASE WHEN jsonb_typeof(p_spec->'command') = 'object' THEN p_spec->'command'->>'agent' END;
  wanted jsonb := CASE WHEN jsonb_typeof(p_spec->'capabilities') = 'array' THEN p_spec->'capabilities' END;
  offered text;
  missing text;
BEGIN
  IF agent IN ('claude', 'codex', 'pi') AND NOT EXISTS (
    SELECT FROM slots WHERE agents ? agent AND seen_at > now() - interval '1 day'
  ) THEN
    SELECT string_agg(DISTINCT a, ', ' ORDER BY a) INTO offered
      FROM slots, jsonb_array_elements_text(agents) a
      WHERE seen_at > now() - interval '1 day' AND a <> 'none';
    RAISE EXCEPTION 'no slot seen in the last day offers agent %, so nothing would claim the task (offered: %)',
      agent, coalesce(offered, 'nothing') USING ERRCODE = '22023';
  END IF;
  -- a list that is not of sorted, distinct names is submit_task_shaped's to refuse, as not a task
  IF wanted IS DISTINCT FROM coalesce((SELECT jsonb_agg(DISTINCT c COLLATE "C" ORDER BY c COLLATE "C")
      FROM jsonb_array_elements_text(wanted) c WHERE c ~ '^[a-z][a-z0-9-]{0,31}$'), '[]') THEN
    wanted := NULL;
  END IF;
  IF agent IN ('claude', 'codex', 'pi') AND wanted IS NOT NULL AND NOT EXISTS (
    SELECT FROM slots WHERE agents ? agent AND capabilities @> wanted AND seen_at > now() - interval '1 day'
  ) THEN
    SELECT string_agg(DISTINCT w, ', ' ORDER BY w) INTO missing FROM jsonb_array_elements_text(wanted) w
      WHERE NOT EXISTS (SELECT FROM slots
        WHERE agents ? agent AND capabilities ? w AND seen_at > now() - interval '1 day');
    SELECT string_agg(DISTINCT c, ', ' ORDER BY c) INTO offered
      FROM slots, jsonb_array_elements_text(capabilities) c
      WHERE agents ? agent AND seen_at > now() - interval '1 day';
    RAISE EXCEPTION 'no slot seen in the last day offers capability % with agent %, so nothing would claim the task (offered: %)',
      coalesce(missing, (SELECT string_agg(w, ' and ' ORDER BY w) FROM jsonb_array_elements_text(wanted) w)
        || ' together'), agent, coalesce(offered, 'nothing') USING ERRCODE = 'XP412';
  END IF;
  IF agent = 'none' AND jsonb_array_length(wanted) > 0 AND NOT EXISTS (
    SELECT FROM slots WHERE agents ? 'none' AND capabilities @> wanted AND seen_at > now() - interval '7 days'
  ) THEN
    RAISE EXCEPTION 'no slot seen in the last week offers capability % to an agentless task, so nothing would claim it',
      (SELECT string_agg(w, ' and ' ORDER BY w) FROM jsonb_array_elements_text(wanted) w) USING ERRCODE = 'XP412';
  END IF;
  SELECT s.o_task, s.o_attempt, s.o_duplicate INTO o_task, o_attempt, o_duplicate FROM submit_task_shaped(p_spec) s;
END $$;

-- additive: a binary at 9 to 34 submits no agentless task, and its own submissions keep their shape
INSERT INTO schema_migrations (version, floor) VALUES (35, 9);
