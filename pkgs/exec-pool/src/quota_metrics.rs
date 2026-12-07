use std::fmt::Write as _;

use postgres::Transaction;

use crate::queue::{QueueError, Store};

impl Store {
    /// The `exec_pool_quota_*` series, or nothing when the queue has no `quota_policy` table (before migration 0034).
    /// Account and reason labels outside a short identifier pattern render as `other`.
    ///
    /// # Errors
    /// What the database reports.
    pub fn quota_metrics(&mut self) -> Result<String, QueueError> {
        self.tx(|tx| {
            tx.batch_execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")?;
            let present: bool = tx
                .query_one("SELECT to_regclass('quota_policy') IS NOT NULL", &[])?
                .try_get(0)?;
            if !present {
                return Ok(String::new());
            }
            let mut out = String::new();
            policy(tx, &mut out)?;
            accounts(tx, &mut out)?;
            parks(tx, &mut out)?;
            Ok(out)
        })
    }
}

fn policy(tx: &mut Transaction<'_>, out: &mut String) -> Result<(), QueueError> {
    let r = tx.query_one(
        "SELECT revision, coalesce(policy->>'enabled' = 'true', false) FROM quota_policy WHERE singleton",
        &[],
    )?;
    let (revision, enabled): (i64, bool) = (r.try_get(0)?, r.try_get(1)?);
    let _ = write!(
        out,
        "# HELP exec_pool_quota_enabled Whether the installed quota policy gates claims (1) or admits every claim (0).\n\
         # TYPE exec_pool_quota_enabled gauge\n\
         exec_pool_quota_enabled {}\n\
         # HELP exec_pool_quota_policy_revision Revision of the installed quota policy.\n\
         # TYPE exec_pool_quota_policy_revision gauge\n\
         exec_pool_quota_policy_revision {revision}\n",
        u8::from(enabled)
    );
    Ok(())
}

fn accounts(tx: &mut Transaction<'_>, out: &mut String) -> Result<(), QueueError> {
    let rows = tx.query(
        "SELECT account, max(paused)::float8, sum(reserved)::int8 FROM ( \
           SELECT CASE WHEN l.account_key ~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$' THEN l.account_key ELSE 'other' END \
             AS account, coalesce(extract(epoch FROM now() - l.paused_at), 0) AS paused, \
             (SELECT coalesce(sum(r.reserved_tokens), 0) FROM quota_reservations r \
               WHERE r.account_key = l.account_key AND r.active) AS reserved \
           FROM quota_account_locks l) a GROUP BY 1 ORDER BY 1",
        &[],
    )?;
    out.push_str(
        "# HELP exec_pool_quota_account_paused_seconds Seconds since admission paused each account (0 while it admits).\n\
         # TYPE exec_pool_quota_account_paused_seconds gauge\n",
    );
    for r in &rows {
        let (account, paused): (&str, f64) = (r.try_get(0)?, r.try_get(1)?);
        let _ = writeln!(
            out,
            "exec_pool_quota_account_paused_seconds{{account=\"{account}\"}} {paused}"
        );
    }
    out.push_str(
        "# HELP exec_pool_quota_reserved_tokens Tokens held by each account's active reservations.\n\
         # TYPE exec_pool_quota_reserved_tokens gauge\n",
    );
    for r in &rows {
        let (account, reserved): (&str, i64) = (r.try_get(0)?, r.try_get(2)?);
        let _ = writeln!(
            out,
            "exec_pool_quota_reserved_tokens{{account=\"{account}\"}} {reserved}"
        );
    }
    Ok(())
}

fn parks(tx: &mut Transaction<'_>, out: &mut String) -> Result<(), QueueError> {
    let total: i64 = tx
        .query_one("SELECT count(*) FROM quota_decisions", &[])?
        .try_get(0)?;
    let _ = write!(
        out,
        "# HELP exec_pool_quota_parks_total Claims quota admission parked, one per attempt, epoch and policy revision.\n\
         # TYPE exec_pool_quota_parks_total counter\n\
         exec_pool_quota_parks_total {total}\n\
         # HELP exec_pool_quota_parks Claims parked under the installed policy revision, by reason.\n\
         # TYPE exec_pool_quota_parks gauge\n"
    );
    for r in tx.query(
        "SELECT CASE WHEN d.reason ~ '^[a-z][a-z0-9_]{0,63}$' THEN d.reason ELSE 'other' END, count(*) \
         FROM quota_decisions d JOIN quota_policy p ON p.singleton AND d.revision = p.revision GROUP BY 1 ORDER BY 1",
        &[],
    )? {
        let (reason, n): (String, i64) = (r.try_get(0)?, r.try_get(1)?);
        let _ = writeln!(out, "exec_pool_quota_parks{{reason=\"{reason}\"}} {n}");
    }
    Ok(())
}
