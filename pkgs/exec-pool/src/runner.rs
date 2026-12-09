//! What the pool runner (#652) and its slot-control helper agree on, and the runner's decisions.
//!
//! Apart from the host, so they are tested without one. The runner (`exec_pool`, the queue's peer role) claims an attempt, writes a
//! [`Manifest`] and starts `exec-pool-exec@<slot>`; that helper (root, no queue access) runs the task in the slot's
//! guest as its user and writes an [`ExecResult`]; the runner settles the attempt from it with [`decide`] and releases
//! the slot with `dev-env-reset@<slot>`. Each attempt runs in its own [`Workspace`], which that reset removes with the
//! home. A session task's lease is one turn ([`Session`]): its HOME and checkout are made afresh in the slot's dock,
//! the checkout cloned back to where the last park left it (`crate::snapshot`), and the turn ends in a park
//! ([`decide_turn`]), not a settle.

use std::fmt::Write as _;
use std::io::{self, Read as _};
use std::os::unix::fs::{MetadataExt as _, OpenOptionsExt as _};
use std::path::Path;
use std::thread;
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};

use crate::limit;
use crate::queue::{QueueError, Transcript};
use crate::snapshot::{Git, Resume};
use crate::wake::Wake;
use crate::workspace::{self, DOCK_TRANSCRIPT, SESSION_HOME, SESSION_WORK, Workspace};
use crate::{
    Agent, CheckpointRef, Error, Outcome, ParkReason, Receipt, SchemaVersion, Settle, TaskSpec,
    agent, parse_versioned,
};

/// How much of each output stream the result carries; the host keeps up to [`CAPTURE_BYTES`] of it.
pub const TAIL_BYTES: usize = 2048;
/// The counter of runs that failed before their agent started, by step, and its help text.
pub const PREPARE_FAILURES: (&str, &str) = (
    "exec_pool_prepare_failures_total",
    "Runs that failed before their agent started, by the step they failed at.",
);
/// The counter of a session park's failed pushes, each try, and its help text.
pub const PARK_PUSH_FAILURES: (&str, &str) = (
    "exec_pool_park_push_failures_total",
    "Tries to push a parked session turn's work to its remote that failed.",
);
/// A turn's first prompts typed into a slot's agent that no Enter submitted, each one ending its turn.
pub const PROMPTS_UNSUBMITTED: (&str, &str) = (
    "exec_pool_prompts_unsubmitted_total",
    "Prompts typed into a slot's agent that Herdr saw no work start on after every Enter, by slot.",
);
/// The slot's processes the kernel's OOM killer killed while a run was in it, from its `memory.events`.
pub const MEMORY_KILLS: (&str, &str) = (
    "exec_pool_memory_kills_total",
    "Processes of a slot the kernel's OOM killer killed during a run, by slot.",
);

/// The names of the processes in `cgroup` (`/environments.slice/container@pool1.service`) that the kernel's
/// `oom-kill:` lines in `kmsg` say it killed, in order, each once.
#[must_use]
pub fn oom_victims(kmsg: &str, cgroup: &str) -> Vec<String> {
    let mut names: Vec<String> = Vec::new();
    for line in kmsg.lines().filter(|l| l.contains("oom-kill:")) {
        let field = |key: &str| line.split([',', ' ']).find_map(|f| f.strip_prefix(key));
        let ours = field("task_memcg=").is_some_and(|m| {
            m == cgroup || m.strip_prefix(cgroup).is_some_and(|r| r.starts_with('/'))
        });
        if let (true, Some(task)) = (ours, field("task="))
            && !names.iter().any(|n| n == task)
        {
            names.push(task.to_owned());
        }
    }
    names
}
pub const CAPTURE_BYTES: u64 = 1 << 20;
/// The largest manifest or result read: both are a few KiB.
const READ_LIMIT: u64 = 1 << 20;

/// One attempt as the runner hands it to the helper.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Manifest {
    pub schema_version: SchemaVersion,
    pub slot: String,
    pub attempt_id: String,
    pub lease_epoch: u64,
    pub task: TaskSpec,
    /// A session task's turn; `None` for a one-shot task.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub session: Option<Session>,
}

/// One turn of a session task, as its claim carries it.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Session {
    /// The agent's session id, the queue's.
    pub uuid: String,
    /// What the turn tells the agent: the task's prompt on its first turn, the messages sent since on a later one.
    pub input: String,
    /// The last inbox message the input holds, handed back with the park.
    pub upto: i64,
    /// The directory under `~/.claude/projects` of the transcript the last park left, which the runner put beside the
    /// manifest; `None` before there is one.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub transcript: Option<String>,
    /// Codex's own identity, separate from `uuid`; absent only before a native session exists.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub native_session: Option<String>,
}

/// One guest command of a run, under its transient unit's name; `limit_secs` bounds a quick one tighter than its
/// stage does.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Step {
    pub stage: Stage,
    pub unit: &'static str,
    pub argv: Vec<String>,
    pub limit_secs: Option<u64>,
}

/// The bound of a quick step: a relink or the transcript probe.
pub const QUICK_SECS: u64 = 30;
/// The bound of a passed check's hand-off ([`Manifest::hand_off`]): the apply and the commit each, and the pushes
/// together, which go over the network.
pub const HAND_OFF_SECS: u64 = 120;
/// How many times the hand-off tries its push; each is bound by [`HAND_OFF_SECS`] over this.
pub const HAND_OFF_PUSHES: u64 = 3;
/// The unit of a hand-off's push.
pub const PUSH_UNIT: &str = "exec-pool-push";
/// The unit that clones the committed branch bare into a directory the push alone reads.
pub const CLONE_UNIT: &str = "exec-pool-pristine";
/// The config every hand-off git command is given on its command line, over any file: no hook, no `ext::` transport,
/// no credential helper, no proxy command, no signing program, no fsmonitor hook.
pub const HAND_OFF_PINS: [&str; 6] = [
    "core.hooksPath=/dev/null",
    "protocol.ext.allow=never",
    "credential.helper=",
    "core.gitProxy=",
    "commit.gpgsign=false",
    "core.fsmonitor=false",
];
/// The system git config a hand-off step reads: the guest's, Nix-written, whose `insteadOf` takes GitHub to the slot's
/// egress proxy. A step's `env -i` passes it and nothing it inherits.
pub const SYSTEM_GITCONFIG: &str = "/etc/gitconfig";

const fn step(stage: Stage, unit: &'static str, argv: Vec<String>) -> Step {
    Step {
        stage,
        unit,
        argv,
        limit_secs: None,
    }
}

impl Manifest {
    /// # Errors
    /// What [`parse_versioned`] or [`TaskSpec::validate`] (against the task's own capabilities: the queue checked
    /// the grant at submit) or [`agent::argv`] (and for a session [`agent::session_argv`]) rejects, and a `rev` that
    /// would read as an option.
    pub fn parse(json: &str) -> Result<Self, Error> {
        let m: Self = parse_versioned(json)?;
        m.task.validate(&m.task.capabilities)?;
        agent::argv(&m.task).map_err(|e| Error::Json(e.to_string()))?;
        if let Some(s) = &m.session {
            if (m.task.command.agent == Agent::Claude && s.native_session.is_some())
                || (m.task.command.agent == Agent::Codex && s.transcript.is_some())
            {
                return Err(Error::Json(
                    "session state belongs to a different harness".to_owned(),
                ));
            }
            (if m.task.command.agent == Agent::Codex {
                agent::codex_session_argv(&m.task, s.native_session.as_deref(), ("dtach", "env"))
            } else {
                agent::session_argv(&m.task, &s.uuid, agent::Turn::Start, ("dtach", "env"))
            })
            .and_then(|_| agent::turn_input(&m.task, &s.input, agent::Turn::Start))
            .map_err(|e| Error::Json(e.to_string()))?;
            if let Some(p) = s
                .transcript
                .as_deref()
                .filter(|p| !Transcript::valid_project(p))
            {
                return Err(Error::Json(format!("transcript project {p:?}")));
            }
        }
        if m.task.source.rev.starts_with('-') {
            return Err(Error::Json(format!(
                "source.rev {:?} starts with '-'",
                m.task.source.rev
            )));
        }
        Ok(m)
    }

    /// The host directory its output goes to: hex of the attempt id, then the epoch, one path component whatever
    /// the id holds.
    #[must_use]
    pub fn run_dir(&self) -> String {
        let mut s = String::new();
        for b in self.attempt_id.bytes() {
            let _ = write!(s, "{b:02x}");
        }
        let _ = write!(s, "-{}", self.lease_epoch);
        s
    }

    /// What the runner writes to its cancel marker to have the helper stop this attempt, and no other.
    #[must_use]
    pub fn cancel_token(&self) -> String {
        format!("{} {}\n", self.attempt_id, self.lease_epoch)
    }

    /// What the runner writes to the same marker to have the helper stop this attempt because the host powers off:
    /// a session's turn parks to continue elsewhere, a one-shot run goes back to the queue.
    #[must_use]
    pub fn drain_token(&self) -> String {
        format!("{} {} host_draining\n", self.attempt_id, self.lease_epoch)
    }

    /// The attempt's workspace under the guest user's home.
    ///
    /// # Errors
    /// What [`Workspace::new`] rejects.
    pub fn workspace(&self, guest_home: &str) -> Result<Workspace, workspace::Error> {
        Workspace::new(guest_home, &self.attempt_id, self.lease_epoch)
    }

    /// The guest commands in order: create the workspace, clone into it, check out the rev (an agent task on its
    /// [`agent::branch`]), then
    /// [`agent::argv`] in the task's workdir with the workspace's HOME. Each is an argv, never a shell string; `git`,
    /// `env` and `mkdir` are store paths the guest shares. Git reads the guest's system config alone, whose rewrite
    /// sends GitHub to the slot's proxy; the checkout's own config holds `identity` (name, email) for the agent's
    /// commits and, for a GitHub repository, an ssh push URL, which that rewrite sends to the proxy too.
    ///
    /// # Errors
    /// What [`agent::argv`] or [`Workspace::run`] rejects.
    pub fn steps(
        &self,
        ws: &Workspace,
        tools: (&str, &str, &str),
        identity: (&str, &str),
    ) -> Result<Vec<Step>, StepsError> {
        let (_, env, mkdir) = tools;
        let t = &self.task;
        let run = ws.run(env, &t.command.workdir, &agent::argv(t)?)?;
        let [root, dirs] = ws.create(mkdir);
        let [clone, checkout] = self.clone_argv(&ws.checkout(), tools, identity)?;
        Ok(vec![
            step(Stage::Prepare, "exec-pool-root", root),
            step(Stage::Prepare, "exec-pool-workspace", dirs),
            step(Stage::Prepare, "exec-pool-clone", clone),
            step(Stage::Prepare, "exec-pool-checkout", checkout),
            step(Stage::Run, "exec-pool-task", run),
        ])
    }

    /// A session turn's preparing guest commands: the workspace's `tmp` and `out` in the slot home; the clone into the
    /// dock's empty checkout and its way back to where the last park left it (`resume`, from the remote as the turn
    /// listed it); `relink`, which links the guest user's current Home Manager files into the session's empty HOME;
    /// and with a transcript its copy by `install` from the dock to where the agent reads it. The agent's own step
    /// follows the transcript probe: [`Manifest::turn`].
    ///
    /// # Errors
    /// What [`agent::branch`] or [`crate::snapshot::wip_ref`] rejects.
    pub fn session_steps(
        &self,
        ws: &Workspace,
        tools: (&str, &str, &str),
        identity: (&str, &str),
        (resume, relink, install): (&Resume, Vec<String>, &str),
    ) -> Result<Vec<Step>, StepsError> {
        let [root, dirs] = ws.create_scratch(tools.2);
        let [clone, _] = self.clone_argv(SESSION_WORK, tools, identity)?;
        let mut steps = vec![
            step(Stage::Prepare, "exec-pool-root", root),
            step(Stage::Prepare, "exec-pool-workspace", dirs),
            step(Stage::Prepare, "exec-pool-clone", clone),
        ];
        let g = Git {
            env: tools.1,
            git: tools.0,
            checkout: SESSION_WORK,
        };
        let names = (
            agent::branch(&self.task)?,
            crate::snapshot::wip_ref(&self.task)?,
        );
        for (unit, argv) in resume.steps(&g, (&names.0, &self.task.source.rev, &names.1)) {
            steps.push(step(Stage::Prepare, unit, argv));
        }
        steps.push(Step {
            limit_secs: Some(QUICK_SECS),
            ..step(Stage::Prepare, "exec-pool-relink", relink)
        });
        if let Some(s) = &self.session
            && let Some(project) = &s.transcript
        {
            let to = format!("{SESSION_HOME}/.claude/projects/{project}/{}.jsonl", s.uuid);
            let argv = [install, "-D", "-m", "0600", "--", DOCK_TRANSCRIPT, &to];
            steps.push(Step {
                limit_secs: Some(QUICK_SECS),
                ..step(
                    Stage::Prepare,
                    "exec-pool-transcript",
                    argv.map(str::to_owned).to_vec(),
                )
            });
        }
        Ok(steps)
    }

    /// The session turn's agent step, in the dock: [`agent::session_argv`], `dtach` and `env` store paths, its input
    /// prompted in the pane; with no `dtach`, [`agent::headless_argv`] of the turn's input.
    ///
    /// # Errors
    /// [`agent::Error::NoSession`] for a one-shot manifest, what [`agent::session_argv`],
    /// [`agent::headless_argv`] or [`Workspace::run_session`] rejects.
    pub fn turn(
        &self,
        ws: &Workspace,
        (dtach, env): (Option<&str>, &str),
        turn: agent::Turn,
    ) -> Result<Step, StepsError> {
        let s = self
            .session
            .as_ref()
            .ok_or(agent::Error::NoSession(self.task.command.agent))?;
        let argv = match dtach {
            Some(dtach) if self.task.command.agent == Agent::Codex => {
                agent::codex_session_argv(&self.task, s.native_session.as_deref(), (dtach, env))?
            }
            Some(dtach) => agent::session_argv(&self.task, &s.uuid, turn, (dtach, env))?,
            None => agent::headless_argv(&self.task, &s.uuid, &s.input, turn)?,
        };
        Ok(step(
            Stage::Run,
            "exec-pool-task",
            ws.run_session(env, &self.task.command.workdir, &argv)?,
        ))
    }

    /// The clone into `checkout` and the checkout of the rev there, by `git` with no global config: the guest's
    /// system config alone, which sends GitHub to the slot's proxy (a private repository clones too).
    fn clone_argv(
        &self,
        checkout: &str,
        (git, env, _): (&str, &str, &str),
        identity: (&str, &str),
    ) -> Result<[Vec<String>; 2], StepsError> {
        let s = |v: &[&str]| v.iter().map(|&x| x.to_owned()).collect::<Vec<_>>();
        let git = |args: &[&str]| {
            let mut v = s(&[env, "GIT_CONFIG_GLOBAL=/dev/null", git]);
            v.extend(s(args));
            v
        };
        let t = &self.task;
        // a none task is told nothing of a branch: its rev detached
        let on = match t.command.agent {
            Agent::None => vec!["--detach".to_owned()],
            _ => vec!["-b".to_owned(), agent::branch(t)?],
        };
        let mut checkout_args = s(&["-C", checkout, "checkout", "--quiet"]);
        checkout_args.extend(on);
        checkout_args.push(t.source.rev.clone());
        let checkout_args: Vec<&str> = checkout_args.iter().map(String::as_str).collect();
        let mut clone = s(&[
            "clone",
            "--quiet",
            "-c",
            &format!("user.name={}", identity.0),
            "-c",
            &format!("user.email={}", identity.1),
        ]);
        if let Some(url) = github_push_url(&t.source.repo) {
            clone.extend(["-c".to_owned(), format!("remote.origin.pushurl={url}")]);
        }
        clone.extend(s(&["--", &t.source.repo, checkout]));
        let clone: Vec<&str> = clone.iter().map(String::as_str).collect();
        Ok([git(&clone), git(&checkout_args)])
    }

    /// The guest commands that hand a `pi` task's passed check back: apply pi-offload's patch to the checkout's index,
    /// commit it on the task's [`agent::branch`], create [`Workspace::hand_off_dir`] (refused when anything, a symlink
    /// included, is already there), clone that branch bare into it, replace the clone's config with one holding only
    /// `core.bare`, and push from there, each within [`HAND_OFF_SECS`] and running no hook the agent's worktree could
    /// have planted.
    ///
    /// The push reads no config the agent could write: not the checkout's (`url.*.insteadOf`, `include.path`,
    /// `core.gitProxy`, `credential.*` and the rest stay in a repository the push never opens), not the user's, only the
    /// host-written system config, the replaced `core.bare` of the clone and the pins of [`HAND_OFF_PINS`]. Its URL is
    /// [`github_push_url`]'s, never a remote's.
    ///
    /// # Errors
    /// [`StepsError::NotPassed`] for a verdict that is not `passed` (the run exited 0 all the same),
    /// [`StepsError::Patch`] for a passed run whose patch is missing or not pi-offload's own,
    /// `<HOME>/.cache/pi-offload/<run>/change.patch`, [`StepsError::NoPushUrl`] for a source with no pinned push URL,
    /// or what [`agent::branch`] rejects.
    pub fn hand_off(
        &self,
        ws: &Workspace,
        tools: (&str, &str),
        offload: &agent::Offload,
    ) -> Result<Vec<Step>, StepsError> {
        self.hand_off_in(ws, tools, offload, SYSTEM_GITCONFIG)
    }

    /// [`Manifest::hand_off`] with `system` as the system git config its steps read.
    ///
    /// # Errors
    /// As [`Manifest::hand_off`].
    pub fn hand_off_in(
        &self,
        ws: &Workspace,
        (git, env): (&str, &str),
        offload: &agent::Offload,
        system: &str,
    ) -> Result<Vec<Step>, StepsError> {
        if offload.status != agent::OffloadStatus::Passed {
            return Err(StepsError::NotPassed(offload.status));
        }
        let patch = offload.patch.as_deref().unwrap_or_default();
        let ours = patch
            .strip_prefix(&format!("{}/.cache/pi-offload/", ws.home()))
            .and_then(|p| p.strip_suffix("/change.patch"))
            .is_some_and(|run| {
                !run.is_empty()
                    && !run.starts_with('.')
                    && run
                        .bytes()
                        .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_' || b == b'.')
            });
        if !ours {
            return Err(StepsError::Patch(patch.to_owned()));
        }
        let branch = agent::branch(&self.task)?;
        let checkout = ws.checkout();
        let line = self
            .task
            .command
            .argv
            .first()
            .and_then(|p| p.lines().find(|l| !l.trim().is_empty()))
            .unwrap_or("pi-offload change");
        let cut = (0..=60.min(line.len()))
            .rev()
            .find(|&i| line.is_char_boundary(i))
            .unwrap_or(0);
        let subject = format!("pool: {}", line.get(..cut).unwrap_or_default().trim());
        let body = format!(
            "Why: exec-pool task {} ran pi-offload, which passed its check in {} of {} rounds.",
            self.task.id,
            offload.rounds,
            self.task.command.check.as_ref().map_or(0, |c| c.rounds)
        );
        let url = github_push_url(&self.task.source.repo)
            .ok_or_else(|| StepsError::NoPushUrl(self.task.source.repo.clone()))?;
        let git_bin = git;
        let git = |at: &[&str], args: &[&str]| pinned_git((git_bin, env, system), at, args);
        let inside = ["-C", checkout.as_str()];
        let pristine = ws.hand_off_dir();
        let push = Step {
            limit_secs: Some(HAND_OFF_SECS / HAND_OFF_PUSHES),
            ..step(
                Stage::Run,
                PUSH_UNIT,
                git(
                    &["--git-dir", &pristine],
                    &["push", "--quiet", &url, &format!("refs/heads/{branch}")],
                ),
            )
        };
        let mut steps = vec![
            bounded(
                "exec-pool-apply",
                git(&inside, &["apply", "--index", patch]),
            ),
            bounded(
                "exec-pool-commit",
                git(&inside, &["commit", "--quiet", "-m", &subject, "-m", &body]),
            ),
        ];
        steps.extend(pristine_steps(
            (git_bin, env, system),
            &checkout,
            &pristine,
            &branch,
        ));
        steps.extend((0..HAND_OFF_PUSHES).map(|_| push.clone()));
        Ok(steps)
    }

    /// The files the patch pi-offload left would change, for the guard.
    ///
    /// # Errors
    /// What [`Manifest::hand_off`] refuses, before the patch is listed.
    pub fn patch_files(
        &self,
        ws: &Workspace,
        (git, env): (&str, &str),
        offload: &agent::Offload,
    ) -> Result<Vec<String>, StepsError> {
        self.hand_off(ws, (git, env), offload)?;
        let patch = offload.patch.clone().unwrap_or_default();
        let checkout = ws.checkout();
        Ok(pinned_git(
            (git, env, SYSTEM_GITCONFIG),
            &["-C", checkout.as_str()],
            &["apply", "--numstat", "-z", &patch],
        ))
    }

    /// What a one-shot check task's run that exited 0 hands off: [`Manifest::hand_off`] of pi-offload's verdict, the
    /// last line of its `stdout` (`whole`: the capture held all of it, so no earlier line can pass for the last).
    ///
    /// # Errors
    /// Why the run fails instead: no verdict as the last line of a whole output, or what [`Manifest::hand_off`]
    /// refuses.
    pub fn hand_off_after(
        &self,
        ws: &Workspace,
        tools: (&str, &str),
        (check, stdout, whole): (&crate::Check, &str, bool),
    ) -> Result<Vec<Step>, String> {
        let verdict = agent::offload(check, stdout)
            .filter(|_| whole)
            .ok_or_else(|| {
                "pi-offload exited 0 with no verdict as its whole output's last line".to_owned()
            })?;
        self.hand_off(ws, tools, &verdict)
            .map_err(|e| e.to_string())
    }

    /// The guest command that lists the task's branch on its repository once the run is over, through the same config
    /// as the clone; [`pushed`] reads its output.
    ///
    /// # Errors
    /// What [`agent::branch`] rejects.
    pub fn pushed_check(&self, git: &str, env: &str) -> Result<Vec<String>, agent::Error> {
        let branch = agent::branch(&self.task)?;
        Ok([
            env,
            "GIT_CONFIG_GLOBAL=/dev/null",
            "GIT_TERMINAL_PROMPT=0",
            git,
            "ls-remote",
            "--heads",
            "--",
            &self.task.source.repo,
            &format!("refs/heads/{branch}"),
        ]
        .map(str::to_owned)
        .to_vec())
    }
}

/// The guest command whose output [`holds_tree`] reads: the checkout's HEAD and every change not committed.
///
/// Untracked files count; `git` reads no global or system config and writes no index refresh.
#[must_use]
pub fn tree_check(git: &str, env: &str, checkout: &str) -> Vec<String> {
    [
        env,
        "GIT_CONFIG_GLOBAL=/dev/null",
        "GIT_CONFIG_NOSYSTEM=1",
        "GIT_OPTIONAL_LOCKS=0",
        git,
        "-C",
        checkout,
        "status",
        "--porcelain=v2",
        "--branch",
        "--untracked-files=all",
    ]
    .map(str::to_owned)
    .to_vec()
}

#[must_use]
pub fn ahead_check(git: &str, env: &str, checkout: &str) -> Vec<String> {
    [
        env,
        "GIT_CONFIG_GLOBAL=/dev/null",
        "GIT_CONFIG_NOSYSTEM=1",
        "GIT_OPTIONAL_LOCKS=0",
        git,
        "-C",
        checkout,
        "rev-list",
        "--count",
        "HEAD",
        "--not",
        "--remotes",
    ]
    .map(str::to_owned)
    .to_vec()
}

/// Whether the task's branch as listed after the run (`after`) holds the whole tree.
///
/// That is: its commit is the checkout's HEAD and [`tree_check`]'s `status` (`None`: it failed) shows no change.
/// Anything else is unknown, so not.
#[must_use]
pub fn holds_tree(after: &Listed, status: Option<&str>) -> bool {
    let (Listed::At(pushed), Some(status)) = (after, status) else {
        return false;
    };
    let head = status.lines().find_map(|l| l.strip_prefix("# branch.oid "));
    head == Some(pushed.as_str()) && status.lines().all(|l| l.starts_with("# "))
}

/// The guest command that links the guest user's current Home Manager files into the session's HOME.
///
/// Every file of the generation under `guest_home` is linked, replacing what is there, and directories are made
/// writable ones, so the agent can write beside the links.
#[must_use]
pub fn relink(cp: &str, guest_home: &str) -> Vec<String> {
    [
        cp,
        // -H: the generation's home-files is itself a link to the files
        "-rsTH",
        "--no-preserve=mode",
        "--remove-destination",
        &format!("{guest_home}/.local/state/home-manager/gcroots/current-home/home-files"),
        SESSION_HOME,
    ]
    .map(str::to_owned)
    .to_vec()
}

/// The checkpoint a parked turn at `epoch` leaves: where its work is on the task's remote, `at` (a full ref name and
/// its commit, `absent` when there is none yet).
#[must_use]
pub fn session_checkpoint(task: &TaskSpec, epoch: u64, at: &ParkedAt) -> CheckpointRef {
    CheckpointRef {
        legacy_hosts: crate::Ignored,
        schema_version: SchemaVersion::CURRENT,
        uri: format!("{}#{}", task.source.repo, at.name),
        digest: at.commit.clone().unwrap_or_else(|| "absent".to_owned()),
        generation: epoch,
    }
}

/// Where a park left a session's work on its remote.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ParkedAt {
    /// The snapshot ref, or `refs/heads/<branch>` when nothing was left uncommitted.
    pub name: String,
    /// Its commit; `None`: the remote holds neither (nothing committed, nothing changed).
    pub commit: Option<String>,
}

/// The failed steps of a session turn's pane in the runner's result: no Herdr, no turn to run, or a pane or prompt
/// that never reached the agent.
pub const PANE_STEPS: [&str; 3] = ["herdr", "turn", "prompt"];

/// Whether the session turn `r` parks as `turn_error` with its input undelivered.
///
/// It failed at one of [`PANE_STEPS`] before its agent ran, not stopped by a cancel or a drain. Its park leaves that
/// input unread, and the next turn is handed it again (a first turn's prompt included).
#[must_use]
pub fn parks_undelivered(r: &ExecResult) -> bool {
    r.stage == Stage::Prepare
        && !r.cancelled
        && !r.drained
        && r.failed_step
            .as_deref()
            .is_some_and(|s| PANE_STEPS.contains(&s))
}

/// Where a session turn goes: parked to wait for its next message, or settled as a one-shot run would be.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TurnSettle {
    Park(ParkReason),
    Settle(Settle),
}

/// Where the session turn `attempt` at `epoch` goes after its run.
///
/// No result (or someone else's), a guest that went away, or a turn whose work the park could not keep (its push
/// failed, its transcript is too large; a cancelled turn too) is `needs_review`, the work left in the slot's dock; a
/// cancel is `cancelled`; a turn that never reached the agent goes back to `queued`, except one whose pane or prompt
/// failed ([`PANE_STEPS`]), which parks as `turn_error` with its input left unread. Every end of the agent's call parks
/// the session: `turn_timeout` for a call stopped at the time limit, `turn_end` for Claude's verdict of success or a
/// provider limit it met ([`limit::hit`]; the runner parks that one until the reset),
/// `turn_memory_kill` when the OOM killer killed a process of the slot during it, else `turn_error`; never a failure.
#[must_use]
pub fn decide_turn(
    attempt: &str,
    epoch: u64,
    result: Option<&ExecResult>,
    stdout: &str,
) -> TurnSettle {
    let Some(r) = result.filter(|r| r.attempt_id == attempt && r.lease_epoch == epoch) else {
        return TurnSettle::Settle(Settle::NeedsReview);
    };
    if r.unkept.is_some() {
        return TurnSettle::Settle(Settle::NeedsReview);
    }
    if r.cancelled {
        return TurnSettle::Settle(Settle::Cancelled);
    }
    if r.reach
        .map_or(r.stage == Stage::Prepare, |x| x != Reach::Ran)
    {
        // its agent never ran, its tree (if made) already on the wip ref: a drained turn runs again where it may
        if r.drained {
            return TurnSettle::Settle(Settle::Drained);
        }
        if parks_undelivered(r) {
            return TurnSettle::Park(ParkReason::TurnError);
        }
        return TurnSettle::Settle(Settle::Queued);
    }
    if !r.container_active {
        return TurnSettle::Settle(Settle::NeedsReview);
    }
    if r.drained {
        return TurnSettle::Park(ParkReason::HostDraining);
    }
    if r.timed_out {
        return TurnSettle::Park(ParkReason::TurnTimeout);
    }
    if limit::hit(Agent::Claude, stdout, r.agent_stderr()).is_some() {
        return TurnSettle::Park(ParkReason::TurnEnd);
    }
    match agent::verdict_outcome(r.exit_code, stdout) {
        Outcome::Succeeded => TurnSettle::Park(ParkReason::TurnEnd),
        _ if r.oom_kills.is_some_and(|n| n > 0) => TurnSettle::Park(ParkReason::TurnMemoryKill),
        _ => TurnSettle::Park(ParkReason::TurnError),
    }
}

/// How far a session turn got: no tree made (nothing to park), its tree made with no run its verdict saw, or a run.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Reach {
    Unmade,
    Made,
    Ran,
}

impl Reach {
    #[must_use]
    pub const fn of(prepared: bool, stage: Stage) -> Self {
        match (prepared, stage) {
            (false, _) => Self::Unmade,
            (true, Stage::Prepare) => Self::Made,
            (true, Stage::Run) => Self::Ran,
        }
    }

    #[must_use]
    pub const fn parks(self) -> bool {
        !matches!(self, Self::Unmade)
    }
}

/// The ssh URL a push to an `https://github.com/<owner>/<repo>[.git]` repository goes to; `None` for any other.
#[must_use]
pub fn github_push_url(repo: &str) -> Option<String> {
    let path = repo.strip_prefix("https://github.com/")?;
    let path = path.strip_suffix(".git").unwrap_or(path);
    let (owner, name) = path.split_once('/')?;
    let part = |p: &str| {
        !p.is_empty()
            && !p.starts_with(['-', '.'])
            && p.bytes()
                .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'.' | b'-'))
    };
    (part(owner) && part(name)).then(|| format!("git@github.com:{owner}/{name}.git"))
}

fn bounded(unit: &'static str, argv: Vec<String>) -> Step {
    Step {
        limit_secs: Some(HAND_OFF_SECS),
        ..step(Stage::Run, unit, argv)
    }
}

fn pristine_steps(
    (git, env, system): (&str, &str, &str),
    checkout: &str,
    pristine: &str,
    branch: &str,
) -> [Step; 4] {
    let config = format!("{pristine}/config");
    let tool = |name: &str, args: &[&str]| {
        let mut v = clean_env((git, env, system));
        v.push(coreutil(env, name));
        v.extend(args.iter().map(|&a| a.to_owned()));
        v
    };
    [
        bounded(
            "exec-pool-pristine-dir",
            tool("mkdir", &["-m", "0700", "--", pristine]),
        ),
        bounded(
            CLONE_UNIT,
            pinned_git(
                (git, env, system),
                &[],
                &[
                    "clone",
                    "--quiet",
                    "--bare",
                    "--no-local",
                    "--template=",
                    "--single-branch",
                    "--branch",
                    branch,
                    "--",
                    checkout,
                    pristine,
                ],
            ),
        ),
        bounded("exec-pool-pristine-reset", tool("rm", &["--", &config])),
        bounded(
            "exec-pool-pristine-config",
            pinned_git(
                (git, env, system),
                &[],
                &["config", "--file", &config, "core.bare", "true"],
            ),
        ),
    ]
}

fn clean_env((git, env, system): (&str, &str, &str)) -> Vec<String> {
    let dir = |p: &str| {
        Path::new(p)
            .parent()
            .map_or_else(String::new, |d| d.display().to_string())
    };
    vec![
        env.to_owned(),
        "-i".to_owned(),
        format!("PATH={}:{}", dir(git), dir(env)),
        format!("GIT_CONFIG_SYSTEM={system}"),
        "GIT_CONFIG_GLOBAL=/dev/null".to_owned(),
        "GIT_TERMINAL_PROMPT=0".to_owned(),
        format!("GIT_SSH_COMMAND={}", coreutil(env, "false")),
    ]
}

fn coreutil(env: &str, tool: &str) -> String {
    Path::new(env).with_file_name(tool).display().to_string()
}

fn pinned_git((git, env, system): (&str, &str, &str), at: &[&str], args: &[&str]) -> Vec<String> {
    let no_ssh = coreutil(env, "false");
    let mut v = clean_env((git, env, system));
    v.push(git.to_owned());
    for pin in HAND_OFF_PINS {
        v.extend(["-c".to_owned(), pin.to_owned()]);
    }
    v.extend(["-c".to_owned(), format!("core.sshCommand={no_ssh}")]);
    v.extend(at.iter().chain(args).map(|&a| a.to_owned()));
    v
}

/// The commit `ls_remote`, the output of [`Manifest::pushed_check`], shows for `branch`; `None` when it shows none.
#[must_use]
pub fn remote_head(ls_remote: &str, branch: &str) -> Option<String> {
    let want = format!("refs/heads/{branch}");
    ls_remote
        .lines()
        .filter_map(|l| l.split_once('\t'))
        .find(|(_, r)| *r == want)
        .map(|(sha, _)| sha.to_owned())
}

/// `branch` if this run handed code back on it.
///
/// That is: the repository shows it after the run (`after`) at another commit than before (`before`), so neither an
/// earlier run's branch nor one left as it was counts, and a listing that failed tells nothing.
#[must_use]
pub fn handed_back(before: &Listed, after: &Listed, branch: &str) -> Option<String> {
    match (before, after) {
        (Listed::Absent, Listed::At(_)) => Some(branch.to_owned()),
        (Listed::At(b), Listed::At(a)) if a != b => Some(branch.to_owned()),
        _ => None,
    }
}

/// What a listing of the task's branch showed.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Listed {
    /// The listing failed.
    Unknown,
    Absent,
    /// The branch, at this commit.
    At(String),
}

#[derive(Debug, thiserror::Error, PartialEq, Eq)]
pub enum StepsError {
    #[error(transparent)]
    Agent(#[from] agent::Error),
    #[error(transparent)]
    Workspace(#[from] workspace::Error),
    #[error(
        "pi-offload's patch {0:?} is not its change.patch under the attempt's HOME/.cache/pi-offload"
    )]
    Patch(String),
    #[error("pi-offload exited 0 with status {0:?}: only a passed check is handed back")]
    NotPassed(agent::OffloadStatus),
    #[error("{0:?} has no pinned push URL (https://github.com/OWNER/NAME): nothing is handed back")]
    NoPushUrl(String),
}

/// How a run ended, for a check task's result: what stopped it first (the slot's run timeout, a cancel, a drain), else
/// its `exit`.
#[must_use]
pub const fn run_end(result: Option<&ExecResult>, exit: Option<i32>) -> agent::RunEnd {
    match result {
        Some(r) if r.cancelled => agent::RunEnd::Cancelled,
        Some(r) if r.drained => agent::RunEnd::Drained,
        Some(r) if r.timed_out => agent::RunEnd::TimedOut,
        _ => agent::RunEnd::Exit(exit),
    }
}

/// How one hand-off step went.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Ran {
    Passed,
    Failed,
    /// A cancel or a drain stopped it: named by the run's own flags, not a hand-off failure.
    Stopped,
}

/// Runs a hand-off's `steps` with `run` in order, the push's tries ([`PUSH_UNIT`], adjacent) until one passes.
///
/// `None` when the hand-off went through or was stopped; else the unit of the step that failed, a push's after its
/// last try.
pub fn run_hand_off(steps: &[Step], mut run: impl FnMut(&Step) -> Ran) -> Option<&'static str> {
    let mut pushed = false;
    let mut failed = None;
    for step in steps {
        if step.unit == PUSH_UNIT {
            if pushed {
                continue;
            }
            match run(step) {
                Ran::Passed => pushed = true,
                Ran::Failed => failed = Some(step.unit),
                Ran::Stopped => return None,
            }
            continue;
        }
        if failed.is_some() {
            break;
        }
        match run(step) {
            Ran::Passed => {}
            Ran::Failed => return Some(step.unit),
            Ran::Stopped => return None,
        }
    }
    if pushed { None } else { failed }
}

/// The exit code `systemd-run --wait --service-type=oneshot` reports for its unit, `None` for none.
///
/// 255 is `EXIT_EXCEPTION`, killed by a signal, so also `None`. Only exit 0 is a clean exit for a oneshot unit, so a
/// command a stopping guest killed with SIGTERM does not read as a success; a command's own 255 reads as unknown.
#[must_use]
pub fn guest_exit(code: Option<i32>) -> Option<i32> {
    code.filter(|&c| c != 255)
}

/// Where a run stopped. `Prepare`: the task's own argv never started, so nothing of it can have had an effect.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Stage {
    Prepare,
    Run,
}

/// What the helper reports for one attempt.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
#[expect(
    clippy::struct_excessive_bools,
    reason = "a record on the wire: each flag is one fact the helper reports, read on its own"
)]
pub struct ExecResult {
    pub schema_version: SchemaVersion,
    pub attempt_id: String,
    pub lease_epoch: u64,
    /// The last stage that started.
    pub stage: Stage,
    /// `None`: no exit status (killed by a signal, or the guest command could not be waited for).
    pub exit_code: Option<i32>,
    /// The helper stopped the guest command at its timeout.
    pub timed_out: bool,
    /// The helper stopped the attempt, before or during a step, for the runner's cancel marker.
    #[serde(default)]
    pub cancelled: bool,
    /// The helper stopped the attempt, before or during a step, for the runner's drain marker: the host powers off.
    #[serde(default)]
    pub drained: bool,
    /// The task's branch, `pool/<task id>`, when the repository shows it after the run.
    #[serde(default)]
    pub branch: Option<String>,
    /// The commit `branch` was at once this run pushed it: what the task wrote, so a merged pull request whose head
    /// is another was finished by someone else.
    #[serde(default)]
    pub head: Option<String>,
    /// Where a run that never reached its agent failed: a prepare step's unit, or `admit`, `dock`, `list`, `manifest`,
    /// `herdr`, `prompt` or
    /// `turn` outside one; `None` once its agent started, or for a run stopped by a cancel or a drain.
    #[serde(default)]
    pub failed_step: Option<String>,
    /// How a passed check's hand-off failed: the failing step, or the refusal. A step failure settles `needs_review`,
    /// as the check passed and its change is lost with the guest.
    #[serde(default)]
    pub hand_off_failed: Option<agent::HandOffFailure>,
    /// Where the park left a session turn's work on the remote, once its prepare steps ran and the work got there.
    #[serde(default)]
    pub parked_at: Option<ParkedAt>,
    /// Why the park could not keep a session turn's work (its push, its transcript too large): it stays in the dock.
    #[serde(default)]
    pub unkept: Option<String>,
    /// A session turn's, set by the helper once its steps are done; `None` from one before it.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub reach: Option<Reach>,
    /// The directory under `~/.claude/projects` of the transcript the helper put beside the manifest for the park.
    #[serde(default)]
    pub transcript: Option<String>,
    /// Native identity of the Codex state durably captured beside this run's result.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub native_session: Option<String>,
    /// The whole guest was positively verified stopped before exporting its isolated native home.
    #[serde(default, skip_serializing_if = "is_false")]
    pub native_stopped: bool,
    /// Bounded normalized Codex verdict, kept separately from the terminal capture.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub native_verdict: Option<String>,
    /// [`holds_tree`] once the run's agent ran: the branch's head is the checkout's HEAD and nothing is uncommitted.
    #[serde(default)]
    pub handed_back: Option<bool>,
    #[serde(default, skip_serializing_if = "is_false")]
    pub unpushed: bool,
    /// What the session turn's agent asked with `pool-wait`, taken from its tree after the detach.
    #[serde(default)]
    pub wake: Option<Wake>,
    /// The last inbox message prompted into the session turn's pane while it ran ([`TurnHint::mail`]), which the
    /// park marks read with what the claim handed over.
    #[serde(default)]
    pub upto: Option<i64>,
    /// Processes of the slot the kernel's OOM killer killed during the run, by its `memory.events`; `None`: none, or
    /// not read (so a runner rolled back past this field still reads a result with no kill).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub oom_kills: Option<u64>,
    /// Their names, as the kernel's log has them ([`oom_victims`]).
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub oom_victims: Vec<String>,
    /// `container@<slot>` was active when the command ended; a guest that went away leaves the outcome unknown.
    pub container_active: bool,
    pub stdout_tail: String,
    pub stderr_tail: String,
    /// The end of stderr when the agent's own step returned, before the hand-off, park and hand-back steps wrote to
    /// it: what [`ExecResult::agent_stderr`] reads a provider limit from. `None` from a helper before it.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub run_stderr_tail: Option<String>,
    pub prepare_ms: u64,
    pub run_ms: u64,
}

#[expect(
    clippy::trivially_copy_pass_by_ref,
    reason = "serde skip_serializing_if takes a reference"
)]
fn is_false(value: &bool) -> bool {
    !value
}

impl ExecResult {
    #[must_use]
    pub fn work_kept(&self) -> bool {
        self.parked_at.as_ref().is_some_and(|a| a.commit.is_some())
    }

    /// The agent's own stderr tail: [`Self::run_stderr_tail`], else the whole run's.
    #[must_use]
    pub fn agent_stderr(&self) -> &str {
        self.run_stderr_tail.as_deref().unwrap_or(&self.stderr_tail)
    }

    /// The result of `m`'s run before its first step: in preparing, nothing exited yet.
    #[must_use]
    pub fn begun(m: &Manifest) -> Self {
        Self {
            schema_version: SchemaVersion::CURRENT,
            attempt_id: m.attempt_id.clone(),
            lease_epoch: m.lease_epoch,
            stage: Stage::Prepare,
            exit_code: None,
            timed_out: false,
            cancelled: false,
            branch: None,
            head: None,
            failed_step: None,
            hand_off_failed: None,
            parked_at: None,
            unkept: None,
            reach: None,
            transcript: None,
            native_session: None,
            native_stopped: false,
            native_verdict: None,
            handed_back: None,
            unpushed: false,
            wake: None,
            upto: None,
            drained: false,
            oom_kills: None,
            oom_victims: Vec::new(),
            container_active: true,
            stdout_tail: String::new(),
            stderr_tail: String::new(),
            run_stderr_tail: None,
            prepare_ms: 0,
            run_ms: 0,
        }
    }

    /// # Errors
    /// What [`parse_versioned`] rejects.
    pub fn parse(json: &str) -> Result<Self, Error> {
        parse_versioned(json)
    }
}

/// What the runner tells the helper of a live session turn, on every heartbeat, beside the manifest.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TurnHint {
    pub schema_version: SchemaVersion,
    /// How long an idle agent stays in its pane before its session parks: shorter while work waits for a slot.
    pub grace_secs: u64,
    /// The session's unread messages sent since its claim, by inbox id: the helper prompts each once.
    pub mail: Vec<(i64, String)>,
}

impl TurnHint {
    /// # Errors
    /// What [`parse_versioned`] rejects.
    pub fn parse(json: &str) -> Result<Self, Error> {
        parse_versioned(json)
    }
}

#[must_use]
pub fn unpushed_after(head: Option<&str>, ahead: Option<&str>, after: &Listed) -> bool {
    let (Some(head), Some(ahead)) = (head, ahead) else {
        return true;
    };
    match ahead.trim().parse::<u64>() {
        Ok(0) => false,
        Ok(_) => !matches!(after, Listed::At(pushed) if pushed == head),
        Err(_) => true,
    }
}

#[must_use]
pub fn keeps(r: &ExecResult) -> bool {
    r.stage == Stage::Run
        && !r.cancelled
        && (r.unpushed || ((r.timed_out || r.drained) && r.handed_back != Some(true)))
}

#[must_use]
pub fn resume_before_run(
    mut steps: Vec<Step>,
    resume: Vec<(&'static str, Vec<String>)>,
) -> Vec<Step> {
    let at = steps.len().saturating_sub(1);
    steps.splice(
        at..at,
        resume.into_iter().map(|(unit, argv)| Step {
            stage: Stage::Prepare,
            unit,
            argv,
            limit_secs: None,
        }),
    );
    steps
}

pub fn record_kept(
    result: &mut ExecResult,
    kept: Result<ParkedAt, String>,
    branch: Option<(String, String)>,
) {
    match kept {
        Ok(at) => {
            result.parked_at = Some(at);
            if let Some((name, commit)) = branch {
                result.branch = Some(name);
                result.head = Some(commit);
            }
        }
        Err(e) => result.unkept = Some(e),
    }
}

const CUT_RETRIES: u64 = 2;

/// Where the attempt `attempt` at `epoch` settles after its run.
///
/// A cancel is `cancelled`. A host power-off is `drained` before the agent started, or after it when its work was kept
/// on the remote; `needs_review` when the keep failed ([`ExecResult::unkept`]), else `interrupted`. A time limit with
/// work kept is `drained` (its try given back) for the first [`CUT_RETRIES`] leases, then `queued`, else `needs_review`,
/// as is a guest that went away. Otherwise [`agent::outcome`] decides,
/// `needs_review` for a success whose commits the remote lacks ([`ExecResult::unpushed`]).
#[must_use]
pub fn decide(
    attempt: &str,
    epoch: u64,
    agent: Agent,
    result: Option<&ExecResult>,
    stdout: &str,
) -> Settle {
    let Some(r) = result.filter(|r| r.attempt_id == attempt && r.lease_epoch == epoch) else {
        return Settle::NeedsReview;
    };
    if r.cancelled {
        return Settle::Cancelled;
    }
    if r.unkept.is_some() && r.stage == Stage::Run && (r.drained || r.timed_out) {
        return Settle::NeedsReview;
    }
    // drained before its agent started, a run starts again elsewhere, its try given back; after, what it did is
    // unknown, and it is not replayed
    if r.drained {
        return if r.stage == Stage::Prepare || r.work_kept() {
            Settle::Drained
        } else {
            Settle::Interrupted
        };
    }
    if r.stage == Stage::Prepare {
        return Settle::Queued;
    }
    if r.timed_out && r.work_kept() {
        return if epoch <= CUT_RETRIES {
            Settle::Drained
        } else {
            Settle::Queued
        };
    }
    if r.timed_out
        || !r.container_active
        || matches!(
            r.hand_off_failed,
            Some(agent::HandOffFailure::Step(_) | agent::HandOffFailure::Guarded(_))
        )
    {
        return Settle::NeedsReview;
    }
    match agent::outcome(agent, r.exit_code, stdout, r.agent_stderr()) {
        Outcome::Succeeded if r.unpushed => Settle::NeedsReview,
        Outcome::Succeeded => Settle::Succeeded,
        Outcome::Failed => Settle::Failed,
        Outcome::NeedsReview => Settle::NeedsReview,
    }
}

/// The receipt a terminal settle carries; a fixture with no agent reports no effect. `None` for a settle that takes
/// none.
#[must_use]
pub fn receipt(task_id: &str, attempt_id: &str, lease_epoch: u64, to: Settle) -> Option<Receipt> {
    let outcome = match to {
        Settle::Succeeded => Outcome::Succeeded,
        Settle::Failed => Outcome::Failed,
        Settle::NeedsReview | Settle::Interrupted => Outcome::NeedsReview,
        Settle::Waiting | Settle::Queued | Settle::Cancelled | Settle::Drained => return None,
    };
    Some(Receipt {
        schema_version: SchemaVersion::CURRENT,
        task_id: task_id.to_owned(),
        attempt_id: attempt_id.to_owned(),
        lease_epoch,
        outcome,
        effects: Vec::new(),
        checkpoint: None,
    })
}

/// Whether `hold_secs` from `now` (unix seconds) ends before the host's poweroff: for a claim, that its run starts
/// well ahead of the drain; for a running attempt, that the drain has not begun.
///
/// `show` is `systemctl show -p LoadState -p NextElapseUSecRealtime --timestamp=unix` of its off timer. A timer with no next elapse is stopped, as a switch restarting
/// it leaves it for a moment: that claims nothing either.
///
/// # Errors
/// A timer that is not loaded, or output this does not read: the runner claims nothing then.
pub fn claim_fits(now: u64, hold_secs: u32, show: &str) -> Result<bool, String> {
    next_elapse(show).map(|off| now.saturating_add(u64::from(hold_secs)) <= off)
}

/// Whether the claim window is open: its closing timer fires before its opening one next, as both `systemctl show`
/// outputs read ([`claim_fits`]); a host restarted inside the window finds it open.
///
/// # Errors
/// Either timer not loaded or unread: the runner claims nothing then.
pub fn window_open(close_show: &str, open_show: &str) -> Result<bool, String> {
    Ok(next_elapse(close_show)? < next_elapse(open_show)?)
}

fn next_elapse(show: &str) -> Result<u64, String> {
    let field = |k: &str| {
        show.lines()
            .find_map(|l| l.strip_prefix(k)?.strip_prefix('='))
    };
    if field("LoadState") != Some("loaded") {
        return Err(format!("timer not loaded: {show:?}"));
    }
    let next = field("NextElapseUSecRealtime")
        .ok_or_else(|| format!("timer's next elapse missing: {show:?}"))?;
    next.strip_prefix('@')
        .and_then(|n| n.parse::<u64>().ok())
        .ok_or_else(|| format!("timer's next elapse unread: {next:?}"))
}

/// The host's drain request, beside each slot's runtime directory: root writes it (`exec-pool-drain on`,
/// `modules/homelab/exec-pool-runner.nix`) with the unix second it holds until, and removes it.
pub const DRAIN_REQUEST: &str = "drain";

/// Whether a drain request reading `marker` still holds at `now` (unix seconds): until the second it names.
///
/// One that names none holds, so a torn write stops claims rather than lets a deploy cut a turn; the deadline bounds a
/// request whose deploy died before it cleared it.
#[must_use]
pub fn drain_holds(marker: &str, now: u64) -> bool {
    marker
        .trim()
        .parse::<u64>()
        .ok()
        .is_none_or(|until| now < until)
}

/// `f`, again every `wait` while the queue is [`QueueError::Unavailable`] and `patience` lasts.
///
/// Nothing was committed then, so a retry cannot land twice, and a turn that ends while the queue restarts still
/// settles or parks. Any other outcome, [`QueueError::OutcomeUnknown`] included, is returned as it is.
///
/// # Errors
/// What `f` last returned.
pub fn while_unavailable<T>(
    patience: Duration,
    wait: Duration,
    mut f: impl FnMut() -> Result<T, QueueError>,
) -> Result<T, QueueError> {
    let t = Instant::now();
    loop {
        match f() {
            Err(QueueError::Unavailable(_)) if t.elapsed().saturating_add(wait) < patience => {
                thread::sleep(wait);
            }
            r => return r,
        }
    }
}

/// The last [`TAIL_BYTES`] of `bytes`, lossy UTF-8.
#[must_use]
pub fn tail(bytes: &[u8]) -> String {
    let from = bytes.len().saturating_sub(TAIL_BYTES);
    String::from_utf8_lossy(bytes.get(from..).unwrap_or_default()).into_owned()
}

/// Reads `path` only if it is a regular file, not a symlink, and is still the file that was checked when opened:
/// root reads the manifest from a directory the runner's user owns.
///
/// # Errors
/// Anything else, or a file larger than the read limit.
pub fn read_regular(path: &Path) -> io::Result<String> {
    read_regular_up_to(path, READ_LIMIT)
}

/// [`read_regular`] with its own bound of `limit` bytes.
///
/// # Errors
/// As [`read_regular`].
pub fn read_regular_up_to(path: &Path, limit: u64) -> io::Result<String> {
    let limit = usize::try_from(limit).unwrap_or(usize::MAX);
    String::from_utf8(read_bytes(path, limit)?).map_err(io::Error::other)
}

/// Linux's `O_NONBLOCK`, the same on x86-64 and aarch64.
const O_NONBLOCK: i32 = 0o4000;

/// [`read_regular`]'s bytes, up to `limit` of them.
///
/// # Errors
/// As [`read_regular`].
pub fn read_bytes(path: &Path, limit: usize) -> io::Result<Vec<u8>> {
    let before = std::fs::symlink_metadata(path)?;
    if !before.file_type().is_file() {
        return Err(io::Error::other(format!(
            "{} is not a regular file",
            path.display()
        )));
    }
    // non-blocking: a FIFO swapped in after the check would otherwise hang the open
    let file = std::fs::OpenOptions::new()
        .read(true)
        .custom_flags(O_NONBLOCK)
        .open(path)?;
    let opened = file.metadata()?;
    if (opened.dev(), opened.ino()) != (before.dev(), before.ino()) {
        return Err(io::Error::other(format!(
            "{} changed while opened",
            path.display()
        )));
    }
    let mut buf = Vec::new();
    file.take(u64::try_from(limit).map_or(u64::MAX, |n| n.saturating_add(1)))
        .read_to_end(&mut buf)?;
    if buf.len() > limit {
        return Err(io::Error::other(format!(
            "{} is over {limit} bytes",
            path.display()
        )));
    }
    Ok(buf)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn task() -> serde_json::Value {
        json!({
            "schema_version": 1, "id": "t1", "idempotency_key": "k1",
            "source": { "repo": "https://example.org/r.git", "rev": "abc123" },
            "command": { "agent": "none", "argv": ["cargo", "test", "--offline"], "workdir": "crates/x" },
            "capabilities": ["rust"], "resource_class": "small", "credential_class": "none",
            "retry": { "max_attempts": 2 }
        })
    }

    fn manifest(task: &serde_json::Value) -> Result<Manifest, Error> {
        Manifest::parse(
            &json!({ "schema_version": 1, "slot": "pool1", "attempt_id": "t1.a", "lease_epoch": 3, "task": task })
                .to_string(),
        )
    }

    fn checked_command() -> serde_json::Value {
        json!({ "agent": "pi", "argv": ["fix x"], "workdir": "crates/x",
                "check": { "cmd": "cargo test", "rounds": 3, "timeout_secs": 60 } })
    }

    fn checked() -> Manifest {
        let mut t = task();
        t["source"]["repo"] = json!("https://github.com/o/r.git");
        t["command"] = json!({ "agent": "pi", "argv": ["\n  \nfix x\nand more"], "workdir": "crates/x",
                               "check": { "cmd": "cargo test", "rounds": 3, "timeout_secs": 60 } });
        manifest(&t).unwrap()
    }

    fn verdict(status: &str, patch: Option<&str>) -> agent::Offload {
        let line = json!({ "status": status, "rounds": 2, "patch": patch }).to_string();
        let m = checked();
        agent::offload(m.task.command.check.as_ref().unwrap(), &line).unwrap()
    }

    #[test]
    fn a_run_that_exited_0_hands_off_only_a_passed_verdict_read_whole() {
        let m = checked();
        let ws = m.workspace("/home/u").unwrap();
        let check = m.task.command.check.clone().unwrap();
        let patch = format!("{}/.cache/pi-offload/1700-1-ab/change.patch", ws.home());
        let line = |status: &str| {
            format!(
                "noise\n{}\n",
                json!({ "status": status, "rounds": 1, "patch": patch })
            )
        };
        let tools = ("/git", "/env");
        assert_eq!(
            m.hand_off_after(&ws, tools, (&check, &line("passed"), true))
                .unwrap()
                .len(),
            6 + usize::try_from(HAND_OFF_PUSHES).unwrap()
        );
        for (stdout, whole, why) in [
            (line("passed"), false, "no verdict"),
            ("Traceback\n".to_owned(), true, "no verdict"),
            (format!("{}trailing\n", line("passed")), true, "no verdict"),
            (line("failed"), true, "only a passed check"),
            (line("invalid"), true, "only a passed check"),
        ] {
            let got = m.hand_off_after(&ws, tools, (&check, &stdout, whole));
            assert!(
                got.as_ref().is_err_and(|e| e.contains(why)),
                "{stdout:?} whole={whole}: {got:?}"
            );
        }
    }

    #[test]
    fn a_check_run_s_end_is_what_stopped_it_first_else_its_exit() {
        use agent::RunEnd;
        let r = |timed_out, cancelled, drained| ExecResult {
            timed_out,
            cancelled,
            drained,
            ..result(Stage::Run, Some(0))
        };
        assert_eq!(run_end(None, Some(3)), RunEnd::Exit(Some(3)));
        assert_eq!(
            run_end(Some(&r(false, false, false)), Some(0)),
            RunEnd::Exit(Some(0))
        );
        assert_eq!(run_end(Some(&r(true, true, true)), None), RunEnd::Cancelled);
        assert_eq!(
            run_end(Some(&r(true, false, false)), None),
            RunEnd::TimedOut
        );
        assert_eq!(
            run_end(Some(&r(false, true, true)), None),
            RunEnd::Cancelled
        );
        assert_eq!(run_end(Some(&r(false, false, true)), None), RunEnd::Drained);
    }

    fn unit(unit: &'static str) -> Step {
        step(Stage::Run, unit, Vec::new())
    }

    fn hand_off_steps() -> Vec<Step> {
        let m = checked();
        let ws = m.workspace("/home/u").unwrap();
        let patch = format!("{}/.cache/pi-offload/1700-1-ab/change.patch", ws.home());
        m.hand_off(&ws, ("/git", "/env"), &verdict("passed", Some(&patch)))
            .unwrap()
    }

    #[test]
    fn a_push_is_tried_again_until_one_passes_and_only_a_last_failure_fails_the_hand_off() {
        let run = |script: &[Ran]| {
            let mut tried = Vec::new();
            let mut script = script.iter();
            let failed = run_hand_off(&hand_off_steps(), |s| {
                tried.push(s.unit);
                *script.next().unwrap()
            });
            (failed, tried)
        };
        let before = |then: &[Ran]| [&[Ran::Passed; 6][..], then].concat();
        let (failed, tried) = run(&before(&[Ran::Failed, Ran::Passed]));
        assert_eq!(failed, None);
        assert_eq!(tried.iter().filter(|u| **u == PUSH_UNIT).count(), 2);
        let (failed, tried) = run(&before(&[Ran::Failed, Ran::Failed, Ran::Failed]));
        assert_eq!(failed, Some(PUSH_UNIT));
        assert_eq!(tried.len(), 9);
        let (failed, tried) = run(&[Ran::Passed, Ran::Passed, Ran::Passed, Ran::Failed]);
        assert_eq!(failed, Some(CLONE_UNIT));
        assert_eq!(tried.len(), 4);
        let (failed, tried) = run(&[Ran::Passed, Ran::Passed, Ran::Failed]);
        assert_eq!(failed, Some("exec-pool-pristine-dir"));
        assert_eq!(tried.len(), 3);
        let (failed, tried) = run(&[Ran::Failed]);
        assert_eq!(failed, Some("exec-pool-apply"));
        assert_eq!(tried, ["exec-pool-apply"]);
        let (failed, tried) = run(&before(&[Ran::Failed, Ran::Stopped]));
        assert_eq!(failed, None);
        assert_eq!(tried.len(), 8);
        assert_eq!(
            run_hand_off(&[unit("exec-pool-commit")], |_| Ran::Failed),
            Some("exec-pool-commit")
        );
    }

    #[test]
    fn a_stopped_run_and_a_failed_hand_off_name_their_cause_in_the_reason() {
        use agent::{HandOffFailure, RunEnd};
        let m = checked();
        let check = m.task.command.check.unwrap();
        let line = json!({ "status": "passed", "rounds": 1, "patch": "/p" }).to_string();
        let reason = |stdout: &str, end, failed: Option<&HandOffFailure>| {
            agent::settled_offload(&check, stdout, false, (end, failed))
                .reason
                .unwrap()
        };
        for (end, want) in [
            (RunEnd::TimedOut, "timed_out"),
            (RunEnd::Cancelled, "cancelled"),
            (RunEnd::Drained, "drained"),
        ] {
            assert!(reason("", end, None).contains(want), "{end:?}");
        }
        let push = HandOffFailure::Step(PUSH_UNIT.to_owned());
        let got = reason(&line, RunEnd::Exit(Some(128)), Some(&push));
        assert!(
            got.contains("exec-pool-push") && got.contains("exit 128"),
            "{got}"
        );
        let got = reason(&line, RunEnd::TimedOut, Some(&push));
        assert!(
            got.contains("exec-pool-push timed_out") && !got.contains("run timeout"),
            "{got}"
        );
        let refused = HandOffFailure::Refused("bad patch".to_owned());
        assert!(reason("", RunEnd::Exit(Some(1)), Some(&refused)).contains("bad patch"));
    }

    #[test]
    fn a_failed_hand_off_step_settles_needs_review_not_failed() {
        let mut r = result(Stage::Run, Some(1));
        r.attempt_id = "t1.a".to_owned();
        r.lease_epoch = 3;
        assert_eq!(decide("t1.a", 3, Agent::Pi, Some(&r), ""), Settle::Failed);
        r.hand_off_failed = Some(agent::HandOffFailure::Step(PUSH_UNIT.to_owned()));
        assert_eq!(
            decide("t1.a", 3, Agent::Pi, Some(&r), ""),
            Settle::NeedsReview
        );
        r.hand_off_failed = Some(agent::HandOffFailure::Refused("x".to_owned()));
        assert_eq!(decide("t1.a", 3, Agent::Pi, Some(&r), ""), Settle::Failed);
        r.hand_off_failed = Some(agent::HandOffFailure::Guarded("scripts/x.allow".to_owned()));
        assert_eq!(
            decide("t1.a", 3, Agent::Pi, Some(&r), ""),
            Settle::NeedsReview
        );
    }

    #[test]
    fn a_source_with_no_pinned_push_url_is_refused_not_pushed_to_origin() {
        let ws = checked().workspace("/home/u").unwrap();
        let patch = format!("{}/.cache/pi-offload/1700-1-ab/change.patch", ws.home());
        for repo in [
            "https://example.org/r.git",
            "/srv/r.git",
            "https://github.com/o",
            "https://github.com/-o/r.git",
            "git@github.com:o/r.git",
        ] {
            let mut t = task();
            t["source"]["repo"] = json!(repo);
            t["command"] = checked_command();
            let got = manifest(&t).unwrap().hand_off(
                &ws,
                ("/git", "/env"),
                &verdict("passed", Some(&patch)),
            );
            assert!(
                matches!(got, Err(StepsError::NoPushUrl(_))),
                "{repo}: {got:?}"
            );
        }
    }

    const CLEAN: [&str; 7] = [
        "/env",
        "-i",
        "PATH=/:/",
        "GIT_CONFIG_SYSTEM=/etc/gitconfig",
        "GIT_CONFIG_GLOBAL=/dev/null",
        "GIT_TERMINAL_PROMPT=0",
        "GIT_SSH_COMMAND=/false",
    ];
    const PINNED: [&str; 15] = [
        "/git",
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "protocol.ext.allow=never",
        "-c",
        "credential.helper=",
        "-c",
        "core.gitProxy=",
        "-c",
        "commit.gpgsign=false",
        "-c",
        "core.fsmonitor=false",
        "-c",
        "core.sshCommand=/false",
    ];
    const WORK: &str = "/home/u/attempts/74312e61-3/work";
    const PRISTINE: &str = "/home/u/attempts/74312e61-3/hand-off.git";

    fn passed_hand_off() -> (Vec<Step>, String) {
        let m = checked();
        let ws = m.workspace("/home/u").unwrap();
        let patch = format!("{}/.cache/pi-offload/1700-1-ab/change.patch", ws.home());
        let steps = m
            .hand_off(&ws, ("/git", "/env"), &verdict("passed", Some(&patch)))
            .unwrap();
        (steps, patch)
    }

    fn after_git(step: &Step) -> &[String] {
        let git: Vec<String> = CLEAN.iter().chain(&PINNED).map(|&a| a.to_owned()).collect();
        assert!(step.argv.starts_with(&git), "{:?}", step.argv);
        step.argv.get(git.len()..).unwrap()
    }

    #[test]
    fn a_passed_check_s_hand_off_runs_its_steps_in_order_within_their_bounds() {
        let (steps, _) = passed_hand_off();
        let units: Vec<_> = steps.iter().map(|s| (s.stage, s.unit)).collect();
        assert_eq!(
            units,
            [
                (Stage::Run, "exec-pool-apply"),
                (Stage::Run, "exec-pool-commit"),
                (Stage::Run, "exec-pool-pristine-dir"),
                (Stage::Run, "exec-pool-pristine"),
                (Stage::Run, "exec-pool-pristine-reset"),
                (Stage::Run, "exec-pool-pristine-config"),
                (Stage::Run, "exec-pool-push"),
                (Stage::Run, "exec-pool-push"),
                (Stage::Run, "exec-pool-push")
            ]
        );
        assert!(
            steps[..6]
                .iter()
                .all(|s| s.limit_secs == Some(HAND_OFF_SECS))
        );
        assert!(
            steps[6..]
                .iter()
                .all(|s| s.limit_secs == Some(HAND_OFF_SECS / HAND_OFF_PUSHES))
        );
    }

    #[test]
    fn a_passed_check_s_patch_is_applied_committed_and_pushed_on_the_task_s_branch() {
        let (steps, patch) = passed_hand_off();
        assert_eq!(
            after_git(&steps[0]),
            ["-C", WORK, "apply", "--index", &patch]
        );
        assert_eq!(
            after_git(&steps[1]),
            [
                "-C",
                WORK,
                "commit",
                "--quiet",
                "-m",
                "pool: fix x",
                "-m",
                "Why: exec-pool task t1 ran pi-offload, which passed its check in 2 of 3 rounds."
            ]
        );
        for step in &steps[6..] {
            assert_eq!(
                after_git(step),
                [
                    "--git-dir",
                    PRISTINE,
                    "push",
                    "--quiet",
                    "git@github.com:o/r.git",
                    "refs/heads/pool/t1"
                ]
            );
        }
    }

    #[test]
    fn the_push_s_clone_is_made_by_the_runner_and_its_config_replaced() {
        let (steps, _) = passed_hand_off();
        let clean = CLEAN.map(str::to_owned);
        let config = format!("{PRISTINE}/config");
        assert!(steps[2].argv.starts_with(&clean));
        assert_eq!(
            steps[2].argv.get(CLEAN.len()..).unwrap(),
            ["/mkdir", "-m", "0700", "--", PRISTINE]
        );
        assert_eq!(
            after_git(&steps[3]),
            [
                "clone",
                "--quiet",
                "--bare",
                "--no-local",
                "--template=",
                "--single-branch",
                "--branch",
                "pool/t1",
                "--",
                WORK,
                PRISTINE
            ]
        );
        assert!(steps[4].argv.starts_with(&clean));
        assert_eq!(
            steps[4].argv.get(CLEAN.len()..).unwrap(),
            ["/rm", "--", &config]
        );
        assert_eq!(
            after_git(&steps[5]),
            ["config", "--file", &config, "core.bare", "true"]
        );
    }

    #[test]
    fn a_verdict_that_did_not_pass_or_a_foreign_patch_is_no_hand_off() {
        let m = checked();
        let ws = m.workspace("/home/u").unwrap();
        let patch = format!("{}/.cache/pi-offload/1700-1-ab/change.patch", ws.home());
        for status in ["failed", "invalid", "error"] {
            assert!(
                matches!(
                    m.hand_off(&ws, ("/git", "/env"), &verdict(status, Some(&patch))),
                    Err(StepsError::NotPassed(_))
                ),
                "an exit 0 that did not pass is no hand-off but a failure: {status}"
            );
        }
        let home = ws.home();
        for bad in [
            None,
            Some(String::new()),
            Some("/etc/change.patch".to_owned()),
            Some(format!("{home}/change.patch")),
            Some(format!("{home}/../x/change.patch")),
            Some(format!("{home}/a//change.patch")),
            Some(format!("{home}/a/../../x/change.patch")),
            Some(format!("{home}/a\nb/change.patch")),
            Some(format!("{home}/a/other.patch")),
            Some(format!("{home}x/a/change.patch")),
            Some(format!("{home}/a/change.patch")),
            Some(format!("{home}/.cache/pi-offload/change.patch")),
            Some(format!("{home}/.cache/pi-offload/a/b/change.patch")),
            Some(format!("{home}/.cache/pi-offload/../change.patch")),
            Some(format!("{home}/.cache/pi-offload/.x/change.patch")),
        ] {
            assert!(
                matches!(
                    m.hand_off(&ws, ("/git", "/env"), &verdict("passed", bad.as_deref())),
                    Err(StepsError::Patch(_))
                ),
                "{bad:?}"
            );
        }
    }

    #[test]
    fn a_drain_request_holds_until_its_deadline_and_a_torn_one_holds() {
        assert!(drain_holds("1000\n", 999));
        assert!(!drain_holds("1000\n", 1000));
        assert!(drain_holds("", 5));
        assert!(drain_holds("soon", 5));
    }

    #[test]
    fn the_queue_away_is_waited_out_and_nothing_else_is_retried() {
        let mut calls = 0_u32;
        let r = while_unavailable(Duration::from_secs(5), Duration::from_millis(1), || {
            calls = calls.saturating_add(1);
            if calls < 3 {
                Err(QueueError::Unavailable("restarting".to_owned()))
            } else {
                Ok(calls)
            }
        });
        assert!(matches!(r, Ok(3)));
        let mut calls = 0_u32;
        let r: Result<(), _> =
            while_unavailable(Duration::from_secs(5), Duration::from_millis(1), || {
                calls = calls.saturating_add(1);
                Err(QueueError::OutcomeUnknown("commit".to_owned()))
            });
        assert!(matches!(r, Err(QueueError::OutcomeUnknown(_))) && calls == 1);
        // past its patience the outage is the caller's: the lease is the reconciler's to expire
        let r: Result<(), _> = while_unavailable(Duration::ZERO, Duration::from_millis(1), || {
            Err(QueueError::Unavailable("down".to_owned()))
        });
        assert!(matches!(r, Err(QueueError::Unavailable(_))));
    }

    #[test]
    fn a_claim_fits_only_a_lease_that_ends_before_the_poweroff() {
        let show = |next: &str| format!("LoadState=loaded\nNextElapseUSecRealtime={next}\n");
        // 20:10 and a 50-minute lease against 21:00
        let off = 1_764_014_400;
        assert_eq!(
            claim_fits(off - 3000, 3000, &show(&format!("@{off}"))),
            Ok(true)
        );
        assert_eq!(
            claim_fits(off - 2999, 3000, &show(&format!("@{off}"))),
            Ok(false)
        );
        for bad in [
            "LoadState=not-found\nNextElapseUSecRealtime=\n".to_owned(),
            show(""),
            show("Tue 2026-11-24 21:00:00 CET"),
            "LoadState=loaded\n".to_owned(),
            String::new(),
        ] {
            assert!(claim_fits(0, 3000, &bad).is_err(), "{bad:?}");
        }
    }

    #[test]
    fn the_claim_window_is_open_while_it_closes_before_it_opens_again() {
        let show = |next: &str| format!("LoadState=loaded\nNextElapseUSecRealtime={next}\n");
        let (close_at_0830, open_at_2100) = (1_764_052_200, 1_764_097_200);
        assert_eq!(
            window_open(
                &show(&format!("@{close_at_0830}")),
                &show(&format!("@{open_at_2100}"))
            ),
            Ok(true)
        );
        assert_eq!(
            window_open(
                &show(&format!("@{}", close_at_0830 + 86_400)),
                &show(&format!("@{open_at_2100}"))
            ),
            Ok(false)
        );
        let stopped = "LoadState=loaded\nNextElapseUSecRealtime=\n";
        assert!(window_open(stopped, &show(&format!("@{open_at_2100}"))).is_err());
        assert!(window_open(&show(&format!("@{close_at_0830}")), "LoadState=not-found\n").is_err());
    }

    fn d(attempt: &str, epoch: u64, r: Option<&ExecResult>) -> Settle {
        decide(attempt, epoch, Agent::None, r, "")
    }

    fn result(stage: Stage, exit_code: Option<i32>) -> ExecResult {
        ExecResult {
            schema_version: SchemaVersion::CURRENT,
            attempt_id: "t1.a".to_owned(),
            lease_epoch: 3,
            stage,
            exit_code,
            timed_out: false,
            cancelled: false,
            branch: None,
            head: None,
            failed_step: None,
            hand_off_failed: None,
            parked_at: None,
            unkept: None,
            reach: None,
            transcript: None,
            native_session: None,
            native_stopped: false,
            native_verdict: None,
            handed_back: None,
            unpushed: false,
            wake: None,
            upto: None,
            drained: false,
            oom_kills: None,
            oom_victims: Vec::new(),
            container_active: true,
            stdout_tail: String::new(),
            stderr_tail: String::new(),
            run_stderr_tail: None,
            prepare_ms: 1,
            run_ms: 1,
        }
    }

    #[test]
    fn manifest_round_trips_and_names_its_directory_safely() {
        let m = manifest(&task()).unwrap();
        assert_eq!(
            Manifest::parse(&serde_json::to_string(&m).unwrap()).unwrap(),
            m
        );
        assert_eq!(m.run_dir(), "74312e61-3");
        let odd = Manifest {
            attempt_id: "../x/y".to_owned(),
            ..m
        };
        assert!(!odd.run_dir().contains('/') && !odd.run_dir().contains(".."));
    }

    #[test]
    fn manifest_refuses_another_version_an_unknown_field_and_an_option_for_a_rev() {
        let mut bad = task();
        bad["source"]["rev"] = json!("--upload-pack=x");
        assert!(manifest(&bad).is_err());
        let mut extra = task();
        extra["token"] = json!("secret");
        assert!(manifest(&extra).is_err());
        let v2 = json!({ "schema_version": 2, "slot": "pool1", "attempt_id": "a", "lease_epoch": 1, "task": task() });
        assert_eq!(
            Manifest::parse(&v2.to_string()),
            Err(Error::SchemaVersion(2))
        );
    }

    fn steps(m: &Manifest) -> [(Stage, Vec<String>); 5] {
        let ws = m.workspace("/home/u").unwrap();
        let all: Vec<(Stage, Vec<String>)> = m
            .steps(
                &ws,
                ("/git", "/env", "/mkdir"),
                ("Pool", "pool@example.org"),
            )
            .unwrap()
            .into_iter()
            .map(|s| (s.stage, s.argv))
            .collect();
        all.try_into().unwrap()
    }

    const UUID: &str = "a3a7c578-9125-8a32-a933-73a095d4a27b";

    fn session(input: &str) -> Manifest {
        let mut t = task();
        t["command"] =
            json!({ "agent": "claude", "argv": ["fix it", "opus"], "workdir": "crates/x" });
        Manifest::parse(
            &json!({ "schema_version": 1, "slot": "pool1", "attempt_id": "t1.a", "lease_epoch": 3, "task": t,
                     "session": { "uuid": UUID, "input": input, "upto": 7 } })
            .to_string(),
        )
        .unwrap()
    }

    #[test]
    fn native_turn_resumes_only_its_explicit_identity_and_rejects_mixed_state() {
        let mut json = serde_json::to_value(session("follow up")).unwrap();
        json["task"]["command"]["agent"] = serde_json::json!("codex");
        json["task"]["command"]["argv"] = serde_json::json!(["initial", "gpt-6-luna"]);
        json["session"]["transcript"] = serde_json::Value::Null;
        let first = Manifest::parse(&json.to_string()).unwrap();
        let ws = Workspace::new("/home/worker", &first.attempt_id, first.lease_epoch).unwrap();
        let start = first
            .turn(&ws, (Some("dtach"), "env"), agent::Turn::Start)
            .unwrap();
        assert!(!start.argv.iter().any(|a| a == "resume" || a == "--latest"));
        let native = "8c9d0d44-37da-4c21-b266-38fdb6e40430";
        json["session"]["native_session"] = serde_json::json!(native);
        let resumed = Manifest::parse(&json.to_string()).unwrap();
        let call = resumed
            .turn(&ws, (Some("dtach"), "env"), agent::Turn::Resume)
            .unwrap();
        assert_eq!(&call.argv[call.argv.len() - 2..], ["resume", native]);
        assert!(
            !call
                .argv
                .iter()
                .any(|a| a == &resumed.session.as_ref().unwrap().uuid)
        );
        assert!(
            resumed
                .turn(&ws, (None, "env"), agent::Turn::Resume)
                .is_err()
        );
        json["session"]["transcript"] = serde_json::json!("-session-cur-work");
        assert!(Manifest::parse(&json.to_string()).is_err());
        json["session"]["transcript"] = serde_json::Value::Null;
        json["task"]["command"]["agent"] = serde_json::json!("claude");
        assert!(Manifest::parse(&json.to_string()).is_err());
    }

    fn session_steps(m: &Manifest, resume: &Resume) -> Vec<Step> {
        let ws = m.workspace("/home/u").unwrap();
        m.session_steps(
            &ws,
            ("/git", "/env", "/mkdir"),
            ("Pool", "pool@example.org"),
            (resume, relink("/cp", "/home/u"), "/install"),
        )
        .unwrap()
    }

    #[test]
    fn every_turn_clones_into_the_empty_dock_and_returns_to_its_last_park() {
        let m = session("fix it");
        let units = |steps: &[Step]| steps.iter().map(|s| s.unit).collect::<Vec<_>>();
        let first = session_steps(&m, &Resume::Rev);
        assert_eq!(
            units(&first),
            [
                "exec-pool-root",
                "exec-pool-workspace",
                "exec-pool-clone",
                "exec-pool-checkout",
                "exec-pool-relink"
            ]
        );
        assert!(first.iter().all(|s| s.stage == Stage::Prepare));
        // the scratch in the slot home, the checkout in the dock, on the task's branch
        let dir = "/home/u/attempts/74312e61-3";
        assert_eq!(
            first[1].argv,
            [
                "/mkdir",
                "-m",
                "0700",
                "--",
                dir,
                &format!("{dir}/tmp"),
                &format!("{dir}/out")
            ]
        );
        assert!(first[2].argv.ends_with(&[
            "--".into(),
            "https://example.org/r.git".into(),
            SESSION_WORK.into()
        ]));
        assert!(
            first[3]
                .argv
                .ends_with(&["-b".into(), "pool/t1".into(), "abc123".into()])
        );
        assert_eq!(
            first[4].argv,
            [
                "/cp",
                "-rsTH",
                "--no-preserve=mode",
                "--remove-destination",
                "/home/u/.local/state/home-manager/gcroots/current-home/home-files",
                SESSION_HOME
            ]
        );
        let mut later = m;
        if let Some(s) = later.session.as_mut() {
            s.transcript = Some("-session-cur-work-crates-x".to_owned());
        }
        let resumed = session_steps(&later, &Resume::Snapshot("s1".to_owned()));
        assert_eq!(
            units(&resumed),
            [
                "exec-pool-root",
                "exec-pool-workspace",
                "exec-pool-clone",
                "exec-pool-fetch",
                "exec-pool-checkout",
                "exec-pool-restore",
                "exec-pool-relink",
                "exec-pool-transcript"
            ]
        );
        assert!(
            resumed[3]
                .argv
                .ends_with(&["origin".into(), "refs/pool-wip/t1".into()])
        );
        assert!(
            resumed[4]
                .argv
                .ends_with(&["-B".into(), "pool/t1".into(), "s1^".into()])
        );
        assert_eq!(
            resumed[7].argv,
            [
                "/install",
                "-D",
                "-m",
                "0600",
                "--",
                "/session/cur/transcript.jsonl",
                &format!("{SESSION_HOME}/.claude/projects/-session-cur-work-crates-x/{UUID}.jsonl")
            ]
        );
        let mut outside = later;
        if let Some(s) = outside.session.as_mut() {
            s.transcript = Some("..".to_owned());
        }
        assert!(Manifest::parse(&serde_json::to_string(&outside).unwrap()).is_err());
    }

    #[test]
    fn a_turn_starts_its_session_until_a_transcript_exists_then_resumes_it() {
        let m = session("now add a test");
        let ws = m.workspace("/home/u").unwrap();
        let tools = (Some("/dtach"), "/env");
        let start = m.turn(&ws, tools, agent::Turn::Start).unwrap();
        assert_eq!(start.stage, Stage::Run);
        assert_eq!(
            start.argv[..6],
            [
                "/env",
                "-C",
                &format!("{SESSION_WORK}/crates/x"),
                "--",
                &format!("HOME={SESSION_HOME}"),
                "TMPDIR=/home/u/attempts/74312e61-3/tmp"
            ]
        );
        // interactive Claude as a named worker ran it, in a terminal the slot's pane attaches to: no print mode
        assert_eq!(
            start.argv[6..],
            [
                "/dtach",
                "-N",
                agent::AGENT_SOCKET,
                "/env",
                "TERM=xterm-256color",
                "HERDR_AUTOATTACH_DISABLED=1",
                "fish",
                "-c",
                "claude $argv",
                "--",
                "--dangerously-skip-permissions",
                "--model",
                "opus",
                "--session-id",
                UUID
            ]
        );
        let resumed = m.turn(&ws, tools, agent::Turn::Resume).unwrap();
        assert_eq!(resumed.argv[resumed.argv.len() - 2..], ["--resume", UUID]);
        assert!(
            !start
                .argv
                .iter()
                .any(|a| a == "-p" || a.contains("now add a test"))
        );
        let one_shot = manifest(&task()).unwrap();
        assert!(one_shot.turn(&ws, tools, agent::Turn::Start).is_err());
        // a runner with no pane (sessionSurface = "headless") runs the turn in print mode, its input the prompt
        let headless = m.turn(&ws, (None, "/env"), agent::Turn::Start).unwrap();
        assert_eq!(
            headless.argv[6..15],
            [
                "claude",
                "-p",
                "--output-format",
                "json",
                "--dangerously-skip-permissions",
                "--model",
                "opus",
                "--session-id",
                UUID
            ]
        );
        assert!(
            headless.argv[15] == "--"
                && headless.argv[16].starts_with("You run as an execution pool task")
                && headless.argv[16].ends_with("now add a test")
        );
        let resumed = m.turn(&ws, (None, "/env"), agent::Turn::Resume).unwrap();
        assert_eq!(
            resumed.argv[resumed.argv.len() - 4..],
            ["--resume", UUID, "--", "now add a test"]
        );
    }

    #[test]
    fn a_turn_is_told_the_rules_when_it_starts_its_session_and_only_its_input_after() {
        let m = session("now add a test");
        let start = agent::turn_input(&m.task, "now add a test", agent::Turn::Start).unwrap();
        assert!(
            start.starts_with("You run as an execution pool task")
                && start.contains("pool-wait")
                && start.ends_with("now add a test")
        );
        assert_eq!(
            agent::turn_input(&m.task, "now add a test", agent::Turn::Resume).unwrap(),
            "now add a test"
        );
        assert!(agent::turn_input(&m.task, "", agent::Turn::Resume).is_err());
    }

    #[test]
    fn a_parked_turn_names_where_its_work_is_on_the_remote() {
        let m = session("x");
        let at = ParkedAt {
            name: "refs/pool-wip/t1".to_owned(),
            commit: Some("s1".to_owned()),
        };
        let c = session_checkpoint(&m.task, 4, &at);
        assert_eq!(c.validate(), Ok(()), "what Store::park validates");
        assert_eq!(
            (c.uri.as_str(), c.digest.as_str(), c.generation),
            ("https://example.org/r.git#refs/pool-wip/t1", "s1", 4)
        );
        let none = ParkedAt {
            name: "refs/heads/pool/t1".to_owned(),
            commit: None,
        };
        assert_eq!(session_checkpoint(&m.task, 4, &none).digest, "absent");
    }

    #[test]
    fn a_run_stopped_for_a_poweroff_parks_its_turn_or_goes_back_to_the_queue() {
        let drained = ExecResult {
            drained: true,
            exit_code: None,
            ..result(Stage::Run, Some(0))
        };
        assert_eq!(
            decide_turn("t1.a", 3, Some(&drained), ""),
            TurnSettle::Park(ParkReason::HostDraining)
        );
        assert_eq!(
            decide("t1.a", 3, Agent::Claude, Some(&drained), ""),
            Settle::Interrupted,
            "a one-shot run its agent began may have pushed: review, never a replay"
        );
        assert!(receipt("t1", "t1.a", 3, Settle::Interrupted).is_some());
        let preparing = ExecResult {
            stage: Stage::Prepare,
            ..drained
        };
        assert_eq!(
            decide("t1.a", 3, Agent::Claude, Some(&preparing), ""),
            Settle::Drained,
            "one its agent never reached starts again elsewhere"
        );
        assert_eq!(
            decide_turn("t1.a", 3, Some(&preparing), ""),
            TurnSettle::Settle(Settle::Drained),
            "a turn its agent never reached runs again, its tree as it was"
        );
        let m = manifest(&task()).unwrap();
        assert_ne!(m.drain_token(), m.cancel_token());
        assert!(m.drain_token().starts_with(m.cancel_token().trim_end()));
    }

    #[test]
    fn every_prepared_turn_parks_and_any_push_that_failed_blocks_it_in_review() {
        assert_eq!(
            Reach::of(true, Stage::Prepare),
            Reach::Made,
            "a verdict that saw no run"
        );
        assert!(Reach::Made.parks() && Reach::Ran.parks());
        assert!(
            !Reach::of(false, Stage::Prepare).parks(),
            "no tree was made"
        );
        let made = ExecResult {
            reach: Some(Reach::Made),
            ..result(Stage::Prepare, Some(0))
        };
        assert_eq!(
            decide_turn("t1.a", 3, Some(&made), ""),
            TurnSettle::Settle(Settle::Queued)
        );
        let unkept = |r: ExecResult| ExecResult {
            unkept: Some("the park's push: the remote hung up".to_owned()),
            ..r
        };
        let cancelled = ExecResult {
            cancelled: true,
            ..result(Stage::Run, None)
        };
        let drained = ExecResult {
            drained: true,
            ..result(Stage::Prepare, None)
        };
        for r in [cancelled, drained, result(Stage::Prepare, Some(0))] {
            let r = unkept(r);
            assert_eq!(
                decide_turn("t1.a", 3, Some(&r), ""),
                TurnSettle::Settle(Settle::NeedsReview),
                "{r:?}"
            );
        }
    }

    #[test]
    fn every_end_of_a_turn_parks_the_session_and_an_unknown_one_goes_to_review() {
        let turn = |r: Option<&ExecResult>, stdout: &str| decide_turn("t1.a", 3, r, stdout);
        let ok = result(Stage::Run, Some(0));
        assert_eq!(
            turn(Some(&ok), "{\"is_error\":false}"),
            TurnSettle::Park(ParkReason::TurnEnd)
        );
        for (r, stdout) in [
            (result(Stage::Run, Some(0)), "{\"is_error\":true}"),
            (result(Stage::Run, Some(1)), ""),
            (result(Stage::Run, None), ""),
        ] {
            assert_eq!(
                turn(Some(&r), stdout),
                TurnSettle::Park(ParkReason::TurnError),
                "{r:?}"
            );
        }
        let timed_out = ExecResult {
            timed_out: true,
            ..result(Stage::Run, Some(143))
        };
        assert_eq!(
            turn(Some(&timed_out), "{\"is_error\":false}"),
            TurnSettle::Park(ParkReason::TurnTimeout)
        );
        assert_eq!(turn(None, ""), TurnSettle::Settle(Settle::NeedsReview));
        let unkept = ExecResult {
            unkept: Some("push: the remote hung up".to_owned()),
            ..ok.clone()
        };
        assert_eq!(
            turn(Some(&unkept), "{\"is_error\":false}"),
            TurnSettle::Settle(Settle::NeedsReview),
            "work the park could not push is never parked as kept"
        );
        for drained in [false, true] {
            let unrestored = ExecResult {
                stage: Stage::Prepare,
                failed_step: Some("restore".to_owned()),
                unkept: Some("the prior native state could not be restored".to_owned()),
                drained,
                ..ok.clone()
            };
            assert_eq!(
                turn(Some(&unrestored), ""),
                TurnSettle::Settle(Settle::NeedsReview),
                "invalid durable state must not retry a fresh session, even during drain"
            );
        }
        assert_eq!(
            decide_turn("t1.a", 2, Some(&ok), ""),
            TurnSettle::Settle(Settle::NeedsReview),
            "another epoch's result"
        );
        let gone = ExecResult {
            container_active: false,
            ..ok.clone()
        };
        assert_eq!(
            turn(Some(&gone), ""),
            TurnSettle::Settle(Settle::NeedsReview)
        );
        assert_eq!(
            turn(Some(&result(Stage::Prepare, Some(1))), ""),
            TurnSettle::Settle(Settle::Queued)
        );
        for step in PANE_STEPS {
            let failed = ExecResult {
                failed_step: Some(step.to_owned()),
                ..result(Stage::Prepare, Some(1))
            };
            assert_eq!(
                turn(Some(&failed), ""),
                TurnSettle::Park(ParkReason::TurnError),
                "a failed {step} step parks the session, never spends its attempts"
            );
            assert!(parks_undelivered(&failed));
            let drained = ExecResult {
                drained: true,
                ..failed
            };
            assert!(
                !parks_undelivered(&drained),
                "a drained turn is queued unread"
            );
        }
        let cancelled = ExecResult {
            cancelled: true,
            ..ok
        };
        assert_eq!(
            turn(Some(&cancelled), ""),
            TurnSettle::Settle(Settle::Cancelled)
        );
    }

    #[test]
    fn a_failed_turn_with_a_memory_kill_in_its_slot_parks_as_one() {
        let turn = |r: Option<&ExecResult>, stdout: &str| decide_turn("t1.a", 3, r, stdout);
        let killed = |kills| ExecResult {
            oom_kills: Some(kills),
            ..result(Stage::Run, None)
        };
        assert_eq!(
            turn(Some(&killed(1)), ""),
            TurnSettle::Park(ParkReason::TurnMemoryKill)
        );
        assert_eq!(
            turn(Some(&killed(0)), ""),
            TurnSettle::Park(ParkReason::TurnError)
        );
        assert_eq!(
            turn(
                Some(&ExecResult {
                    exit_code: Some(0),
                    ..killed(2)
                }),
                "{\"is_error\":false}"
            ),
            TurnSettle::Park(ParkReason::TurnEnd),
            "a turn that outlived the kill ended as it would"
        );
    }

    #[test]
    fn oom_victims_are_the_slots_own_by_name_each_once() {
        let line = |memcg: &str, task: &str| {
            format!(
                "oom-kill:constraint=CONSTRAINT_MEMCG,nodemask=(null),cpuset=/,mems_allowed=0,\
                 oom_memcg=/environments.slice,task_memcg={memcg},task={task},pid=4242,uid=1000"
            )
        };
        let ours = "/environments.slice/container@pool1.service";
        let kmsg = [
            line(
                &format!("{ours}/payload/system.slice/exec-pool-task.service"),
                "nix",
            ),
            "Out of memory: Killed process 4242 (nix) total-vm:3500000kB".to_owned(),
            line(
                "/environments.slice/container@pool10.service/payload",
                "cargo",
            ),
            line(&format!("{ours}/payload"), "nix"),
            line(ours, "claude"),
        ]
        .join("\n");
        assert_eq!(oom_victims(&kmsg, ours), ["nix", "claude"]);
        assert!(oom_victims("", ours).is_empty());
    }

    #[test]
    fn steps_make_the_workspace_then_clone_and_run_in_it() {
        let m = manifest(&task()).unwrap();
        let [(s1, root), (s2, _), (s3, clone), (s4, checkout), (s5, run)] = steps(&m);
        assert_eq!(
            [s1, s2, s3, s4, s5],
            [
                Stage::Prepare,
                Stage::Prepare,
                Stage::Prepare,
                Stage::Prepare,
                Stage::Run
            ]
        );
        assert_eq!(root, ["/mkdir", "-m", "0700", "--", "/home/u/attempts"]);
        let dir = "/home/u/attempts/74312e61-3";
        let git = ["/env", "GIT_CONFIG_GLOBAL=/dev/null", "/git"];
        assert_eq!(clone[..3], git, "no rewrite to ssh from the user's config");
        assert_eq!(checkout[..3], git);
        assert_eq!(
            clone[3..],
            [
                "clone",
                "--quiet",
                "-c",
                "user.name=Pool",
                "-c",
                "user.email=pool@example.org",
                "--",
                "https://example.org/r.git",
                &format!("{dir}/work")
            ]
        );
        assert_eq!(
            checkout[3..],
            [
                "-C",
                &format!("{dir}/work"),
                "checkout",
                "--quiet",
                "--detach",
                "abc123"
            ]
        );
        assert_eq!(
            run,
            [
                "/env",
                "-C",
                &format!("{dir}/work/crates/x"),
                "--",
                &format!("HOME={dir}/home"),
                &format!("TMPDIR={dir}/tmp"),
                "cargo",
                "test",
                "--offline"
            ]
        );
    }

    #[test]
    fn a_github_checkout_pushes_over_ssh_and_its_branch_is_read_back() {
        let mut t = task();
        t["source"]["repo"] = json!("https://github.com/sammasak/nixos-config.git");
        t["command"] = json!({ "agent": "claude", "argv": ["go"], "workdir": "." });
        let m = manifest(&t).unwrap();
        let [_, _, (_, clone), (_, checkout), _] = steps(&m);
        assert_eq!(checkout[7..], ["-b", "pool/t1", "abc123"]);
        let at = clone.iter().position(|a| a == "--").unwrap();
        assert_eq!(
            clone[at - 2..at],
            [
                "-c",
                "remote.origin.pushurl=git@github.com:sammasak/nixos-config.git"
            ]
        );
        for (repo, want) in [
            ("https://github.com/o/r", Some("git@github.com:o/r.git")),
            (
                "https://github.com/o/r.x.git",
                Some("git@github.com:o/r.x.git"),
            ),
            ("https://github.com/o/r/extra", None),
            ("https://github.com/-o/r", None),
            ("https://github.com/o/", None),
            ("https://gitlab.com/o/r", None),
            ("http://github.com/o/r", None),
        ] {
            assert_eq!(github_push_url(repo).as_deref(), want, "{repo}");
        }
        assert_eq!(
            m.pushed_check("/git", "/env").unwrap()[4..],
            [
                "ls-remote",
                "--heads",
                "--",
                "https://github.com/sammasak/nixos-config.git",
                "refs/heads/pool/t1"
            ]
        );
        let shown = "1f2e\trefs/heads/pool/t1\n";
        assert_eq!(remote_head(shown, "pool/t1").as_deref(), Some("1f2e"));
        assert_eq!(remote_head("1f2e\trefs/heads/pool/t10\n", "pool/t1"), None);
        assert_eq!(remote_head("", "pool/t1"), None);
        let at = |sha: &str| Listed::At(sha.to_owned());
        let b = "pool/t1";
        let (absent, unknown) = (Listed::Absent, Listed::Unknown);
        assert_eq!(
            handed_back(&absent, &at("1f2e"), b).as_deref(),
            Some(b),
            "new"
        );
        assert_eq!(
            handed_back(&at("0a0a"), &at("1f2e"), b).as_deref(),
            Some(b),
            "moved"
        );
        assert_eq!(
            handed_back(&at("1f2e"), &at("1f2e"), b),
            None,
            "an earlier run's, as it was"
        );
        assert_eq!(handed_back(&absent, &absent, b), None, "none pushed");
        assert_eq!(
            handed_back(&unknown, &at("1f2e"), b),
            None,
            "unknown before"
        );
        assert_eq!(handed_back(&absent, &unknown, b), None, "unknown after");
    }

    #[test]
    fn the_tree_is_handed_back_only_when_its_head_is_pushed_and_nothing_is_uncommitted() {
        assert_eq!(
            tree_check("/git", "/env", "/session/cur/work")[4..8],
            ["/git", "-C", "/session/cur/work", "status"]
        );
        let at = |sha: &str| Listed::At(sha.to_owned());
        let clean = "# branch.oid 1f2e\n# branch.head pool/t1\n";
        assert!(holds_tree(&at("1f2e"), Some(clean)));
        for (after, status, why) in [
            (at("0a0a"), Some(clean), "HEAD is not the pushed commit"),
            (
                at("1f2e"),
                Some("# branch.oid 1f2e\n1 .M N... 100644 100644 100644 a b src/lib.rs\n"),
                "a change not committed",
            ),
            (
                at("1f2e"),
                Some("# branch.oid 1f2e\n? notes.md\n"),
                "an untracked file",
            ),
            (at("1f2e"), None, "the status failed"),
            (Listed::Absent, Some(clean), "nothing pushed"),
            (Listed::Unknown, Some(clean), "the listing failed"),
            (at("1f2e"), Some(""), "no HEAD"),
        ] {
            assert!(!holds_tree(&after, status), "{why}");
        }
    }

    #[test]
    fn only_a_run_that_never_started_the_task_is_queued_again() {
        let ok = result(Stage::Run, Some(0));
        assert_eq!(d("t1.a", 3, Some(&ok)), Settle::Succeeded);
        assert_eq!(
            d("t1.a", 3, Some(&result(Stage::Run, Some(1)))),
            Settle::Failed
        );
        assert_eq!(
            d("t1.a", 3, Some(&result(Stage::Prepare, Some(128)))),
            Settle::Queued
        );
        assert_eq!(
            d("t1.a", 3, Some(&result(Stage::Prepare, None))),
            Settle::Queued
        );
    }

    #[test]
    fn an_unknown_end_goes_to_review() {
        let ok = result(Stage::Run, Some(0));
        assert_eq!(d("t1.a", 3, None), Settle::NeedsReview);
        assert_eq!(
            d("t1.a", 2, Some(&ok)),
            Settle::NeedsReview,
            "another epoch's result"
        );
        assert_eq!(
            d("t2.a", 3, Some(&ok)),
            Settle::NeedsReview,
            "another attempt's result"
        );
        assert_eq!(
            d("t1.a", 3, Some(&result(Stage::Run, None))),
            Settle::NeedsReview
        );
        let timed_out = ExecResult {
            timed_out: true,
            ..ok.clone()
        };
        assert_eq!(d("t1.a", 3, Some(&timed_out)), Settle::NeedsReview);
        let gone = ExecResult {
            container_active: false,
            exit_code: Some(1),
            ..ok
        };
        assert_eq!(d("t1.a", 3, Some(&gone)), Settle::NeedsReview);
    }

    #[test]
    fn a_cancelled_run_settles_cancelled_at_any_stage_but_only_its_own() {
        for stage in [Stage::Prepare, Stage::Run] {
            let stopped = ExecResult {
                cancelled: true,
                ..result(stage, None)
            };
            assert_eq!(d("t1.a", 3, Some(&stopped)), Settle::Cancelled);
            assert_eq!(d("t1.a", 2, Some(&stopped)), Settle::NeedsReview);
        }
        assert_eq!(receipt("t1", "t1.a", 3, Settle::Cancelled), None);
    }

    #[test]
    fn a_one_shot_cut_by_a_drain_or_the_limit_continues_from_its_kept_work() {
        let kept = Some(ParkedAt {
            name: "refs/pool-wip/t1".to_owned(),
            commit: Some("abc".to_owned()),
        });
        let run = |f: fn(&mut ExecResult)| {
            let mut r = result(Stage::Run, None);
            f(&mut r);
            decide("t1.a", 3, Agent::Claude, Some(&r), "")
        };
        assert_eq!(
            run(|r| r.drained = true),
            Settle::Interrupted,
            "nothing kept"
        );
        assert_eq!(
            run(|r| r.timed_out = true),
            Settle::NeedsReview,
            "nothing kept"
        );
        let with = |mut r: ExecResult| {
            r.parked_at.clone_from(&kept);
            r
        };
        let drained = with(ExecResult {
            drained: true,
            ..result(Stage::Run, None)
        });
        assert_eq!(
            decide("t1.a", 3, Agent::Claude, Some(&drained), ""),
            Settle::Drained
        );
        let cut = with(ExecResult {
            timed_out: true,
            ..result(Stage::Run, None)
        });
        assert_eq!(
            decide("t1.a", 3, Agent::Claude, Some(&cut), ""),
            Settle::Queued
        );
        let nothing = ExecResult {
            parked_at: Some(ParkedAt {
                name: "refs/heads/pool/t1".to_owned(),
                commit: None,
            }),
            timed_out: true,
            ..result(Stage::Run, None)
        };
        assert_eq!(
            decide("t1.a", 3, Agent::Claude, Some(&nothing), ""),
            Settle::NeedsReview
        );
    }

    #[test]
    fn a_cut_one_shot_settles_queued_and_its_next_attempt_resumes_from_what_was_kept() {
        let wip = ParkedAt {
            name: "refs/pool-wip/t1".to_owned(),
            commit: Some("w1".to_owned()),
        };
        let at_branch = ParkedAt {
            name: "refs/heads/pool/t1".to_owned(),
            commit: Some("b1".to_owned()),
        };
        let cuts: [(&str, ExecResult, Settle); 3] = [
            (
                "limit",
                ExecResult {
                    timed_out: true,
                    ..result(Stage::Run, Some(143))
                },
                Settle::Queued,
            ),
            (
                "ceiling",
                ExecResult {
                    timed_out: true,
                    run_ms: 4 * 1_800_000,
                    ..result(Stage::Run, Some(143))
                },
                Settle::Queued,
            ),
            (
                "drain",
                ExecResult {
                    drained: true,
                    ..result(Stage::Run, Some(143))
                },
                Settle::Drained,
            ),
        ];
        for (name, cut, want) in cuts {
            assert!(keeps(&cut), "{name}: the work is kept");
            if cut.timed_out {
                let first = ExecResult {
                    lease_epoch: 1,
                    parked_at: Some(wip.clone()),
                    ..cut.clone()
                };
                assert_eq!(
                    decide("t1.a", 1, Agent::Claude, Some(&first), ""),
                    Settle::Drained,
                    "{name}: a first cut gives its try back, so one attempt is not spent"
                );
            }
            for (kept, resume) in [
                (wip.clone(), Resume::Snapshot("w1".to_owned())),
                (at_branch.clone(), Resume::Branch("b1".to_owned())),
            ] {
                let mut r = cut.clone();
                let branch = kept.commit.clone().map(|c| ("pool/t1".to_owned(), c));
                record_kept(&mut r, Ok(kept.clone()), branch);
                assert_eq!(
                    decide("t1.a", 3, Agent::Claude, Some(&r), ""),
                    want,
                    "{name}"
                );
                let snapshot = r
                    .parked_at
                    .as_ref()
                    .filter(|a| a.name.starts_with("refs/pool-wip/"))
                    .and_then(|a| a.commit.clone());
                let on_branch = r.head.clone().filter(|_| snapshot.is_none());
                assert_eq!(
                    Resume::of(on_branch, snapshot),
                    resume,
                    "{name}: the next attempt starts from it"
                );
            }
        }
    }

    #[test]
    fn an_unread_unpushed_check_is_unpushed() {
        let at = Listed::At("h1".to_owned());
        assert!(!unpushed_after(Some("h1"), Some("0"), &Listed::Absent));
        assert!(
            !unpushed_after(Some("h1"), Some("2"), &at),
            "pushed at HEAD"
        );
        assert!(
            unpushed_after(Some("h2"), Some("2"), &at),
            "pushed elsewhere"
        );
        assert!(unpushed_after(Some("h1"), Some("2"), &Listed::Absent));
        assert!(unpushed_after(Some("h1"), Some("2"), &Listed::Unknown));
        assert!(unpushed_after(None, Some("0"), &at), "no HEAD read");
        assert!(unpushed_after(Some("h1"), None, &at), "rev-list failed");
        assert!(unpushed_after(Some("h1"), Some(""), &at), "empty count");
        assert!(unpushed_after(Some("h1"), Some("x"), &at), "not a count");
    }

    #[test]
    fn only_a_run_whose_work_may_be_lost_is_kept() {
        let run = result(Stage::Run, Some(0));
        assert!(!keeps(&run), "a clean success");
        assert!(keeps(&ExecResult {
            unpushed: true,
            ..result(Stage::Run, Some(0))
        }));
        for cut in [
            ExecResult {
                timed_out: true,
                ..result(Stage::Run, None)
            },
            ExecResult {
                drained: true,
                ..result(Stage::Run, None)
            },
        ] {
            assert!(keeps(&cut));
            let held = ExecResult {
                handed_back: Some(true),
                ..cut.clone()
            };
            assert!(!keeps(&held), "the branch holds the whole tree");
            let prep = ExecResult {
                stage: Stage::Prepare,
                ..cut.clone()
            };
            assert!(!keeps(&prep), "its agent never ran");
            let cancelled = ExecResult {
                cancelled: true,
                ..cut
            };
            assert!(!keeps(&cancelled), "a cancel is not kept");
        }
    }

    #[test]
    fn the_resume_steps_go_before_the_agents_step() {
        let step = |unit| Step {
            stage: Stage::Prepare,
            unit,
            argv: Vec::new(),
            limit_secs: None,
        };
        let steps = vec![
            step("a"),
            step("b"),
            Step {
                stage: Stage::Run,
                ..step("run")
            },
        ];
        let out = resume_before_run(
            steps,
            vec![("fetch", vec!["x".to_owned()]), ("restore", Vec::new())],
        );
        let units: Vec<_> = out.iter().map(|s| s.unit).collect();
        assert_eq!(units, ["a", "b", "fetch", "restore", "run"]);
        assert_eq!(out[2].stage, Stage::Prepare);
        assert_eq!(out[2].argv, ["x"]);
        assert_eq!(resume_before_run(Vec::new(), Vec::new()), Vec::new());
    }

    #[test]
    fn a_kept_snapshot_records_where_it_went_and_a_lost_one_is_unkept() {
        let at = ParkedAt {
            name: "refs/pool-wip/t1".to_owned(),
            commit: Some("abc".to_owned()),
        };
        let mut r = result(Stage::Run, None);
        record_kept(
            &mut r,
            Ok(at.clone()),
            Some(("pool/t1".to_owned(), "abc".to_owned())),
        );
        assert_eq!(r.parked_at, Some(at.clone()));
        assert_eq!(
            (r.branch.as_deref(), r.head.as_deref()),
            (Some("pool/t1"), Some("abc"))
        );
        assert!(r.unkept.is_none());
        let mut wip = result(Stage::Run, None);
        record_kept(&mut wip, Ok(at), None);
        assert!(wip.parked_at.is_some() && wip.branch.is_none() && wip.head.is_none());
        let mut lost = result(Stage::Run, None);
        record_kept(&mut lost, Err("the park's push: hung up".to_owned()), None);
        assert!(lost.parked_at.is_none());
        assert_eq!(lost.unkept.as_deref(), Some("the park's push: hung up"));
        lost.drained = true;
        assert_eq!(
            decide("t1.a", 3, Agent::Claude, Some(&lost), ""),
            Settle::NeedsReview
        );
        lost.drained = false;
        lost.timed_out = true;
        assert_eq!(
            decide("t1.a", 3, Agent::Claude, Some(&lost), ""),
            Settle::NeedsReview
        );
    }

    #[test]
    fn a_success_with_commits_the_remote_lacks_is_not_a_success() {
        let ok = ExecResult {
            unpushed: true,
            ..result(Stage::Run, Some(0))
        };
        assert_eq!(
            decide(
                "t1.a",
                3,
                Agent::Claude,
                Some(&ok),
                "{\"is_error\":false}\n"
            ),
            Settle::NeedsReview
        );
        let pushed = ExecResult {
            unpushed: false,
            ..ok
        };
        assert_eq!(
            decide(
                "t1.a",
                3,
                Agent::Claude,
                Some(&pushed),
                "{\"is_error\":false}\n"
            ),
            Settle::Succeeded
        );
    }

    #[test]
    fn the_unpushed_count_asks_for_commits_no_remote_branch_holds() {
        assert_eq!(
            ahead_check("git", "env", "/w")[4..],
            [
                "git",
                "-C",
                "/w",
                "rev-list",
                "--count",
                "HEAD",
                "--not",
                "--remotes"
            ]
        );
    }

    #[test]
    fn an_agent_run_settles_by_the_adapter() {
        let ok = result(Stage::Run, Some(0));
        let claude = |stdout| decide("t1.a", 3, Agent::Claude, Some(&ok), stdout);
        assert_eq!(claude("{\"is_error\":false}\n"), Settle::Succeeded);
        assert_eq!(claude("{\"is_error\":true}\n"), Settle::Failed);
        assert_eq!(
            claude(""),
            Settle::NeedsReview,
            "a Claude run with no result"
        );
        let mut t = task();
        t["command"] = json!({ "agent": "claude", "argv": ["fix it"], "workdir": "." });
        let [.., (_, run)] = steps(&manifest(&t).unwrap());
        assert_eq!(run[2], "/home/u/attempts/74312e61-3/work/.");
        assert_eq!(
            run[6..],
            agent::argv(&manifest(&t).unwrap().task).unwrap()[..]
        );
        t["command"]["argv"] = json!(["a", "b", "c"]);
        assert!(manifest(&t).is_err(), "an agent argv the adapter refuses");
    }

    #[test]
    fn a_terminal_settle_carries_a_receipt_that_settles_it() {
        assert!(receipt("t1", "t1.a", 3, Settle::Queued).is_none());
        let r = receipt("t1", "t1.a", 3, Settle::Failed).unwrap();
        assert_eq!(
            (r.outcome, r.effects.len(), r.lease_epoch),
            (Outcome::Failed, 0, 3)
        );
        assert!(Receipt::parse(&serde_json::to_string(&r).unwrap()).is_ok());
    }

    #[test]
    fn a_signal_from_the_guest_is_no_exit() {
        assert_eq!(guest_exit(Some(0)), Some(0));
        assert_eq!(guest_exit(Some(3)), Some(3));
        assert_eq!(guest_exit(Some(255)), None);
        assert_eq!(guest_exit(None), None);
    }

    #[test]
    fn tail_keeps_the_end() {
        let long = vec![b'x'; TAIL_BYTES + 10];
        assert_eq!(tail(&long).len(), TAIL_BYTES);
        assert_eq!(tail(b"short"), "short");
    }

    #[test]
    fn read_regular_refuses_a_symlink() {
        let dir = std::env::temp_dir().join(format!("exec-pool-runner-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let file = dir.join("m.json");
        std::fs::write(&file, "{}").unwrap();
        let link = dir.join("link.json");
        let _ = std::fs::remove_file(&link);
        std::os::unix::fs::symlink(&file, &link).unwrap();
        assert_eq!(read_regular(&file).unwrap(), "{}");
        assert!(read_regular(&link).is_err());
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
