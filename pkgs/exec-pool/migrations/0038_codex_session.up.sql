-- A Codex session uses the native-state protocol installed by 0037. Older connected runners remain fenced there.
-- Keep submit_task as the single owner/idempotency/capability path; only widen which session agent may enter it.
-- A Codex session requires codex-sessions, so only a slot whose host opted in (homelab.execPool.codexSessions) claims it.
CREATE OR REPLACE FUNCTION start_session(p_spec jsonb, OUT o_task text, OUT o_attempt text, OUT o_duplicate boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF jsonb_typeof(p_spec) IS DISTINCT FROM 'object'
     OR (p_spec->'command'->'agent' IS DISTINCT FROM '"claude"'
         AND p_spec->'command'->'agent' IS DISTINCT FROM '"codex"') THEN
    RAISE EXCEPTION 'start_session: a session must be a claude or codex task' USING ERRCODE = '22023';
  END IF;
  IF p_spec->'command'->'agent' = '"codex"'
     AND NOT (jsonb_typeof(p_spec->'capabilities') = 'array' AND p_spec->'capabilities' ? 'codex-sessions') THEN
    RAISE EXCEPTION 'start_session: a codex session requires codex-sessions, which only a host with homelab.execPool.codexSessions offers'
      USING ERRCODE = '22023';
  END IF;
  SELECT s.o_task, s.o_attempt, s.o_duplicate INTO o_task, o_attempt, o_duplicate FROM submit_task(p_spec) s;
  IF NOT o_duplicate THEN
    UPDATE tasks SET session = true WHERE id = o_task;
  ELSIF NOT (SELECT t.session FROM tasks t WHERE t.id = o_task) THEN
    RAISE EXCEPTION 'idempotency key % already names a one-shot task', p_spec->>'idempotency_key'
      USING ERRCODE = '23505';
  END IF;
END $$;
REVOKE ALL ON FUNCTION start_session(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION start_session(jsonb) TO exec_pool_submit;

-- Additive to floor 9; migration 37 continues to fence Codex claims from old runners.
INSERT INTO schema_migrations (version, floor) VALUES (38, 9);
