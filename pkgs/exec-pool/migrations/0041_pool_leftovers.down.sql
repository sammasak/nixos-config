GRANT SELECT ON tasks, attempts, events, results, slots, inbox TO exec_pool_shipper;
GRANT SELECT, INSERT, UPDATE ON ship_tasks, ship_events, ship_reviews, ship_owed, ship_switches TO exec_pool_shipper;
GRANT USAGE ON SEQUENCE ship_events_id_seq, ship_owed_id_seq TO exec_pool_shipper;
CREATE POLICY attempts_shipper_read ON attempts FOR SELECT TO exec_pool_shipper USING (true);
CREATE TRIGGER ship_notify AFTER INSERT ON events FOR EACH ROW
  WHEN (NEW.to_status IN ('waiting', 'succeeded', 'failed', 'needs_review', 'cancelled'))
  EXECUTE FUNCTION ship_notify();
CREATE TRIGGER quota_require_reservation BEFORE UPDATE ON attempts
  FOR EACH ROW EXECUTE FUNCTION quota_require_reservation();
DELETE FROM schema_migrations WHERE version = 41;
