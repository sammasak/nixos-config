use std::str::FromStr;

use jiff::Timestamp;
use postgres::Transaction;
use serde_json::Value;

use crate::TaskSpec;
use crate::queue::QueueError;
use crate::quota::{Decision, Policy, Request, Risk, TaskQuota, Usage};

fn client_error(message: impl Into<String>) -> QueueError {
    QueueError::Client(message.into())
}

fn db_int(field: &'static str, value: u64) -> Result<i64, QueueError> {
    i64::try_from(value).map_err(|_| QueueError::Range(field))
}

fn db_u32(field: &'static str, value: i64) -> Result<u32, QueueError> {
    u32::try_from(value).map_err(|_| QueueError::Range(field))
}

fn db_u64(field: &'static str, value: i64) -> Result<u64, QueueError> {
    u64::try_from(value).map_err(|_| QueueError::Range(field))
}

const fn risk_name(risk: Risk) -> &'static str {
    match risk {
        Risk::Low => "low",
        Risk::High => "high",
    }
}

fn lock_policy(tx: &mut Transaction<'_>) -> Result<(i64, Policy), QueueError> {
    tx.query_one("SELECT public.quota_lock_policy()", &[])?;
    let row = tx.query_one(
        "SELECT revision, policy FROM public.quota_policy WHERE singleton",
        &[],
    )?;
    let revision: i64 = row.try_get(0)?;
    let raw: Value = row.try_get(1)?;
    let policy = serde_json::from_value(raw)
        .map_err(|e| client_error(format!("invalid stored quota policy: {e}")))?;
    Ok((revision, policy))
}

fn record_decision(
    tx: &mut Transaction<'_>,
    attempt: &str,
    epoch: i64,
    revision: i64,
    reason: &str,
) -> Result<(), QueueError> {
    tx.execute(
        "INSERT INTO public.quota_decisions (attempt_id, epoch, revision, reason) VALUES ($1, $2, $3, $4) \
         ON CONFLICT (attempt_id, epoch, revision) DO NOTHING",
        &[&attempt, &epoch, &revision, &reason],
    )?;
    Ok(())
}

fn epoch_and_window(
    policy: &Policy,
    quota: &TaskQuota,
    epoch: u64,
) -> Result<(i64, u32, String, String), QueueError> {
    let epoch = db_int("lease_epoch", epoch)?;
    let turn = u32::try_from(epoch).map_err(|_| QueueError::Range("lease_epoch"))?;
    let budget = policy
        .accounts
        .get(&quota.account)
        .and_then(|account| account.budget.as_ref())
        .ok_or_else(|| client_error("quota account has no budget window"))?;
    let start = Timestamp::from_str(&budget.valid_from)
        .map_err(|e| client_error(format!("invalid quota window start: {e}")))?;
    let reset = Timestamp::from_str(&budget.reset_at)
        .map_err(|e| client_error(format!("invalid quota window reset: {e}")))?;
    if reset <= start {
        return Err(client_error("quota reset must follow its window start"));
    }
    Ok((epoch, turn, start.to_string(), reset.to_string()))
}

fn request_for<'a>(
    task: &'a TaskSpec,
    quota: &'a TaskQuota,
    turn: u32,
) -> Result<Request<'a>, QueueError> {
    let model = task
        .command
        .argv
        .get(1)
        .ok_or_else(|| client_error("quota request has no explicit model"))?;
    Ok(Request {
        account: &quota.account,
        class: &quota.class,
        task: &task.id,
        agent: task.command.agent,
        model,
        risk: quota.risk,
        turn,
        round: quota.round,
        estimated_tokens: quota.estimated_tokens,
    })
}

struct UsageKey<'a> {
    account: &'a str,
    class: &'a str,
    task: &'a str,
    attempt: &'a str,
    epoch: i64,
    round: i32,
    start: &'a str,
    reset: &'a str,
}

fn usage_for(tx: &mut Transaction<'_>, key: &UsageKey<'_>) -> Result<Usage, QueueError> {
    let row = tx.query_one(
        "SELECT \
           coalesce(sum(charged_tokens) FILTER (WHERE window_from = $7::text::timestamptz AND reset_at = $8::text::timestamptz), 0)::bigint AS account_consumed, \
           coalesce(sum(reserved_tokens) FILTER (WHERE active AND window_from = $7::text::timestamptz AND reset_at = $8::text::timestamptz), 0)::bigint AS account_reserved, \
           count(*) FILTER (WHERE active)::bigint AS account_concurrency, \
           coalesce(sum(charged_tokens) FILTER (WHERE class_key = $2 AND window_from = $7::text::timestamptz AND reset_at = $8::text::timestamptz), 0)::bigint AS class_consumed, \
           coalesce(sum(reserved_tokens) FILTER (WHERE class_key = $2 AND active AND window_from = $7::text::timestamptz AND reset_at = $8::text::timestamptz), 0)::bigint AS class_reserved, \
           count(*) FILTER (WHERE class_key = $2 AND active)::bigint AS class_concurrency, \
           coalesce(sum(charged_tokens) FILTER (WHERE task_id = $3), 0)::bigint AS task_consumed, \
           coalesce(sum(reserved_tokens) FILTER (WHERE task_id = $3 AND active), 0)::bigint AS task_reserved, \
           coalesce(sum(charged_tokens) FILTER (WHERE attempt_id = $4 AND epoch = $5), 0)::bigint AS turn_consumed, \
           coalesce(sum(reserved_tokens) FILTER (WHERE attempt_id = $4 AND epoch = $5 AND active), 0)::bigint AS turn_reserved, \
           coalesce(sum(charged_tokens) FILTER (WHERE task_id = $3 AND round = $6), 0)::bigint AS round_consumed, \
           coalesce(sum(reserved_tokens) FILTER (WHERE task_id = $3 AND round = $6 AND active), 0)::bigint AS round_reserved \
         FROM public.quota_reservations WHERE account_key = $1",
        &[&key.account, &key.class, &key.task, &key.attempt, &key.epoch, &key.round, &key.start, &key.reset],
    )?;
    Ok(Usage {
        account_consumed: db_u64("account_consumed", row.try_get(0)?)?,
        account_reserved: db_u64("account_reserved", row.try_get(1)?)?,
        account_concurrency: db_u32("account_concurrency", row.try_get(2)?)?,
        class_consumed: db_u64("class_consumed", row.try_get(3)?)?,
        class_reserved: db_u64("class_reserved", row.try_get(4)?)?,
        class_concurrency: db_u32("class_concurrency", row.try_get(5)?)?,
        task_consumed: db_u64("task_consumed", row.try_get(6)?)?,
        task_reserved: db_u64("task_reserved", row.try_get(7)?)?,
        turn_consumed: db_u64("turn_consumed", row.try_get(8)?)?,
        turn_reserved: db_u64("turn_reserved", row.try_get(9)?)?,
        round_consumed: db_u64("round_consumed", row.try_get(10)?)?,
        round_reserved: db_u64("round_reserved", row.try_get(11)?)?,
    })
}

pub fn install(tx: &mut Transaction<'_>, policy: &Policy, reason: &str) -> Result<(), QueueError> {
    policy
        .validate()
        .map_err(|e| client_error(format!("invalid quota policy: {e:?}")))?;
    if reason.trim().is_empty() || reason.len() > 512 {
        return Err(client_error(
            "quota policy reason must contain 1 to 512 bytes",
        ));
    }
    let actor: String = tx.query_one("SELECT current_user", &[])?.try_get(0)?;
    let document = serde_json::to_value(policy)?;
    tx.query_one(
        "SELECT public.quota_install_policy($1, $2, $3)::bigint AS revision",
        &[&actor, &reason, &document],
    )?;
    Ok(())
}

pub fn reserve(
    tx: &mut Transaction<'_>,
    task: &TaskSpec,
    attempt_id: &str,
    next_epoch: u64,
) -> Result<bool, QueueError> {
    let (revision, policy) = lock_policy(tx)?;
    if !policy.enabled {
        return Ok(true);
    }
    let Ok(epoch) = db_int("lease_epoch", next_epoch) else {
        return Ok(false);
    };
    let Some(quota) = task.quota.as_ref() else {
        record_decision(tx, attempt_id, epoch, revision, "missing_quota")?;
        return Ok(false);
    };
    if !policy.accounts.contains_key(&quota.account) {
        record_decision(tx, attempt_id, epoch, revision, "unknown_account")?;
        return Ok(false);
    }
    if policy
        .accounts
        .get(&quota.account)
        .and_then(|account| account.budget.as_ref())
        .is_none()
    {
        record_decision(tx, attempt_id, epoch, revision, "unknown_budget")?;
        return Ok(false);
    }
    if i32::try_from(quota.round).is_err() || i64::try_from(quota.estimated_tokens).is_err() {
        record_decision(tx, attempt_id, epoch, revision, "overflow")?;
        return Ok(false);
    }
    if task.command.argv.get(1).is_none() {
        record_decision(tx, attempt_id, epoch, revision, "missing_model")?;
        return Ok(false);
    }
    tx.query_one("SELECT public.quota_lock_account($1)", &[&quota.account])?;
    let paused: bool = tx
        .query_one(
            "SELECT paused FROM public.quota_account_state($1)",
            &[&quota.account],
        )?
        .try_get(0)?;
    if paused {
        record_decision(tx, attempt_id, epoch, revision, "account_paused")?;
        return Ok(false);
    }
    let (epoch, turn, start, reset) = match epoch_and_window(&policy, quota, next_epoch) {
        Ok(parts) => parts,
        Err(QueueError::Range(_)) => {
            record_decision(tx, attempt_id, epoch, revision, "overflow")?;
            return Ok(false);
        }
        Err(_) => {
            record_decision(tx, attempt_id, epoch, revision, "invalid_metadata")?;
            return Ok(false);
        }
    };
    let reservation = ReservationContext {
        policy: &policy,
        task,
        quota,
        attempt_id,
        epoch,
        revision,
        turn,
        start: &start,
        reset: &reset,
    };
    evaluate_and_reserve(tx, &reservation)
}

#[derive(Clone, Copy)]
struct ReservationContext<'a> {
    policy: &'a Policy,
    task: &'a TaskSpec,
    quota: &'a TaskQuota,
    attempt_id: &'a str,
    epoch: i64,
    revision: i64,
    turn: u32,
    start: &'a str,
    reset: &'a str,
}

fn evaluate_and_reserve(
    tx: &mut Transaction<'_>,
    reservation: &ReservationContext<'_>,
) -> Result<bool, QueueError> {
    let ReservationContext {
        policy,
        task,
        quota,
        attempt_id,
        epoch,
        revision,
        turn,
        start,
        reset,
    } = *reservation;
    let existing = tx.query_opt(
        "SELECT task_id = $3 AND account_key = $4 AND class_key = $5 AND risk = $6 AND round = $7 \
           AND reserved_tokens = $8 AND active AND window_from = $9::text::timestamptz AND reset_at = $10::text::timestamptz \
         FROM public.quota_reservations WHERE attempt_id = $1 AND epoch = $2",
        &[
            &attempt_id,
            &epoch,
            &task.id,
            &quota.account,
            &quota.class,
            &risk_name(quota.risk.unwrap_or(Risk::High)),
            &i32::try_from(quota.round).map_err(|_| QueueError::Range("round"))?,
            &db_int("estimated_tokens", quota.estimated_tokens)?,
            &start,
            &reset,
        ],
    )?;
    if let Some(row) = existing {
        return Ok(row.try_get::<_, bool>(0)?);
    }
    let round = i32::try_from(quota.round).map_err(|_| QueueError::Range("round"))?;
    let Ok(request) = request_for(task, quota, turn) else {
        record_decision(tx, attempt_id, epoch, revision, "invalid_metadata")?;
        return Ok(false);
    };
    let usage = usage_for(
        tx,
        &UsageKey {
            account: &quota.account,
            class: &quota.class,
            task: &task.id,
            attempt: attempt_id,
            epoch,
            round,
            start,
            reset,
        },
    )?;
    let now: String = tx.query_one(
        "SELECT to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"Z\"')",
        &[],
    )?.try_get(0)?;
    match policy.evaluate(Some(&request), Some(&usage), &now) {
        Decision::Bypass => Ok(true),
        Decision::Park(reason) => {
            record_decision(
                tx,
                attempt_id,
                epoch,
                revision,
                &format!("{reason:?}").to_lowercase(),
            )?;
            Ok(false)
        }
        Decision::Admit { reserve_tokens } => {
            let reserve_tokens = db_int("reserve_tokens", reserve_tokens)?;
            tx.query_one(
                "SELECT public.quota_add_reservation($1, $2, $3, $4, $5, $6, $7, $8, $9::text::timestamptz, $10::text::timestamptz)",
                &[
                    &attempt_id,
                    &epoch,
                    &task.id,
                    &quota.account,
                    &quota.class,
                    &risk_name(quota.risk.unwrap_or(Risk::High)),
                    &round,
                    &reserve_tokens,
                    &start,
                    &reset,
                ],
            )?;
            Ok(true)
        }
    }
}

pub fn settle(
    tx: &mut Transaction<'_>,
    attempt_id: &str,
    epoch: u64,
    reason: &str,
    reported_usage: Option<&Value>,
) -> Result<(), QueueError> {
    let epoch = db_int("lease_epoch", epoch)?;
    let account: Option<String> = tx
        .query_one(
            "SELECT public.quota_settle($1, $2, $3)",
            &[&attempt_id, &epoch, &reported_usage],
        )?
        .try_get(0)?;
    let Some(account) = account else {
        return Ok(());
    };
    if reason.starts_with("turn_error")
        || reason.starts_with("provider_error")
        || reason == "lease_expired"
        || reason == "failed"
    {
        tx.query_one("SELECT public.quota_lock_account($1)", &[&account])?;
        tx.query_one(
            "SELECT public.quota_pause_account($1, 'unknown_usage_after_inflight_failure')",
            &[&account],
        )?;
    }
    Ok(())
}

pub fn snapshot(tx: &mut Transaction<'_>) -> Result<Value, QueueError> {
    Ok(tx
        .query_one("SELECT public.quota_snapshot()", &[])?
        .try_get(0)?)
}
