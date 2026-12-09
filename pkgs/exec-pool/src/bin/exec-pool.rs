//! `exec-pool`: submit an agent task to the queue and watch it, for a user `homelab.postgresql.clients` lets log in
//! as `exec_pool_submit`, whose grants (migrations 0002 and 0005) allow queueing a task through `submit_task`,
//! cancelling one it queued through `cancel_task`, starting a session through `start_session` and messaging it through
//! `send_message` (migration 0009) and `send_timer` (0014), and reading the queue without its prompts, nothing else; `ship` reads and writes the shipper's ledger (0032) as far as its grants allow. It reaches the queue over the Unix socket in `EXEC_POOL_DB`, by default [`DB`], or, with a unit's `db-password` credential, over TCP. Exit codes are
//! `exec-pool-queue`'s: 0 done, 1 refused, 2 usage, 3 outcome unknown (run `status` before submitting again), 75
//! database unavailable; `wait` adds 124, not settled by its timeout.

use std::collections::{BTreeMap, BTreeSet};
use std::io::{self, Read as _};
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::thread;
use std::time::{Duration, Instant};

use exec_pool::check_lane::{self, GateCheck};
use exec_pool::queue::{QueueError, Store};
use exec_pool::ship::ledger::{Mode, ShipEventRow, ShipStage, ShipTask};
use exec_pool::{
    Agent, Check, Command, Pins, RelPath, RetryPolicy, SchemaVersion, Source, TaskSpec,
};
use exec_pool::{pane, wake};
use jiff::ZonedDateTime;
use serde_json::{Value, json};

const DB: &str = "host=/run/postgresql dbname=exec_pool user=exec_pool_submit";
/// The repositories a slot fetches with the token and pushes to (homelab.execPool.repos), one `owner/name` a line, unless
/// `EXEC_POOL_REPOS` names another file; a host without it (a submitter off the queue host) checks none.
const REPOS: &str = "/etc/exec-pool/repos";
const USAGE: &str = "usage: exec-pool COMMAND
  submit --agent claude|codex|pi --repo URL --rev REV --workdir PATH --prompt TEXT|--prompt-file FILE [--model M]
        [--key K] [--priority N] [--requires NAME]... [--quota-file FILE]
        [--check CMD [--rounds N] [--check-timeout S]]
        prints the task id. The checkout of REV at URL is cloned into the slot and the agent runs in PATH, relative
        to it, and is refused unless it is in the pool's repository list (homelab.execPool.repos, /etc/exec-pool/repos). FILE - reads the prompt from stdin, which no shell re-splits (an ssh command line). K is the idempotency key, by default derived from the rest: the same submission again is the same
        task, so give a new --key to run it once more. N, -100 to 100 (0), orders the claim: higher first, and a
        queued task gains one for every 10 minutes it waits, so a low one still runs; a running task is never stopped
        for another. The same key again keeps the priority it was first given. Each --requires NAME is a capability
        the slot must offer (homelab.execPool.capabilities: github, monitoring, always-on, host-HOST for the
        slot's host, and paddock once asus offers it, #1221); a task no slot seen in the last 4 days offers them to,
        with its agent, is refused, naming the capability. A sammasak/paddock task requires paddock unless --no-gpu
        says it needs no GPU host (refused on any other repository): asus's slots offer it (claude in the reserved
        Paddock slot, pi in the Pi slot), and such a task queues while asus is off, if asus was seen in the last 4
        days, waking nothing. --check, pi only and with no
        --model: the slot runs pi-offload's loop on homelab/local instead of pi -p, up to N rounds (3, at most 8) with CMD run
        after each under S seconds (900, at most 3600); a passed run's patch is committed on pool/<task id> and pushed,
        and the result keeps pi-offload's status, rounds, pi_tokens, served_models and why a run that did not pass
        failed. A failed run is not retried.
  check --repo URL --rev SHA --gate NAME --timeout SECS [--requires NAME]... [--workdir PATH] [--wait SECS]
        [--key K] [--priority N] [-- COMMAND ARG...]
                    the check lane: COMMAND (by default devenv tasks run NAME; one of your own only under NAME check:...)
                    runs with no agent in a fresh clone of
                    the 40-hex SHA at URL, in PATH (.), on a slot offering every NAME (--requires host-msi-ms7758: msi's;
                    none: any host), stopped at SECS (exit 124; the slot's own time limit stops it first when shorter).
                    Waits for it (at most --wait SECS, then exit 124 with the task left queued or running: the same
                    flags again find it), writes its gate record, which gate:verify --input gate=NAME reads for SHA,
                    under $XDG_STATE_HOME (else ~/.local/state)/devenv-platform/gate-records/, and prints its path and
                    record: exit, host, seconds, outcome, task and log (exec-pool logs ID). Exit 0 when COMMAND exited 0,
                    1 when it did not or the task settled with no result. A NAME no slot seen in the last 4 days offers is refused;
                    nothing wakes a host for it
  start             submit's flags, claude|codex: starts a session, whose first turn runs the prompt and parks it
                    waiting; prints its id. A codex session requires codex-sessions, which only the slots of a host
                    with homelab.execPool.codexSessions offer
  send ID [--at HH:MM|RFC3339] --prompt TEXT|--prompt-file FILE
                    the session's next turn runs TEXT: a waiting session (or one in needs_review, which this resumes)
                    is queued for it, a running one takes it once its turn ends. With --at, a timer: TEXT is delivered
                    from that time (HH:MM: the next one, local time; one passed under 6 h ago is refused), when it
                    queues a waiting session; it resumes none in needs_review. Prints the attempt and its status
  attach ID [--timeout SECS]
                    wakes the session into a slot's Herdr pane with no message of yours (it is told the owner opened
                    it) and prints the host, slot and Herdr agent to open, once its turn runs (600 s by default)
  status [ID]       the task (or attempt) ID with its priority and events, or the number of attempts in each status
  list [--limit N]  the newest N tasks (20), newest first, each with its priority; a session's shows why it waits
                    (parked)
  result ID         the task's state and, once the runner recorded it, its result (a session's last turn): the
                    agent's outcome, the exit code and up to 16 KiB of output (Claude's result text, or the end of
                    stdout)
  logs ID [-f|--follow] [--turn N]
                    the agent's output (stdout and stderr as they came) of the task's last turn, or its Nth (from 1,
                    of the turns that logged): the last 256 KiB, as the runner read it at most 10 s ago, whichever host
                    ran it. -f follows it, and a session's next turns, until the task is neither queued nor running
  wait ID [--timeout SECS]
                    blocks until the task settles (succeeded, failed, needs_review or cancelled) or, a session,
                    parks waiting, then prints its result
  sessions [ID] [--limit N] [--merged] [--report FILE]
                    where each session's (and one-shot agent task's) time and money went, one JSON object per line,
                    newest first (N, 20), with its model (its --model, default when none) and session: turns,
                    wall, running, queued, review and waiting seconds (waiting_by_reason: by why its turns parked),
                    the tokens and cost its turns reported (cost_usd null when no turn was priced), and pr: the pull
                    request of its branch pool/<task> on GitHub as gh finds it ({number, state open|closed|merged,
                    merged_at, url, head}; null with none, and pr_error when gh could not tell), and rescued: true
                    when it merged at another commit than
                    the one the task pushed (head), null when either is not known. --merged: only those whose pull request merged. --report FILE:
                    of those out of a slot and the queue, one line per merged pull request of the branch that FILE
                    does not list yet, each then added to it; a session's later lines carry only the cost added since
                    its line before (cost_usd) and the pull requests reported before them (cost_shared_with); and
                    once, a session out of them over 30 minutes that pushed its branch and has no pull request at
                    all, with pr null and reason no_pr
  usage-report --since RFC3339 --until RFC3339
                    private JSON for the half-open UTC window (at most 31 days): turn usage and lifecycle events,
                    with task and repository identifiers for later evidence joins; it does not verify delivery
  quota-status     declarative policy and admission accounting, without prompts
  cancel ID         cancels a task you submitted: a queued one, or one in needs_review, at once; a running one is
                    stopped by its runner within seconds and settles cancelled (follow it with wait). Prints the
                    attempt and its status after
  ship enrol ID [--issue N]
                    enrols the session ID, live (not succeeded, failed or cancelled) and of a repository on the pool's
                    list, for the shipper, in state running; again, it prints the row it has (refused for another N).
                    N is the issue it works on
  ship events [ID] [--exceptions] [--limit N]
                    the shipper's events (of ID), newest first, N of them (20, at most 1000); --exceptions: only the
                    open ones: each session in state exception or merge_ready, its latest event with its state
  ship owed [--all] | ship owed --clear ID
                    the deploys owed after a merge, one line per host, each with its id, task, pull request and head;
                    --all: the cleared ones too. --clear ID: marks one done; one cleared already is refused
  ship pause STAGE [--note TEXT] [--off] | ship resume STAGE
                    forces STAGE (evidence_ok, sent_back, review_queued, posted, merged, issue_closed or refill) to a
                    dry run, or with --off off, at once and with no deploy; one already paused, or by a role that could
                    not resume it, is refused.
                    resume STAGE removes the switch (resumed false: there was none); the stage runs as Nix sets it
  ship summary [--since HH:MM|RFC3339]
                    events per stage (dry runs included), and of live events the median review wait and the median
                    rounds of merged pull requests, since then (HH:MM: the last one, local time) or ever";
/// What `attach` tells the session it wakes.
const ATTACH_PROMPT: &str = "The owner opened this session in its pane to work with you: say in one line where you \
are, then wait for their input.";
const ATTACH_TIMEOUT: Duration = Duration::from_secs(600);
/// Flags that take no value.
const SWITCHES: [&str; 6] = ["follow", "merged", "exceptions", "all", "off", "no-gpu"];
/// Flags that may be given more than once, each value kept.
const REPEATED: [&str; 1] = ["requires"];
/// How often `logs -f` reads the queue.
const FOLLOW_POLL: Duration = Duration::from_secs(2);
/// How often `wait` reads the queue, and how long it waits after the settle for the runner to record the result.
const POLL: Duration = Duration::from_secs(5);
const RECORD_GRACE: Duration = Duration::from_secs(30);
/// What `wait` returns on: a settle, or a session's park.
const SETTLED: [&str; 5] = [
    "succeeded",
    "failed",
    "needs_review",
    "cancelled",
    "waiting",
];

enum Fail {
    Usage(String),
    Refused(String),
    Queue(QueueError),
    TimedOut(Value),
}

impl From<QueueError> for Fail {
    fn from(e: QueueError) -> Self {
        Self::Queue(e)
    }
}

struct Args {
    flags: BTreeMap<String, String>,
    repeated: BTreeMap<String, Vec<String>>,
    positional: Vec<String>,
    command: Vec<String>,
}

impl Args {
    fn parse(rest: &[String]) -> Result<Self, Fail> {
        let mut args = Self {
            flags: BTreeMap::new(),
            repeated: BTreeMap::new(),
            positional: Vec::new(),
            command: Vec::new(),
        };
        let mut it = rest.iter();
        while let Some(arg) = it.next() {
            if arg == "--" {
                args.command = it.cloned().collect();
                break;
            }
            let arg = if arg == "-f" { "--follow" } else { arg };
            let Some(key) = arg.strip_prefix("--") else {
                args.positional.push(arg.to_owned());
                continue;
            };
            let value = if SWITCHES.contains(&key) {
                &String::new()
            } else {
                it.next()
                    .ok_or_else(|| Fail::Usage(format!("--{key} needs a value")))?
            };
            if REPEATED.contains(&key) {
                args.repeated
                    .entry(key.to_owned())
                    .or_default()
                    .push(value.clone());
            } else if args.flags.insert(key.to_owned(), value.clone()).is_some() {
                return Err(Fail::Usage(format!("--{key} given twice")));
            }
        }
        Ok(args)
    }

    fn get(&self, key: &str) -> Result<&str, Fail> {
        self.opt(key)
            .ok_or_else(|| Fail::Usage(format!("--{key} is required")))
    }

    fn opt(&self, key: &str) -> Option<&str> {
        self.flags.get(key).map(String::as_str)
    }

    fn all(&self, key: &str) -> &[String] {
        self.repeated.get(key).map_or(&[], Vec::as_slice)
    }

    /// Refuses a flag `cmd` does not take, so a misspelt `--modle` is not silently dropped.
    fn only(&self, cmd: &str, known: &[&str], positional: usize) -> Result<(), Fail> {
        if let Some(k) = self
            .flags
            .keys()
            .chain(self.repeated.keys())
            .find(|k| !known.contains(&k.as_str()))
        {
            return Err(Fail::Usage(format!("{cmd} takes no --{k}")));
        }
        if cmd != "check" && !self.command.is_empty() {
            return Err(Fail::Usage(format!("{cmd} takes no command after --")));
        }
        if self.positional.len() > positional {
            return Err(Fail::Usage(format!(
                "{cmd}: unexpected {:?}",
                self.positional
            )));
        }
        Ok(())
    }
}

/// FNV-1a: stable across Rust releases, unlike `DefaultHasher`, so a resubmission by a newer binary keeps its key.
fn fnv1a(bytes: &[u8]) -> u64 {
    bytes.iter().fold(0xcbf2_9ce4_8422_2325, |h, b| {
        (h ^ u64::from(*b)).wrapping_mul(0x0100_0000_01b3)
    })
}

/// The task `cmd`'s flags describe (`submit`, or `start` for a session), in the one shape `submit_task` (migration
/// 0002) takes. Its id is a placeholder: the queue assigns the real one from the key, so a resubmission under the key
/// returns the task already queued.
fn task_spec(cmd: &str, args: &Args) -> Result<TaskSpec, Fail> {
    let session = cmd == "start";
    args.only(
        cmd,
        &[
            "agent",
            "repo",
            "rev",
            "workdir",
            "prompt",
            "prompt-file",
            "model",
            "key",
            "priority",
            "requires",
            "no-gpu",
            "quota-file",
            "check",
            "rounds",
            "check-timeout",
        ],
        0,
    )?;
    let agent_name = args.get("agent")?;
    let agent = match serde_json::from_value(Value::String(agent_name.to_owned())) {
        Ok(Agent::None) | Err(_) => {
            return Err(Fail::Usage(format!(
                "--agent {agent_name:?} is not claude, codex or pi"
            )));
        }
        Ok(Agent::Pi) if session => {
            return Err(Fail::Usage(format!(
                "--agent {agent_name:?}: a session supports claude or codex"
            )));
        }
        Ok(a) => a,
    };
    let (repo, rev, workdir) = (args.get("repo")?, args.get("rev")?, args.get("workdir")?);
    let prompt = &prompt(args)?;
    let model = args.opt("model");
    let quota = task_quota(args)?;
    if quota.is_some() && model.is_none() {
        return Err(Fail::Usage(
            "--quota-file requires an explicit --model".to_owned(),
        ));
    }
    let requires = requires(args, repo, session && agent == Agent::Codex)?;
    let check = check(args)?;
    // a task with no requirement keeps the key it had before --requires, and one with no check before --check
    let mut identity = if requires.is_empty() {
        json!([agent, repo, rev, workdir, prompt, model])
    } else {
        json!([agent, repo, rev, workdir, prompt, model, requires])
    };
    if let (Some(c), Value::Array(items)) = (&check, &mut identity) {
        items.push(json!(["check", c]));
    }
    let key = task_key(args, identity, quota.as_ref(), session);
    let task = TaskSpec {
        schema_version: SchemaVersion::CURRENT,
        id: "cli".to_owned(),
        idempotency_key: key,
        source: Source {
            repo: repo.to_owned(),
            rev: rev.to_owned(),
        },
        command: Command {
            agent,
            argv: std::iter::once(prompt.as_str())
                .chain(model)
                .map(str::to_owned)
                .collect(),
            workdir: RelPath::try_from(workdir.to_owned())
                .map_err(|e| Fail::Usage(format!("--workdir: {e}")))?,
            check,
            allowed_files: Vec::new(),
        },
        capabilities: requires,
        resource_class: "small".to_owned(),
        credential_class: "slot".to_owned(),
        // an agent's effects are not known to be safe to replay
        retry: RetryPolicy { max_attempts: 1 },
        pins: Pins::default(),
        quota,
    };
    task.validate(&task.capabilities)
        .map_err(|e| Fail::Usage(e.to_string()))?;
    exec_pool::agent::argv(&task).map_err(|e| Fail::Usage(e.to_string()))?;
    Ok(task)
}

fn requires(args: &Args, repo: &str, codex_session: bool) -> Result<BTreeSet<String>, Fail> {
    let mut requires: BTreeSet<String> = args.all("requires").iter().cloned().collect();
    let no_gpu = args.opt("no-gpu").is_some();
    if no_gpu && !is_paddock_repo(repo) {
        return Err(Fail::Usage(format!(
            "--no-gpu is for {PADDOCK_OWNER}/{PADDOCK_NAME} tasks only"
        )));
    }
    let implicit =
        is_paddock_repo(repo) && !no_gpu && requires.insert(PADDOCK_CAPABILITY.to_owned());
    if codex_session {
        requires.insert(CODEX_SESSIONS.to_owned());
    }
    if let Some(bad) = requires.iter().find(|r| !capability_name(r)) {
        return Err(Fail::Usage(format!(
            "--requires {bad:?} is not a capability name (a-z, 0-9 and -, from a letter, at most 32)"
        )));
    }
    if requires.len() > MAX_REQUIRES {
        return Err(Fail::Usage(if implicit {
            format!(
                "at most {MAX_REQUIRES} --requires, {PADDOCK_CAPABILITY} included: a {PADDOCK_OWNER}/{PADDOCK_NAME} task requires it unless --no-gpu"
            )
        } else {
            format!("at most {MAX_REQUIRES} --requires")
        }));
    }
    Ok(requires)
}

fn check(args: &Args) -> Result<Option<Check>, Fail> {
    let Some(cmd) = args.opt("check") else {
        return ["rounds", "check-timeout"]
            .iter()
            .find(|f| args.opt(f).is_some())
            .map_or(Ok(None), |f| {
                Err(Fail::Usage(format!("--{f} needs --check")))
            });
    };
    let number = |flag: &str, default: u32| {
        args.opt(flag).map_or(Ok(default), |n| {
            n.parse::<u32>()
                .map_err(|_| Fail::Usage(format!("--{flag} must be a number")))
        })
    };
    Ok(Some(Check {
        cmd: cmd.to_owned(),
        rounds: number("rounds", Check::DEFAULT_ROUNDS)?,
        timeout_secs: number("check-timeout", Check::DEFAULT_TIMEOUT_SECS)?,
    }))
}

fn task_key(
    args: &Args,
    identity: Value,
    quota: Option<&exec_pool::quota::TaskQuota>,
    session: bool,
) -> String {
    args.opt("key").map_or_else(
        || {
            let identity = match quota {
                Some(quota) => json!([identity, quota]),
                None => identity,
            };
            // a session and a one-shot task of the same flags are two tasks
            let identity = if session {
                json!(["session", identity])
            } else {
                identity
            };
            format!("cli:{:016x}", fnv1a(identity.to_string().as_bytes()))
        },
        str::to_owned,
    )
}

fn task_quota(args: &Args) -> Result<Option<exec_pool::quota::TaskQuota>, Fail> {
    let Some(path) = args.opt("quota-file") else {
        return Ok(None);
    };
    let mut text = String::new();
    std::fs::File::open(path)
        .and_then(|file| file.take(16_385).read_to_string(&mut text))
        .map_err(|e| Fail::Usage(format!("--quota-file: {e}")))?;
    if text.len() > 16_384 {
        return Err(Fail::Usage("--quota-file exceeds 16 KiB".to_owned()));
    }
    serde_json::from_str(&text)
        .map(Some)
        .map_err(|e| Fail::Usage(format!("--quota-file: {e}")))
}

/// What `submit_task` takes (`0028_requires.up.sql`): at most 8 names of `[a-z][a-z0-9-]{0,31}`.
const MAX_REQUIRES: usize = 8;
const PADDOCK_CAPABILITY: &str = "paddock";
const CODEX_SESSIONS: &str = "codex-sessions";
const PADDOCK_OWNER: &str = "sammasak";
const PADDOCK_NAME: &str = "paddock";

fn is_paddock_repo(url: &str) -> bool {
    github_repo(url).is_some_and(|(owner, name)| {
        owner.eq_ignore_ascii_case(PADDOCK_OWNER) && name.eq_ignore_ascii_case(PADDOCK_NAME)
    })
}

fn queue_fail(task: &TaskSpec, e: QueueError) -> Fail {
    match e {
        QueueError::Unoffered(m) if task.capabilities.contains(CODEX_SESSIONS) => {
            Fail::Refused(format!(
                "{m}; a codex session requires {CODEX_SESSIONS}, which only the slots of a host with homelab.execPool.codexSessions offer"
            ))
        }
        QueueError::Unoffered(m)
            if is_paddock_repo(&task.source.repo)
                && task.capabilities.contains(PADDOCK_CAPABILITY) =>
        {
            Fail::Refused(format!(
                "{m}; a {PADDOCK_OWNER}/{PADDOCK_NAME} task requires {PADDOCK_CAPABILITY}, which only asus's pool slots offer, unless --no-gpu says it needs no GPU host"
            ))
        }
        e => Fail::Queue(e),
    }
}

fn capability_name(name: &str) -> bool {
    name.len() <= 32
        && name.starts_with(|c: char| c.is_ascii_lowercase())
        && name
            .chars()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-')
}

fn prompt(args: &Args) -> Result<String, Fail> {
    match (args.opt("prompt"), args.opt("prompt-file")) {
        (Some(p), None) => Ok(p.to_owned()),
        (None, Some(f)) => read_prompt(f),
        _ => Err(Fail::Usage(
            "one of --prompt or --prompt-file is required".to_owned(),
        )),
    }
}

fn read_prompt(file: &str) -> Result<String, Fail> {
    let read = if file == "-" {
        std::io::read_to_string(std::io::stdin())
    } else {
        std::fs::read_to_string(file)
    };
    read.map_err(|e| Fail::Usage(format!("--prompt-file {file}: {e}")))
}

fn submit(cmd: &str, args: &Args, store: &mut Store) -> Result<(), Fail> {
    let task = task_spec(cmd, args)?;
    if let Some(list) = repo_list()? {
        listed(&task.source.repo, &list).map_err(Fail::Usage)?;
    }
    let priority = priority(args)?;
    let queued = if cmd == "start" {
        store.start_session(&task, priority)
    } else {
        store.submit_task(&task, priority)
    };
    let (id, duplicate) = queued.map_err(|e| queue_fail(&task, e))?;
    if duplicate {
        eprintln!("exec-pool: already submitted under its key; see exec-pool status {id}");
    }
    println!("{id}");
    Ok(())
}

fn priority(args: &Args) -> Result<i32, Fail> {
    args.opt("priority").map_or(Ok(0), |n| {
        n.parse::<i32>()
            .ok()
            .filter(|n| (-100..=100).contains(n))
            .ok_or_else(|| Fail::Usage("--priority must be -100 to 100".to_owned()))
    })
}

fn check_spec(args: &Args) -> Result<(GateCheck, TaskSpec, PathBuf), Fail> {
    args.only(
        "check",
        &[
            "repo", "rev", "gate", "timeout", "wait", "workdir", "key", "priority", "requires",
        ],
        0,
    )?;
    let secs = args
        .get("timeout")?
        .parse()
        .map_err(|_| Fail::Usage("--timeout must be a number of seconds".to_owned()))?;
    let check = GateCheck::new(
        args.get("repo")?,
        args.get("rev")?,
        args.get("gate")?,
        secs,
        &args.command,
    )
    .map_err(Fail::Usage)?;
    let records =
        check_lane::records_dir(std::env::var_os("XDG_STATE_HOME"), std::env::var_os("HOME"))
            .ok_or_else(|| {
                Fail::Usage(
                    "no absolute XDG_STATE_HOME or HOME to keep the gate record under".to_owned(),
                )
            })?;
    let requires: BTreeSet<String> = args.all("requires").iter().cloned().collect();
    if let Some(bad) = requires.iter().find(|r| !capability_name(r)) {
        return Err(Fail::Usage(format!(
            "--requires {bad:?} is not a capability name (a-z, 0-9 and -, from a letter, at most 32)"
        )));
    }
    if requires.len() > MAX_REQUIRES {
        return Err(Fail::Usage(format!("at most {MAX_REQUIRES} --requires")));
    }
    let workdir = RelPath::try_from(args.opt("workdir").unwrap_or(".").to_owned())
        .map_err(|e| Fail::Usage(format!("--workdir: {e}")))?;
    let key = args.opt("key").map_or_else(
        || {
            let identity = json!([
                "check", check.repo, check.head, check.gate, check.argv, workdir, requires
            ]);
            format!("cli:{:016x}", fnv1a(identity.to_string().as_bytes()))
        },
        str::to_owned,
    );
    let task = check.task(workdir, requires, key);
    task.validate(&task.capabilities)
        .map_err(|e| Fail::Usage(e.to_string()))?;
    Ok((check, task, records))
}

fn check_lane(args: &Args, store: &mut Store) -> Result<(), Fail> {
    let (check, task, records) = check_spec(args)?;
    let wait_for = args
        .opt("wait")
        .map(|n| {
            n.parse()
                .map(Duration::from_secs)
                .map_err(|_| Fail::Usage("--wait must be a number of seconds".to_owned()))
        })
        .transpose()?;
    if let Some(list) = repo_list()? {
        listed(&task.source.repo, &list).map_err(Fail::Usage)?;
    }
    let (id, duplicate) = store.submit_task(&task, priority(args)?)?;
    eprintln!(
        "exec-pool: {} {id}; exec-pool logs {id} follows it",
        if duplicate {
            "already submitted as"
        } else {
            "queued"
        }
    );
    let waited = Instant::now();
    let shown = wait(store, &id, wait_for)?;
    let events = store
        .task(&id)?
        .and_then(|t| t.get("events").and_then(Value::as_array).cloned())
        .unwrap_or_default();
    let Some(record) = check.record(&shown, &events, jiff::Timestamp::now()) else {
        return Err(if wait_for.is_some_and(|w| waited.elapsed() >= w) {
            Fail::TimedOut(shown)
        } else {
            Fail::Refused(format!("{id} settled with no result: {shown}"))
        });
    };
    let path = check.path(&records);
    write_record(&path, &record).map_err(|e| Fail::Refused(format!("{}: {e}", path.display())))?;
    println!("{}", json!({ "path": path, "record": record }));
    match record.get("exit").and_then(Value::as_i64) {
        Some(0) => Ok(()),
        exit => Err(Fail::Refused(format!(
            "{} at {} {}; exec-pool logs {id}",
            check.gate,
            check.head,
            exit.map_or_else(
                || "has no passing exit code (a signal, or the slot's own time limit)".to_owned(),
                |e| format!("exited {e}")
            )
        ))),
    }
}

fn write_record(path: &Path, record: &Value) -> io::Result<()> {
    let dir = path
        .parent()
        .ok_or_else(|| io::Error::other("no parent directory"))?;
    std::fs::create_dir_all(dir)?;
    let tmp = dir.join(format!(".tmp.{}", std::process::id()));
    std::fs::write(&tmp, format!("{record}\n"))
        .and_then(|()| std::fs::rename(&tmp, path))
        .inspect_err(|_| {
            let _ = std::fs::remove_file(&tmp);
        })
}

fn run(cmd: &str, args: &Args, store: &mut Store) -> Result<(), Fail> {
    match cmd {
        "submit" | "start" => submit(cmd, args, store)?,
        "check" => check_lane(args, store)?,
        "status" => {
            args.only("status", &[], 1)?;
            match args.positional.first() {
                None => println!("{}", store.counts()?),
                Some(id) => println!(
                    "{}",
                    store
                        .task(id)?
                        .ok_or_else(|| QueueError::NotFound(id.clone()))?
                ),
            }
        }
        "list" => {
            args.only("list", &["limit"], 0)?;
            let limit = args.opt("limit").map_or(Ok(20), |n| {
                n.parse::<i64>()
                    .ok()
                    .filter(|n| *n > 0)
                    .ok_or_else(|| Fail::Usage("--limit must be a positive number".to_owned()))
            })?;
            store.tasks(limit)?.iter().for_each(|t| println!("{t}"));
        }
        "result" => {
            args.only("result", &[], 1)?;
            println!("{}", shown(store, id(args)?)?);
        }
        "logs" => {
            args.only("logs", &["follow", "turn"], 1)?;
            let turn =
                args.opt("turn")
                    .map(|n| {
                        n.parse::<u32>().ok().filter(|n| *n > 0).ok_or_else(|| {
                            Fail::Usage("--turn must be a positive number".to_owned())
                        })
                    })
                    .transpose()?;
            logs(store, id(args)?, turn, args.opt("follow").is_some())?;
        }
        "wait" => {
            args.only("wait", &["timeout"], 1)?;
            println!("{}", wait(store, id(args)?, timeout(args)?)?);
        }
        "send" => {
            args.only("send", &["prompt", "prompt-file", "at"], 1)?;
            let (attempt, status) = match args.opt("at") {
                None => store.send(id(args)?, &prompt(args)?)?,
                Some(at) => {
                    let due_at = wake::due_at(at, &ZonedDateTime::now())
                        .map_err(|e| Fail::Usage(format!("--at {e}")))?;
                    store.send_timer(id(args)?, &prompt(args)?, &due_at)?
                }
            };
            println!("{}", json!({ "attempt": attempt, "status": status }));
        }
        "attach" => {
            args.only("attach", &["timeout"], 1)?;
            let timeout = timeout(args)?.unwrap_or(ATTACH_TIMEOUT);
            store.send(id(args)?, ATTACH_PROMPT)?;
            println!("{}", attached(store, id(args)?, timeout)?);
        }
        "sessions" => {
            args.only("sessions", &["limit", "merged", "report"], 1)?;
            sessions(store, args)?;
        }
        "usage-report" => {
            usage_report(args, store)?;
        }
        "quota-status" => {
            args.only("quota-status", &[], 0)?;
            println!("{}", store.quota_status()?);
        }
        "cancel" => {
            args.only("cancel", &[], 1)?;
            let (attempt, status) = store.cancel(id(args)?)?;
            println!("{}", json!({ "attempt": attempt, "status": status }));
        }
        "ship" => ship(store, args)?.iter().for_each(|l| println!("{l}")),
        other => return Err(Fail::Usage(format!("unknown command {other:?}"))),
    }
    Ok(())
}

fn usage_report(args: &Args, store: &mut Store) -> Result<(), Fail> {
    args.only("usage-report", &["since", "until"], 0)?;
    let window = exec_pool::usage_report::Window::parse(args.get("since")?, args.get("until")?)
        .map_err(Fail::Usage)?;
    println!("{}", store.usage_report(&window)?);
    Ok(())
}

fn repo_list() -> Result<Option<String>, Fail> {
    let repos = std::env::var("EXEC_POOL_REPOS").unwrap_or_else(|_| REPOS.to_owned());
    match std::fs::read_to_string(&repos) {
        Ok(list) => Ok(Some(list)),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(Fail::Usage(format!("{repos}: {e}"))),
    }
}

const PAUSABLE: [ShipStage; 7] = [
    ShipStage::EvidenceOk,
    ShipStage::SentBack,
    ShipStage::ReviewQueued,
    ShipStage::Posted,
    ShipStage::Merged,
    ShipStage::IssueClosed,
    ShipStage::Refill,
];
const SHIP_EVENTS_MAX: u32 = 1000;
const NOTE_BYTES: usize = 4096;

#[derive(Debug, PartialEq)]
enum Ship<'a> {
    Enrol {
        id: &'a str,
        issue: Option<u32>,
    },
    Events {
        id: Option<&'a str>,
        exceptions: bool,
        limit: u32,
    },
    Owed {
        all: bool,
    },
    Clear(i64),
    Pause {
        stage: ShipStage,
        mode: Mode,
        note: Option<&'a str>,
    },
    Resume(ShipStage),
    Summary {
        since: Option<jiff::Timestamp>,
    },
}

fn ship_cmd<'a>(args: &'a Args, now: &ZonedDateTime) -> Result<Ship<'a>, Fail> {
    let sub = args.positional.first().map_or("", String::as_str);
    let cmd = format!("ship {sub}");
    let arg = args.positional.get(1).map(String::as_str);
    let needed = || arg.ok_or_else(|| Fail::Usage(format!("{cmd} needs its argument")));
    let positive = |flag: &str| {
        args.opt(flag)
            .map(|n| {
                n.parse::<i64>()
                    .ok()
                    .filter(|n| *n > 0)
                    .ok_or_else(|| Fail::Usage(format!("--{flag} must be a positive number")))
            })
            .transpose()
    };
    let stage = || {
        let s = needed()?;
        PAUSABLE
            .into_iter()
            .find(|p| p.as_str() == s)
            .ok_or_else(|| {
                let names: Vec<&str> = PAUSABLE.iter().map(|p| p.as_str()).collect();
                Fail::Usage(format!("{cmd}: {s:?} is not one of {}", names.join(", ")))
            })
    };
    Ok(match sub {
        "enrol" => {
            args.only(&cmd, &["issue"], 2)?;
            let issue = positive("issue")?
                .map(|n| {
                    u32::try_from(n)
                        .ok()
                        .filter(|n| i32::try_from(*n).is_ok())
                        .ok_or_else(|| Fail::Usage(format!("--issue {n} is out of range")))
                })
                .transpose()?;
            Ship::Enrol {
                id: needed()?,
                issue,
            }
        }
        "events" => {
            args.only(&cmd, &["exceptions", "limit"], 2)?;
            Ship::Events {
                id: arg,
                exceptions: args.opt("exceptions").is_some(),
                limit: positive("limit")?.map_or(20, |n| {
                    u32::try_from(n).map_or(SHIP_EVENTS_MAX, |n| n.min(SHIP_EVENTS_MAX))
                }),
            }
        }
        "owed" => {
            args.only(&cmd, &["all", "clear"], 1)?;
            match (args.opt("clear"), args.opt("all")) {
                (Some(_), Some(_)) => return Err(Fail::Usage("--clear takes no --all".to_owned())),
                (Some(id), None) => Ship::Clear(
                    id.parse()
                        .map_err(|_| Fail::Usage("--clear takes an owed deploy's id".to_owned()))?,
                ),
                (None, all) => Ship::Owed { all: all.is_some() },
            }
        }
        "pause" => {
            args.only(&cmd, &["note", "off"], 2)?;
            let note = args.opt("note");
            if note.is_some_and(|n| n.is_empty() || n.len() > NOTE_BYTES) {
                return Err(Fail::Usage(format!("--note is 1 to {NOTE_BYTES} bytes")));
            }
            Ship::Pause {
                stage: stage()?,
                mode: if args.opt("off").is_some() {
                    Mode::Off
                } else {
                    Mode::DryRun
                },
                note,
            }
        }
        "resume" => {
            args.only(&cmd, &[], 2)?;
            Ship::Resume(stage()?)
        }
        "summary" => {
            args.only(&cmd, &["since"], 1)?;
            Ship::Summary {
                since: args
                    .opt("since")
                    .map(|s| since(s, now).map_err(|e| Fail::Usage(format!("--since {s:?}: {e}"))))
                    .transpose()?,
            }
        }
        _ => {
            return Err(Fail::Usage(format!(
                "{sub:?}: ship takes enrol, events, owed, pause, resume or summary"
            )));
        }
    })
}

fn since(spec: &str, now: &ZonedDateTime) -> Result<jiff::Timestamp, String> {
    if spec.len() != 5 || spec.as_bytes().get(2) != Some(&b':') {
        return spec
            .parse()
            .map_err(|_| "neither HH:MM nor RFC 3339 with an offset".to_owned());
    }
    let t = jiff::civil::Time::strptime("%H:%M", spec).map_err(|e| e.to_string())?;
    let zoned = |d: jiff::civil::Date| {
        d.at(t.hour(), t.minute(), 0, 0)
            .to_zoned_datetime(now.time_zone().clone())
            .map(|z| z.timestamp())
            .map_err(|e| e.to_string())
    };
    let today = zoned(now.date())?;
    if today <= now.timestamp() {
        return Ok(today);
    }
    zoned(now.date().yesterday().map_err(|e| e.to_string())?)
}

fn ship(store: &mut Store, args: &Args) -> Result<Vec<Value>, Fail> {
    let cmd = ship_cmd(args, &ZonedDateTime::now())?;
    let repos = match cmd {
        Ship::Enrol { .. } => repo_list()?,
        _ => None,
    };
    run_ship(store, &cmd, repos.as_deref())
}

fn run_ship(store: &mut Store, cmd: &Ship<'_>, repos: Option<&str>) -> Result<Vec<Value>, Fail> {
    ledger(store, cmd, repos).map_err(|e| match e {
        Fail::Queue(QueueError::Db { code, message }) if code == "42501" => Fail::Refused(format!(
            "{message}: the role this connects as lacks the ledger grant this needs"
        )),
        e => e,
    })
}

fn ledger(store: &mut Store, cmd: &Ship<'_>, repos: Option<&str>) -> Result<Vec<Value>, Fail> {
    let ledger = store.tx(|tx| {
        Ok(tx
            .query_one("SELECT to_regclass('ship_switches') IS NOT NULL", &[])?
            .try_get::<_, bool>(0)?)
    })?;
    if !ledger {
        return Err(Fail::Refused(
            "the queue has no shipper tables (migration 32)".to_owned(),
        ));
    }
    Ok(match *cmd {
        Ship::Enrol { id, issue } => vec![enrol(store, id, issue, repos)?],
        Ship::Events {
            id,
            exceptions: false,
            limit,
        } => store.ship_events(id, limit)?.iter().map(event).collect(),
        Ship::Events { id, limit, .. } => open_events(store, id, limit)?,
        Ship::Owed { all } => {
            let mut hosts: BTreeMap<String, Vec<Value>> = BTreeMap::new();
            for o in store.ship_owed(!all)? {
                hosts.entry(o.host).or_default().push(json!({
                    "id": o.id, "at": o.at, "task": o.task_id, "pr": o.pr, "head": o.head, "cleared": o.cleared,
                }));
            }
            hosts
                .into_iter()
                .map(|(host, owed)| json!({ "host": host, "owed": owed }))
                .collect()
        }
        Ship::Clear(id) => {
            if !store.ship_clear_owed(id)? {
                return Err(Fail::Refused(format!(
                    "no owed deploy {id} still open: none, or cleared already"
                )));
            }
            vec![json!({ "cleared": id })]
        }
        Ship::Pause { stage, mode, note } => {
            let paused = store.tx(|tx| {
                let resumable: bool = tx
                    .query_one(
                        "SELECT has_table_privilege('ship_switches', 'SELECT') \
                         AND has_table_privilege('ship_switches', 'DELETE')",
                        &[],
                    )?
                    .try_get(0)?;
                if !resumable {
                    return Ok(false);
                }
                tx.execute(
                    "INSERT INTO ship_switches (stage, mode, note) VALUES ($1, $2, $3)",
                    &[&stage.as_str(), &mode.as_str(), &note],
                )?;
                Ok(true)
            });
            match paused {
                Ok(false) => {
                    return Err(Fail::Refused(format!(
                        "{} not paused: the role this connects as could not resume it (it lacks SELECT or DELETE \
                         on ship_switches)",
                        stage.as_str()
                    )));
                }
                Err(QueueError::Db { code, .. }) if code == "23505" => {
                    return Err(Fail::Refused(format!(
                        "{} is paused already: resume it first",
                        stage.as_str()
                    )));
                }
                r => r?,
            };
            vec![json!({ "stage": stage.as_str(), "mode": mode.as_str(), "note": note })]
        }
        Ship::Resume(stage) => {
            let removed = store.tx(|tx| {
                Ok(tx.execute(
                    "DELETE FROM ship_switches WHERE stage = $1",
                    &[&stage.as_str()],
                )?)
            })?;
            vec![json!({ "stage": stage.as_str(), "resumed": removed == 1 })]
        }
        Ship::Summary { since } => vec![summary(store, since)?],
    })
}

fn enrol(
    store: &mut Store,
    id: &str,
    issue: Option<u32>,
    repos: Option<&str>,
) -> Result<Value, Fail> {
    let task = store
        .task(id)?
        .ok_or_else(|| QueueError::NotFound(id.to_owned()))?;
    let field = |k: &str| task.get(k).and_then(Value::as_str);
    let (Some(task_id), Some(url)) = (field("task"), field("repo")) else {
        return Err(Fail::Refused(format!(
            "{id}: the queue shows no task and repository"
        )));
    };
    if task.get("session") != Some(&Value::Bool(true)) {
        return Err(Fail::Refused(format!(
            "{task_id} is a one-shot task: only a session is enrolled"
        )));
    }
    if let Some(settled @ ("succeeded" | "failed" | "cancelled")) = field("status") {
        return Err(Fail::Refused(format!(
            "{task_id} is {settled}: only a live session is enrolled"
        )));
    }
    if let Some(list) = repos {
        listed(url, list).map_err(Fail::Refused)?;
    }
    let (owner, name) = github_repo(url)
        .ok_or_else(|| Fail::Refused(format!("{url:?} is not a GitHub repository")))?;
    let row = store.ship_enrol(task_id, &format!("{owner}/{name}"), issue)?;
    if issue.is_some() && row.issue != issue {
        return Err(Fail::Refused(format!(
            "{task_id} is enrolled already for {}, not {}",
            issue_name(row.issue),
            issue_name(issue)
        )));
    }
    Ok(ship_task(&row))
}

fn summary(store: &mut Store, since: Option<jiff::Timestamp>) -> Result<Value, Fail> {
    let from = since.map_or_else(|| "-infinity".to_owned(), |t| t.to_string());
    let row = store.tx(|tx| {
        Ok(tx.query_one(
            "SELECT \
               (SELECT coalesce(jsonb_object_agg(stage, n), '{}') FROM \
                 (SELECT stage, count(*) AS n FROM ship_events WHERE at >= $1::text::timestamptz GROUP BY stage) c), \
               (SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY wait_ms) / 1000 FROM ship_events \
                 WHERE stage = 'review_started' AND NOT dry_run AND at >= $1::text::timestamptz), \
               (SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY coalesce(e.round, (SELECT max(p.round) \
                 FROM ship_events p WHERE p.task_id = e.task_id AND p.id < e.id), 0)) FROM ship_events e \
                 WHERE e.stage = 'merged' AND NOT e.dry_run AND e.at >= $1::text::timestamptz)",
            &[&from],
        )?)
    })?;
    let col = |i: usize| row.try_get::<_, Option<Value>>(i).map_err(QueueError::from);
    let num = |i: usize| row.try_get::<_, Option<f64>>(i).map_err(QueueError::from);
    Ok(json!({
        "since": since.map(|t| t.to_string()),
        "events": col(0)?,
        "review_wait_median_s": num(1)?,
        "merged_rounds_median": num(2)?,
    }))
}

fn issue_name(issue: Option<u32>) -> String {
    issue.map_or_else(|| "no issue".to_owned(), |n| format!("issue {n}"))
}

fn open_events(store: &mut Store, id: Option<&str>, limit: u32) -> Result<Vec<Value>, Fail> {
    let open: Vec<(String, String)> = store.tx(|tx| {
        tx.query(
            "SELECT task_id, state FROM ship_tasks WHERE state IN ('exception', 'merge_ready') \
             AND ($1::text IS NULL OR task_id = $1)",
            &[&id],
        )?
        .iter()
        .map(|r| Ok((r.try_get(0)?, r.try_get(1)?)))
        .collect()
    })?;
    let mut latest = Vec::new();
    for (task, state) in open {
        for row in store.ship_events(Some(&task), 1)? {
            let mut line = event(&row);
            if let Some(fields) = line.as_object_mut() {
                fields.insert("state".to_owned(), json!(state));
            }
            latest.push((row.id, line));
        }
    }
    latest.sort_by_key(|(id, _)| std::cmp::Reverse(*id));
    Ok(latest
        .into_iter()
        .take(usize::try_from(limit).unwrap_or(usize::MAX))
        .map(|(_, line)| line)
        .collect())
}

fn event(e: &ShipEventRow) -> Value {
    json!({
        "id": e.id, "at": e.at, "task": e.task_id, "stage": e.stage.as_str(), "pr": e.pr, "head": e.head,
        "round": e.round, "grade": e.grade, "criteria": e.criteria, "detail": e.detail, "dry_run": e.dry_run,
        "wait_ms": e.wait_ms,
    })
}

fn ship_task(t: &ShipTask) -> Value {
    json!({
        "task": t.task_id, "repo": t.repo, "issue": t.issue, "state": t.state.as_str(), "round": t.round,
        "pr": t.pr, "head": t.head,
    })
}

/// `sessions`: the queue's summaries, each with its pull request, filtered and recorded as its flags ask.
fn sessions(store: &mut Store, args: &Args) -> Result<(), Fail> {
    let limit = args.opt("limit").map_or(Ok(20), |n| {
        n.parse::<i64>()
            .ok()
            .filter(|n| *n > 0)
            .ok_or_else(|| Fail::Usage("--limit must be a positive number".to_owned()))
    })?;
    let report = args.opt("report").map(std::path::Path::new);
    let reported = match report {
        None => BTreeMap::new(),
        Some(f) => match std::fs::read_to_string(f) {
            Ok(s) => read_reported(&s),
            Err(e) if e.kind() == io::ErrorKind::NotFound => BTreeMap::new(),
            Err(e) => return Err(Fail::Usage(format!("--report {}: {e}", f.display()))),
        },
    };
    let now = jiff::Timestamp::now();
    for summary in store.session_summaries(args.positional.first().map(String::as_str), limit)? {
        let Some(f) = report else {
            let summary = with_pull(summary);
            if args.opt("merged").is_some() && !merged(&summary) {
                continue;
            }
            println!("{summary}");
            continue;
        };
        if !out_of_the_pool(&summary) {
            continue;
        }
        // a reported session is asked again: it may since have merged another pull request from its branch
        let pulls = match pulls(&summary) {
            Ok(p) => p,
            Err(e) => {
                eprintln!(
                    "exec-pool: {}: {e}",
                    summary.get("task").unwrap_or(&Value::Null)
                );
                continue;
            }
        };
        let task = summary
            .get("task")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_owned();
        let prior = reported.get(&task);
        let unseen = no_pr_line(&summary, &pulls, prior, now);
        for (line, records) in report_lines(&summary, &pulls, prior)
            .into_iter()
            .chain(unseen)
        {
            use std::io::Write as _;
            std::fs::OpenOptions::new()
                .create(true)
                .append(true)
                .open(f)
                .and_then(|mut f| records.iter().try_for_each(|r| writeln!(f, "{r}")))
                .map_err(|e| Fail::Usage(format!("--report {}: {e}", f.display())))?;
            // recorded before it is logged: a lost line, not one counted twice
            println!("{line}");
        }
    }
    Ok(())
}

/// What a report file records of one session: a bare `task` line (all a binary from before per-PR lines wrote), and
/// a `task NUMBER COST` line per pull request reported, COST the `cost_usd` its line logged (`-` for none).
#[derive(Debug, Default, PartialEq)]
struct Reported {
    bare: bool,
    no_pr: bool,
    prs: BTreeSet<u64>,
    cost_usd: f64,
    unpriced: bool,
}

fn read_reported(text: &str) -> BTreeMap<String, Reported> {
    let mut all: BTreeMap<String, Reported> = BTreeMap::new();
    for line in text.lines() {
        let mut words = line.split_whitespace();
        let Some(task) = words.next() else { continue };
        let (second, third) = (words.next(), words.next());
        if let (NO_PR, Some(flagged), None) = (task, second, third) {
            all.entry(flagged.to_owned()).or_default().no_pr = true;
            continue;
        }
        let r = all.entry(task.to_owned()).or_default();
        match (second.and_then(|n| n.parse().ok()), third) {
            (Some(n), Some(cost)) => {
                r.prs.insert(n);
                match cost.parse::<f64>() {
                    Ok(c) => r.cost_usd += c,
                    Err(_) => r.unpriced = true,
                }
            }
            _ => r.bare = true,
        }
    }
    all
}

/// The report's lines for a session out of the pool, one per merged pull request of `pulls` (its branch's, oldest
/// first) that `prior` has not recorded, each with the records to append for it. The first line of a session is
/// today's summary with `pr` and `rescued`.
fn report_lines(
    summary: &Value,
    pulls: &[Value],
    prior: Option<&Reported>,
) -> Vec<(Value, Vec<String>)> {
    let task = summary["task"].as_str().unwrap_or_default();
    let newest = pulls.last().map(|p| &p["number"]);
    let mut merged_prs = pulls.iter().filter(|p| p["state"] == "merged");
    let mut earlier: Vec<u64> = prior
        .map(|r| r.prs.iter().copied().collect())
        .unwrap_or_default();
    // a bare line alone is from a binary before per-PR lines: taken as the oldest merged one, its cost not kept
    let legacy = prior.is_some_and(|r| r.bare && r.prs.is_empty());
    let mut assumed = None;
    if legacy {
        assumed = merged_prs.next().and_then(|p| p["number"].as_u64());
        earlier.extend(assumed);
    }
    let mut logged = prior.map_or(0.0, |r| r.cost_usd);
    let mut unpriced = legacy || prior.is_some_and(|r| r.unpriced);
    let mut lines = Vec::new();
    for pr in merged_prs {
        let Some(number) = pr["number"].as_u64() else {
            continue;
        };
        if earlier.contains(&number) {
            continue;
        }
        let mut line = summary.clone();
        let rescued = if Some(&pr["number"]) == newest {
            rescued(pr, summary.get("head").unwrap_or(&Value::Null))
        } else {
            Value::Null
        };
        let mut records = Vec::new();
        if let Some(fields) = line.as_object_mut() {
            fields.insert("pr".to_owned(), pr.clone());
            fields.insert("rescued".to_owned(), rescued);
            // cost: a session's first line carries all of it so far, each later one only what was added since
            if !earlier.is_empty() {
                let cost = fields.get("cost_usd").and_then(Value::as_f64);
                match cost {
                    Some(c) if !unpriced => {
                        let added = ((c - logged) * 1e6).round().max(0.0) / 1e6 + 0.0;
                        fields.insert("cost_usd".to_owned(), json!(added));
                    }
                    Some(_) => {
                        fields.remove("cost_usd");
                    }
                    None => {}
                }
                fields.insert("cost_shared_with".to_owned(), json!(earlier));
            }
        }
        if earlier.is_empty() {
            records.push(task.to_owned());
        }
        if let Some(n) = assumed.take() {
            records.push(format!("{task} {n} -"));
        }
        if let Some(c) = line.get("cost_usd").and_then(Value::as_f64) {
            logged += c;
            records.push(format!("{task} {number} {c}"));
        } else {
            unpriced = true;
            records.push(format!("{task} {number} -"));
        }
        earlier.push(number);
        lines.push((line, records));
    }
    lines
}

const NO_PR: &str = "no_pr";
const NO_PR_AFTER: jiff::SignedDuration = jiff::SignedDuration::from_mins(30);

fn no_pr_line(
    summary: &Value,
    pulls: &[Value],
    prior: Option<&Reported>,
    now: jiff::Timestamp,
) -> Option<(Value, Vec<String>)> {
    let task = summary["task"].as_str()?;
    let since = summary["changed_at"]
        .as_str()?
        .parse::<jiff::Timestamp>()
        .ok()?;
    let pushed = summary["head"].as_str().is_some_and(|h| !h.is_empty());
    let long = now.duration_since(since) > NO_PR_AFTER;
    if !pulls.is_empty()
        || !pushed
        || !long
        || !out_of_the_pool(summary)
        || prior.is_some_and(|r| r.no_pr)
    {
        return None;
    }
    let mut line = summary.clone();
    let fields = line.as_object_mut()?;
    fields.insert("pr".to_owned(), Value::Null);
    fields.insert("reason".to_owned(), json!(NO_PR));
    Some((line, vec![format!("{NO_PR} {task}")]))
}

/// Whether a session's summary shows it neither in a slot nor queued for one: what it cost is what it will have
/// cost unless it is woken again.
fn out_of_the_pool(summary: &Value) -> bool {
    !matches!(
        summary["state"].as_str(),
        Some("queued" | "leased" | "running" | "checkpointing") | None
    )
}

fn merged(summary: &Value) -> bool {
    summary.pointer("/pr/state").and_then(Value::as_str) == Some("merged")
}

/// `(owner, name)` of a GitHub repository as `submit --repo` names it; `None` for any other host or shape.
fn github_repo(url: &str) -> Option<(&str, &str)> {
    let path = [
        "https://github.com/",
        "ssh://git@github.com/",
        "git@github.com:",
    ]
    .iter()
    .find_map(|p| url.strip_prefix(p))?;
    let path = path.trim_end_matches('/');
    let path = path.strip_suffix(".git").unwrap_or(path);
    let (owner, name) = path.split_once('/')?;
    let ok = |s: &str| {
        !s.is_empty()
            && !s.starts_with('.')
            && s.bytes()
                .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_' | b'.'))
    };
    (ok(owner) && ok(name)).then_some((owner, name))
}

/// Whether the slot proxy lets a task reach `repo`: a GitHub repository named in `list`, as its regex matches (case
/// aside). Refused here, a start is not left to fail at prepare, where git cannot read through the proxy.
fn listed(repo: &str, list: &str) -> Result<(), String> {
    let refused = || {
        format!(
            "--repo {repo:?} is not in the execution pool's repository list (homelab.execPool.repos, {REPOS}): add it there and deploy the pool's hosts"
        )
    };
    let (owner, name) = github_repo(repo).ok_or_else(refused)?;
    let want = format!("{owner}/{name}");
    list.lines()
        .map(str::trim)
        .any(|l| l.eq_ignore_ascii_case(&want))
        .then_some(())
        .ok_or_else(refused)
}

/// The pull requests of a GitHub `pulls?head=…&state=all` listing, oldest first: each one's number, state (merged
/// once it has a merge time), merge time and head commit.
fn pulls_of(listing: &Value) -> Result<Vec<Value>, String> {
    let mut pulls: Vec<&Value> = listing
        .as_array()
        .ok_or_else(|| format!("GitHub answered {listing}"))?
        .iter()
        .collect();
    pulls.sort_by_key(|p| p["number"].as_u64());
    Ok(pulls
        .into_iter()
        .map(|p| {
            let merged_at = &p["merged_at"];
            json!({
                "number": p["number"],
                "state": if merged_at.is_string() { "merged" } else { p["state"].as_str().unwrap_or("unknown") },
                "merged_at": merged_at,
                "url": p["html_url"],
                "head": p.pointer("/head/sha").cloned().unwrap_or(Value::Null),
            })
        })
        .collect())
}

/// The pull requests of a summary's branch `pool/<task>` as `gh api` on this host finds them, oldest first; the error
/// says why they could not be told: no GitHub repository, no gh, or a refused call.
fn pulls(summary: &Value) -> Result<Vec<Value>, String> {
    let task = summary
        .get("task")
        .and_then(Value::as_str)
        .unwrap_or_default();
    // never the branch the session reported: one naming another's would take that pull request
    let branch = format!("pool/{task}");
    summary
        .get("repo")
        .and_then(Value::as_str)
        .and_then(github_repo)
        .ok_or_else(|| "not a GitHub repository".to_owned())
        .and_then(|(owner, name)| {
            let out = std::process::Command::new("gh")
                .args(["api", "-X", "GET", &format!("repos/{owner}/{name}/pulls")])
                .args(["-f", &format!("head={owner}:{branch}"), "-f", "state=all"])
                .stdin(std::process::Stdio::null())
                .output()
                .map_err(|e| format!("gh: {e}"))?;
            if !out.status.success() {
                let err = String::from_utf8_lossy(&out.stderr);
                return Err(format!("gh api: {}", err.trim()));
            }
            serde_json::from_slice(&out.stdout)
                .map_err(|e| format!("gh api: {e}"))
                .and_then(|v| pulls_of(&v))
        })
}

/// `summary` with `pr`, its branch's newest pull request, and `pr_error` when [`pulls`] could not tell.
fn with_pull(mut summary: Value) -> Value {
    let found = pulls(&summary).map(|mut p| p.pop().unwrap_or(Value::Null));
    if let Some(fields) = summary.as_object_mut() {
        match found {
            Ok(pr) => {
                let rescued = rescued(&pr, fields.get("head").unwrap_or(&Value::Null));
                fields.insert("pr".to_owned(), pr);
                fields.insert("rescued".to_owned(), rescued);
            }
            Err(e) => {
                fields.insert("pr".to_owned(), Value::Null);
                fields.insert("pr_error".to_owned(), Value::String(e));
            }
        }
    }
    summary
}

/// Whether a merged pull request was finished by someone else than the task: its head is not the commit the task
/// pushed. Null unless it merged and the runner recorded that commit.
fn rescued(pr: &Value, pushed: &Value) -> Value {
    match (pr["state"].as_str(), pr["head"].as_str(), pushed.as_str()) {
        (Some("merged"), Some(merged), Some(pushed)) => Value::Bool(merged != pushed),
        _ => Value::Null,
    }
}

fn timeout(args: &Args) -> Result<Option<Duration>, Fail> {
    args.opt("timeout")
        .map(|n| {
            n.parse()
                .map(Duration::from_secs)
                .map_err(|_| Fail::Usage("--timeout must be a number of seconds".to_owned()))
        })
        .transpose()
}

fn id(args: &Args) -> Result<&str, Fail> {
    args.positional
        .first()
        .map(String::as_str)
        .ok_or_else(|| Fail::Usage("an ID is required".to_owned()))
}

fn shown(store: &mut Store, id: &str) -> Result<Value, Fail> {
    Ok(store
        .result(id)?
        .ok_or_else(|| QueueError::NotFound(id.to_owned()))?)
}

/// Prints turn `turn`'s log (the last one's: `None`), what is new of it at each read when `follow`, and the turns
/// after it while following the last, until the task is neither queued nor running; notes on stderr what the queue
/// no longer holds.
fn logs(store: &mut Store, id: &str, turn: Option<u32>, follow: bool) -> Result<(), Fail> {
    // the turn shown, by its lease epoch, and the offset printed up to
    let mut shown: Option<(u64, u64)> = None;
    loop {
        let found = match store.logs(id, turn) {
            Ok(l) => l,
            Err(QueueError::Unavailable(e) | QueueError::OutcomeUnknown(e)) if follow => {
                eprintln!("exec-pool: {e}; waiting");
                thread::sleep(FOLLOW_POLL);
                continue;
            }
            Err(e) => return Err(e.into()),
        };
        if let Some(t) = &found.turn {
            let from = match shown {
                Some((epoch, at)) if epoch == t.lease_epoch => at,
                _ => {
                    eprintln!(
                        "exec-pool: turn {} of {} (lease epoch {}){}",
                        t.turn,
                        t.turns,
                        t.lease_epoch,
                        if t.live { ", running" } else { "" }
                    );
                    0
                }
            };
            if t.start > from {
                eprintln!(
                    "exec-pool: [{} bytes before this are not kept]",
                    t.start.saturating_sub(from)
                );
            }
            let skip = usize::try_from(from.saturating_sub(t.start)).unwrap_or(usize::MAX);
            let new = t.log.get(skip..).unwrap_or_default();
            io::Write::write_all(&mut io::stdout(), new)
                .and_then(|()| io::Write::flush(&mut io::stdout()))
                .map_err(|e| Fail::Usage(format!("stdout: {e}")))?;
            let end = t
                .start
                .saturating_add(u64::try_from(t.log.len()).unwrap_or(u64::MAX));
            shown = Some((t.lease_epoch, end.max(from)));
        }
        let more = match (&found.turn, turn) {
            (Some(t), Some(_)) => t.live,
            _ => found.pending,
        };
        if !follow || !more {
            if found.turn.is_none() {
                eprintln!("exec-pool: no turn of {id} has logged yet");
            }
            return Ok(());
        }
        thread::sleep(FOLLOW_POLL);
    }
}

/// The session's turn once it runs, where its pane is: host, slot and the agent's name in that host's Herdr.
fn attached(store: &mut Store, id: &str, timeout: Duration) -> Result<Value, Fail> {
    let start = Instant::now();
    loop {
        let v = store
            .task(id)?
            .ok_or_else(|| QueueError::NotFound(id.to_owned()))?;
        let at = |k: &str| v.get(k).and_then(Value::as_str);
        if let (Some("running"), Some(host), Some(slot), Some(task)) =
            (at("status"), at("host"), at("slot"), at("task"))
        {
            let agent = pane::agent_name(task);
            return Ok(json!({
                "task": task, "host": host, "slot": slot, "agent": agent,
                "open": format!("herdr --machine {host} agent get {agent}"),
            }));
        }
        if start.elapsed() >= timeout {
            return Err(Fail::TimedOut(v));
        }
        thread::sleep(POLL);
    }
}

/// Polls until the task is settled and its result recorded, or [`RECORD_GRACE`] after the settle (or at the
/// timeout, once settled); an unavailable database is waited out like the task.
fn wait(store: &mut Store, id: &str, timeout: Option<Duration>) -> Result<Value, Fail> {
    let start = Instant::now();
    let mut settled_at = None;
    let mut last = Value::Null;
    loop {
        match shown(store, id) {
            Ok(v) => {
                let settled = v
                    .get("status")
                    .and_then(Value::as_str)
                    .is_some_and(|s| SETTLED.contains(&s));
                if settled && settled_at.is_none() {
                    settled_at = Some(Instant::now());
                }
                let out_of_time = timeout.is_some_and(|t| start.elapsed() >= t);
                if settled_at.is_some_and(|t| {
                    v.get("result").is_some_and(|r| !r.is_null())
                        || t.elapsed() >= RECORD_GRACE
                        || out_of_time
                }) {
                    return Ok(v);
                }
                if !settled {
                    settled_at = None;
                }
                last = v;
            }
            // a read: an unknown commit changed nothing
            Err(Fail::Queue(QueueError::Unavailable(e) | QueueError::OutcomeUnknown(e))) => {
                eprintln!("exec-pool: {e}; waiting");
            }
            Err(e) => return Err(e),
        }
        let left = timeout.map_or(POLL, |t| t.saturating_sub(start.elapsed()));
        if left.is_zero() {
            return Err(Fail::TimedOut(last));
        }
        thread::sleep(left.min(POLL));
    }
}

fn main() -> ExitCode {
    let cli: Vec<String> = std::env::args().skip(1).collect();
    let outcome = (|| {
        let (cmd, rest) = cli
            .split_first()
            .ok_or_else(|| Fail::Usage("no command".to_owned()))?;
        let args = Args::parse(rest)?;
        let conninfo = std::env::var("EXEC_POOL_DB").unwrap_or_else(|_| DB.to_owned());
        // a unit's db-password credential (LoadCredential), as exec-pool-runner's: another host's queue over TCP
        let password = std::env::var_os("CREDENTIALS_DIRECTORY")
            .map(|dir| std::path::Path::new(&dir).join("db-password"))
            .filter(|p| p.exists())
            .map(|p| {
                std::fs::read(&p).map_err(|e| Fail::Usage(format!("db-password credential: {e}")))
            })
            .transpose()?;
        let mut store = match password {
            Some(pw) => Store::open_remote(&conninfo, pw.strip_suffix(b"\n").unwrap_or(&pw))?,
            None => Store::open(&conninfo)?,
        };
        run(cmd, &args, &mut store)
    })();
    match outcome {
        Ok(()) => ExitCode::SUCCESS,
        Err(Fail::Usage(m)) => {
            eprintln!("exec-pool: {m}\n{USAGE}");
            ExitCode::from(2)
        }
        Err(Fail::Refused(m)) => {
            eprintln!("exec-pool: {m}");
            ExitCode::from(1)
        }
        Err(Fail::TimedOut(last)) => {
            println!("{last}");
            eprintln!("exec-pool: not settled in time (--timeout, or check's --wait)");
            ExitCode::from(124)
        }
        Err(Fail::Queue(e)) => {
            eprintln!("exec-pool: {e}");
            ExitCode::from(match e {
                QueueError::Unavailable(_) => 75,
                QueueError::OutcomeUnknown(_) => 3,
                _ => 1,
            })
        }
    }
}

#[cfg(test)]
mod tests {
    #![allow(
        clippy::unwrap_used,
        clippy::panic,
        clippy::indexing_slicing,
        clippy::arithmetic_side_effects,
        reason = "a failure is the test failing"
    )]

    use super::*;

    fn args(a: &[&str]) -> Args {
        let v: Vec<String> = a.iter().map(|s| (*s).to_owned()).collect();
        Args::parse(&v).unwrap_or_else(|_| panic!("parse {a:?}"))
    }

    fn spec(a: &[&str]) -> Result<TaskSpec, String> {
        task_spec("submit", &args(a)).map_err(|e| match e {
            Fail::Usage(m) | Fail::Refused(m) => m,
            Fail::Queue(e) => e.to_string(),
            Fail::TimedOut(v) => v.to_string(),
        })
    }

    #[test]
    fn quota_assignments_are_explicit_bounded_and_part_of_the_submission_key() {
        let file =
            std::env::temp_dir().join(format!("exec-pool-quota-cli-{}.json", std::process::id()));
        let filename = file.to_str().unwrap();
        let mut flags = BASE.to_vec();
        flags.extend(["--quota-file", filename]);
        std::fs::write(
            &file,
            r#"{"account":"shared","class":"implementation","estimatedTokens":100}"#,
        )
        .unwrap();
        assert!(spec(&flags).unwrap_err().contains("explicit --model"));
        flags.extend(["--model", "sonnet"]);
        let first = spec(&flags).unwrap();
        let assignment = first.quota.as_ref().unwrap();
        assert_eq!(assignment.account, "shared");
        assert_eq!(assignment.round, 1);
        assert_eq!(assignment.risk, None);
        assert_eq!(spec(&flags).unwrap().idempotency_key, first.idempotency_key);
        std::fs::write(
            &file,
            r#"{"account":"shared","class":"implementation","estimatedTokens":101}"#,
        )
        .unwrap();
        assert_ne!(spec(&flags).unwrap().idempotency_key, first.idempotency_key);
        std::fs::write(&file, r#"{"account":"shared","class":"implementation","estimatedTokens":100,"apiKey":"forbidden"}"#).unwrap();
        assert!(spec(&flags).unwrap_err().contains("unknown field"));
        std::fs::write(&file, " ".repeat(16_385)).unwrap();
        assert!(spec(&flags).unwrap_err().contains("16 KiB"));
        std::fs::remove_file(file).unwrap();
    }

    const BASE: [&str; 10] = [
        "--agent",
        "claude",
        "--repo",
        "https://github.com/sammasak/nixos-config.git",
        "--rev",
        "abc123",
        "--workdir",
        "pkgs/exec-pool",
        "--prompt",
        "fix the test",
    ];

    fn with(extra: &[&'static str]) -> Vec<&'static str> {
        BASE.iter().chain(extra).copied().collect()
    }

    #[test]
    fn check_takes_its_command_after_a_double_dash_and_no_other_command_does() {
        let head = "881f311ff728f31921f3b7247a467d7a38a70ad1";
        let flags = [
            "--repo",
            "https://github.com/sammasak/nixos-config",
            "--rev",
            head,
            "--gate",
            "check:qa",
            "--timeout",
            "60",
        ];
        let spec = |extra: &[&str]| {
            let all: Vec<&str> = flags.iter().chain(extra).copied().collect();
            check_spec(&args(&all))
                .map(|(_, t, _)| t)
                .map_err(|e| match e {
                    Fail::Usage(m) => m,
                    _ => panic!("not a usage error"),
                })
        };
        let t = spec(&[
            "--",
            "flock",
            "-o",
            "/run/work-locks/heavy-work.lock",
            "--",
            "x",
        ])
        .unwrap();
        assert_eq!(
            t.command.argv[3..],
            ["flock", "-o", "/run/work-locks/heavy-work.lock", "--", "x"]
        );
        assert_eq!(t.command.workdir.as_str(), ".");
        assert_ne!(spec(&[]).unwrap().idempotency_key, t.idempotency_key);
        assert_eq!(
            spec(&[]).unwrap().idempotency_key,
            spec(&[]).unwrap().idempotency_key
        );
        assert!(
            spec(&["--prompt", "p"])
                .unwrap_err()
                .contains("takes no --prompt")
        );
        assert!(
            spec(&["--requires", "Host"])
                .unwrap_err()
                .contains("capability name")
        );
        assert!(
            spec(&["--workdir", "../x"])
                .unwrap_err()
                .contains("--workdir")
        );
        let bad = check_spec(&args(&[
            "--repo",
            "r",
            "--rev",
            head,
            "--gate",
            "qa",
            "--timeout",
            "x",
        ]));
        assert!(matches!(bad, Err(Fail::Usage(m)) if m.contains("--timeout")));
        let other = args(&["x", "--", "true"]);
        assert!(
            matches!(other.only("result", &[], 1), Err(Fail::Usage(m)) if m.contains("after --"))
        );
    }

    #[test]
    fn flags_map_to_a_queued_one_attempt_agent_task() {
        let t = spec(&with(&["--model", "opus"])).unwrap();
        assert_eq!(t.command.agent, Agent::Claude);
        assert_eq!(t.command.argv, ["fix the test", "opus"]);
        assert_eq!(t.command.workdir.as_str(), "pkgs/exec-pool");
        assert_eq!(
            t.source.repo,
            "https://github.com/sammasak/nixos-config.git"
        );
        assert_eq!(t.source.rev, "abc123");
        assert_eq!(t.retry.max_attempts, 1);
        assert!(t.capabilities.is_empty());
        assert_eq!(spec(&BASE).unwrap().command.argv, ["fix the test"]);
    }

    #[test]
    fn the_key_is_derived_from_the_task_unless_given() {
        let a = spec(&BASE).unwrap();
        assert_eq!(spec(&BASE).unwrap(), a);
        assert!(a.idempotency_key.starts_with("cli:"));
        let other = spec(&with(&["--model", "opus"])).unwrap();
        assert_ne!(other.idempotency_key, a.idempotency_key);
        assert_eq!(
            spec(&with(&["--key", "run-2"])).unwrap().idempotency_key,
            "run-2"
        );
    }

    #[test]
    fn each_requires_is_a_capability_of_the_task_and_part_of_its_key() {
        let t = spec(&with(&["--requires", "monitoring", "--requires", "github"])).unwrap();
        assert_eq!(
            t.capabilities,
            BTreeSet::from(["github".to_owned(), "monitoring".to_owned()])
        );
        let plain = spec(&BASE).unwrap();
        assert_ne!(t.idempotency_key, plain.idempotency_key);
        assert_eq!(
            spec(&with(&["--requires", "github", "--requires", "monitoring"]))
                .unwrap()
                .idempotency_key,
            t.idempotency_key
        );
        let session = task_spec("start", &args(&with(&["--requires", "always-on"]))).ok();
        assert_eq!(
            session.map(|s| s.capabilities),
            Some(BTreeSet::from(["always-on".to_owned()]))
        );
        for bad in ["GitHub", "read_only", "-x", ""] {
            let got = spec(&with(&["--requires", bad])).unwrap_err();
            assert!(got.contains("not a capability name"), "{bad:?}: {got}");
        }
        let many: Vec<&str> = BASE
            .iter()
            .copied()
            .chain(
                ["a", "b", "c", "d", "e", "f", "g", "h", "i"]
                    .iter()
                    .flat_map(|n| ["--requires", *n]),
            )
            .collect();
        assert!(spec(&many).unwrap_err().contains("at most 8"));
    }

    fn on_repo(repo: &'static str, extra: &[&'static str]) -> Vec<&'static str> {
        let mut a = with(extra);
        let at = a.iter().position(|f| *f == "--repo").unwrap() + 1;
        a[at] = repo;
        a
    }

    fn paddock(extra: &[&'static str]) -> Vec<&'static str> {
        on_repo("git@github.com:Sammasak/Paddock.git", extra)
    }

    #[test]
    fn a_paddock_task_or_session_requires_paddock() {
        let want = BTreeSet::from(["paddock".to_owned()]);
        assert_eq!(spec(&paddock(&[])).unwrap().capabilities, want);
        let session = task_spec("start", &args(&paddock(&[]))).ok();
        assert_eq!(session.map(|s| s.capabilities), Some(want));
    }

    #[test]
    fn the_implicit_paddock_requirement_keys_like_the_explicit_one() {
        assert_eq!(
            spec(&paddock(&["--requires", "paddock"]))
                .unwrap()
                .idempotency_key,
            spec(&paddock(&[])).unwrap().idempotency_key
        );
    }

    #[test]
    fn no_gpu_leaves_paddock_out_and_keeps_the_unconstrained_key() {
        let anywhere = spec(&paddock(&["--no-gpu"])).unwrap();
        assert!(anywhere.capabilities.is_empty());
        assert_ne!(
            anywhere.idempotency_key,
            spec(&paddock(&[])).unwrap().idempotency_key
        );
        assert_eq!(
            spec(&paddock(&["--no-gpu", "--requires", "github"]))
                .unwrap()
                .capabilities,
            BTreeSet::from(["github".to_owned()])
        );
    }

    #[test]
    fn other_repositories_get_no_paddock_and_refuse_no_gpu() {
        for other in [
            "https://github.com/sammasak/paddock-fork",
            "https://github.com/other/paddock",
            "/srv/git/paddock",
        ] {
            let got = spec(&on_repo(other, &[])).unwrap();
            assert!(got.capabilities.is_empty(), "{other}");
        }
        let got = spec(&with(&["--no-gpu"])).unwrap_err();
        assert!(got.contains("sammasak/paddock tasks only"), "{got}");
    }

    #[test]
    fn an_implicit_ninth_requirement_is_named_in_the_refusal() {
        let eight: Vec<&str> = paddock(&[])
            .into_iter()
            .chain(
                ["a", "b", "c", "d", "e", "f", "g", "h"]
                    .iter()
                    .flat_map(|n| ["--requires", *n]),
            )
            .collect();
        let got = spec(&eight).unwrap_err();
        assert!(
            got.contains("at most 8 --requires, paddock included"),
            "{got}"
        );
    }

    #[test]
    fn a_paddock_task_no_slot_offers_is_refused_naming_no_gpu() {
        let unoffered = || QueueError::Unoffered("no slot offers capability paddock".to_owned());
        match queue_fail(&spec(&paddock(&[])).unwrap(), unoffered()) {
            Fail::Refused(m) => {
                assert!(m.starts_with("no slot offers capability paddock; "), "{m}");
                assert!(m.contains("--no-gpu"), "{m}");
            }
            _ => panic!("not refused"),
        }
        for task in [
            spec(&BASE).unwrap(),
            spec(&paddock(&["--no-gpu", "--requires", "github"])).unwrap(),
        ] {
            assert!(
                matches!(
                    queue_fail(&task, unoffered()),
                    Fail::Queue(QueueError::Unoffered(_))
                ),
                "{}",
                task.source.repo
            );
        }
    }

    #[test]
    fn a_session_supports_claude_and_codex_and_is_keyed_apart_from_its_one_shot() {
        let start = |a: &[&str]| task_spec("start", &args(a)).map_err(|_| ());
        let session = start(&BASE).unwrap();
        assert_eq!(session.command, spec(&BASE).unwrap().command);
        assert_ne!(
            session.idempotency_key,
            spec(&BASE).unwrap().idempotency_key
        );
        let mut codex = BASE.to_vec();
        codex[1] = "codex";
        let codex_session = start(&codex).unwrap();
        assert_eq!(codex_session.command.agent, Agent::Codex);
        assert_ne!(
            codex_session.idempotency_key,
            spec(&codex).unwrap().idempotency_key
        );
        assert!(spec(&codex).is_ok());
        let mut pi = BASE.to_vec();
        pi[1] = "pi";
        assert!(start(&pi).is_err());
    }

    #[test]
    fn a_codex_session_requires_codex_sessions_and_a_one_shot_codex_task_does_not() {
        let mut codex = BASE.to_vec();
        codex[1] = "codex";
        let session = task_spec("start", &args(&codex)).ok().unwrap();
        assert_eq!(
            session.capabilities,
            BTreeSet::from(["codex-sessions".to_owned()])
        );
        assert!(spec(&codex).unwrap().capabilities.is_empty());
        assert!(
            task_spec("start", &args(&BASE))
                .ok()
                .unwrap()
                .capabilities
                .is_empty()
        );
        codex.extend(["--requires", "github"]);
        assert_eq!(
            task_spec("start", &args(&codex)).ok().unwrap().capabilities,
            BTreeSet::from(["codex-sessions".to_owned(), "github".to_owned()])
        );
        let unoffered =
            QueueError::Unoffered("no slot offers capability codex-sessions".to_owned());
        match queue_fail(&session, unoffered) {
            Fail::Refused(m) => assert!(m.contains("homelab.execPool.codexSessions"), "{m}"),
            _ => panic!("not refused"),
        }
    }

    #[test]
    fn the_prompt_file_is_the_prompt_flag() {
        let file = std::env::temp_dir().join(format!("exec-pool-prompt-{}", std::process::id()));
        std::fs::write(&file, "fix the test").unwrap();
        let mut a: Vec<String> = BASE[..8].iter().map(|s| (*s).to_owned()).collect();
        a.extend(["--prompt-file".to_owned(), file.display().to_string()]);
        let got = task_spec(
            "submit",
            &Args::parse(&a).unwrap_or_else(|_| panic!("parse")),
        )
        .ok();
        std::fs::remove_file(&file).unwrap();
        assert_eq!(got, Some(spec(&BASE).unwrap()));
        for (a, want) in [
            (with(&["--prompt-file", "-"]), "one of --prompt"),
            (BASE[..8].to_vec(), "one of --prompt"),
        ] {
            let got = spec(&a).unwrap_err();
            assert!(got.contains(want), "{a:?}: {got}");
        }
    }

    #[test]
    fn a_repository_off_the_pool_s_list_is_refused_naming_the_list() {
        let list = "sammasak/nixos-config\r\n  sammasak/Pi-Harness\n";
        for url in [
            "https://github.com/sammasak/nixos-config.git",
            "ssh://git@github.com/sammasak/nixos-config/",
            "git@github.com:sammasak/pi-harness.git",
        ] {
            assert_eq!(listed(url, list), Ok(()), "{url}");
        }
        for url in [
            "https://github.com/sammasak/paddock.git",
            "https://github.com/other/nixos-config",
            "/srv/git/nixos-config",
        ] {
            let got = listed(url, list).unwrap_err();
            assert!(got.contains("homelab.execPool.repos"), "{url}: {got}");
        }
    }

    /// The newest pull request of a listing, as `with_pull` takes it.
    fn pull_of(listing: &Value) -> Result<Value, String> {
        Ok(pulls_of(listing)?.pop().unwrap_or(Value::Null))
    }

    #[test]
    fn a_session_s_repository_and_pull_request_are_read_from_what_github_lists() {
        for url in [
            "https://github.com/sammasak/nixos-config.git",
            "https://github.com/sammasak/nixos-config",
            "git@github.com:sammasak/nixos-config.git",
            "ssh://git@github.com/sammasak/nixos-config/",
        ] {
            assert_eq!(
                github_repo(url),
                Some(("sammasak", "nixos-config")),
                "{url}"
            );
        }
        for url in [
            "https://gitlab.com/sammasak/nixos-config",
            "https://github.com/sammasak",
            "https://github.com/sammasak/a/b",
            "https://github.com/../x",
            "https://github.com/sammasak/x?y",
            "/srv/git/nixos-config",
        ] {
            assert_eq!(github_repo(url), None, "{url}");
        }
        let listed = json!([
            {"number": 788, "state": "closed", "merged_at": "2026-11-25T06:40:00Z", "html_url": "https://github.com/o/r/pull/788", "head": {"sha": "1f2e"}},
            {"number": 780, "state": "closed", "merged_at": null, "html_url": "https://github.com/o/r/pull/780"}
        ]);
        assert_eq!(
            pull_of(&listed).unwrap(),
            json!({"number": 788, "state": "merged", "merged_at": "2026-11-25T06:40:00Z", "url": "https://github.com/o/r/pull/788", "head": "1f2e"})
        );
        let pr = pull_of(&listed).unwrap();
        assert_eq!(
            rescued(&pr, &json!("1f2e")),
            json!(false),
            "the task's own commit merged"
        );
        assert_eq!(
            rescued(&pr, &json!("0a0a")),
            json!(true),
            "another commit merged"
        );
        assert_eq!(rescued(&pr, &Value::Null), Value::Null, "no head recorded");
        let open = pull_of(&json!([listed[1]])).unwrap();
        assert_eq!(rescued(&open, &json!("1f2e")), Value::Null, "not merged");
        assert_eq!(pull_of(&json!([listed[1]])).unwrap()["state"], "closed");
        assert_eq!(pull_of(&json!([])).unwrap(), Value::Null);
        assert!(pull_of(&json!({"message": "Not Found"})).is_err());
    }

    #[test]
    fn the_report_takes_a_merged_session_once_it_is_out_of_the_pool() {
        let at = |state: &str, pr: Value| json!({"task": "cli-1", "state": state, "pr": pr});
        let merged_pr = json!({"number": 1, "state": "merged"});
        for state in [
            "waiting",
            "needs_review",
            "succeeded",
            "failed",
            "cancelled",
        ] {
            let s = at(state, merged_pr.clone());
            assert!(out_of_the_pool(&s) && merged(&s), "{state}");
        }
        for state in ["queued", "leased", "running", "checkpointing"] {
            assert!(!out_of_the_pool(&at(state, merged_pr.clone())), "{state}");
        }
        assert!(!merged(&at(
            "waiting",
            json!({"number": 1, "state": "open"})
        )));
        assert!(!merged(&at("waiting", Value::Null)));
    }

    /// The report run as `sessions --report` runs it, on `file`'s text: the lines it logs and the text after.
    fn report(file: &str, summary: &Value, pulls: &[Value]) -> (Vec<Value>, String) {
        let reported = read_reported(file);
        let task = summary["task"].as_str().unwrap();
        let mut text = file.to_owned();
        let prior = reported.get(task);
        let now = NOW.parse().unwrap();
        let lines = report_lines(summary, pulls, prior)
            .into_iter()
            .chain(no_pr_line(summary, pulls, prior, now))
            .map(|(line, records)| {
                for r in records {
                    text.push_str(&r);
                    text.push('\n');
                }
                line
            })
            .collect();
        (lines, text)
    }

    fn merged_pull(number: u64, head: &str) -> Value {
        json!({"number": number, "state": "merged", "merged_at": "2026-11-26T00:31:00Z", "url": "u", "head": head})
    }

    fn total(lines: &[Value]) -> f64 {
        lines.iter().filter_map(|l| l["cost_usd"].as_f64()).sum()
    }

    #[test]
    fn a_one_pr_session_logs_today_s_line_once() {
        let summary = json!({"task": "cli-1", "state": "waiting", "cost_usd": 2.0, "head": "aa"});
        let pr = merged_pull(839, "aa");
        let (lines, file) = report("", &summary, std::slice::from_ref(&pr));
        let mut want = summary.clone();
        want["pr"] = pr.clone();
        want["rescued"] = json!(false);
        assert_eq!(lines, [want]);
        assert_eq!(
            lines[0].to_string(),
            r#"{"cost_usd":2.0,"head":"aa","pr":{"head":"aa","merged_at":"2026-11-26T00:31:00Z","number":839,"state":"merged","url":"u"},"rescued":false,"state":"waiting","task":"cli-1"}"#
        );
        assert_eq!(file, "cli-1\ncli-1 839 2\n");
        let (old, same) = report("cli-1\n", &summary, std::slice::from_ref(&pr));
        assert!(old.is_empty(), "reported by a binary before per-PR lines");
        assert_eq!(same, "cli-1\n");
        let (again, same) = report(&file, &summary, &[pr]);
        assert!(again.is_empty(), "{again:?}");
        assert_eq!(same, file);
    }

    #[test]
    fn a_session_s_second_merged_pr_logs_a_line_counting_its_cost_once() {
        let summary = json!({"task": "cli-7", "state": "waiting", "cost_usd": 4.51, "head": "bb"});
        let pulls = [
            merged_pull(839, "aa"),
            json!({"number": 840, "state": "closed", "merged_at": null}),
            merged_pull(847, "bb"),
        ];
        let (lines, file) = report("", &summary, &pulls);
        assert_eq!(lines.len(), 2);
        assert_eq!(lines[0]["pr"]["number"], 839);
        assert_eq!(lines[0]["cost_usd"], 4.51);
        assert_eq!(lines[0]["rescued"], Value::Null, "not the branch's newest");
        assert_eq!(lines[0].get("cost_shared_with"), None);
        assert_eq!(lines[1]["pr"]["number"], 847);
        assert_eq!(lines[1]["cost_shared_with"], json!([839]));
        assert_eq!(lines[1]["rescued"], json!(false));
        assert!((total(&lines) - 4.51).abs() < 1e-9);
        let (again, _) = report(&file, &summary, &pulls);
        assert!(again.is_empty(), "{again:?}");

        let later = json!({"task": "cli-7", "state": "waiting", "cost_usd": 6.01, "head": "cc"});
        let mut more = pulls.to_vec();
        more.push(merged_pull(861, "cc"));
        let (third, file) = report(&file, &later, &more);
        assert_eq!(third.len(), 1);
        assert_eq!(third[0]["pr"]["number"], 861);
        assert_eq!(third[0]["cost_usd"], 1.5, "only what it added since");
        assert_eq!(third[0]["cost_shared_with"], json!([839, 847]));
        assert!(report(&file, &later, &more).0.is_empty());
    }

    #[test]
    fn a_session_reported_before_per_pr_lines_logs_its_next_pr_unpriced() {
        let summary = json!({"task": "cli-7", "state": "waiting", "cost_usd": 4.51, "head": "bb"});
        let pulls = [merged_pull(839, "aa"), merged_pull(847, "bb")];
        let (lines, file) = report("cli-7\n", &summary, &pulls);
        assert_eq!(lines.len(), 1);
        assert_eq!(lines[0]["pr"]["number"], 847);
        assert_eq!(
            lines[0].get("cost_usd"),
            None,
            "its first line's cost went unrecorded"
        );
        assert_eq!(lines[0]["cost_shared_with"], json!([839]));
        assert_eq!(file, "cli-7\ncli-7 839 -\ncli-7 847 -\n");
        assert!(report(&file, &summary, &pulls).0.is_empty());
    }

    #[test]
    fn an_unpriced_one_shot_s_pull_requests_stay_unpriced() {
        let summary = json!({"task": "cli-9", "state": "succeeded", "cost_usd": null});
        let pulls = [merged_pull(5, "aa"), merged_pull(6, "bb")];
        let (lines, file) = report("", &summary, &pulls);
        assert_eq!(lines.len(), 2);
        assert!(lines.iter().all(|l| l["cost_usd"].is_null()));
        assert_eq!(file, "cli-9\ncli-9 5 -\ncli-9 6 -\n");
    }

    fn finished(task: &str, state: &str, minutes: i64, head: Option<&str>) -> Value {
        let now: jiff::Timestamp = NOW.parse().unwrap();
        let at = now
            .checked_sub(jiff::SignedDuration::from_mins(minutes))
            .unwrap();
        let changed_at = at.display_with_offset(jiff::tz::Offset::UTC).to_string();
        json!({"task": task, "state": state, "cost_usd": 1.25, "head": head, "changed_at": changed_at})
    }

    const NOW: &str = "2026-11-26T12:00:00.25Z";

    #[test]
    fn a_pushed_session_with_no_pr_logs_one_no_pr_line() {
        let summary = finished("cli-3", "waiting", 31, Some("aa"));
        let (lines, file) = report("", &summary, &[]);
        let mut want = summary.clone();
        want["pr"] = Value::Null;
        want["reason"] = json!("no_pr");
        assert_eq!(lines, [want]);
        assert_eq!(file, "no_pr cli-3\n");
        let read = read_reported(&file);
        assert!(read["cli-3"].no_pr && read["cli-3"].prs.is_empty() && !read["cli-3"].bare);
        let (again, same) = report(&file, &summary, &[]);
        assert!(again.is_empty(), "{again:?}");
        assert_eq!(same, file);
        for state in ["needs_review", "succeeded", "failed", "cancelled"] {
            let s = finished("cli-3", state, 90, Some("aa"));
            assert_eq!(report("", &s, &[]).0.len(), 1, "{state}");
        }

        let pr = merged_pull(901, "aa");
        let (merged, file) = report(&file, &summary, std::slice::from_ref(&pr));
        assert_eq!(merged.len(), 1);
        assert_eq!(
            merged[0].to_string(),
            r#"{"changed_at":"2026-11-26T11:29:00.25+00:00","cost_usd":1.25,"head":"aa","pr":{"head":"aa","merged_at":"2026-11-26T00:31:00Z","number":901,"state":"merged","url":"u"},"rescued":false,"state":"waiting","task":"cli-3"}"#,
            "today's merged line"
        );
        assert_eq!(file, "no_pr cli-3\ncli-3\ncli-3 901 1.25\n");
        assert!(report(&file, &summary, &[pr]).0.is_empty());
    }

    #[test]
    fn no_no_pr_line_while_a_pr_exists_nothing_was_pushed_or_it_is_recent() {
        let closed =
            json!({"number": 840, "state": "closed", "merged_at": null, "url": "u", "head": "aa"});
        let open =
            json!({"number": 841, "state": "open", "merged_at": null, "url": "u", "head": "aa"});
        let pushed = finished("cli-4", "succeeded", 120, Some("aa"));
        for pulls in [[closed], [open]] {
            let (lines, file) = report("", &pushed, &pulls);
            assert!(lines.is_empty(), "{lines:?}");
            assert_eq!(file, "");
        }
        for summary in [
            finished("cli-4", "succeeded", 120, None),
            finished("cli-4", "succeeded", 120, Some("")),
            finished("cli-4", "waiting", 29, Some("aa")),
            finished("cli-4", "running", 120, Some("aa")),
            finished("cli-4", "queued", 120, Some("aa")),
            json!({"task": "cli-4", "state": "succeeded", "head": "aa"}),
        ] {
            let (lines, file) = report("", &summary, &[]);
            assert!(lines.is_empty(), "{summary}: {lines:?}");
            assert_eq!(file, "", "{summary}");
        }
    }

    #[test]
    fn bad_flags_are_refused() {
        let mut no_rev = BASE.to_vec();
        no_rev.drain(4..6);
        for (a, want) in [
            (no_rev, "--rev is required"),
            (with(&["--modle", "opus"]), "submit takes no --modle"),
            (with(&["--model", "-x"]), "model \"-x\""),
            (with(&["extra"]), "unexpected"),
        ] {
            let got = spec(&a).unwrap_err();
            assert!(got.contains(want), "{a:?}: {got}");
        }
        let mut bad = BASE.to_vec();
        for (i, v, want) in [
            (1, "none", "is not claude"),
            (7, "../x", "--workdir"),
            (7, "/abs", "--workdir"),
            (9, "", "argv"),
        ] {
            let old = std::mem::replace(&mut bad[i], v);
            let got = spec(&bad).unwrap_err();
            assert!(got.contains(want), "{v:?}: {got}");
            bad[i] = old;
        }
    }

    fn pi(extra: &[&'static str]) -> Vec<&'static str> {
        let mut a = with(extra);
        a[1] = "pi";
        a
    }

    #[test]
    fn a_check_is_a_pi_task_s_with_pi_offload_s_budget() {
        let t = spec(&pi(&["--check", "cargo test"])).unwrap();
        assert_eq!(
            t.command.check,
            Some(Check {
                cmd: "cargo test".to_owned(),
                rounds: 3,
                timeout_secs: 900,
            })
        );
        let argv = exec_pool::agent::argv(&t).unwrap().join(" ");
        for part in [
            "pi-offload ",
            " --check cargo test ",
            " --rounds 3 ",
            " --check-timeout 900 ",
            " --model homelab/local ",
            " --project pkgs/exec-pool",
        ] {
            assert!(argv.contains(part), "{part}: {argv}");
        }
        let budget = spec(&pi(&[
            "--check",
            "cargo test",
            "--rounds",
            "8",
            "--check-timeout",
            "3600",
        ]))
        .unwrap();
        assert_eq!(
            budget
                .command
                .check
                .as_ref()
                .map(|c| (c.rounds, c.timeout_secs)),
            Some((8, 3600))
        );
        let least = spec(&pi(&[
            "--check",
            "x",
            "--rounds",
            "1",
            "--check-timeout",
            "1",
        ]))
        .unwrap();
        assert_eq!(
            least
                .command
                .check
                .as_ref()
                .map(|c| (c.rounds, c.timeout_secs)),
            Some((1, 1))
        );
        let plain = spec(&pi(&[])).unwrap();
        assert_eq!(plain.command.check, None);
        assert_ne!(
            t.idempotency_key, plain.idempotency_key,
            "the check is part of the key"
        );
        assert_ne!(budget.idempotency_key, t.idempotency_key);
        let claude = spec(&BASE).unwrap();
        assert_eq!(
            claude.idempotency_key,
            task_key(
                &args(&BASE),
                json!([
                    Agent::Claude,
                    "https://github.com/sammasak/nixos-config.git",
                    "abc123",
                    "pkgs/exec-pool",
                    "fix the test",
                    null
                ]),
                None,
                false
            ),
            "a task without a check keeps its key"
        );
    }

    #[test]
    fn a_bad_check_is_refused_before_the_queue_is_asked() {
        let long = "x".repeat(4097);
        let long: &'static str = Box::leak(long.into_boxed_str());
        for (a, want) in [
            (with(&["--check", "cargo test"]), "a pi task's alone"),
            (
                pi(&["--check", "x", "--model", "homelab/best"]),
                "names no model",
            ),
            (
                {
                    let mut a = with(&["--check", "cargo test"]);
                    a[1] = "codex";
                    a
                },
                "a pi task's alone",
            ),
            (pi(&["--rounds", "2"]), "--rounds needs --check"),
            (
                pi(&["--check-timeout", "60"]),
                "--check-timeout needs --check",
            ),
            (pi(&["--check", ""]), "the command is empty"),
            (pi(&["--check", "  "]), "the command is empty"),
            (pi(&["--check", long]), "over 4096 bytes"),
            (pi(&["--check", "a\0b"]), "NUL"),
            (
                pi(&["--check", "x", "--rounds", "0"]),
                "rounds must be 1 to 8",
            ),
            (
                pi(&["--check", "x", "--rounds", "9"]),
                "rounds must be 1 to 8",
            ),
            (
                pi(&["--check", "x", "--rounds", "three"]),
                "--rounds must be a number",
            ),
            (
                pi(&["--check", "x", "--rounds", "-1"]),
                "--rounds must be a number",
            ),
            (
                pi(&["--check", "x", "--check-timeout", "0"]),
                "1 to 3600 seconds",
            ),
            (
                pi(&["--check", "x", "--check-timeout", "3601"]),
                "1 to 3600 seconds",
            ),
            (
                pi(&["--check", "x", "--check-timeout", "1.5"]),
                "--check-timeout must be a number",
            ),
        ] {
            let got = spec(&a).unwrap_err();
            assert!(got.contains(want), "{a:?}: {got}");
        }
        match task_spec("start", &args(&pi(&["--check", "x"]))) {
            Err(Fail::Usage(m)) => assert!(m.contains("a session supports claude or codex"), "{m}"),
            _ => panic!(
                "no session runs a check: sessions are claude's or codex's, and a check pi's"
            ),
        }
    }

    fn ship_parse(a: &[&str]) -> Result<Ship<'static>, String> {
        let a: &'static Args = Box::leak(Box::new(args(a)));
        let now = "2026-12-02T07:00:00Z"
            .parse::<jiff::Timestamp>()
            .unwrap()
            .to_zoned_datetime(jiff::tz::TimeZone::fixed(jiff::tz::Offset::constant(1)));
        ship_cmd(a, &now).map_err(|e| match e {
            Fail::Usage(m) => format!("usage: {m}"),
            _ => "not a usage error".to_owned(),
        })
    }

    #[test]
    fn ship_flags_are_checked_before_the_queue_is_asked() {
        assert_eq!(
            ship_parse(&["events", "--limit", "100000"]),
            Ok(Ship::Events {
                id: None,
                exceptions: false,
                limit: 1000
            })
        );
        assert_eq!(
            ship_parse(&["events", "t1", "--exceptions"]),
            Ok(Ship::Events {
                id: Some("t1"),
                exceptions: true,
                limit: 20
            })
        );
        assert_eq!(
            ship_parse(&["pause", "merged", "--off", "--note", "owner gate"]),
            Ok(Ship::Pause {
                stage: ShipStage::Merged,
                mode: Mode::Off,
                note: Some("owner gate")
            })
        );
        assert_eq!(
            ship_parse(&["pause", "refill"]),
            Ok(Ship::Pause {
                stage: ShipStage::Refill,
                mode: Mode::DryRun,
                note: None
            })
        );
        assert_eq!(ship_parse(&["owed", "--clear", "7"]), Ok(Ship::Clear(7)));
        assert_eq!(ship_parse(&["owed", "--all"]), Ok(Ship::Owed { all: true }));
        assert_eq!(
            ship_parse(&["enrol", "t1", "--issue", "2147483647"]),
            Ok(Ship::Enrol {
                id: "t1",
                issue: Some(2_147_483_647)
            })
        );
        let note = "x".repeat(NOTE_BYTES + 1);
        for (a, want) in [
            (
                vec!["pause", "merge"],
                "is not one of evidence_ok, sent_back",
            ),
            (vec!["pause", "enrolled"], "is not one of"),
            (vec!["resume", ""], "is not one of"),
            (vec!["pause"], "needs its argument"),
            (vec!["events", "--limit", "0"], "--limit must be a positive"),
            (vec!["events", "--limit", "x"], "--limit must be a positive"),
            (vec!["events", "--limit", ""], "--limit must be a positive"),
            (vec!["summary", "--since", "25:00"], "--since \"25:00\""),
            (vec!["summary", "--since", ""], "neither HH:MM nor RFC 3339"),
            (
                vec!["summary", "--since", "2026-12-01T10:00:00"],
                "neither HH:MM",
            ),
            (
                vec!["enrol", "t1", "--issue", "0"],
                "--issue must be a positive",
            ),
            (vec!["enrol", "t1", "--issue", "2147483648"], "out of range"),
            (vec!["enrol"], "needs its argument"),
            (vec!["owed", "--clear", "x"], "owed deploy's id"),
            (
                vec!["owed", "--clear", "1", "--all"],
                "--clear takes no --all",
            ),
            (vec!["owed", "x"], "unexpected"),
            (vec!["pause", "merged", "--note", ""], "--note is 1 to 4096"),
            (
                vec!["pause", "merged", "--note", &note],
                "--note is 1 to 4096",
            ),
            (vec!["events", "--off"], "ship events takes no --off"),
            (vec!["ship"], "ship takes enrol"),
            (vec![], "ship takes enrol"),
        ] {
            let got = ship_parse(&a).unwrap_err();
            assert!(
                got.starts_with("usage: ") && got.contains(want),
                "{a:?}: {got}"
            );
        }
    }

    #[test]
    fn since_hh_mm_is_the_last_such_time_and_rfc_3339_is_taken_as_given() {
        let since = |s: &str| ship_parse(&["summary", "--since", s]).unwrap();
        let at = |t: &str| Ship::Summary {
            since: Some(t.parse().unwrap()),
        };
        assert_eq!(since("07:30"), at("2026-12-02T06:30:00Z"));
        assert_eq!(since("08:00"), at("2026-12-02T07:00:00Z"));
        assert_eq!(since("23:59"), at("2026-12-01T22:59:00Z"), "yesterday's");
        assert_eq!(
            since("2026-11-30T12:00:00+05:00"),
            at("2026-11-30T07:00:00Z")
        );
        assert_eq!(ship_parse(&["summary"]), Ok(Ship::Summary { since: None }));
    }

    struct Pg {
        root: std::path::PathBuf,
        server: std::process::Child,
    }

    impl Pg {
        fn new(name: &str) -> Self {
            use std::process::{Command as Run, Stdio};
            let root =
                std::env::temp_dir().join(format!("exec-pool-cli-{}-{name}", std::process::id()));
            let _ = std::fs::remove_dir_all(&root);
            std::fs::create_dir_all(&root).unwrap();
            let data = root.join("data");
            let ok = Run::new("initdb")
                .args([
                    "-U",
                    "exec_pool",
                    "--auth=trust",
                    "--no-sync",
                    "-E",
                    "UTF8",
                    "--locale=C",
                    "-D",
                ])
                .arg(&data)
                .stdout(Stdio::null())
                .status()
                .unwrap()
                .success();
            assert!(ok, "initdb failed");
            let server = Run::new("postgres")
                .arg("-D")
                .arg(&data)
                .arg("-k")
                .arg(&root)
                .args(["-c", "listen_addresses=", "-c", "fsync=off"])
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .spawn()
                .unwrap();
            let pg = Self { root, server };
            let deadline = Instant::now() + Duration::from_secs(30);
            while pg.sql("exec_pool").is_err() {
                assert!(Instant::now() < deadline, "postgres did not start");
                thread::sleep(Duration::from_millis(50));
            }
            pg.sql("exec_pool")
                .unwrap()
                .batch_execute(
                    "CREATE ROLE exec_pool_submit LOGIN; CREATE ROLE exec_pool_runner LOGIN; \
                     CREATE ROLE exec_pool_shipper NOLOGIN",
                )
                .unwrap();
            pg
        }

        fn conninfo(&self, user: &str) -> String {
            format!("host={} dbname=postgres user={user}", self.root.display())
        }

        fn sql(&self, user: &str) -> Result<postgres::Client, postgres::Error> {
            postgres::Client::connect(&self.conninfo(user), postgres::NoTls)
        }

        fn store(&self, user: &str) -> Store {
            Store::open(&self.conninfo(user)).unwrap()
        }

        fn ready(&self) -> Store {
            let mut s = self.store("exec_pool");
            s.migrate().unwrap();
            let slot = exec_pool::Slot {
                schema_version: SchemaVersion::CURRENT,
                host: "acer-swift".to_owned(),
                id: "pool1".to_owned(),
                state: exec_pool::SlotState::Idle,
                capabilities: BTreeSet::new(),
                agents: BTreeSet::from([Agent::Claude]),
                pins: Pins::default(),
                reserved: None,
            };
            assert!(s.claim(&slot, 60).unwrap().is_none());
            s
        }
    }

    impl Drop for Pg {
        fn drop(&mut self) {
            let _ = std::process::Command::new("pg_ctl")
                .args(["-m", "immediate", "-w", "stop", "-D"])
                .arg(self.root.join("data"))
                .stdout(std::process::Stdio::null())
                .status();
            let _ = self.server.wait();
            let _ = std::fs::remove_dir_all(&self.root);
        }
    }

    fn ship_on(
        store: &mut Store,
        a: &[&str],
        repos: Option<&str>,
    ) -> Result<Vec<Value>, (u8, String)> {
        let cmd = ship_parse(a).map_err(|m| (2, m))?;
        run_ship(store, &cmd, repos).map_err(|e| match e {
            Fail::Refused(m) => (1, m),
            Fail::Queue(QueueError::Db { code, message }) => (1, format!("{code}: {message}")),
            Fail::Queue(e @ QueueError::Unavailable(_)) => (75, e.to_string()),
            Fail::Queue(e @ QueueError::OutcomeUnknown(_)) => (3, e.to_string()),
            Fail::Queue(e) => (1, e.to_string()),
            Fail::Usage(m) => (2, m),
            Fail::TimedOut(v) => (124, v.to_string()),
        })
    }

    const LIST: &str = "sammasak/nixos-config\n";

    #[test]
    fn a_queue_before_migration_32_has_no_ship_commands() {
        let pg = Pg::new("pre32");
        let mut s = pg.ready();
        s.migrate_down().unwrap();
        for a in [
            &["enrol", "t1"][..],
            &["events"],
            &["owed"],
            &["owed", "--clear", "1"],
            &["pause", "merged"],
            &["resume", "merged"],
            &["summary"],
        ] {
            assert_eq!(
                ship_on(&mut s, a, None),
                Err((
                    1,
                    "the queue has no shipper tables (migration 32)".to_owned()
                )),
                "{a:?}"
            );
        }
    }

    #[test]
    fn only_a_session_of_a_listed_repository_is_enrolled() {
        let pg = Pg::new("enrol");
        let mut s = pg.ready();
        let session = s
            .start_session(
                &task_spec("start", &args(&BASE)).unwrap_or_else(|_| panic!("spec")),
                0,
            )
            .unwrap()
            .0;
        let one_shot = s.submit_task(&spec(&BASE).unwrap(), 0).unwrap().0;
        let want = json!({"task": session, "repo": "sammasak/nixos-config", "issue": 1137, "state": "running",
            "round": 0, "pr": null, "head": null});
        let enrol = ["enrol", session.as_str(), "--issue", "1137"];
        assert_eq!(ship_on(&mut s, &enrol, Some(LIST)), Ok(vec![want.clone()]));
        assert_eq!(
            ship_on(&mut s, &["enrol", &session], None),
            Ok(vec![want]),
            "again: the row it has"
        );
        let (code, m) = ship_on(&mut s, &["enrol", &one_shot], Some(LIST)).unwrap_err();
        assert!(code == 1 && m.contains("is a one-shot task"), "{m}");
        let (code, m) = ship_on(&mut s, &["enrol", "cli-none"], Some(LIST)).unwrap_err();
        assert!(code == 1 && m.contains("cli-none"), "{m}");
        let other = s
            .start_session(
                &task_spec("start", &args(&with(&["--key", "k2"])))
                    .unwrap_or_else(|_| panic!("spec")),
                0,
            )
            .unwrap()
            .0;
        let (code, m) =
            ship_on(&mut s, &["enrol", &other], Some("sammasak/pi-harness\n")).unwrap_err();
        assert!(code == 1 && m.contains("homelab.execPool.repos"), "{m}");
        let (code, m) = ship_on(&mut s, &["enrol", &session, "--issue", "7"], None).unwrap_err();
        assert!(
            code == 1 && m.contains("enrolled already for issue 1137, not issue 7"),
            "{m}"
        );
        s.cancel(&other).unwrap();
        let (code, m) = ship_on(&mut s, &["enrol", &other], Some(LIST)).unwrap_err();
        assert!(code == 1 && m.contains("is cancelled"), "{m}");
    }

    fn seeded(pg: &Pg) -> (Store, String) {
        let mut s = pg.ready();
        let id = s
            .start_session(
                &task_spec("start", &args(&BASE)).unwrap_or_else(|_| panic!("spec")),
                0,
            )
            .unwrap()
            .0;
        s.ship_enrol(&id, "sammasak/nixos-config", None).unwrap();
        pg.sql("exec_pool")
            .unwrap()
            .execute(
                "INSERT INTO ship_events (task_id, stage, round, dry_run, wait_ms) VALUES \
                 ($1, 'review_queued', 0, false, 0), ($1, 'review_started', 0, false, 60000), \
                 ($1, 'merge_ready', 1, false, 0), ($1, 'review_started', 1, false, 180000), \
                 ($1, 'exception', 1, false, 5), ($1, 'review_started', 1, true, 999999), \
                 ($1, 'merge_ready', 2, false, 0), ($1, 'merged', 9, true, 0), ($1, 'merged', 2, false, 0)",
                &[&id],
            )
            .unwrap();
        (s, id)
    }

    #[test]
    fn events_are_newest_first_and_exceptions_only_the_open_ones() {
        let pg = Pg::new("events");
        let (mut s, id) = seeded(&pg);
        let stages = |lines: Vec<Value>| -> Vec<String> {
            lines
                .iter()
                .map(|l| l["stage"].as_str().unwrap().to_owned())
                .collect()
        };
        let all = ship_on(&mut s, &["events", &id], None).unwrap();
        assert_eq!(stages(all.clone()).len(), 9);
        assert_eq!(all[0]["stage"], "merged");
        assert_eq!(all[0]["task"], id.as_str());
        assert_eq!(all[0]["round"], 2);
        assert_eq!(all[0]["dry_run"], false);
        assert_eq!(
            stages(ship_on(&mut s, &["events", "--limit", "2"], None).unwrap()),
            ["merged", "merged"]
        );
        assert!(
            ship_on(&mut s, &["events", "cli-none"], None)
                .unwrap()
                .is_empty()
        );
        assert!(
            ship_on(&mut s, &["events", "--exceptions"], None)
                .unwrap()
                .is_empty(),
            "the task is running"
        );
        let mut db = pg.sql("exec_pool").unwrap();
        db.execute("UPDATE ship_tasks SET state = 'merge_ready'", &[])
            .unwrap();
        let open = ship_on(&mut s, &["events", "--exceptions"], None).unwrap();
        assert_eq!(
            stages(open.clone()),
            ["merged"],
            "its latest event, whatever its stage"
        );
        assert_eq!(open[0]["state"], "merge_ready");
        assert_eq!(open[0]["dry_run"], false);
        db.execute("UPDATE ship_tasks SET state = 'exception'", &[])
            .unwrap();
        let open = ship_on(&mut s, &["events", &id, "--exceptions"], None).unwrap();
        assert_eq!(open.len(), 1);
        assert_eq!(open[0]["state"], "exception");
        assert!(
            ship_on(&mut s, &["events", "cli-none", "--exceptions"], None)
                .unwrap()
                .is_empty()
        );
    }

    #[test]
    fn owed_deploys_list_by_host_and_clear_once() {
        let pg = Pg::new("owed");
        let (mut s, id) = seeded(&pg);
        pg.sql("exec_pool")
            .unwrap()
            .execute(
                "INSERT INTO ship_owed (task_id, pr, head, host) VALUES ($1, 1145, $2, 'msi-ms7758'), \
                 ($1, 1145, $2, 'acer-swift'), ($1, 1150, $2, 'acer-swift')",
                &[&id, &"0123456789abcdef0123456789abcdef01234567"],
            )
            .unwrap();
        let owed = ship_on(&mut s, &["owed"], None).unwrap();
        assert_eq!(owed.len(), 2);
        assert_eq!(owed[0]["host"], "acer-swift");
        assert_eq!(owed[0]["owed"].as_array().unwrap().len(), 2);
        assert_eq!(owed[0]["owed"][1]["pr"], 1150);
        assert_eq!(
            owed[1]["owed"][0]["head"],
            "0123456789abcdef0123456789abcdef01234567"
        );
        let first = owed[0]["owed"][0]["id"].as_i64().unwrap().to_string();
        assert_eq!(
            ship_on(&mut s, &["owed", "--clear", &first], None).unwrap()[0]["cleared"],
            json!(first.parse::<i64>().unwrap())
        );
        let (code, m) = ship_on(&mut s, &["owed", "--clear", &first], None).unwrap_err();
        assert!(code == 1 && m.contains("cleared already"), "{m}");
        assert_eq!(
            ship_on(&mut s, &["owed", "--clear", "999"], None)
                .unwrap_err()
                .0,
            1
        );
        assert_eq!(
            ship_on(&mut s, &["owed"], None).unwrap()[0]["owed"]
                .as_array()
                .unwrap()
                .len(),
            1
        );
        let every = ship_on(&mut s, &["owed", "--all"], None).unwrap();
        assert_eq!(every[0]["owed"][0]["cleared"], true);
    }

    #[test]
    fn pause_writes_a_switch_the_shipper_reads_and_resume_removes_it() {
        let pg = Pg::new("pause");
        let mut s = pg.ready();
        assert_eq!(
            ship_on(&mut s, &["pause", "merged", "--note", "owner gate"], None),
            Ok(vec![
                json!({"stage": "merged", "mode": "dry-run", "note": "owner gate"})
            ])
        );
        assert_eq!(
            s.ship_switch(ShipStage::Merged).unwrap(),
            Some(Mode::DryRun)
        );
        let (code, m) = ship_on(&mut s, &["pause", "merged", "--off"], None).unwrap_err();
        assert!(code == 1 && m.contains("paused already"), "{m}");
        assert_eq!(
            ship_on(&mut s, &["resume", "merged"], None),
            Ok(vec![json!({"stage": "merged", "resumed": true})])
        );
        assert_eq!(s.ship_switch(ShipStage::Merged).unwrap(), None);
        assert_eq!(
            ship_on(&mut s, &["resume", "merged"], None),
            Ok(vec![json!({"stage": "merged", "resumed": false})])
        );
        ship_on(&mut s, &["pause", "refill", "--off"], None).unwrap();
        assert_eq!(s.ship_switch(ShipStage::Refill).unwrap(), Some(Mode::Off));
    }

    #[test]
    fn the_summary_counts_stages_and_takes_medians() {
        let pg = Pg::new("summary");
        let (mut s, _) = seeded(&pg);
        let got = ship_on(&mut s, &["summary"], None).unwrap();
        assert_eq!(
            got,
            [
                json!({"since": null, "review_wait_median_s": 120.0, "merged_rounds_median": 2.0, "events":
                {"review_queued": 1, "review_started": 3, "merge_ready": 2, "exception": 1, "merged": 2}})
            ]
        );
        let later = ship_on(
            &mut s,
            &["summary", "--since", "2999-01-01T00:00:00Z"],
            None,
        )
        .unwrap();
        assert_eq!(
            later,
            [
                json!({"since": "2999-01-01T00:00:00Z", "events": {}, "review_wait_median_s": null,
                "merged_rounds_median": null})
            ]
        );
    }

    #[test]
    fn the_submitter_role_reads_and_pauses_nothing_it_could_not_resume() {
        let pg = Pg::new("grants");
        let (mut owner, id) = seeded(&pg);
        let mut submit = pg.store("exec_pool_submit");
        for a in [&["events"][..], &["owed"], &["summary"]] {
            assert!(ship_on(&mut submit, a, None).is_ok(), "{a:?}");
        }
        let (code, m) = ship_on(&mut submit, &["pause", "posted"], None).unwrap_err();
        assert!(code == 1 && m.contains("could not resume it"), "{m}");
        assert_eq!(owner.ship_switch(ShipStage::Posted).unwrap(), None);
        for a in [
            &["enrol", id.as_str()][..],
            &["events", "--exceptions"],
            &["owed", "--clear", "1"],
            &["resume", "posted"],
        ] {
            let (code, m) = ship_on(&mut submit, a, None).unwrap_err();
            assert!(
                code == 1 && m.contains("lacks the ledger grant"),
                "{a:?}: {m}"
            );
        }
    }
}
