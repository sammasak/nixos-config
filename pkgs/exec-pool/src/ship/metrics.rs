//! The shipper's series for the queue's textfile (`exec-pool-queue metrics`), from the ledger of migration 0032.
//!
//! No series carries a task id. Stages and non-terminal states are fixed lists, each present at zero; exception reasons
//! and owed hosts appear only once seen. A queue before 0032 renders nothing here.

use std::fmt::Write as _;

use postgres::Transaction;

use crate::queue::{QueueError, Store};
use crate::ship::ledger::{ShipStage, ShipState};

const TERMINAL: [ShipState; 2] = [ShipState::Merged, ShipState::Done];
const ROUND_BUCKETS: [i32; 3] = [1, 2, 3];

impl Store {
    /// The `exec_pool_ship_*` series, or nothing when the queue has no `ship_events` table (before migration 0032).
    ///
    /// # Errors
    /// What the database reports.
    pub fn ship_metrics(&mut self) -> Result<String, QueueError> {
        self.tx(|tx| {
            tx.batch_execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")?;
            let present: bool = tx
                .query_one("SELECT to_regclass('ship_events') IS NOT NULL", &[])?
                .try_get(0)?;
            if !present {
                return Ok(String::new());
            }
            let mut out = String::new();
            events(tx, &mut out)?;
            oldest(tx, &mut out)?;
            review_wait(tx, &mut out)?;
            rounds(tx, &mut out)?;
            exceptions(tx, &mut out)?;
            owed(tx, &mut out)?;
            Ok(out)
        })
    }
}

fn events(tx: &mut Transaction<'_>, out: &mut String) -> Result<(), QueueError> {
    out.push_str(
        "# HELP exec_pool_ship_events_total Shipper ledger events by stage and whether the stage ran dry.\n\
         # TYPE exec_pool_ship_events_total counter\n",
    );
    let rows = tx.query(
        "SELECT stage, dry_run, count(*) FROM ship_events GROUP BY 1, 2",
        &[],
    )?;
    for stage in ShipStage::ALL.map(ShipStage::as_str) {
        for dry in [false, true] {
            let mut n = 0_i64;
            for r in &rows {
                if r.try_get::<_, &str>(0)? == stage && r.try_get::<_, bool>(1)? == dry {
                    n = r.try_get(2)?;
                }
            }
            let _ = writeln!(
                out,
                "exec_pool_ship_events_total{{stage=\"{stage}\",dry_run=\"{dry}\"}} {n}"
            );
        }
    }
    Ok(())
}

fn oldest(tx: &mut Transaction<'_>, out: &mut String) -> Result<(), QueueError> {
    out.push_str(
        "# HELP exec_pool_ship_oldest_seconds Seconds the longest-held shipped session has sat in each non-terminal \
         state (0 with none).\n\
         # TYPE exec_pool_ship_oldest_seconds gauge\n",
    );
    let rows = tx.query(
        "SELECT state, extract(epoch FROM now() - min(updated_at))::int8 FROM ship_tasks \
         WHERE state NOT IN ('merged', 'done') GROUP BY 1",
        &[],
    )?;
    for state in ShipState::ALL.into_iter().filter(|s| !TERMINAL.contains(s)) {
        let mut secs = 0_i64;
        for r in &rows {
            if r.try_get::<_, &str>(0)? == state.as_str() {
                secs = r.try_get(1)?;
            }
        }
        let _ = writeln!(
            out,
            "exec_pool_ship_oldest_seconds{{state=\"{}\"}} {secs}",
            state.as_str()
        );
    }
    Ok(())
}

fn review_wait(tx: &mut Transaction<'_>, out: &mut String) -> Result<(), QueueError> {
    let r = tx.query_one(
        "WITH starts AS (SELECT r.submitted_at, min(e.at) AS started_at FROM ship_reviews r \
           JOIN events e ON e.task_id = r.review_task_id AND e.to_status = 'running' \
           GROUP BY r.review_task_id, r.submitted_at) \
         SELECT count(*), coalesce(sum(extract(epoch FROM started_at - submitted_at)), 0)::float8, \
           coalesce(max(extract(epoch FROM started_at - submitted_at)), 0)::float8 FROM starts \
         WHERE started_at >= now() - interval '24 hours'",
        &[],
    )?;
    let (count, sum, max): (i64, f64, f64) = (r.try_get(0)?, r.try_get(1)?, r.try_get(2)?);
    let _ = write!(
        out,
        "# HELP exec_pool_ship_review_wait_24h_count Submitted reviews first started in the last 24 hours.\n\
         # TYPE exec_pool_ship_review_wait_24h_count gauge\n\
         exec_pool_ship_review_wait_24h_count {count}\n\
         # HELP exec_pool_ship_review_wait_24h_sum_seconds Total seconds from reviewer submission to first running status.\n\
         # TYPE exec_pool_ship_review_wait_24h_sum_seconds gauge\n\
         exec_pool_ship_review_wait_24h_sum_seconds {sum}\n\
         # HELP exec_pool_ship_review_wait_24h_max_seconds Longest submission-to-start wait for reviews first started in the last 24 hours (0 with none).\n\
         # TYPE exec_pool_ship_review_wait_24h_max_seconds gauge\n\
         exec_pool_ship_review_wait_24h_max_seconds {max}\n"
    );
    Ok(())
}

fn rounds(tx: &mut Transaction<'_>, out: &mut String) -> Result<(), QueueError> {
    let filters: Vec<String> = ROUND_BUCKETS
        .iter()
        .map(|b| format!("count(*) FILTER (WHERE review_round <= {b})"))
        .collect();
    let r = tx.query_one(
        &format!(
            "WITH merged AS (SELECT e.round::int8 AS review_round \
               FROM ship_events e WHERE e.stage = 'merged' AND NOT e.dry_run \
               AND e.at >= now() - interval '7 days') \
             SELECT ARRAY[{}], count(*) FILTER (WHERE review_round IS NOT NULL), \
               coalesce(sum(review_round), 0)::int8, count(*) FILTER (WHERE review_round IS NULL) FROM merged",
            filters.join(", ")
        ),
        &[],
    )?;
    let (counts, count, sum, unknown): (Vec<i64>, i64, i64, i64) =
        (r.try_get(0)?, r.try_get(1)?, r.try_get(2)?, r.try_get(3)?);
    out.push_str(
        "# HELP exec_pool_ship_merged_rounds_7d_bucket Number of live merges with known rounds in the last 7 days at or below each bound.\n\
         # TYPE exec_pool_ship_merged_rounds_7d_bucket gauge\n",
    );
    for (b, n) in ROUND_BUCKETS.iter().zip(counts) {
        let _ = writeln!(
            out,
            "exec_pool_ship_merged_rounds_7d_bucket{{le=\"{b}\"}} {n}"
        );
    }
    let _ = write!(
        out,
        "exec_pool_ship_merged_rounds_7d_bucket{{le=\"+Inf\"}} {count}\n\
         # HELP exec_pool_ship_merged_rounds_7d_unknown Merges with no round recorded in the last 7 days.\n\
         # TYPE exec_pool_ship_merged_rounds_7d_unknown gauge\n\
         exec_pool_ship_merged_rounds_7d_unknown {unknown}\n\
         # HELP exec_pool_ship_merged_rounds_7d_sum Total review rounds of live merges in the last 7 days.\n\
         # TYPE exec_pool_ship_merged_rounds_7d_sum gauge\n\
         exec_pool_ship_merged_rounds_7d_sum {sum}\n\
         # HELP exec_pool_ship_merged_rounds_7d_count Live merges in the last 7 days.\n\
         # TYPE exec_pool_ship_merged_rounds_7d_count gauge\n\
         exec_pool_ship_merged_rounds_7d_count {count}\n"
    );
    Ok(())
}

fn exceptions(tx: &mut Transaction<'_>, out: &mut String) -> Result<(), QueueError> {
    out.push_str(
        "# HELP exec_pool_ship_exceptions_open Shipped sessions in exception, by the code before the first colon of \
         their exception event's detail (other without one).\n\
         # TYPE exec_pool_ship_exceptions_open gauge\n",
    );
    for r in tx.query(
        "SELECT coalesce(substring((SELECT e.detail FROM ship_events e WHERE e.task_id = t.task_id \
           AND e.stage = 'exception' ORDER BY e.id DESC LIMIT 1) FROM '^([a-z][a-z0-9_]{0,31}):'), 'other'), count(*) \
         FROM ship_tasks t WHERE t.state = 'exception' GROUP BY 1 ORDER BY 1",
        &[],
    )? {
        let (reason, n): (String, i64) = (r.try_get(0)?, r.try_get(1)?);
        let _ = writeln!(
            out,
            "exec_pool_ship_exceptions_open{{reason=\"{reason}\"}} {n}"
        );
    }
    Ok(())
}

fn owed(tx: &mut Transaction<'_>, out: &mut String) -> Result<(), QueueError> {
    out.push_str(
        "# HELP exec_pool_ship_owed_deploys Deploys the shipper owes, not cleared yet, by host.\n\
         # TYPE exec_pool_ship_owed_deploys gauge\n",
    );
    for r in tx.query(
        "SELECT host, count(*) FROM ship_owed WHERE cleared_at IS NULL GROUP BY 1 ORDER BY 1",
        &[],
    )? {
        let (host, n): (String, i64) = (r.try_get(0)?, r.try_get(1)?);
        let _ = writeln!(out, "exec_pool_ship_owed_deploys{{host=\"{host}\"}} {n}");
    }
    Ok(())
}
