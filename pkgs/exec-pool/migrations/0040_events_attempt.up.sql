CREATE INDEX events_attempt ON events (attempt_id, id);
INSERT INTO schema_migrations (version, floor) VALUES (40, 9);
