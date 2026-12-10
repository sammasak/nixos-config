DROP TRIGGER IF EXISTS quota_require_reservation ON attempts;
DROP TRIGGER IF EXISTS ship_notify ON events;
DROP POLICY IF EXISTS attempts_shipper_read ON attempts;
REVOKE ALL ON tasks, attempts, events, results, slots, inbox FROM exec_pool_shipper;
REVOKE ALL ON ship_tasks, ship_events, ship_reviews, ship_owed, ship_switches FROM exec_pool_shipper;
REVOKE ALL ON SEQUENCE ship_events_id_seq, ship_owed_id_seq FROM exec_pool_shipper;
INSERT INTO schema_migrations (version, floor) VALUES (41, 9);
