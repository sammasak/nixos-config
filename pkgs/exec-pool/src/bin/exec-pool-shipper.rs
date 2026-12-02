//! The pool shipper: wakes on the queue's `exec_pool_ship` NOTIFY or every `sweepSecs`, builds a snapshot of each
//! enrolled session, asks `ship::decide` for its one action and executes it in its stage's mode, recording each in the
//! ledger; docs/records/execution-pool-contract.md, Shipping.

use std::collections::{BTreeMap, BTreeSet};
use std::process::ExitCode;
use std::thread;
use std::time::{Duration, Instant};

use exec_pool::queue::{QueueError, Store};
use exec_pool::ship::decide::{
    Action, CONFLICT_TEXT, Pr as PrFacts, Reason, Review, ReviewStatus, Rules, Snapshot, Writer,
    decide,
};
use exec_pool::ship::evidence::{self, Ctx, Evidence, Missing};
use exec_pool::ship::github::{
    Failure, Gh, GhCli, GitHub, Pr, PrFiles, Read, Request, Transport, Write, marker,
    merge_reconciled, token_from_hosts_yml,
};
use exec_pool::ship::grade::{self, ReviewRequest, Verdict};
use exec_pool::ship::ledger::{
    Mode, QueueAction, ShipEvent, ShipPending, ShipStage, ShipState, Transition,
};
use exec_pool::ship::refill::{self, Live, Refill, Start};
use exec_pool::{Agent, ParkReason, Status, TaskSpec};
use postgres::fallible_iterator::FallibleIterator as _;
use postgres::{Client, NoTls};
use serde::Deserialize;
use serde_json::{Value, json};

pub const RUNNING_LABEL: &str = "agent:pool-running";
pub const PARKED_LABEL: &str = "agent:pool-parked";
pub const DONE_LABEL: &str = "agent:pool-done";
const LOG_BYTES: usize = 200;
const DETAIL_BYTES: usize = 4096;
const READ_PAGES: u32 = 20;
const EXIT_UNAVAILABLE: u8 = 75;
const EXIT_CONFIG: u8 = 78;
const BACKOFF: Duration = Duration::from_secs(5);
const POLL: Duration = Duration::from_millis(200);

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum StageMode {
    Off,
    DryRun,
    On,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Stages {
    pub evidence: StageMode,
    pub send_back: StageMode,
    pub review: StageMode,
    pub post: StageMode,
    pub merge: StageMode,
    pub close: StageMode,
    pub refill: StageMode,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct Config {
    pub repos: Vec<String>,
    pub hosts: Vec<String>,
    pub stages: Stages,
    pub review_model: String,
    pub max_rounds: u32,
    pub max_changed_lines: Option<u32>,
    #[serde(default = "sweep_default")]
    pub sweep_secs: u64,
    #[serde(default)]
    pub refill: RefillConfig,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct RefillConfig {
    pub label: String,
    pub epics: Vec<u64>,
    pub sessions_per_host: BTreeMap<String, u32>,
    pub base_priority: i32,
}

impl Default for RefillConfig {
    fn default() -> Self {
        Self {
            label: "agent:pool-ready".to_owned(),
            epics: Vec::new(),
            sessions_per_host: BTreeMap::new(),
            base_priority: 10,
        }
    }
}

const fn sweep_default() -> u64 {
    60
}

impl Config {
    /// The config `text` holds, checked.
    ///
    /// # Errors
    /// Why it is not one: JSON that does not parse, an unknown key, an empty repo list, a repo not `owner/name`, a
    /// model that is empty or starts with `-`, rounds outside 1 to 10, a sweep of 0 seconds.
    pub fn parse(text: &str) -> Result<Self, String> {
        let c: Self = serde_json::from_str(text).map_err(|e| e.to_string())?;
        let repo_ok = |r: &String| {
            r.split_once('/').is_some_and(|(o, n)| {
                !o.is_empty()
                    && !n.is_empty()
                    && !n.contains('/')
                    && !r.contains(char::is_whitespace)
            })
        };
        if c.repos.is_empty() || !c.repos.iter().all(repo_ok) {
            return Err("repos: one or more owner/name".to_owned());
        }
        if c.review_model.is_empty() || c.review_model.starts_with('-') {
            return Err("reviewModel: non-empty, not starting with -".to_owned());
        }
        if !(1..=10).contains(&c.max_rounds) {
            return Err("maxRounds: 1 to 10".to_owned());
        }
        if c.sweep_secs == 0 {
            return Err("sweepSecs: at least 1".to_owned());
        }
        if c.refill.label.is_empty()
            || !(0..=refill::PRIORITY_MAX).contains(&c.refill.base_priority)
        {
            return Err(format!(
                "refill: a label, and basePriority from 0 to {}",
                refill::PRIORITY_MAX
            ));
        }
        Ok(c)
    }
}

/// A stage of the shipper's config, and the ledger stage its switch row names.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Stage {
    Evidence,
    SendBack,
    Review,
    Post,
    Merge,
    Close,
    Refill,
}

impl Stage {
    const fn ledger(self) -> ShipStage {
        match self {
            Self::Evidence => ShipStage::EvidenceOk,
            Self::SendBack => ShipStage::SentBack,
            Self::Review => ShipStage::ReviewQueued,
            Self::Post => ShipStage::Posted,
            Self::Merge => ShipStage::Merged,
            Self::Close => ShipStage::IssueClosed,
            Self::Refill => ShipStage::Refill,
        }
    }

    const fn configured(self, s: &Stages) -> StageMode {
        match self {
            Self::Evidence => s.evidence,
            Self::SendBack => s.send_back,
            Self::Review => s.review,
            Self::Post => s.post,
            Self::Merge => s.merge,
            Self::Close => s.close,
            Self::Refill => s.refill,
        }
    }

    const fn writes_github(self) -> bool {
        matches!(self, Self::Post | Self::Merge | Self::Close)
    }
}

/// The mode a stage runs in: its config, a switch row overriding it, and without a token a GitHub stage at most dry.
#[must_use]
pub const fn effective(
    configured: StageMode,
    switch: Option<Mode>,
    github: bool,
    token: bool,
) -> StageMode {
    let m = match switch {
        Some(Mode::Off) => StageMode::Off,
        Some(Mode::DryRun) => StageMode::DryRun,
        None => configured,
    };
    if github && !token && matches!(m, StageMode::On) {
        StageMode::DryRun
    } else {
        m
    }
}

/// What the shipper reads from GitHub beside [`GitHub`]: a dry-run review's stand-in verdict, and refill's issues.
pub trait GitHubReads {
    /// Every comment body on `n`, oldest first.
    ///
    /// # Errors
    /// [`Failure`] when GitHub refused or did not answer.
    fn comment_bodies(&self, repo: &str, n: u64) -> Read<Vec<String>>;
    /// The open issues of `repo` carrying `label`, bodies included; a pull request among them is marked one.
    ///
    /// # Errors
    /// [`Failure`] when GitHub refused or did not answer.
    fn labelled_issues(&self, repo: &str, label: &str) -> Read<Vec<refill::Issue>>;
}

/// [`GitHubReads`] through `gh api`, on the configured repositories only.
pub struct GhReads<T: Transport> {
    pub transport: T,
    pub repos: Vec<String>,
}

impl<T: Transport> GhReads<T> {
    fn pages(&self, repo: &str, path: &str) -> Read<Vec<Value>> {
        if !self.repos.iter().any(|r| r == repo) {
            return Err(Failure::Refused {
                status: 0,
                message: format!("{repo} is not a configured repository"),
            });
        }
        let mut out = Vec::new();
        for page in 1..=READ_PAGES {
            let req = Request {
                method: "GET",
                path: format!("{path}per_page=100&page={page}"),
                body: None,
            };
            let resp = self.transport.call(&req).map_err(Failure::Unknown)?;
            if !(200..300).contains(&resp.status) {
                return Err(Failure::Refused {
                    status: resp.status,
                    message: cut(&resp.body, LOG_BYTES),
                });
            }
            let Ok(Value::Array(items)) = serde_json::from_str::<Value>(&resp.body) else {
                return Err(Failure::Unknown("a listing does not parse".to_owned()));
            };
            let last = items.len() < 100;
            out.extend(items);
            if last {
                break;
            }
        }
        Ok(out)
    }
}

fn query_escape(s: &str) -> String {
    s.bytes()
        .map(|b| {
            if b.is_ascii_alphanumeric() || b"-_.~".contains(&b) {
                char::from(b).to_string()
            } else {
                format!("%{b:02X}")
            }
        })
        .collect()
}

impl<T: Transport> GitHubReads for GhReads<T> {
    fn comment_bodies(&self, repo: &str, n: u64) -> Read<Vec<String>> {
        Ok(self
            .pages(repo, &format!("repos/{repo}/issues/{n}/comments?"))?
            .iter()
            .filter_map(|c| c.get("body").and_then(Value::as_str).map(str::to_owned))
            .collect())
    }

    fn labelled_issues(&self, repo: &str, label: &str) -> Read<Vec<refill::Issue>> {
        let text = |v: &Value, k: &str| {
            v.get(k)
                .and_then(Value::as_str)
                .unwrap_or_default()
                .to_owned()
        };
        Ok(self
            .pages(
                repo,
                &format!(
                    "repos/{repo}/issues?state=open&labels={}&",
                    query_escape(label)
                ),
            )?
            .iter()
            .filter_map(|v| {
                Some(refill::Issue {
                    repo: repo.to_owned(),
                    number: v.get("number")?.as_u64()?,
                    title: text(v, "title"),
                    body: text(v, "body"),
                    labels: v
                        .get("labels")
                        .and_then(Value::as_array)
                        .map(|ls| ls.iter().map(|l| text(l, "name")).collect())
                        .unwrap_or_default(),
                    pull_request: v.get("pull_request").is_some(),
                })
            })
            .collect())
    }
}

fn cut(text: &str, max: usize) -> String {
    let mut end = text.len().min(max);
    while !text.is_char_boundary(end) {
        end = end.saturating_sub(1);
    }
    text.get(..end).unwrap_or_default().to_owned()
}

fn log(task: &str, what: &str, dry_run: bool, detail: &str) {
    println!(
        "{}",
        json!({ "task": task, "action": what, "dry_run": dry_run, "detail": cut(detail, LOG_BYTES) })
    );
}

struct ReviewSeen {
    head: String,
    status: ReviewStatus,
    output: String,
    failures: u32,
    shadow: bool,
}

struct Facts {
    pr: Option<Pr>,
    evidence: Option<Result<Evidence, Vec<Missing>>>,
    review: Option<ReviewSeen>,
    unread: bool,
    memory_killed: bool,
    result_text: String,
    conflict_sends: u32,
    mergeable_asks: u32,
    posted: bool,
    files: Option<PrFiles>,
}

pub struct Shipper<'a, G: GitHub, C: GitHubReads> {
    pub conninfo: String,
    pub store: Store,
    pub db: Client,
    pub gh: &'a G,
    pub comments: &'a C,
    pub cfg: Config,
    pub token: bool,
    warned: bool,
    shadow: bool,
    refused: BTreeSet<String>,
}

fn count(
    db: &mut Client,
    sql: &str,
    params: &[&(dyn postgres::types::ToSql + Sync)],
) -> Result<u32, QueueError> {
    let n: i64 = db.query_one(sql, params)?.try_get(0)?;
    Ok(u32::try_from(n).unwrap_or(u32::MAX))
}

fn status_of(s: &str) -> Result<Status, QueueError> {
    Ok(serde_json::from_value(Value::String(s.to_owned()))?)
}

impl<'a, G: GitHub, C: GitHubReads> Shipper<'a, G, C> {
    /// A shipper on `conninfo`: the store and a second connection for reads and LISTEN.
    ///
    /// # Errors
    /// The database being unreachable.
    pub fn connect(
        conninfo: &str,
        gh: &'a G,
        comments: &'a C,
        cfg: Config,
        token: bool,
    ) -> Result<Self, QueueError> {
        Ok(Self {
            conninfo: conninfo.to_owned(),
            store: Store::open(conninfo)?,
            db: Client::connect(conninfo, NoTls)?,
            gh,
            comments,
            cfg,
            token,
            warned: false,
            shadow: false,
            refused: BTreeSet::new(),
        })
    }

    fn mode(&mut self, stage: Stage) -> Result<StageMode, QueueError> {
        let switch = self.store.ship_switch(stage.ledger())?;
        let mode = effective(
            stage.configured(&self.cfg.stages),
            switch,
            stage.writes_github(),
            self.token,
        );
        Ok(if self.shadow && mode == StageMode::On {
            StageMode::DryRun
        } else {
            mode
        })
    }

    /// Sweeps until `stop`: at once, then on each NOTIFY and every `sweepSecs`; a failed sweep backs off and reconnects.
    pub fn serve(&mut self, stop: &dyn Fn() -> bool) {
        let mut listening = self.listen();
        let mut last: Option<Instant> = None;
        let every = Duration::from_secs(self.cfg.sweep_secs);
        while !stop() {
            let woke = listening && self.woken();
            if woke || last.is_none_or(|t| t.elapsed() >= every) {
                match self.sweep() {
                    Ok(()) => last = Some(Instant::now()),
                    Err(e) => {
                        log("-", "sweep_error", false, &e.to_string());
                        thread::sleep(BACKOFF);
                        listening = self.reconnect();
                    }
                }
            }
            if !listening {
                thread::sleep(POLL);
            }
        }
    }

    fn listen(&mut self) -> bool {
        self.db
            .batch_execute("LISTEN exec_pool_ship")
            .map_err(|e| log("-", "listen_error", false, &e.to_string()))
            .is_ok()
    }

    fn woken(&mut self) -> bool {
        if self.db.is_closed() {
            return true;
        }
        let mut n = self.db.notifications();
        let first = n.timeout_iter(POLL).next();
        let mut woke = !matches!(first, Ok(None));
        while let Ok(Some(_)) = n.iter().next() {
            woke = true;
        }
        woke
    }

    fn reconnect(&mut self) -> bool {
        match (
            Store::open(&self.conninfo),
            Client::connect(&self.conninfo, NoTls),
        ) {
            (Ok(store), Ok(db)) => {
                self.store = store;
                self.db = db;
                self.listen()
            }
            _ => false,
        }
    }

    /// One decision and one action for every enrolled session not done; a task's own error is logged, not fatal.
    ///
    /// # Errors
    /// What the database reports listing the sessions.
    pub fn sweep(&mut self) -> Result<(), QueueError> {
        if self.db.is_closed() {
            return Err(QueueError::Client("the read connection closed".to_owned()));
        }
        for p in self.store.ship_pending()? {
            if let Err(e) = self.handle(&p) {
                log(&p.task.task_id, "error", false, &e.to_string());
            }
        }
        if let Err(e) = self.refill() {
            log("-", "refill_error", false, &e.to_string());
        }
        Ok(())
    }

    fn live(&mut self) -> Result<Live, QueueError> {
        let column = |rows: Vec<postgres::Row>| -> Result<BTreeSet<String>, QueueError> {
            rows.iter().map(|r| Ok(r.try_get(0)?)).collect()
        };
        Ok(Live {
            seen_hosts: column(self.db.query(
                "SELECT host FROM slots WHERE seen_at > now() - interval '5 minutes' \
                 UNION SELECT host FROM attempts WHERE host IS NOT NULL \
                 AND status IN ('leased', 'running', 'checkpointing')",
                &[],
            )?)?,
            running: count(
                &mut self.db,
                "SELECT count(DISTINCT s.task_id) FROM ship_tasks s JOIN attempts a ON a.task_id = s.task_id \
                 WHERE a.status IN ('queued', 'leased', 'running', 'checkpointing')",
                &[],
            )?,
            enrolled_keys: column(self.db.query(
                "SELECT t.idempotency_key FROM ship_tasks s JOIN tasks t ON t.id = s.task_id",
                &[],
            )?)?,
        })
    }

    fn refill(&mut self) -> Result<(), QueueError> {
        self.shadow = false;
        let mode = self.mode(Stage::Refill)?;
        let c = &self.cfg.refill;
        if mode == StageMode::Off || c.epics.is_empty() {
            return Ok(());
        }
        let cfg = Refill {
            label: c.label.clone(),
            repos: self.cfg.repos.clone(),
            epics: c.epics.clone(),
            sessions_per_host: c.sessions_per_host.clone(),
            base_priority: c.base_priority,
        };
        let live = self.live()?;
        let mut issues = Vec::new();
        for repo in &cfg.repos {
            match self.comments.labelled_issues(repo, &cfg.label) {
                Ok(mut found) => issues.append(&mut found),
                Err(e) => log("-", "refill_read_failed", false, &format!("{repo}: {e:?}")),
            }
        }
        for start in refill::plan(&issues, &live, &cfg) {
            match start {
                Start::TooLong { repo, issue, bytes } => {
                    if self.refused.insert(format!("{repo}#{issue}")) {
                        log(
                            "-",
                            "refill_refused",
                            false,
                            &format!(
                                "{repo}#{issue}: body of {bytes} bytes, over {}",
                                refill::BODY_MAX
                            ),
                        );
                    }
                }
                Start::Session(s) if mode == StageMode::DryRun => log(
                    "-",
                    "refill",
                    true,
                    &format!(
                        "would start {} #{} (epic #{}, priority {})",
                        s.repo, s.issue, s.epic, s.priority
                    ),
                ),
                Start::Session(s) => {
                    if let Err(e) = self.start(&s, &cfg.label) {
                        log("-", "refill_start_failed", false, &format!("{} #{}: {e}", s.repo, s.issue));
                    }
                }
            }
        }
        Ok(())
    }

    fn start(&mut self, s: &refill::Session, ready: &str) -> Result<(), QueueError> {
        let spec: TaskSpec = serde_json::from_value(json!({
            "schema_version": 1, "id": "refill", "idempotency_key": s.key,
            "source": { "repo": format!("https://github.com/{}.git", s.repo), "rev": "main" },
            "command": { "agent": "claude", "argv": [s.prompt], "workdir": "." },
            "capabilities": [], "resource_class": "small", "credential_class": "slot",
            "retry": { "max_attempts": 1 }
        }))?;
        let id = match self.store.start_session(&spec, s.priority) {
            Ok((id, _)) => id,
            Err(QueueError::Db { code, .. }) if code == "23505" => self
                .db
                .query_one("SELECT id FROM tasks WHERE idempotency_key = $1", &[&s.key])?
                .try_get(0)?,
            Err(e) => return Err(e),
        };
        let status: String = self
            .db
            .query_one("SELECT status FROM attempts WHERE task_id = $1", &[&id])?
            .try_get(0)?;
        if matches!(status.as_str(), "succeeded" | "failed" | "cancelled" | "needs_review") {
            log(&id, "refill_settled", false, &format!("{} #{} is {status}: not enrolled", s.repo, s.issue));
            return Ok(());
        }
        let task = self.store.ship_enrol(&id, &s.repo, u32::try_from(s.issue).ok())?;
        let detail = format!("issue #{} epic #{} priority {}", s.issue, s.epic, s.priority);
        let mut ev = ShipEvent::at(ShipStage::Refill);
        ev.detail = Some(detail.clone());
        self.store.ship_transition(&id, task.state, task.state, &ev, &[])?;
        log(&id, "refill", false, &detail);
        match self
            .gh
            .set_issue(&s.repo, s.issue, &[RUNNING_LABEL], &[ready], false)
        {
            Write::Done => {}
            Write::Unknown(why) => {
                let labels = self.gh.issue(&s.repo, s.issue).map(|i| i.labels);
                log(
                    &id,
                    "refill_label_unknown",
                    false,
                    &format!("{why}; labels now {labels:?}"),
                );
            }
            w @ Write::Refused { .. } => log(&id, "refill_label_failed", false, &format!("{w:?}")),
        }
        Ok(())
    }

    /// Executes `action` for the enrolled task `task` as if `decide` had returned it, on facts read now.
    ///
    /// # Errors
    /// What the database reports.
    #[allow(
        dead_code,
        reason = "the rule table never returns MergeReady; tests/shipper.rs drives that arm through here"
    )]
    pub fn act(&mut self, task: &str, action: Action) -> Result<(), QueueError> {
        let Some(p) = self
            .store
            .ship_pending()?
            .into_iter()
            .find(|p| p.task.task_id == task)
        else {
            return Ok(());
        };
        let Some(facts) = self.facts(&p)? else {
            return Ok(());
        };
        self.execute(&p, &facts, action)
    }

    fn handle(&mut self, p: &ShipPending) -> Result<(), QueueError> {
        if matches!(
            p.task.state,
            ShipState::Exception | ShipState::Parked | ShipState::Done
        ) {
            return Ok(());
        }
        self.shadow = false;
        if !self.token && !self.warned {
            self.warned = true;
            let mut ev = ShipEvent::at(ShipStage::Exception);
            ev.detail = Some("no GitHub token: post, merge and close run dry".to_owned());
            self.record(p, p.task.state, &ev, &[])?;
        }
        let Some(facts) = self.facts(p)? else {
            return Ok(());
        };
        let snap = snapshot(p, &facts);
        let rules = Rules {
            max_rounds: self.cfg.max_rounds,
            ..Rules::default()
        };
        let action = decide(&snap, &rules);
        self.shadow = facts.review.as_ref().is_some_and(|r| r.shadow)
            && matches!(
                action,
                Action::SendFindings { .. }
                    | Action::Park { .. }
                    | Action::Merge { .. }
                    | Action::AskMergeableLater
            );
        if let Some(review) = &facts.review
            && let Some(pr) = &facts.pr
            && !facts.posted
            && !review.shadow
            && review.head == pr.head_sha
            && matches!(
                review.status,
                ReviewStatus::Done(Verdict::Pass { .. } | Verdict::Fail { .. })
            )
            && action != Action::Nothing
        {
            match self.mode(Stage::Post)? {
                StageMode::On => return self.post_review(p, pr, &review.output),
                StageMode::DryRun => {
                    let mut ev = event(ShipStage::Posted, pr);
                    ev.dry_run = true;
                    ev.detail = Some("would post the review".to_owned());
                    self.record(p, p.task.state, &ev, &[])?;
                }
                StageMode::Off => {}
            }
        }
        if facts.unread
            && matches!(
                action,
                Action::SendBack(_) | Action::SendConflict | Action::SendFindings { .. }
            )
        {
            return Ok(());
        }
        self.execute(p, &facts, action)
    }

    fn facts(&mut self, p: &ShipPending) -> Result<Option<Facts>, QueueError> {
        let t = &p.task;
        let read = match t.pr {
            Some(n) => self.gh.pr(&t.repo, u64::from(n)).map(Some),
            None => self
                .gh
                .pr_for_branch(&t.repo, &format!("pool/{}", t.task_id)),
        };
        let pr = match read {
            Ok(pr) => pr,
            Err(e) => {
                log(&t.task_id, "read_pr_failed", false, &format!("{e:?}"));
                return Ok(None);
            }
        };
        let head = pr.as_ref().map_or("", |pr| pr.head_sha.as_str()).to_owned();
        let files = pr.as_ref().and_then(|pr| {
            self.gh
                .pr_files(&t.repo, pr.number)
                .map_err(|e| log(&t.task_id, "read_files_failed", false, &format!("{e:?}")))
                .ok()
        });
        let (evidence, review) = match &pr {
            Some(pr) => (self.evidence(p, pr, files.as_ref())?, self.review(p, pr)?),
            None => (None, None),
        };
        let id = t.task_id.as_str();
        let per_head = |db: &mut Client, detail: &str| {
            count(
                db,
                "SELECT count(*) FROM ship_events WHERE task_id = $1 AND head = $2 AND detail = $3 AND NOT dry_run",
                &[&id, &head, &detail],
            )
        };
        let db = &mut self.db;
        Ok(Some(Facts {
            unread: count(
                db,
                "SELECT count(*) FROM inbox WHERE task_id = $1 AND kind = 'message' AND consumed_epoch IS NULL",
                &[&id],
            )? > 0,
            memory_killed: count(
                db,
                "SELECT count(*) FROM events WHERE task_id = $1 AND reason = 'turn_memory_kill' AND at > coalesce( \
                 (SELECT max(at) FROM ship_events WHERE task_id = $1 AND head IS NOT NULL AND head <> $2), \
                 (SELECT enrolled_at FROM ship_tasks WHERE task_id = $1))",
                &[&id, &head],
            )? > 0,
            result_text: db
                .query_opt(
                    "SELECT r.output FROM results r JOIN attempts a ON a.id = r.attempt_id WHERE a.task_id = $1",
                    &[&id],
                )?
                .map(|r| r.try_get(0))
                .transpose()?
                .unwrap_or_default(),
            conflict_sends: per_head(db, "conflict")?,
            mergeable_asks: per_head(db, "mergeable_unknown")?,
            posted: count(
                db,
                "SELECT count(*) FROM ship_events WHERE task_id = $1 AND head = $2 AND stage = 'posted' \
                 AND NOT dry_run",
                &[&id, &head],
            )? > 0,
            pr,
            evidence,
            review,
            files,
        }))
    }

    fn evidence(
        &mut self,
        p: &ShipPending,
        pr: &Pr,
        files: Option<&PrFiles>,
    ) -> Result<Option<Result<Evidence, Vec<Missing>>>, QueueError> {
        if self.mode(Stage::Evidence)? == StageMode::Off {
            return Ok(Some(Ok(Evidence {
                movers: Vec::new(),
                checks: Vec::new(),
            })));
        }
        let Some(files) = files else {
            return Ok(None);
        };
        let hosts: Vec<&str> = self.cfg.hosts.iter().map(String::as_str).collect();
        let lines =
            u32::try_from(files.additions.saturating_add(files.deletions)).unwrap_or(u32::MAX);
        Ok(Some(evidence::check(
            &pr.body,
            &Ctx {
                head: &pr.head_sha,
                changed_paths: &files.files,
                changed_lines: lines,
                max_lines: self.cfg.max_changed_lines,
                hosts: &hosts,
                parity_required: true,
                issue: p.task.issue,
            },
        )))
    }

    fn review(&mut self, p: &ShipPending, pr: &Pr) -> Result<Option<ReviewSeen>, QueueError> {
        if self.mode(Stage::Review)? == StageMode::DryRun {
            return Ok(self.shadow_review(p, pr));
        }
        let rows = self.db.query(
            "SELECT w.head, a.status, r.output FROM ship_reviews w JOIN attempts a ON a.task_id = w.review_task_id \
             LEFT JOIN results r ON r.attempt_id = a.id WHERE w.writer_task_id = $1 \
             ORDER BY w.submitted_at DESC, w.review_task_id DESC",
            &[&p.task.task_id],
        )?;
        let mut seen: Vec<(String, ReviewStatus, String)> = Vec::new();
        for r in &rows {
            let head: Option<String> = r.try_get(0)?;
            let output: Option<String> = r.try_get(2)?;
            let head = head.unwrap_or_default();
            let output = output.unwrap_or_default();
            let status = match status_of(r.try_get(1)?)? {
                Status::Queued | Status::Leased => ReviewStatus::Queued,
                Status::Running | Status::Checkpointing | Status::Waiting => ReviewStatus::Running,
                Status::Succeeded => ReviewStatus::Done(grade::parse(&output, &head)),
                Status::Failed | Status::NeedsReview | Status::Cancelled => ReviewStatus::Failed,
            };
            seen.push((head, status, output));
        }
        let Some((head, status, output)) = seen.first().cloned() else {
            return Ok(None);
        };
        let failures = seen
            .iter()
            .filter(|(h, s, _)| {
                *h == head
                    && matches!(
                        s,
                        ReviewStatus::Failed | ReviewStatus::Done(Verdict::Invalid(_))
                    )
            })
            .count();
        Ok(Some(ReviewSeen {
            head,
            status,
            output,
            failures: u32::try_from(failures).unwrap_or(u32::MAX),
            shadow: false,
        }))
    }

    fn shadow_review(&self, p: &ShipPending, pr: &Pr) -> Option<ReviewSeen> {
        let bodies = match self.comments.comment_bodies(&p.task.repo, pr.number) {
            Ok(b) => b,
            Err(e) => {
                log(
                    &p.task.task_id,
                    "read_comments_failed",
                    false,
                    &format!("{e:?}"),
                );
                return None;
            }
        };
        bodies.iter().rev().find_map(|body| {
            if !body.trim_start().starts_with("Grade:") {
                return None;
            }
            match grade::parse(body, &pr.head_sha) {
                Verdict::Invalid(_) => None,
                v => Some(ReviewSeen {
                    head: pr.head_sha.clone(),
                    status: ReviewStatus::Done(v),
                    output: body.clone(),
                    failures: 0,
                    shadow: true,
                }),
            }
        })
    }

    fn record(
        &mut self,
        p: &ShipPending,
        to: ShipState,
        ev: &ShipEvent,
        actions: &[QueueAction<'_>],
    ) -> Result<(), QueueError> {
        let id = &p.task.task_id;
        let mut ev = ev.clone();
        ev.detail = ev.detail.map(|d| cut(&d, DETAIL_BYTES));
        let detail = ev.detail.clone().unwrap_or_default();
        if ev.dry_run
            && count(
                &mut self.db,
                "SELECT count(*) FROM ship_events WHERE task_id = $1 AND dry_run AND stage = $2 \
                 AND head IS NOT DISTINCT FROM $3 AND detail IS NOT DISTINCT FROM $4",
                &[id, &ev.stage.as_str(), &ev.head, &ev.detail],
            )? > 0
        {
            return Ok(());
        }
        let (to, actions) = if ev.dry_run {
            ev.round = None;
            (p.task.state, &[][..])
        } else {
            (to, actions)
        };
        ev.epoch = (!ev.dry_run).then_some(p.lease_epoch);
        match self
            .store
            .ship_transition(id, p.task.state, to, &ev, actions)?
        {
            Transition::Moved => log(id, ev.stage.as_str(), ev.dry_run, &detail),
            Transition::Stale(now) => log(id, "stale", false, now.as_str()),
        }
        Ok(())
    }

    fn post_review(&mut self, p: &ShipPending, pr: &Pr, output: &str) -> Result<(), QueueError> {
        let repo = &p.task.repo;
        let mark = marker("review", &p.task.task_id, &pr.head_sha);
        let mut ev = event(ShipStage::Posted, pr);
        let found = match self.gh.comments_with_marker(repo, pr.number, &mark) {
            Ok(found) => found,
            Err(e) => {
                log(
                    &p.task.task_id,
                    "read_marker_failed",
                    false,
                    &format!("{e:?}"),
                );
                return Ok(());
            }
        };
        let wrote = if found {
            ev.detail = Some("found posted".to_owned());
            Write::Done
        } else {
            self.gh
                .post_comment(repo, pr.number, &format!("{}\n\n{mark}", output.trim_end()))
        };
        match wrote {
            Write::Done => self.record(p, p.task.state, &ev, &[]),
            Write::Unknown(why) => {
                log(&p.task.task_id, "post_unknown", false, &why);
                Ok(())
            }
            Write::Refused { status, message } => {
                self.exception(p, &format!("post refused {status}: {message}"))
            }
        }
    }

    fn exception(&mut self, p: &ShipPending, detail: &str) -> Result<(), QueueError> {
        let mut ev = ShipEvent::at(ShipStage::Exception);
        ev.detail = Some(detail.to_owned());
        self.record(p, ShipState::Exception, &ev, &[])
    }

    fn execute(
        &mut self,
        p: &ShipPending,
        facts: &Facts,
        action: Action,
    ) -> Result<(), QueueError> {
        let Some(pr) = &facts.pr else {
            return match action {
                Action::Exception(reason) => self.exception(p, &format!("{reason:?}")),
                _ => Ok(()),
            };
        };
        match action {
            Action::Nothing | Action::PostReview { .. } => Ok(()),
            Action::SendBack(text) => self.send(p, pr, None, "evidence", &text),
            Action::SendConflict => self.send(p, pr, None, "conflict", CONFLICT_TEXT),
            Action::SendFindings { text, round } => self.send(
                p,
                pr,
                Some(round),
                &format!("findings round {round}"),
                &text,
            ),
            Action::QueueReview { head } => {
                let retry = facts
                    .review
                    .as_ref()
                    .filter(|r| r.head == head)
                    .map_or(0, |r| r.failures);
                let docs_only = facts
                    .files
                    .as_ref()
                    .is_some_and(|f| evidence::docs_only(&f.files));
                self.queue_review(p, pr, &head, retry, docs_only)
            }
            Action::Park { reason } => self.park(p, pr, &reason),
            Action::Merge { head } => self.merge(p, pr, &head),
            Action::MergeReady { head } => {
                let dry_run = self.mode(Stage::Merge)? == StageMode::DryRun;
                self.merge_ready(p, pr, &head, dry_run)
            }
            Action::AskMergeableLater => {
                if count(
                    &mut self.db,
                    "SELECT count(*) FROM ship_events WHERE task_id = $1 AND detail = 'mergeable_unknown' \
                     AND at > now() - make_interval(secs => $2)",
                    &[
                        &p.task.task_id,
                        &f64::from(u32::try_from(self.cfg.sweep_secs).unwrap_or(u32::MAX)),
                    ],
                )? > 0
                {
                    return Ok(());
                }
                let mut ev = event(ShipStage::Graded, pr);
                ev.detail = Some("mergeable_unknown".to_owned());
                ev.dry_run = self.mode(Stage::Merge)? != StageMode::On;
                self.record(p, p.task.state, &ev, &[])
            }
            Action::RecordOwed(hosts) => self.owed(p, pr, &hosts),
            Action::CloseIssue => self.close(p, pr),
            Action::Exception(reason) => self.exception(p, &format!("{reason:?}")),
        }
    }

    fn send(
        &mut self,
        p: &ShipPending,
        pr: &Pr,
        round: Option<u32>,
        detail: &str,
        text: &str,
    ) -> Result<(), QueueError> {
        let mode = self.mode(Stage::SendBack)?;
        if mode == StageMode::Off {
            return Ok(());
        }
        let mut ev = event(ShipStage::SentBack, pr);
        ev.round = round;
        ev.detail = Some(detail.to_owned());
        ev.dry_run = mode == StageMode::DryRun;
        self.record(p, ShipState::SentBack, &ev, &[QueueAction::Send(text)])
    }

    fn queue_review(
        &mut self,
        p: &ShipPending,
        pr: &Pr,
        head: &str,
        retry: u32,
        docs_only: bool,
    ) -> Result<(), QueueError> {
        let mode = self.mode(Stage::Review)?;
        if mode == StageMode::Off {
            return Ok(());
        }
        let mut ev = event(ShipStage::ReviewQueued, pr);
        ev.head = Some(head.to_owned());
        ev.dry_run = mode == StageMode::DryRun;
        let spec = self.review_spec(p, pr, head, docs_only)?;
        let key = if retry == 0 {
            format!("review-{}-{head}", p.task.task_id)
        } else {
            format!("review-{}-{head}-{retry}", p.task.task_id)
        };
        ev.detail = Some(format!("review {key}"));
        self.record(
            p,
            ShipState::ReviewQueued,
            &ev,
            &[QueueAction::SubmitReview {
                spec: &spec,
                key: &key,
                priority: 0,
            }],
        )
    }

    fn review_spec(
        &mut self,
        p: &ShipPending,
        pr: &Pr,
        head: &str,
        docs_only: bool,
    ) -> Result<TaskSpec, QueueError> {
        let row = self
            .db
            .query_one("SELECT spec FROM tasks WHERE id = $1", &[&p.task.task_id])?;
        let mut spec: TaskSpec = serde_json::from_value(row.try_get(0)?)?;
        let prompt = grade::review_prompt(&ReviewRequest {
            repo: &p.task.repo,
            pr: u32::try_from(pr.number).unwrap_or(u32::MAX),
            head,
            base: "main",
            docs_only,
            round: p.task.round.saturating_add(1),
            previous_findings: None,
        });
        "review".clone_into(&mut spec.id);
        head.clone_into(&mut spec.source.rev);
        spec.command.agent = Agent::Claude;
        spec.command.argv = vec![prompt, self.cfg.review_model.clone()];
        spec.capabilities = BTreeSet::from(["review".to_owned()]);
        Ok(spec)
    }

    fn park(&mut self, p: &ShipPending, pr: &Pr, reason: &Reason) -> Result<(), QueueError> {
        let mode = self.mode(Stage::Post)?;
        if mode == StageMode::Off {
            return Ok(());
        }
        let mut ev = event(ShipStage::Parked, pr);
        ev.dry_run = mode == StageMode::DryRun;
        ev.detail = Some(format!("{reason:?}"));
        if mode == StageMode::On
            && let w @ (Write::Refused { .. } | Write::Unknown(_)) = self.gh.set_issue(
                &p.task.repo,
                pr.number,
                &[PARKED_LABEL],
                &[RUNNING_LABEL],
                false,
            )
        {
            return self.exception(p, &format!("park {reason:?}: label not set: {w:?}"));
        }
        self.record(p, ShipState::Parked, &ev, &[])
    }

    fn merge(&mut self, p: &ShipPending, pr: &Pr, head: &str) -> Result<(), QueueError> {
        let mode = self.mode(Stage::Merge)?;
        let mut ev = event(ShipStage::Merged, pr);
        if mode == StageMode::On && self.mode(Stage::Evidence)? == StageMode::Off {
            return self.exception(
                p,
                "no merge: the evidence stage is off, so the owed hosts are unknown",
            );
        }
        if mode != StageMode::On {
            return self.merge_ready(p, pr, head, mode == StageMode::DryRun);
        }
        match merge_reconciled(self.gh, &p.task.repo, pr.number, head) {
            Write::Done => self.record(p, ShipState::Merging, &ev, &[]),
            Write::Unknown(why) => self.exception(p, &format!("merge unknown: {why}")),
            Write::Refused { status, message } => match self.gh.pr(&p.task.repo, pr.number) {
                Ok(now) if now.head_sha != head => {
                    ev.stage = ShipStage::Exception;
                    ev.detail = Some(format!(
                        "merge refused {status}: head moved to {}",
                        now.head_sha
                    ));
                    self.record(p, p.task.state, &ev, &[])
                }
                _ => self.exception(p, &format!("merge refused {status}: {message}")),
            },
        }
    }

    fn merge_ready(
        &mut self,
        p: &ShipPending,
        pr: &Pr,
        head: &str,
        dry_run: bool,
    ) -> Result<(), QueueError> {
        if p.task.state == ShipState::MergeReady {
            return Ok(());
        }
        let mut ev = event(ShipStage::Exception, pr);
        ev.detail = Some(format!("merge_ready PR {} head {head}", pr.number));
        ev.dry_run = dry_run;
        self.record(p, ShipState::MergeReady, &ev, &[])
    }

    fn owed(&mut self, p: &ShipPending, pr: &Pr, hosts: &[String]) -> Result<(), QueueError> {
        let mode = self.mode(Stage::Merge)?;
        if self.mode(Stage::Evidence)? == StageMode::Off {
            return self.exception(p, "owed unknown: the evidence stage is off");
        }
        let mut ev = event(ShipStage::Owed, pr);
        ev.dry_run = mode == StageMode::DryRun;
        ev.detail = Some(if hosts.is_empty() {
            "owed: none".to_owned()
        } else {
            format!("owed: {}", hosts.join(" "))
        });
        let names: Vec<&str> = hosts.iter().map(String::as_str).collect();
        self.record(
            p,
            ShipState::Merged,
            &ev,
            &[QueueAction::RecordOwed(&names)],
        )
    }

    fn close(&mut self, p: &ShipPending, pr: &Pr) -> Result<(), QueueError> {
        let mode = self.mode(Stage::Close)?;
        if mode == StageMode::Off {
            return Ok(());
        }
        let mut ev = event(ShipStage::IssueClosed, pr);
        ev.dry_run = mode == StageMode::DryRun;
        let repo = p.task.repo.clone();
        ev.detail = Some(match p.task.issue.map(u64::from) {
            None => "no issue".to_owned(),
            Some(n) if mode == StageMode::DryRun => format!("would close #{n}"),
            Some(n) => match self.gh.issue(&repo, n) {
                Ok(issue) if issue.state == "closed" => format!("#{n} closed already"),
                Ok(_) => match self.gh.set_issue(&repo, n, &[], &[], true) {
                    Write::Done => format!("closed #{n}"),
                    w => return self.exception(p, &format!("close #{n}: {w:?}")),
                },
                Err(e) => return self.exception(p, &format!("read #{n}: {e:?}")),
            },
        });
        if mode == StageMode::On {
            let w = self
                .gh
                .set_issue(&repo, pr.number, &[DONE_LABEL], &[RUNNING_LABEL], false);
            if w != Write::Done {
                log(&p.task.task_id, "label_failed", false, &format!("{w:?}"));
            }
        }
        self.record(p, ShipState::Done, &ev, &[QueueAction::Cancel])
    }
}

fn event(stage: ShipStage, pr: &Pr) -> ShipEvent {
    let mut ev = ShipEvent::at(stage);
    ev.pr = u32::try_from(pr.number).ok();
    ev.head = Some(pr.head_sha.clone());
    ev
}

fn snapshot<'f>(p: &'f ShipPending, f: &'f Facts) -> Snapshot<'f> {
    Snapshot {
        state: p.task.state,
        round: p.task.round,
        writer: Writer {
            status: p.writer_status,
            park_reason: p.park_reason.as_deref().and_then(|r| {
                serde_json::from_value::<ParkReason>(Value::String(r.to_owned())).ok()
            }),
            unread: f.unread,
            memory_killed_since_head: f.memory_killed,
            result_text: &f.result_text,
        },
        pr: f.pr.as_ref().map(|pr| PrFacts {
            number: pr.number,
            state: &pr.state,
            merged: pr.merged,
            head: &pr.head_sha,
            mergeable: pr.mergeable,
            conflicting: pr.mergeable == Some(false) && pr.mergeable_state == "dirty",
            labels: &pr.labels,
        }),
        evidence: f.evidence.clone(),
        review: f.review.as_ref().map(|r| Review {
            head: &r.head,
            status: r.status.clone(),
            failures: r.failures,
        }),
        conflict_sends_for_head: f.conflict_sends,
        mergeable_asks: f.mergeable_asks,
    }
}

fn main() -> ExitCode {
    let cfg = match std::env::var("EXEC_POOL_SHIPPER_CONFIG")
        .map_err(|e| e.to_string())
        .and_then(|path| std::fs::read_to_string(path).map_err(|e| e.to_string()))
        .and_then(|text| Config::parse(&text))
    {
        Ok(cfg) => cfg,
        Err(e) => {
            log("-", "config_error", false, &e);
            return ExitCode::from(EXIT_CONFIG);
        }
    };
    let Ok(conninfo) = std::env::var("EXEC_POOL_DB") else {
        log("-", "config_error", false, "EXEC_POOL_DB is not set");
        return ExitCode::from(EXIT_CONFIG);
    };
    let token = std::env::var_os("CREDENTIALS_DIRECTORY")
        .and_then(|dir| {
            std::fs::read_to_string(std::path::Path::new(&dir).join("gh-hosts.yml")).ok()
        })
        .and_then(|text| token_from_hosts_yml(&text));
    let secret = token.clone().unwrap_or_default();
    let gh = Gh::new(&secret, cfg.repos.clone());
    let comments = GhReads {
        transport: GhCli::new(&secret),
        repos: cfg.repos.clone(),
    };
    log(
        "-",
        "start",
        false,
        &format!(
            "repos {}; stages {:?}; token {}",
            cfg.repos.join(" "),
            cfg.stages,
            token.is_some()
        ),
    );
    match Shipper::connect(&conninfo, &gh, &comments, cfg, token.is_some()) {
        Ok(mut shipper) => {
            shipper.serve(&|| false);
            ExitCode::SUCCESS
        }
        Err(e) => {
            log("-", "db_unreachable", false, &e.to_string());
            ExitCode::from(EXIT_UNAVAILABLE)
        }
    }
}
