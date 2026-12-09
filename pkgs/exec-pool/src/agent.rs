//! Turns a task into the command a runner executes in a slot, and that command's exit into the attempt's outcome.
//!
//! An agent task's `command.argv` is `[prompt]` or `[prompt, model]`; a brief is a prompt naming a file in the
//! checkout. The agent gets the prompt behind [`PREFIX`]'s rules for handing code back on its [`branch`]. It runs with
//! the slot's own credentials and egress; nothing here adds any.
//!
//! A session task runs one turn per lease in its own tree, under the session id the queue gave it, as interactive
//! Claude in the slot's Herdr pane: [`session_argv`] starts that session on the turn that finds no transcript of it
//! ([`transcript_probe`]), and resumes it on every other, so a turn that died before its first write starts it again
//! rather than resuming nothing.

use serde::{Deserialize, Serialize};

use crate::{Agent, Check, Outcome, TaskSpec};

#[derive(Debug, thiserror::Error, PartialEq, Eq)]
pub enum Error {
    #[error("an {0:?} task's argv is [prompt] or [prompt, model], with a non-empty prompt")]
    Argv(Agent),
    #[error("model {0:?} must be non-empty and not start with `-`")]
    Model(String),
    #[error(
        "task id {0:?} does not make a branch name: up to 100 of [A-Za-z0-9_-], not starting with `-`"
    )]
    Branch(String),
    #[error("an {0:?} task cannot run as a session yet")]
    NoSession(Agent),
    #[error("session id {0:?} is not a UUID")]
    SessionId(String),
    #[error("a turn's input must not be empty")]
    Input,
}

/// What every agent is told before its prompt; `{branch}` is the task's [`branch`].
pub const PREFIX: &str = "You run as an execution pool task in a throwaway checkout, on branch {branch}. To hand back \
code, commit on {branch} with a message whose body has a `Why:` line and push that branch alone. Where the \
repository has a devenv.nix, commit and push only through its shell, `devenv shell -- git commit ...` and \
`devenv shell -- git push origin {branch}`: entering it installs the hooks, and a plain `git commit` or `git push` \
in a fresh clone runs none. Elsewhere, `git push origin {branch}`. Never push main or any other branch, never \
force-push, never skip a hook (no --no-verify, no SKIP=); if a hook refuses the push, say why in your answer. The task:\n\n";

/// What an agent on a GitHub repository is also told, before "The task:" of [`PREFIX`].
///
/// `gh pr create` and `gh pr comment` go through GraphQL, which the slot's GitHub proxy refuses (it bounds no
/// repository), so it is told the REST calls the proxy passes; `{repo}` is the repository's `owner/name`.
pub const PULL_REQUEST: &str = "To open a pull request from your branch, or comment on one, call GitHub's REST API: \
`gh pr create` and `gh pr comment` use GraphQL, which the pool's GitHub proxy refuses. Open it with \
`gh api repos/{repo}/pulls -f head={branch} -f base=BASE -f title=TITLE -F body=@FILE` and comment with \
`gh api repos/{repo}/issues/NUMBER/comments -F body=@FILE`; no merge, review or other branch. Before you open a \
pull request, check your diff against every item of the task and against what a strict reviewer looks for: \
privilege, PATH and secrets; failure and rollback paths; every sibling call site; a test for each behaviour. Show two \
checks in the body. Input shapes: when the diff adds or changes a parser, flag handling or a module option, a table \
of the shapes you tried and what each gave, at least an empty value, a wrong type, the smallest and largest accepted \
value and, where a file is read, a path that is not UTF-8 or holds a newline, each row backed by a test or a command \
with its output; otherwise one line saying the diff adds none. Docs against code: grep the repository's docs, \
READMEs, trackers and the pull request body for every option, file and command name the diff adds, renames or \
removes, and list what you updated, or that none named it; then read each comment and doc line about the code you \
changed against what it now does. Run the task's acceptance check and put its command and output in the body; fix \
what you find and name in the body what is still unmet. That is your own check, not the independent review: a \
review by a subagent of this session is a self-check only, and posts nothing with a `Grade:` line. The pool starts \
the independent review once your pull request body carries one pool-evidence block on its exact head, one check \
line per check you ran on it, parity `n/a` only for a docs-only change or a repository without drv \
parity:\n\n\
```pool-evidence\n\
head: <40 hex, the PR head>\n\
check: <command> rc=<int> seconds=<int>\n\
parity: same | moved <host> [<host>...] | n/a\n\
closes: #<N> | none\n\
```\n\n\
End your turn when the pull request is open and the block is current. ";

/// What a session's first turn is also told, before "The task:" of [`PREFIX`]: how to wait for an outside event, and
/// what a pause keeps.
pub const SESSION_WAIT: &str = "To wait for an outside event, run `pool-wait --until HH:MM|RFC3339 [--note TEXT]` \
(HH:MM is the slot's local time, as `date` prints it; for another zone pass RFC 3339 with its offset): the session \
is woken then, told the note. If it exits non-zero nothing is set: fix the time and call it again. End your turn \
right after calling it. When you stop and wait for input (a \
review, a gate, the owner), this session pauses: after a while it parks and resumes on its next message, perhaps in \
another slot on another host. What survives a pause: the transcript, the session home and the work tree with \
uncommitted changes. What does not: running processes in the slot (dev servers, background shells, a build in \
flight). Before you stop or wait, commit and push your work to your branch; do not rely on a background process \
across a wait. While you wait, send no status messages: report only a result or a blocker. ";

/// What a session turn is told about its park, on its first turn before "The task:" and after every later turn's
/// input: what of its slot survives the turn.
pub const SESSION_PARK: &str = "Before you end a turn or wait, commit your work and push your branch as above: the next turn may run on another host from a fresh clone of it. The pool keeps what is left uncommitted as a snapshot and the session's transcript, nothing else of the checkout or home: no ignored files, build outputs or running processes. ";

/// What a `pi` task with a check is told before its prompt instead of [`PREFIX`]: the slot, not Pi, hands its change
/// back. `{branch}` is the task's [`branch`].
pub const PI_CHECK_PREFIX: &str = "You run as an execution pool task, in a git worktree pi-offload made of a \
throwaway checkout. Change the files the task needs and nothing else. Do not commit, push or open a pull request: \
once the task's check passes, the pool commits your change on {branch} and pushes it. The task:\n\n";

/// The model a `pi` task with a check runs on: the gateway's local route.
pub const PI_CHECK_MODEL: &str = "homelab/local";

/// [`PREFIX`] for `task`, with [`PULL_REQUEST`] before its last sentence when its repository is on GitHub.
///
/// # Errors
/// What [`branch`] rejects.
pub fn prefix(task: &TaskSpec) -> Result<String, Error> {
    let name = branch(task)?;
    let slug = crate::runner::github_push_url(&task.source.repo).and_then(|u| {
        u.strip_prefix("git@github.com:")
            .and_then(|r| r.strip_suffix(".git"))
            .map(str::to_owned)
    });
    let out = PREFIX.replace("{branch}", &name);
    Ok(match slug {
        Some(slug) => out.replace(
            "The task:",
            &format!(
                "{}The task:",
                PULL_REQUEST
                    .replace("{repo}", &slug)
                    .replace("{branch}", &name)
            ),
        ),
        None => out,
    })
}

/// The prefix of a session's first turn: [`prefix`] with [`SESSION_WAIT`] and [`SESSION_PARK`] before its last
/// sentence.
fn session_prefix(task: &TaskSpec) -> Result<String, Error> {
    Ok(prefix(task)?.replace(
        "The task:",
        &format!("{SESSION_WAIT}{SESSION_PARK}The task:"),
    ))
}

/// The branch an attempt of `task` works and pushes on: `pool/<task id>`.
///
/// # Errors
/// [`Error::Branch`] for an id that is empty, longer than 100 bytes, starts with `-` or holds anything but ASCII
/// letters, digits, `_` and `-`, so the name is a valid ref and no option.
pub fn branch(task: &TaskSpec) -> Result<String, Error> {
    let id = &task.id;
    let ok = !id.is_empty()
        && id.len() <= 100
        && !id.starts_with('-')
        && id
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-');
    if ok {
        Ok(format!("pool/{id}"))
    } else {
        Err(Error::Branch(id.clone()))
    }
}

/// The argv to execute in the task's workdir: a `none` task's own argv, or the agent's non-interactive call.
///
/// # Errors
/// An agent task whose argv is not `[prompt]` or `[prompt, model]`, or whose model would read as a flag.
pub fn argv(task: &TaskSpec) -> Result<Vec<String>, Error> {
    if let Some(check) = &task.command.check {
        return offload_argv(task, check);
    }
    let (mut out, prompt) = call(task)?;
    let Some(prompt) = prompt else {
        return Ok(out);
    };
    let prefix = prefix(task)?;
    // `--` so a prompt starting with `-` is not read as a flag
    out.extend(["--".to_owned(), format!("{prefix}{prompt}")]);
    Ok(out)
}

fn offload_argv(task: &TaskSpec, check: &Check) -> Result<Vec<String>, Error> {
    let (_, prompt) = call(task)?;
    let prompt = prompt
        .filter(|_| task.command.argv.len() == 1)
        .ok_or(Error::Argv(task.command.agent))?;
    let task_text = format!(
        "{}{prompt}",
        PI_CHECK_PREFIX.replace("{branch}", &branch(task)?)
    );
    let mut out: Vec<String> = [
        "pi-offload",
        "--class",
        "other",
        "--via",
        "exec-pool",
        "--repo",
        ".",
        "--model",
        PI_CHECK_MODEL,
        "--rounds",
        &check.rounds.to_string(),
        "--check-timeout",
        &check.timeout_secs.to_string(),
        "--check",
        &check.cmd,
        "--task",
        &task_text,
    ]
    .map(str::to_owned)
    .to_vec();
    let workdir = task.command.workdir.as_str();
    if workdir != "." {
        out.extend(["--project".to_owned(), workdir.to_owned()]);
    }
    Ok(out)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum OffloadStatus {
    Passed,
    Failed,
    Invalid,
    Error,
}

/// What a result keeps of pi-offload's JSON line, bounded, and why a run that did not pass failed.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Offload {
    pub status: OffloadStatus,
    pub rounds: u32,
    pub pi_tokens: u64,
    /// The models the provider reported answering, at most [`OFFLOAD_LIST_MAX`].
    pub served_models: Vec<String>,
    /// The models Pi asked for, at most [`OFFLOAD_LIST_MAX`].
    pub models: Vec<String>,
    /// pi-offload's summary of the run, at most [`OFFLOAD_TEXT_BYTES`].
    pub summary: String,
    /// Why the task failed; `None` when it passed. A failure is never retried on the lane: it is the submitter's to
    /// route elsewhere.
    pub reason: Option<String>,
    /// The patch pi-offload left, a path in the slot; not kept with the result.
    #[serde(skip)]
    pub patch: Option<String>,
}

/// The most entries of a list an [`Offload`] keeps.
pub const OFFLOAD_LIST_MAX: usize = 16;
/// The most bytes of a text an [`Offload`] keeps.
pub const OFFLOAD_TEXT_BYTES: usize = 300;

#[derive(Deserialize)]
struct OffloadLine {
    status: OffloadStatus,
    #[serde(default)]
    rounds: u32,
    #[serde(default)]
    pi_tokens: u64,
    #[serde(default)]
    served_models: Vec<String>,
    #[serde(default)]
    models: Vec<String>,
    #[serde(default)]
    summary: Option<String>,
    #[serde(default)]
    patch: Option<String>,
}

/// pi-offload's verdict: the last non-empty line of `stdout`; `None` when that line is not one.
///
/// A run under `check` that did not pass gets its reason: a 429 in its summary is a rate limit, its last round a
/// check that never passed.
#[must_use]
pub fn offload(check: &Check, stdout: &str) -> Option<Offload> {
    let line = stdout
        .lines()
        .rev()
        .find(|l| !l.trim().is_empty())
        .and_then(|l| serde_json::from_str::<OffloadLine>(l.trim()).ok())?;
    let cut = |s: &str| {
        let s = s.replace(['\0', '\n', '\r'], " ");
        let at = (0..=OFFLOAD_TEXT_BYTES.min(s.len()))
            .rev()
            .find(|&i| s.is_char_boundary(i))
            .unwrap_or(0);
        s.get(..at).unwrap_or_default().to_owned()
    };
    let list = |v: Vec<String>| {
        v.iter()
            .take(OFFLOAD_LIST_MAX)
            .map(|m| cut(m))
            .collect::<Vec<_>>()
    };
    let full = line.summary.as_deref().unwrap_or_default();
    let rate_limited = full
        .split(|c: char| !c.is_ascii_digit())
        .any(|n| n == "429");
    let summary = cut(full);
    let reason = match line.status {
        OffloadStatus::Passed => None,
        OffloadStatus::Failed if rate_limited => Some(format!(
            "rate limited: the provider answered 429 in round {}; not retried on this lane",
            line.rounds
        )),
        OffloadStatus::Failed if line.rounds >= check.rounds => Some(format!(
            "failed after all {} rounds without a passing check",
            check.rounds
        )),
        OffloadStatus::Failed => Some(format!(
            "failed in round {} of {} without a passing check",
            line.rounds, check.rounds
        )),
        OffloadStatus::Invalid => {
            Some("the check passed with no change, which pi-offload calls invalid".to_owned())
        }
        OffloadStatus::Error => Some("pi-offload stopped on an internal error".to_owned()),
    };
    Some(Offload {
        status: line.status,
        rounds: line.rounds,
        pi_tokens: line.pi_tokens,
        served_models: list(line.served_models),
        models: list(line.models),
        summary,
        reason,
        patch: line.patch,
    })
}

/// How a passed check's hand-off failed, as the runner's result records it.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum HandOffFailure {
    /// The unit of the step that exited non-zero or timed out.
    Step(String),
    /// Why the verdict or the patch was refused before any step ran.
    Refused(String),
    Guarded(String),
}

/// How a check task's run ended, as its result names it: its exit, or what stopped it first.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RunEnd {
    Exit(Option<i32>),
    TimedOut,
    Cancelled,
    Drained,
}

/// The verdict a check task's result keeps: [`offload`] of its stdout.
///
/// It has a reason whenever the task did not succeed, and is an [`OffloadStatus::Error`] naming how the run ended
/// ([`RunEnd`]) when pi-offload printed none. A failed hand-off (`failed`) names its step or refusal, and a step the
/// slot stopped says `timed_out`, not the run's timeout.
#[must_use]
pub fn settled_offload(
    check: &Check,
    stdout: &str,
    succeeded: bool,
    (end, failed): (RunEnd, Option<&HandOffFailure>),
) -> Offload {
    let exit = match end {
        RunEnd::Exit(code) => format!(
            "exit {}",
            code.map_or_else(|| "none".to_owned(), |c| c.to_string())
        ),
        RunEnd::TimedOut => "timed_out: stopped at the slot's run timeout".to_owned(),
        RunEnd::Cancelled => "cancelled".to_owned(),
        RunEnd::Drained => "drained: stopped as its host drained".to_owned(),
    };
    let hand_off = failed.map(|f| match f {
        HandOffFailure::Step(unit) if end == RunEnd::TimedOut => {
            format!("the hand-off step {unit} timed_out")
        }
        HandOffFailure::Step(unit) => format!("the hand-off step {unit} failed ({exit})"),
        HandOffFailure::Refused(why) | HandOffFailure::Guarded(why) => {
            format!("the hand-off was refused: {why}")
        }
    });
    match offload(check, stdout) {
        Some(mut o) if o.status == OffloadStatus::Passed && !succeeded => {
            o.reason = Some(hand_off.map_or_else(
                || {
                    format!(
                        "pi-offload passed, but the task did not succeed ({exit}): the run's stderr names the \
                         hand-off step that failed or why its verdict or patch was refused"
                    )
                },
                |h| format!("pi-offload passed, but {h}"),
            ));
            o
        }
        Some(o) => o,
        None => Offload {
            status: OffloadStatus::Error,
            rounds: 0,
            pi_tokens: 0,
            served_models: Vec::new(),
            models: Vec::new(),
            summary: String::new(),
            reason: Some(format!(
                "pi-offload printed no verdict as its last line ({exit}){}",
                hand_off.map_or_else(String::new, |h| format!("; {h}"))
            )),
            patch: None,
        },
    }
}

/// How a session turn's agent call takes its session.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Turn {
    /// No transcript of the session yet: start it under its id, [`PREFIX`] (with [`SESSION_WAIT`]) before the input,
    /// as the agent has not seen it (a first turn, or one after a turn that died before its first write).
    Start,
    /// A transcript exists: resume it.
    Resume,
}

/// The socket of a session turn's agent terminal, in its HOME: the slot's Herdr pane attaches to it.
pub const AGENT_SOCKET: &str = include_str!("../agent-socket").trim_ascii_end();

/// A session turn's agent: interactive Claude in a terminal the slot's Herdr pane attaches to.
///
/// It runs under `dtach -N` [`AGENT_SOCKET`], with `--session-id` or `--resume` of `session` (the queue's UUID) and
/// the task's model.
/// Claude is called as the named workers called it, through the login shell's `claude` function (Herdr's launcher,
/// which adds the worker settings) with `--dangerously-skip-permissions`; Herdr's auto-attach is off, as the guest
/// runs no Herdr. `dtach` and `env` are store paths. The turn's input is no argument: it is prompted in the pane
/// ([`turn_input`]).
///
/// # Errors
/// What [`argv`] rejects of the task, [`Error::NoSession`] for any agent but Claude, or [`Error::SessionId`] for an
/// id that is not a UUID.
pub fn session_argv(
    task: &TaskSpec,
    session: &str,
    turn: Turn,
    (dtach, env): (&str, &str),
) -> Result<Vec<String>, Error> {
    if task.command.agent != Agent::Claude {
        return Err(Error::NoSession(task.command.agent));
    }
    if !is_uuid(session) {
        return Err(Error::SessionId(session.to_owned()));
    }
    let (call, _) = call(task)?;
    let mut out: Vec<String> = [
        dtach,
        "-N",
        AGENT_SOCKET,
        env,
        "TERM=xterm-256color",
        "HERDR_AUTOATTACH_DISABLED=1",
        "fish",
        "-c",
        "claude $argv",
        "--",
        "--dangerously-skip-permissions",
    ]
    .map(str::to_owned)
    .to_vec();
    // the base call's model, without its print-mode flags
    out.extend(call.into_iter().skip_while(|a| a != "--model"));
    let flag = match turn {
        Turn::Start => "--session-id",
        Turn::Resume => "--resume",
    };
    out.extend([flag.to_owned(), session.to_owned()]);
    Ok(out)
}

/// A standalone interactive Codex turn in the slot's Herdr pane, with an optional exact native-session resume.
///
/// Queue admission uses the native-state protocol: the Codex CLI owns its UUID, while the queue stores
/// bounded state paired with that UUID. No prompt is an argument because Herdr sends turn input.
///
/// # Errors
/// [`Error::NoSession`] for any agent but Codex, [`Error::SessionId`] for a non-canonical lowercase UUID, or what
/// [`call`] rejects about the task's prompt/model shape.
pub fn codex_session_argv(
    task: &TaskSpec,
    native_session: Option<&str>,
    (dtach, env): (&str, &str),
) -> Result<Vec<String>, Error> {
    if task.command.agent != Agent::Codex {
        return Err(Error::NoSession(task.command.agent));
    }
    if let Some(session) = native_session
        && (!is_uuid(session) || session.bytes().any(|b| b.is_ascii_uppercase()))
    {
        return Err(Error::SessionId(session.to_owned()));
    }
    let (call, _) = call(task)?;
    let model = call.into_iter().skip_while(|arg| arg != "--model").nth(1);
    let mut out: Vec<String> = [
        dtach,
        "-N",
        AGENT_SOCKET,
        env,
        "TERM=xterm-256color",
        "HERDR_AUTOATTACH_DISABLED=1",
        "CODEX_HOME=/session/cur/home/.exec-pool-codex",
        "fish",
        "-c",
        "codex $argv",
        "--",
        "--no-daemon",
        "--dangerously-bypass-approvals-and-sandbox",
        "--dangerously-bypass-hook-trust",
    ]
    .map(str::to_owned)
    .to_vec();
    if let Some(model) = model {
        out.extend(["--model".to_owned(), model]);
    }
    if let Some(session) = native_session {
        out.extend(["resume".to_owned(), session.to_owned()]);
    }
    Ok(out)
}

/// A headless session turn's agent call, on a host whose runner has no pane for it.
///
/// Claude's print mode with `--session-id` or `--resume` of `session` and [`turn_input`] as its prompt, the task's
/// model kept.
///
/// # Errors
/// What [`session_argv`] and [`turn_input`] reject.
pub fn headless_argv(
    task: &TaskSpec,
    session: &str,
    input: &str,
    turn: Turn,
) -> Result<Vec<String>, Error> {
    if task.command.agent != Agent::Claude {
        return Err(Error::NoSession(task.command.agent));
    }
    if !is_uuid(session) {
        return Err(Error::SessionId(session.to_owned()));
    }
    let prompt = turn_input(task, input, turn)?;
    let (mut out, _) = call(task)?;
    let flag = match turn {
        Turn::Start => "--session-id",
        Turn::Resume => "--resume",
    };
    out.extend([flag.to_owned(), session.to_owned(), "--".to_owned(), prompt]);
    Ok(out)
}

/// What a session turn tells its agent: [`PREFIX`] (with [`SESSION_WAIT`]) before `input` when it starts the
/// session, `input` alone when it resumes it.
///
/// # Errors
/// [`Error::Input`] for an empty input, or what [`branch`] rejects.
pub fn turn_input(task: &TaskSpec, input: &str, turn: Turn) -> Result<String, Error> {
    if input.is_empty() {
        return Err(Error::Input);
    }
    Ok(match turn {
        Turn::Start => format!("{}{input}", session_prefix(task)?),
        Turn::Resume => input.to_owned(),
    })
}

/// The guest command that prints a transcript under `home` written in the last `minutes`, nothing if none.
#[must_use]
pub fn progress_probe(find: &str, home: &str, minutes: u32) -> Vec<String> {
    [
        find,
        &format!("{home}/.claude/projects"),
        "-type",
        "f",
        "-name",
        "*.jsonl",
        "-mmin",
        &format!("-{minutes}"),
        "-print",
        "-quit",
    ]
    .map(str::to_owned)
    .to_vec()
}

/// The guest command whose output names the session's transcript under `home` if Claude has written one.
///
/// It is empty if not: `find` (a store path) over `.claude/projects/*/<session>.jsonl`, following no symlink.
#[must_use]
pub fn transcript_probe(find: &str, home: &str, session: &str) -> Vec<String> {
    [
        find,
        &format!("{home}/.claude/projects"),
        "-mindepth",
        "2",
        "-maxdepth",
        "2",
        "-type",
        "f",
        "-name",
        &format!("{session}.jsonl"),
        "-print",
        "-quit",
    ]
    .map(str::to_owned)
    .to_vec()
}

/// Whether `s` is a UUID in its hyphenated hex form, any version.
fn is_uuid(s: &str) -> bool {
    let groups: Vec<&str> = s.split('-').collect();
    groups.iter().map(|g| g.len()).eq([8, 4, 4, 4, 12])
        && groups
            .iter()
            .all(|g| g.bytes().all(|b| b.is_ascii_hexdigit()))
}

/// The agent's base call with its model, and the prompt the task gave it; a `none` task's own argv and no prompt.
fn call(task: &TaskSpec) -> Result<(Vec<String>, Option<&String>), Error> {
    let agent = task.command.agent;
    let base: &[&str] = match agent {
        Agent::None => return Ok((task.command.argv.clone(), None)),
        Agent::Claude => &[
            "claude",
            "-p",
            "--output-format",
            "json",
            "--dangerously-skip-permissions",
        ],
        Agent::Codex => &[
            "codex",
            "exec",
            "--dangerously-bypass-approvals-and-sandbox",
            "--dangerously-bypass-hook-trust",
        ],
        Agent::Pi => &["pi", "-p"],
    };
    let (prompt, model) = match task.command.argv.as_slice() {
        [p] => (p, None),
        [p, m] => (p, Some(m)),
        _ => return Err(Error::Argv(agent)),
    };
    if prompt.is_empty() {
        return Err(Error::Argv(agent));
    }
    let mut out: Vec<String> = base.iter().map(|s| (*s).to_owned()).collect();
    if let Some(m) = model {
        if m.is_empty() || m.starts_with('-') {
            return Err(Error::Model(m.clone()));
        }
        out.extend(["--model".to_owned(), m.clone()]);
    }
    Ok((out, Some(prompt)))
}

/// Claude's `--output-format json` result; `subtype` can read `success` while `is_error` is true.
#[derive(Deserialize)]
struct ClaudeResult {
    is_error: bool,
}

/// The attempt's outcome from the command's exit code (`None`: killed by a signal), its stdout and its stderr's tail.
///
/// A run that met a provider limit ([`crate::limit::hit`]) is `failed`, whatever its exit; otherwise Claude's final
/// JSON line decides for Claude, the exit code for everything else. A signal, or a Claude run that
/// left no result, may have stopped mid-effect: `needs_review`, which only an operator resolves. Neither `failed` nor
/// `needs_review` requeues, so no outcome here replays an external effect.
#[must_use]
pub fn outcome(agent: Agent, exit: Option<i32>, stdout: &str, stderr: &str) -> Outcome {
    match (agent, exit) {
        (_, None) => Outcome::NeedsReview,
        _ if crate::limit::hit(agent, stdout, stderr).is_some() => Outcome::Failed,
        (Agent::Claude, Some(_)) => verdict_outcome(exit, stdout),
        (_, Some(0)) => Outcome::Succeeded,
        (_, Some(_)) => Outcome::Failed,
    }
}

/// A session adapter's normalized verdict; a missing verdict or interrupted process needs review.
#[must_use]
pub fn verdict_outcome(exit: Option<i32>, stdout: &str) -> Outcome {
    if exit.is_none() {
        return Outcome::NeedsReview;
    }
    stdout
        .lines()
        .rev()
        .find(|l| !l.trim().is_empty())
        .and_then(|l| serde_json::from_str::<ClaudeResult>(l).ok())
        .map_or(Outcome::NeedsReview, |r| {
            if r.is_error {
                Outcome::Failed
            } else {
                Outcome::Succeeded
            }
        })
}
