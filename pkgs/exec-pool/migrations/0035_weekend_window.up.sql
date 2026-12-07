CREATE OR REPLACE FUNCTION submit_task(p_spec jsonb, OUT o_task text, OUT o_attempt text, OUT o_duplicate boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
DECLARE
  agent text := CASE WHEN jsonb_typeof(p_spec->'command') = 'object' THEN p_spec->'command'->>'agent' END;
  wanted jsonb := CASE WHEN jsonb_typeof(p_spec->'capabilities') = 'array' THEN p_spec->'capabilities' END;
  offered text;
  missing text;
BEGIN
  IF agent IN ('claude', 'codex', 'pi') AND NOT EXISTS (
    SELECT FROM slots WHERE agents ? agent AND seen_at > now() - interval '4 days'
  ) THEN
    SELECT string_agg(DISTINCT a, ', ' ORDER BY a) INTO offered
      FROM slots, jsonb_array_elements_text(agents) a
      WHERE seen_at > now() - interval '4 days' AND a <> 'none';
    RAISE EXCEPTION 'no slot seen in the last 4 days offers agent %, so nothing would claim the task (offered: %)',
      agent, coalesce(offered, 'nothing') USING ERRCODE = '22023';
  END IF;
  IF wanted IS DISTINCT FROM coalesce((SELECT jsonb_agg(DISTINCT c COLLATE "C" ORDER BY c COLLATE "C")
      FROM jsonb_array_elements_text(wanted) c WHERE c ~ '^[a-z][a-z0-9-]{0,31}$'), '[]') THEN
    wanted := NULL;
  END IF;
  IF agent IN ('claude', 'codex', 'pi') AND wanted IS NOT NULL AND NOT EXISTS (
    SELECT FROM slots WHERE agents ? agent AND capabilities @> wanted AND seen_at > now() - interval '4 days'
  ) THEN
    SELECT string_agg(DISTINCT w, ', ' ORDER BY w) INTO missing FROM jsonb_array_elements_text(wanted) w
      WHERE NOT EXISTS (SELECT FROM slots
        WHERE agents ? agent AND capabilities ? w AND seen_at > now() - interval '4 days');
    SELECT string_agg(DISTINCT c, ', ' ORDER BY c) INTO offered
      FROM slots, jsonb_array_elements_text(capabilities) c
      WHERE agents ? agent AND seen_at > now() - interval '4 days';
    RAISE EXCEPTION 'no slot seen in the last 4 days offers capability % with agent %, so nothing would claim the task (offered: %)',
      coalesce(missing, (SELECT string_agg(w, ' and ' ORDER BY w) FROM jsonb_array_elements_text(wanted) w)
        || ' together'), agent, coalesce(offered, 'nothing') USING ERRCODE = 'XP412';
  END IF;
  SELECT s.o_task, s.o_attempt, s.o_duplicate INTO o_task, o_attempt, o_duplicate FROM submit_task_shaped(p_spec) s;
END $$;

INSERT INTO schema_migrations (version, floor) VALUES (35, 9);
