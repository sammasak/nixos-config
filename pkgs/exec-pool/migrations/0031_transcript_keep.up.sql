-- Keeps a final session's transcript 14 days for its audit; additive, as no binary from 9 on resumes a final session.
CREATE OR REPLACE FUNCTION transcripts_drop_final() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
BEGIN
  DELETE FROM transcripts t WHERE NOT EXISTS (SELECT FROM attempts a WHERE a.task_id = t.task_id
    AND (a.status NOT IN ('succeeded', 'failed', 'cancelled') OR a.changed_at >= now() - interval '14 days'));
  RETURN NULL;
END $$;

INSERT INTO schema_migrations (version, floor) VALUES (31, 9);
