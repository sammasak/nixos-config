-- Restore the Claude-only admission function before migration 37's down removes the Codex claim fence and state table.
CREATE OR REPLACE FUNCTION start_session(p_spec jsonb, OUT o_task text, OUT o_attempt text, OUT o_duplicate boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  IF jsonb_typeof(p_spec) IS DISTINCT FROM 'object' OR p_spec->'command'->'agent' IS DISTINCT FROM '"claude"' THEN
    RAISE EXCEPTION 'start_session: a session is a claude task' USING ERRCODE = '22023';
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
