-- Teardown only, first in the chain; a no-op below migration 32
DROP TRIGGER IF EXISTS ship_notify ON events;
DROP FUNCTION IF EXISTS ship_notify();
DROP TABLE IF EXISTS ship_switches, ship_owed, ship_reviews, ship_events, ship_tasks;
DO $$
BEGIN
  IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'exec_pool_shipper') THEN
    REVOKE SELECT ON tasks, attempts, events, results, slots, inbox FROM exec_pool_shipper;
    REVOKE exec_pool_submit FROM exec_pool_shipper;
    DROP ROLE exec_pool_shipper;
  END IF;
END $$;
