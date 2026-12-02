//! The shipper's ledger in the queue's database (migration 0032).
//!
//! Each enrolled session's state, its history of stages, the reviewers it submitted, the deploys it owes and the
//! switches that turn a stage off or to a dry run. A transition and the queue actions it decided commit in one
//! transaction, or neither does.

use postgres::{Row, Transaction};
use serde_json::Value;

use crate::queue::{QueueError, Store};
use crate::{Status, TaskSpec};

/// Where an enrolled session is on its way to a merged pull request.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ShipState {
    Running,
    SentBack,
    ReviewQueued,
    Reviewing,
    MergeReady,
    Merging,
    Merged,
    Parked,
    Exception,
    Done,
}

impl ShipState {
    pub const ALL: [Self; 10] = [
        Self::Running,
        Self::SentBack,
        Self::ReviewQueued,
        Self::Reviewing,
        Self::MergeReady,
        Self::Merging,
        Self::Merged,
        Self::Parked,
        Self::Exception,
        Self::Done,
    ];

    #[must_use]
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Running => "running",
            Self::SentBack => "sent_back",
            Self::ReviewQueued => "review_queued",
            Self::Reviewing => "reviewing",
            Self::MergeReady => "merge_ready",
            Self::Merging => "merging",
            Self::Merged => "merged",
            Self::Parked => "parked",
            Self::Exception => "exception",
            Self::Done => "done",
        }
    }

    /// The state `s` names, as [`ShipState::as_str`] writes it.
    #[must_use]
    pub fn parse(s: &str) -> Option<Self> {
        Self::ALL.into_iter().find(|v| v.as_str() == s)
    }
}

/// What a ledger event records, and what a switch turns off or to a dry run.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ShipStage {
    Enrolled,
    EvidenceOk,
    SentBack,
    ReviewQueued,
    ReviewStarted,
    Graded,
    Posted,
    MergeReady,
    Merged,
    IssueClosed,
    Owed,
    Parked,
    Exception,
    Refill,
}

impl ShipStage {
    pub const ALL: [Self; 14] = [
        Self::Enrolled,
        Self::EvidenceOk,
        Self::SentBack,
        Self::ReviewQueued,
        Self::ReviewStarted,
        Self::Graded,
        Self::Posted,
        Self::MergeReady,
        Self::Merged,
        Self::IssueClosed,
        Self::Owed,
        Self::Parked,
        Self::Exception,
        Self::Refill,
    ];

    #[must_use]
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Enrolled => "enrolled",
            Self::EvidenceOk => "evidence_ok",
            Self::SentBack => "sent_back",
            Self::ReviewQueued => "review_queued",
            Self::ReviewStarted => "review_started",
            Self::Graded => "graded",
            Self::Posted => "posted",
            Self::MergeReady => "merge_ready",
            Self::Merged => "merged",
            Self::IssueClosed => "issue_closed",
            Self::Owed => "owed",
            Self::Parked => "parked",
            Self::Exception => "exception",
            Self::Refill => "refill",
        }
    }

    /// The stage `s` names, as [`ShipStage::as_str`] writes it.
    #[must_use]
    pub fn parse(s: &str) -> Option<Self> {
        Self::ALL.into_iter().find(|v| v.as_str() == s)
    }
}

/// A stage's switch; a stage with no switch row runs live.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mode {
    Off,
    DryRun,
}

impl Mode {
    pub const ALL: [Self; 2] = [Self::Off, Self::DryRun];

    #[must_use]
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Off => "off",
            Self::DryRun => "dry-run",
        }
    }

    /// The mode `s` names, as [`Mode::as_str`] writes it.
    #[must_use]
    pub fn parse(s: &str) -> Option<Self> {
        Self::ALL.into_iter().find(|v| v.as_str() == s)
    }
}

/// An enrolled session's ledger row.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ShipTask {
    pub task_id: String,
    pub repo: String,
    pub issue: Option<u32>,
    pub state: ShipState,
    pub round: u32,
    pub pr: Option<u32>,
    pub head: Option<String>,
    pub epoch: Option<u64>,
}

/// The event a transition appends. `pr`, `head` and `round`, when set, also become the task's; `epoch` is the
/// writer's lease epoch the decision was made on, kept on the task alone.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ShipEvent {
    pub stage: ShipStage,
    pub pr: Option<u32>,
    pub head: Option<String>,
    pub round: Option<u32>,
    pub grade: Option<u32>,
    pub criteria: Option<Value>,
    pub detail: Option<String>,
    pub dry_run: bool,
    pub epoch: Option<u64>,
}

impl ShipEvent {
    /// An event at `stage` with nothing else set, live.
    #[must_use]
    pub const fn at(stage: ShipStage) -> Self {
        Self {
            stage,
            pr: None,
            head: None,
            round: None,
            grade: None,
            criteria: None,
            detail: None,
            dry_run: false,
            epoch: None,
        }
    }
}

/// A queue-side action a transition runs in its own transaction, on the transition's task.
#[derive(Debug, Clone, Copy)]
pub enum QueueAction<'a> {
    /// A message to the writer's session, through `send_message`.
    Send(&'a str),
    /// The writer's session cancelled, through `cancel_task`.
    Cancel,
    /// A reviewer task queued through `submit_task` under `key` (replacing the spec's own), recorded in
    /// `ship_reviews` against the event's pull request and head.
    SubmitReview {
        spec: &'a TaskSpec,
        key: &'a str,
        priority: i32,
    },
    /// One owed deploy per host, for the task's pull request and head after the transition.
    RecordOwed(&'a [&'a str]),
}

/// What a compare-and-set transition found.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Transition {
    /// The task was in `from` and is now in `to`; its event and actions committed with it.
    Moved,
    /// The task was in this state instead: nothing was written and no action ran.
    Stale(ShipState),
}

/// An enrolled session not done, with what the queue knows of its writer and its latest reviewer.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ShipPending {
    pub task: ShipTask,
    pub writer_status: Status,
    /// The reason of the writer's last park while it is waiting.
    pub park_reason: Option<String>,
    pub lease_epoch: u64,
    pub result_head: Option<String>,
    pub review_task: Option<String>,
    pub review_status: Option<Status>,
    pub review_output: Option<String>,
}

/// A ledger event as stored; `at` as the database prints it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ShipEventRow {
    pub id: i64,
    pub at: String,
    pub task_id: String,
    pub stage: ShipStage,
    pub pr: Option<u32>,
    pub head: Option<String>,
    pub round: Option<u32>,
    pub grade: Option<u32>,
    pub criteria: Option<Value>,
    pub detail: Option<String>,
    pub dry_run: bool,
    pub wait_ms: u64,
}

/// A deploy the shipper owes a host after a merge; `cleared` once it was done.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Owed {
    pub id: i64,
    pub at: String,
    pub task_id: String,
    pub pr: Option<u32>,
    pub head: Option<String>,
    pub host: String,
    pub cleared: bool,
}

const TASK_COLS: &str = "task_id, repo, issue, state, round, pr, head, epoch";

fn to_i32(field: &'static str, v: Option<u32>) -> Result<Option<i32>, QueueError> {
    v.map(i32::try_from)
        .transpose()
        .map_err(|_| QueueError::Range(field))
}

fn to_u32(field: &'static str, v: Option<i32>) -> Result<Option<u32>, QueueError> {
    v.map(u32::try_from)
        .transpose()
        .map_err(|_| QueueError::Client(format!("{field} is negative")))
}

fn to_u64(field: &'static str, v: i64) -> Result<u64, QueueError> {
    u64::try_from(v).map_err(|_| QueueError::Client(format!("{field} is negative")))
}

fn status(s: &str) -> Result<Status, QueueError> {
    Ok(serde_json::from_value(Value::String(s.to_owned()))?)
}

fn named<T>(what: &str, s: &str, parse: impl Fn(&str) -> Option<T>) -> Result<T, QueueError> {
    parse(s).ok_or_else(|| QueueError::Client(format!("unknown {what} {s:?}")))
}

fn task_of(r: &Row) -> Result<ShipTask, QueueError> {
    Ok(ShipTask {
        task_id: r.try_get("task_id")?,
        repo: r.try_get("repo")?,
        issue: to_u32("issue", r.try_get("issue")?)?,
        state: named("ship state", r.try_get("state")?, ShipState::parse)?,
        round: to_u32("round", Some(r.try_get("round")?))?.unwrap_or_default(),
        pr: to_u32("pr", r.try_get("pr")?)?,
        head: r.try_get("head")?,
        epoch: r
            .try_get::<_, Option<i64>>("epoch")?
            .map(|e| to_u64("epoch", e))
            .transpose()?,
    })
}

fn run(
    tx: &mut Transaction<'_>,
    task: &str,
    ev: &ShipEvent,
    action: QueueAction<'_>,
) -> Result<(), QueueError> {
    match action {
        QueueAction::Send(body) => {
            tx.query_one(
                "SELECT o_attempt FROM send_message($1, $2)",
                &[&task, &body],
            )?;
        }
        QueueAction::Cancel => {
            tx.query_one("SELECT o_attempt FROM cancel_task($1)", &[&task])?;
        }
        QueueAction::SubmitReview {
            spec,
            key,
            priority,
        } => {
            let mut v = serde_json::to_value(spec)?;
            if let Value::Object(m) = &mut v {
                m.remove("id");
                m.insert("idempotency_key".to_owned(), Value::String(key.to_owned()));
            }
            let review: String = tx
                .query_one("SELECT o_task FROM submit_task($1, $2)", &[&v, &priority])?
                .try_get(0)?;
            tx.execute(
                "INSERT INTO ship_reviews (review_task_id, writer_task_id, pr, head) \
                 VALUES ($1, $2, $3, $4) ON CONFLICT (review_task_id) DO NOTHING",
                &[&review, &task, &to_i32("pr", ev.pr)?, &ev.head],
            )?;
        }
        QueueAction::RecordOwed(hosts) => {
            for host in hosts {
                tx.execute(
                    "INSERT INTO ship_owed (task_id, pr, head, host) \
                     SELECT task_id, pr, head, $2 FROM ship_tasks WHERE task_id = $1",
                    &[&task, host],
                )?;
            }
        }
    }
    Ok(())
}

impl Store {
    /// Enrols `task`, a queued task, for shipping in state `running`; enrolling it again returns the row it has.
    ///
    /// # Errors
    /// What the database reports: a task the queue does not hold, an issue of 0.
    pub fn ship_enrol(
        &mut self,
        task: &str,
        repo: &str,
        issue: Option<u32>,
    ) -> Result<ShipTask, QueueError> {
        let issue = to_i32("issue", issue)?;
        self.tx(|tx| {
            tx.execute(
                "INSERT INTO ship_tasks (task_id, repo, issue, state) VALUES ($1, $2, $3, 'running') \
                 ON CONFLICT (task_id) DO NOTHING",
                &[&task, &repo, &issue],
            )?;
            task_of(&tx.query_one(
                &format!("SELECT {TASK_COLS} FROM ship_tasks WHERE task_id = $1"),
                &[&task],
            )?)
        })
    }

    /// Moves `task` from `from` to `to` if it is in `from`, runs `actions` in order and appends `ev` (its `wait_ms` the
    /// time since the task's previous event, or its enrolment), all in one transaction.
    ///
    /// # Errors
    /// [`QueueError::NotFound`] for a task not enrolled; what the database reports for the event (a head that is not
    /// 40 hex digits, a grade over 10, a detail over 4096 bytes) or an action, after which nothing was written.
    pub fn ship_transition(
        &mut self,
        task: &str,
        from: ShipState,
        to: ShipState,
        ev: &ShipEvent,
        actions: &[QueueAction<'_>],
    ) -> Result<Transition, QueueError> {
        let pr = to_i32("pr", ev.pr)?;
        let round = to_i32("round", ev.round)?;
        let grade = to_i32("grade", ev.grade)?;
        let epoch = ev
            .epoch
            .map(i64::try_from)
            .transpose()
            .map_err(|_| QueueError::Range("epoch"))?;
        self.tx(|tx| {
            let moved = tx.execute(
                "UPDATE ship_tasks SET state = $3, pr = coalesce($4, pr), head = coalesce($5, head), \
                 round = coalesce($6, round), epoch = coalesce($7, epoch), updated_at = now() \
                 WHERE task_id = $1 AND state = $2",
                &[
                    &task,
                    &from.as_str(),
                    &to.as_str(),
                    &pr,
                    &ev.head,
                    &round,
                    &epoch,
                ],
            )?;
            if moved == 0 {
                let row = tx
                    .query_opt("SELECT state FROM ship_tasks WHERE task_id = $1", &[&task])?
                    .ok_or_else(|| QueueError::NotFound(task.to_owned()))?;
                return Ok(Transition::Stale(named(
                    "ship state",
                    row.try_get(0)?,
                    ShipState::parse,
                )?));
            }
            for action in actions {
                run(tx, task, ev, *action)?;
            }
            tx.execute(
                "INSERT INTO ship_events (task_id, stage, pr, head, round, grade, criteria, detail, dry_run, wait_ms) \
                 SELECT $1, $2, $3, $4, $5, $6, $7, $8, $9, \
                   greatest(0, floor(extract(epoch FROM now() - coalesce( \
                     (SELECT max(at) FROM ship_events WHERE task_id = $1), \
                     (SELECT enrolled_at FROM ship_tasks WHERE task_id = $1))) * 1000))::bigint",
                &[
                    &task,
                    &ev.stage.as_str(),
                    &pr,
                    &ev.head,
                    &round,
                    &grade,
                    &ev.criteria,
                    &ev.detail,
                    &ev.dry_run,
                ],
            )?;
            Ok(Transition::Moved)
        })
    }

    /// Every enrolled task not done, oldest first, with its writer's attempt and its latest reviewer's.
    ///
    /// # Errors
    /// What the database reports.
    pub fn ship_pending(&mut self) -> Result<Vec<ShipPending>, QueueError> {
        self.tx(|tx| {
            tx.query(
                "SELECT s.task_id, s.repo, s.issue, s.state, s.round, s.pr, s.head, s.epoch, \
                   a.status AS writer_status, a.lease_epoch, r.head AS result_head, \
                   CASE WHEN a.status = 'waiting' THEN (SELECT e.reason FROM events e \
                     WHERE e.attempt_id = a.id AND e.to_status = 'waiting' ORDER BY e.id DESC LIMIT 1) END \
                     AS park_reason, \
                   v.review_task_id, ra.status AS review_status, rr.output AS review_output \
                 FROM ship_tasks s \
                 JOIN attempts a ON a.task_id = s.task_id \
                 LEFT JOIN results r ON r.attempt_id = a.id \
                 LEFT JOIN LATERAL (SELECT review_task_id FROM ship_reviews w WHERE w.writer_task_id = s.task_id \
                   ORDER BY w.submitted_at DESC, w.review_task_id DESC LIMIT 1) v ON true \
                 LEFT JOIN attempts ra ON ra.task_id = v.review_task_id \
                 LEFT JOIN results rr ON rr.attempt_id = ra.id \
                 WHERE s.state <> 'done' ORDER BY s.enrolled_at, s.task_id",
                &[],
            )?
            .iter()
            .map(|r| {
                Ok(ShipPending {
                    task: task_of(r)?,
                    writer_status: status(r.try_get("writer_status")?)?,
                    park_reason: r.try_get("park_reason")?,
                    lease_epoch: to_u64("lease_epoch", r.try_get("lease_epoch")?)?,
                    result_head: r.try_get("result_head")?,
                    review_task: r.try_get("review_task_id")?,
                    review_status: r
                        .try_get::<_, Option<&str>>("review_status")?
                        .map(status)
                        .transpose()?,
                    review_output: r.try_get("review_output")?,
                })
            })
            .collect()
        })
    }

    /// The switch on `stage`, None while it runs live.
    ///
    /// # Errors
    /// What the database reports.
    pub fn ship_switch(&mut self, stage: ShipStage) -> Result<Option<Mode>, QueueError> {
        self.tx(|tx| {
            tx.query_opt(
                "SELECT mode FROM ship_switches WHERE stage = $1",
                &[&stage.as_str()],
            )?
            .map(|r| named("switch mode", r.try_get(0)?, Mode::parse))
            .transpose()
        })
    }

    /// The newest `limit` ledger events, of `task` alone when given, newest first.
    ///
    /// # Errors
    /// What the database reports.
    pub fn ship_events(
        &mut self,
        task: Option<&str>,
        limit: u32,
    ) -> Result<Vec<ShipEventRow>, QueueError> {
        let limit = i64::from(limit);
        self.tx(|tx| {
            tx.query(
                "SELECT id, at::text AS at, task_id, stage, pr, head, round, grade, criteria, detail, dry_run, \
                   wait_ms FROM ship_events WHERE $1::text IS NULL OR task_id = $1 ORDER BY id DESC LIMIT $2",
                &[&task, &limit],
            )?
            .iter()
            .map(|r| {
                Ok(ShipEventRow {
                    id: r.try_get("id")?,
                    at: r.try_get("at")?,
                    task_id: r.try_get("task_id")?,
                    stage: named("ship stage", r.try_get("stage")?, ShipStage::parse)?,
                    pr: to_u32("pr", r.try_get("pr")?)?,
                    head: r.try_get("head")?,
                    round: to_u32("round", r.try_get("round")?)?,
                    grade: to_u32("grade", r.try_get("grade")?)?,
                    criteria: r.try_get("criteria")?,
                    detail: r.try_get("detail")?,
                    dry_run: r.try_get("dry_run")?,
                    wait_ms: to_u64("wait_ms", r.try_get("wait_ms")?)?,
                })
            })
            .collect()
        })
    }

    /// The owed deploys, oldest first: every one, or those not cleared yet.
    ///
    /// # Errors
    /// What the database reports.
    pub fn ship_owed(&mut self, open_only: bool) -> Result<Vec<Owed>, QueueError> {
        self.tx(|tx| {
            tx.query(
                "SELECT id, at::text AS at, task_id, pr, head, host, cleared_at IS NOT NULL AS cleared \
                 FROM ship_owed WHERE NOT $1 OR cleared_at IS NULL ORDER BY id",
                &[&open_only],
            )?
            .iter()
            .map(|r| {
                Ok(Owed {
                    id: r.try_get("id")?,
                    at: r.try_get("at")?,
                    task_id: r.try_get("task_id")?,
                    pr: to_u32("pr", r.try_get("pr")?)?,
                    head: r.try_get("head")?,
                    host: r.try_get("host")?,
                    cleared: r.try_get("cleared")?,
                })
            })
            .collect()
        })
    }

    /// Clears the owed deploy `id`; false when there is none or it was cleared already.
    ///
    /// # Errors
    /// What the database reports.
    pub fn ship_clear_owed(&mut self, id: i64) -> Result<bool, QueueError> {
        self.tx(|tx| {
            Ok(tx.execute(
                "UPDATE ship_owed SET cleared_at = now() WHERE id = $1 AND cleared_at IS NULL",
                &[&id],
            )? == 1)
        })
    }
}
