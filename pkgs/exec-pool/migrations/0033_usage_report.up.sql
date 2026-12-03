CREATE VIEW session_usage_turns AS
  SELECT t.id AS task, a.id AS attempt,
    CASE WHEN t.spec->'source'->>'repo' ~ '^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(\.git)?$'
      THEN regexp_replace(regexp_replace(t.spec->'source'->>'repo', '^https://github\.com/', ''), '\.git$', '') END AS repo,
    t.spec->'command'->>'agent' AS agent, t.session, t.submitted_at, a.status, a.tries,
    r.branch AS latest_branch, r.head AS latest_head,
    CASE WHEN t.spec->'command'->>'agent' = 'none' THEN NULL
      WHEN jsonb_array_length(t.spec->'command'->'argv') = 2 THEN t.spec->'command'->'argv'->>1
      ELSE 'default' END AS requested_model,
    u.lease_epoch, u.parked_at, u.input_tokens, u.output_tokens,
    u.cache_read_tokens, u.cache_creation_tokens, u.cost_usd
  FROM turns u JOIN attempts a ON a.id = u.attempt_id JOIN tasks t ON t.id = a.task_id
  LEFT JOIN results r ON r.attempt_id = a.id
  WHERE t.session OR t.spec->'command'->>'agent' <> 'none';
GRANT SELECT ON session_usage_turns TO exec_pool_submit;

CREATE VIEW session_usage_events AS
  SELECT t.id AS task, a.id AS attempt, e.id AS event_id,
    CASE WHEN t.spec->'source'->>'repo' ~ '^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(\.git)?$'
      THEN regexp_replace(regexp_replace(t.spec->'source'->>'repo', '^https://github\.com/', ''), '\.git$', '') END AS repo,
    t.spec->'command'->>'agent' AS agent, t.session, t.submitted_at, a.status, a.tries,
    r.branch AS latest_branch, r.head AS latest_head,
    CASE WHEN t.spec->'command'->>'agent' = 'none' THEN NULL
      WHEN jsonb_array_length(t.spec->'command'->'argv') = 2 THEN t.spec->'command'->'argv'->>1
      ELSE 'default' END AS requested_model,
    e.lease_epoch, e.at, e.from_status, e.to_status, e.reason
  FROM events e JOIN attempts a ON a.id = e.attempt_id JOIN tasks t ON t.id = a.task_id
  LEFT JOIN results r ON r.attempt_id = a.id
  WHERE t.session OR t.spec->'command'->>'agent' <> 'none';
GRANT SELECT ON session_usage_events TO exec_pool_submit;

INSERT INTO schema_migrations (version, floor) VALUES (33, 9);
