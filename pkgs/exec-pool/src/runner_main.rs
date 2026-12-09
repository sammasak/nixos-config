//! `exec-pool-runner`: the pool runner (#652) for one slot, and its slot-control helper.
//!
//! `run` (the queue's peer role, or `exec_pool_runner` on another host's, from `exec-pool-runner-<slot>.service`)
//! loops: reconcile, claim an attempt for the slot, accept `start`, write the manifest, start `exec-pool-exec@<slot>`,
//! then checkpoint and settle from its result, record the result, and release the slot with `dev-env-reset@<slot>`. It
//! begins no work before `start` is accepted, and never re-sends an event whose outcome is unknown: the lease expires
//! and `reconcile` decides. While the helper runs it renews the lease and reconciles every [`HEARTBEAT`]; a cancel the heartbeat
//! reports, or a lease it finds lost, writes the cancel marker the helper stops at. A runner that dies renews nothing,
//! and the lease expires. A reset that fails quarantines the slot, in the queue too, until an operator removes the
//! marker. With `EXEC_POOL_OFF_TIMER` it claims only while `EXEC_POOL_CLAIM_SECS` from now ends before that timer
//! powers the host off, and `EXEC_POOL_DRAIN_SECS` before it stops the running attempt (the drain); with
//! `EXEC_POOL_OPEN_TIMER` too, it claims only between that timer and the off timer, its claim window. A host's drain
//! request ([`DRAIN_REQUEST`], a deploy's) stops claims too and parks a running session turn the same way, while a
//! one-shot run goes on: the deploy rides it through, its restarted runner adopting it. While the host's scheduled gate
//! holds [`GATE_MARK`], only the host's first [`GATE_SLOTS`] slots claim, and a run step's time limit, a one-shot
//! run's or a turn's, starts again from the gate's end, since a step beside the gate shares the host with it. With a
//! credentials directory it is a remote slot's runner, reaching the queue over TCP with the
//! `db-password` credential. Each state change is one JSON line on stdout.
//!
//! `exec SLOT` (root, from `exec-pool-exec@<slot>.service`) reads the manifest, admits the attempt only to a slot home
//! reset since the last one ran, runs the task's steps in the guest as its user with `systemd-run -M` in the attempt's
//! workspace, keeps the output under its state directory and writes the result there. It stops the step running, and
//! starts no other, once the runner's cancel marker names the attempt. It holds no queue access.
//!
//! `drain-wait DIR SECS ONE_SHOT_SECS` (a deploy's `exec-pool-drain wait`, `DIR` every slot's runtime directory's parent)
//! returns once no slot's helper runs but a one-shot run's, which it waits on only `ONE_SHOT_SECS` and then leaves to
//! finish under the new generation, and exits 1 at `SECS` with a session turn's (or an unreadable manifest's) helper
//! still running. It names every attempt it waits on, with its slot and how long it has run, on stderr every
//! [`DRAIN_REPORT`] and at its end. A failed `systemctl list-units` is retried every [`DRAIN_POLL`], and fails the
//! wait only at `SECS`.

use std::cell::RefCell;
use std::collections::{BTreeMap, BTreeSet};
use std::fs::{self, File};
use std::io::{self, Read as _};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, ExitCode, Stdio};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, mpsc};
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use exec_pool::codex_state::CodexState;
use exec_pool::guard;
use exec_pool::queue::{Arm, Change, Claim, Park, QueueError, Store, TRANSCRIPT_BYTES, Transcript};
use exec_pool::runner::{
    CAPTURE_BYTES, DRAIN_REQUEST, ExecResult, Listed, MEMORY_KILLS, Manifest, PARK_PUSH_FAILURES,
    PREPARE_FAILURES, PROMPTS_UNSUBMITTED, ParkedAt, QUICK_SECS, Ran, Reach, Session, Stage, Step,
    TurnHint, TurnSettle, ahead_check, claim_fits, decide, decide_turn, drain_holds, guest_exit,
    handed_back, holds_tree, keeps, oom_victims, parks_undelivered, read_bytes, read_regular,
    read_regular_up_to, receipt, record_kept, relink, remote_head, resume_before_run,
    session_checkpoint, tail, tree_check, unpushed_after, while_unavailable, window_open,
};
use exec_pool::snapshot::{self, Git, Plan, Resume, landed, listed, plan};
use exec_pool::task_result::TaskResult;
use exec_pool::textfile;
use exec_pool::turn_log::{self, LOG_BYTES};
use exec_pool::wake::{self, Wake};
use exec_pool::workspace::{self, HomeId, SESSION_HOME, SESSION_WORK, Workspace, admit};
use exec_pool::{Agent, Event, Kind, ParkReason, Receipt, SchemaVersion, Settle, Slot, TaskSpec};
use exec_pool::{agent, codex, limit, pane};
use serde_json::{Value, json};

const USAGE: &str = "usage: exec-pool-runner run | exec SLOT | drain-wait DIR SECS ONE_SHOT_SECS   (configured by the environment its unit sets)";
/// How often `drain-wait` looks at the slots' helpers, and how often it says what it waits on.
const DRAIN_POLL: Duration = Duration::from_secs(5);
const DRAIN_REPORT: Duration = Duration::from_secs(30);
const MANIFEST: &str = "manifest.json";
const RESULT: &str = "result.json";
const NATIVE_IN: &str = "codex-state.in";
const NATIVE_DIR: &str = "native-state";
const NATIVE_BODY: &str = "body";
const NATIVE_HOME: &str = workspace::CODEX_HOME;
/// Beside the manifest: the attempt the helper is to stop, as [`Manifest::cancel_token`].
const CANCEL: &str = "cancel";
/// Beside the manifest: a live session turn's [`TurnHint`], renewed every heartbeat.
const TURN_HINT: &str = "turn.json";
/// The idle grace before the first hint arrives: `homelab.execPool.idleGraceSecs`'s default.
const GRACE_SECS: u64 = 120;
/// Why the runner stops a run whose host powers off before it could end; it writes [`Manifest::drain_token`].
const HOST_DRAINING: &str = "host_draining";
/// The slot home the last admitted attempt ran in, beside the slot's run directories.
const LAST_HOME: &str = "home.json";
const POLL: Duration = Duration::from_secs(10);
/// How often the runner renews a lease and reads its cancel mark while the helper runs; the lease must be longer.
const HEARTBEAT: Duration = POLL;
const BACKOFF: Duration = Duration::from_secs(30);
const PREPARE_TIMEOUT: Duration = Duration::from_secs(300);
const PUSHED_TIMEOUT: Duration = Duration::from_secs(60);
/// Beside the slot's run directories: why the slot's dock holds work that is not on its remote, while it does.
const DOCK_BUSY: &str = "dock-busy";
const RESET_STATUS: &str = "/run/dev-env-reset";
/// Beside the manifest, the runner's: the transcript a session turn resumes, and the one its park keeps.
const TRANSCRIPT_IN: &str = "transcript-in.jsonl";
const TRANSCRIPT_OUT: &str = "transcript-out.jsonl";
/// Times `timeoutSecs` since before the prepare and resume steps, after which writes stop restarting the limit.
/// [`PROGRESS_BOUND`] bounds a session turn's progress between idles; this bounds a one-shot, which never idles.
const PROGRESS_CEILING: u32 = 4;
/// How often a one-shot's transcript is probed for a write.
const PROGRESS_PROBE_SECS: u64 = 30;
/// How recent a transcript write the probe counts.
const PROGRESS_MINUTES: u32 = 1;
/// The probe's own time bound, so a wedged guest cannot stall the watch for a prepare step's.
const PROGRESS_PROBE_LIMIT: Duration = Duration::from_secs(QUICK_SECS);
/// How long a park tries to push the turn's work, and its pauses between tries: within the helper unit's timeout.
const PARK_PUSH_WAIT: Duration = Duration::from_secs(1800);
const PARK_PUSH_PAUSE: Duration = Duration::from_secs(30);
const PARK_PUSH_PAUSE_MAX: Duration = Duration::from_secs(300);
/// How long a turn's steps may take to leave the guest after the last one returned, before its dock is removed.
const DETACH_WAIT: Duration = Duration::from_secs(15);
/// How long a stopped step's command has after its SIGTERM before everything of it is killed.
const STOP_WAIT: Duration = Duration::from_secs(60);
const RESET_TRIES: u32 = 3;
/// Held exclusively by the scheduled gate while it holds the host's heavy lock (pkgs/heavy-lock); a slot's
/// evaluations take only the light lock beside it (modules/workers/execution-pool.nix), so a turn runs on through it.
const GATE_MARK: &str = "/run/work-locks/scheduled-gate.lock";
/// How many of a host's slots claim while its scheduled gate runs: the rest leave the gate their share of the host.
/// A cap, not a CPU weight: a long gate is long for its uncached builds with cores idle, which a weight does not shorten.
const GATE_SLOTS: usize = 3;

fn show_timer(timer: &str) -> Result<String, String> {
    Command::new("systemctl")
        .args(["show", "-p", "LoadState", "-p", "NextElapseUSecRealtime"])
        .args(["--timestamp=unix", timer])
        .stdin(Stdio::null())
        .output()
        .map_err(|e| format!("systemctl: {e}"))
        .and_then(|o| String::from_utf8(o.stdout).map_err(|e| e.to_string()))
}

/// Whether `hold_secs` from now ends before `timer` fires, as [`claim_fits`] reads its `systemctl show`.
fn fits(timer: &str, hold_secs: u32) -> Result<bool, String> {
    show_timer(timer).and_then(|show| {
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_err(|e| e.to_string())?;
        claim_fits(now.as_secs(), hold_secs, &show)
    })
}

fn var(name: &str) -> Result<String, String> {
    std::env::var(name).map_err(|_| format!("{name} is not set"))
}

/// Each of `names` from the environment, or the first one missing.
fn vars<const N: usize>(names: [&str; N]) -> Result<[String; N], String> {
    let mut out = Vec::with_capacity(N);
    for name in names {
        out.push(var(name)?);
    }
    out.try_into()
        .map_err(|_| "a variable went missing".to_owned())
}

fn line(v: &Value) {
    println!("{v}");
}

fn log_change(c: &Change) {
    line(&json!({ "msg": "state_change", "change": c }));
}

fn ms(since: Instant) -> u64 {
    u64::try_from(since.elapsed().as_millis()).unwrap_or(u64::MAX)
}

/// `systemctl VERB UNIT` as the runner's user: the polkit rule admits exactly starting this slot's two units and
/// clearing its reset's failed state.
fn task_result_of(manifest: &Manifest, result: Option<&ExecResult>, stdout: &str) -> TaskResult {
    let task = &manifest.task;
    let stdout = if task.command.agent == Agent::Codex && manifest.session.is_some() {
        result
            .and_then(|r| r.native_verdict.as_deref())
            .unwrap_or("")
    } else {
        stdout
    };
    let mut task_result = TaskResult::of(task.command.agent, result, stdout);
    let end = exec_pool::runner::run_end(result, task_result.exit_code);
    task_result.offload = task.command.check.as_ref().map(|c| {
        agent::settled_offload(
            c,
            stdout,
            task_result.outcome == Some(exec_pool::Outcome::Succeeded),
            (end, result.and_then(|r| r.hand_off_failed.as_ref())),
        )
    });
    task_result
}

const fn closed_turn_exit(ended: bool, stopped: bool, exit_code: Option<i32>) -> Option<i32> {
    if ended && !stopped {
        Some(0)
    } else {
        exit_code
    }
}

fn stop_writers(
    systemctl: &dyn Fn(&[&str]) -> Result<String, String>,
    unit: &str,
    cgroup: &Path,
) -> Result<(), String> {
    fn empty(path: &Path) -> io::Result<bool> {
        let entries = match fs::read_dir(path) {
            Ok(entries) => entries,
            Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(true),
            Err(e) => return Err(e),
        };
        if !fs::read_to_string(path.join("cgroup.procs"))?
            .trim()
            .is_empty()
        {
            return Ok(false);
        }
        for entry in entries {
            let entry = entry?;
            if entry.file_type()?.is_dir() && !empty(&entry.path())? {
                return Ok(false);
            }
        }
        Ok(true)
    }
    systemctl(&["stop", unit])?;
    let state = systemctl(&["show", "-p", "ActiveState", "--value", unit])
        .map_err(|_| "the native guest stop could not be verified".to_owned())?;
    if state.trim() != "inactive" {
        return Err("the native guest stop could not be verified".to_owned());
    }
    if !empty(cgroup).map_err(|e| e.to_string())? {
        return Err("a native guest writer survived its stop".to_owned());
    }
    Ok(())
}

fn systemctl(verb: &str, unit: &str) -> Result<(), String> {
    let out = Command::new("systemctl")
        .args([verb, unit])
        .stdin(Stdio::null())
        .output()
        .map_err(|e| format!("systemctl: {e}"))?;
    if out.status.success() {
        Ok(())
    } else {
        Err(format!(
            "systemctl {verb} {unit}: {} {}",
            out.status,
            String::from_utf8_lossy(&out.stderr).trim()
        ))
    }
}

/// The exit status the reset's last run wrote to `file`: an inactive unit is unloaded at once, losing `ExecMainStatus`.
fn main_status(file: &Path) -> Result<String, String> {
    fs::read_to_string(file)
        .map(|s| s.trim().to_owned())
        .map_err(|e| format!("{}: {e}", file.display()))
}

/// Whether a park's push tries again by `waited`, after `cancelled` failures under a cancel: one more after the first.
fn push_within(cancelled: u32, waited: Duration, bound: Duration) -> bool {
    waited <= bound && cancelled < 2
}

fn push_bound(drained: bool, drain_secs: Option<&str>) -> Duration {
    match drain_secs.and_then(|s| s.parse::<u64>().ok()) {
        Some(secs) if drained => Duration::from_secs(secs).min(PARK_PUSH_WAIT),
        _ => PARK_PUSH_WAIT,
    }
}

fn writes(
    pulse: Arc<AtomicU64>,
    ceiling: Option<Instant>,
    (every, mut probe): (Duration, impl FnMut() -> bool),
) -> impl FnMut() -> Watch {
    let mut seen = pulse.load(Ordering::Relaxed);
    let mut probed = Instant::now();
    move || {
        let now = pulse.load(Ordering::Relaxed);
        let wrote = std::mem::replace(&mut seen, now) != now;
        if ceiling.is_some_and(|c| Instant::now() > c) {
            return Watch::Busy;
        }
        if wrote {
            return Watch::Idle;
        }
        if probed.elapsed() >= every {
            probed = Instant::now();
            if probe() {
                return Watch::Idle;
            }
        }
        Watch::Busy
    }
}

/// `reset` unless the slot's dock is marked `stuck`, whose mark is the refusal; a refusal says whether `reset` ran.
fn released(
    stuck: Option<String>,
    reset: impl FnOnce() -> Result<(), String>,
) -> Result<(), (String, bool)> {
    stuck.map_or_else(
        || reset().map_err(|e| (e, true)),
        |why| Err((why.trim_end().to_owned(), false)),
    )
}

/// A reset that ran to its end with `status`: anything but 0 is a refusal its unit counts as a success.
fn reset_status(unit: &str, status: &str) -> Result<(), String> {
    if status == "0" {
        Ok(())
    } else {
        Err(format!(
            "{unit}: refused with exit status {status:?}; its journal says why"
        ))
    }
}

/// `systemctl start` of the oneshot helper, which returns once the helper has run, as a child to wait on.
fn spawn_start(unit: &str) -> Result<Child, String> {
    Command::new("systemctl")
        .args(["start", unit])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| format!("systemctl: {e}"))
}

struct Runner {
    slot: Slot,
    lease_secs: u32,
    runtime: PathBuf,
    exec_dir: PathBuf,
    quarantine: PathBuf,
    /// The host's scheduled poweroff timer, how long before it claims stop, and how long before it a running attempt
    /// is drained.
    off_timer: Option<(String, u32, u32)>,
    open_timer: Option<String>,
    /// How long an idle session agent stays in its pane, and how long while work waits for a slot.
    grace_secs: (u64, u64),
    /// The slot's declared settings (`EXEC_POOL_ARM`), recorded with each turn it parks.
    arm: Option<Arm>,
    /// The scheduled gate's marker, [`GATE_MARK`].
    gate_mark: PathBuf,
    limits: RefCell<BTreeMap<Agent, i64>>,
}

impl Runner {
    fn from_env() -> Result<Self, String> {
        let slot =
            Slot::parse(&var("EXEC_POOL_SLOT")?).map_err(|e| format!("EXEC_POOL_SLOT: {e}"))?;
        let quarantine =
            PathBuf::from(var("EXEC_POOL_STATE")?).join(format!("{}.quarantined", slot.id));
        Ok(Self {
            lease_secs: var("EXEC_POOL_LEASE_SECS")?
                .parse()
                .map_err(|_| "EXEC_POOL_LEASE_SECS must be a number".to_owned())?,
            runtime: PathBuf::from(var("EXEC_POOL_RUNTIME")?),
            exec_dir: PathBuf::from(var("EXEC_POOL_EXEC_DIR")?).join(&slot.id),
            quarantine,
            off_timer: match std::env::var("EXEC_POOL_OFF_TIMER") {
                Ok(timer) => {
                    let secs = |name: &str| {
                        var(name)?
                            .parse()
                            .map_err(|_| format!("{name} must be a number"))
                    };
                    Some((
                        timer,
                        secs("EXEC_POOL_CLAIM_SECS")?,
                        secs("EXEC_POOL_DRAIN_SECS")?,
                    ))
                }
                Err(_) => None,
            },
            open_timer: std::env::var("EXEC_POOL_OPEN_TIMER").ok(),
            grace_secs: (
                var("EXEC_POOL_IDLE_GRACE_SECS")?
                    .parse()
                    .map_err(|_| "EXEC_POOL_IDLE_GRACE_SECS must be a number".to_owned())?,
                var("EXEC_POOL_IDLE_GRACE_BUSY_SECS")?
                    .parse()
                    .map_err(|_| "EXEC_POOL_IDLE_GRACE_BUSY_SECS must be a number".to_owned())?,
            ),
            arm: std::env::var("EXEC_POOL_ARM")
                .ok()
                .map(|a| Arm::parse(&a).map_err(|e| format!("EXEC_POOL_ARM: {e}")))
                .transpose()?,
            gate_mark: PathBuf::from(GATE_MARK),
            limits: RefCell::default(),
            slot,
        })
    }

    fn error(&self, at: &str, e: &dyn std::fmt::Display) {
        line(&json!({ "msg": "error", "slot": self.slot.id, "at": at, "error": e.to_string() }));
    }

    /// Whether the slot's helper is still running, as after a runner restarted mid-run: the slot is not reset under it.
    fn helper_running(&self) -> bool {
        // a oneshot is `activating` while it runs, which is-active does not count; a state systemd did not give (a
        // switch, a timeout) counts as running, so the slot is not reset nor a followed run settled under it
        Command::new("systemctl")
            .args(["show", "-p", "ActiveState", "--value"])
            .arg(format!("exec-pool-exec@{}.service", self.slot.id))
            .stdin(Stdio::null())
            .output()
            .ok()
            .filter(|o| o.status.success())
            .is_none_or(|o| {
                !matches!(
                    String::from_utf8_lossy(&o.stdout).trim(),
                    "inactive" | "failed"
                )
            })
    }

    /// The manifest of the run a helper still runs for this slot, when the queue still holds its lease live: a
    /// restarted runner takes it over rather than let it expire. A lease already past its deadline is adopted too: its
    /// first beat finds it lost and stops the helper, and the reconcile sends it to review.
    fn adoptable(&self, store: &mut Store) -> Option<Manifest> {
        let m = read_regular(&self.runtime.join(MANIFEST))
            .ok()
            .and_then(|s| Manifest::parse(&s).ok())?;
        let live = store.live_on(&self.slot).ok().flatten()?;
        let same = (live.id.as_str(), live.lease_epoch) == (m.attempt_id.as_str(), m.lease_epoch);
        same.then_some(m)
    }

    fn guest_up(&self) -> bool {
        Command::new("systemctl")
            .args([
                "is-active",
                "--quiet",
                &format!("container@{}.service", self.slot.id),
            ])
            .status()
            .is_ok_and(|s| s.success())
    }

    /// The slot back to a fresh home, or quarantined: a reset refuses a running agent or unpushed work, a slot whose
    /// dock holds a session tree not on its remote is not reset at all, and neither is offered again. The refused
    /// unit's failed state is cleared, so the host is not degraded; the marker, its queue row and the alert say it.
    fn release(&self, store: &mut Store) -> bool {
        let t = Instant::now();
        let unit = format!("dev-env-reset@{}.service", self.slot.id);
        let status = Path::new(RESET_STATUS).join(format!("{}.status", self.slot.id));
        let stuck = match fs::read_to_string(self.exec_dir.join(DOCK_BUSY)) {
            Ok(why) => Some(why),
            Err(e) if e.kind() == io::ErrorKind::NotFound => None,
            Err(e) => Some(format!("the retained dock marker cannot be read: {e}")),
        };
        if stuck.is_none() && !self.guest_up() {
            return false;
        }
        let last = match released(stuck, || Self::reset(&unit, &status)) {
            Ok(()) => {
                line(&json!({ "msg": "slot_reset", "slot": self.slot.id, "sanitize_ms": ms(t) }));
                return true;
            }
            Err((why, false)) => why,
            Err((e, true)) => {
                if let Err(e) = systemctl("reset-failed", &unit) {
                    self.error("reset_failed", &e);
                }
                e
            }
        };
        if let Err(e) = fs::write(&self.quarantine, format!("{last}\n")) {
            self.error("quarantine_marker", &e);
        }
        if let Err(e) = store.quarantine(&self.slot, &last) {
            self.error("quarantine", &e);
        }
        line(
            &json!({ "msg": "slot_quarantined", "slot": self.slot.id, "reason": last,
                      "release": format!("rm {}", self.quarantine.display()) }),
        );
        false
    }

    /// `dev-env-reset@<slot>`, tried [`RESET_TRIES`] times; the last refusal. Its refusal for a running agent ends
    /// the unit inactive, not failed, by its `SuccessExitStatus`, so a start that succeeded is read back by the exit
    /// status the reset wrote to `status`.
    fn reset(unit: &str, status: &Path) -> Result<(), String> {
        let mut last = String::new();
        for try_ in 1..=RESET_TRIES {
            match systemctl("start", unit).and_then(|()| reset_status(unit, &main_status(status)?))
            {
                Ok(()) => return Ok(()),
                Err(e) => last = e,
            }
            if try_ < RESET_TRIES {
                thread::sleep(BACKOFF);
            }
        }
        Err(last)
    }

    /// Whether to claim now: not while the host's drain request holds, nor while the scheduled gate runs and this slot
    /// is not among the host's first [`GATE_SLOTS`]; then always without an off timer, else only for a lease that ends
    /// before it fires, and with an open timer only inside the claim window. Logs a change, not every poll.
    fn claims_open(&self, paused: &mut bool) -> bool {
        let (open, why, error) = if self.drain_requested() {
            (false, "drain_requested", None)
        } else if gate_holds(&self.gate_mark) && !self.among_gate_slots() {
            (false, "scheduled_gate", None)
        } else if let Some((timer, hold, _)) = &self.off_timer {
            let fits = fits(timer, *hold).and_then(|f| match &self.open_timer {
                Some(open) if f => window_open(&show_timer(timer)?, &show_timer(open)?),
                _ => Ok(f),
            });
            let why = if self.open_timer.is_some() {
                "claim_window"
            } else {
                "off_timer"
            };
            (fits.as_ref().is_ok_and(|f| *f), why, fits.err())
        } else {
            (true, "", None)
        };
        if open == *paused {
            *paused = !open;
            let msg = if open {
                "claims_resumed"
            } else {
                "claims_paused"
            };
            line(&json!({ "msg": msg, "slot": self.slot.id, "reason": why, "error": error }));
        }
        open
    }

    /// Whether this slot is among the host's first [`GATE_SLOTS`] by the names of the slots' runtime directories, its
    /// own among them ([`slot_order`]). A turn a later slot already runs goes on; a parent it cannot read counts it in,
    /// as no gate does. A removed slot's directory, kept until reboot, still counts: fewer slots claim then, not more.
    fn among_gate_slots(&self) -> bool {
        let own = self.runtime.file_name();
        let Some(slots) = self.runtime.parent().and_then(|d| fs::read_dir(d).ok()) else {
            return true;
        };
        let mut slots: Vec<_> = slots
            .flatten()
            .filter(|e| e.file_type().is_ok_and(|t| t.is_dir()))
            .map(|e| e.file_name())
            .collect();
        slot_order(&mut slots);
        slots
            .iter()
            .position(|s| Some(s.as_os_str()) == own)
            .is_none_or(|i| i < GATE_SLOTS)
    }

    /// Whether the host's drain request, beside every slot's runtime directory, holds now.
    fn drain_requested(&self) -> bool {
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_or(0, |d| d.as_secs());
        self.runtime
            .parent()
            .and_then(|d| read_regular(&d.join(DRAIN_REQUEST)).ok())
            .is_some_and(|m| drain_holds(&m, now))
    }

    /// Whether the host powers off within the drain lead; a timer it cannot read is no reason to stop a run.
    fn draining(&self) -> bool {
        self.off_timer
            .as_ref()
            .is_some_and(|(timer, _, lead)| fits(timer, *lead) == Ok(false))
    }

    fn loop_forever(&self, store: &mut Store) -> ! {
        // the slot's state at startup is unknown: a runner that died mid-run left it as it was
        let mut dirty = true;
        let mut paused = false;
        // whether the queue may still hold a quarantine row for the slot: unknown at startup, so cleared once
        let mut listed = true;
        loop {
            // a guest down or restarting (a switch restarts it) is waited for, not a reset that fails
            // a helper a dead runner started runs on with no one renewing its lease: expire it, reset nothing under it
            if dirty && self.helper_running() {
                if let Some(m) = self.adoptable(store) {
                    line(
                        &json!({ "msg": "adopted", "slot": self.slot.id, "attempt": m.attempt_id,
                                  "lease_epoch": m.lease_epoch }),
                    );
                    self.follow(store, &m, true, 0);
                    continue;
                }
                if let Ok(changes) = store.reconcile() {
                    changes.iter().for_each(log_change);
                }
                thread::sleep(BACKOFF);
                continue;
            }
            // the queue's row is rewritten while the marker stands: a write the database missed is not lost
            if let Ok(reason) = fs::read_to_string(&self.quarantine) {
                listed = true;
                if let Err(e) = store.quarantine(&self.slot, reason.trim_end()) {
                    self.error("quarantine", &e);
                }
                thread::sleep(BACKOFF);
                continue;
            }
            if dirty && !self.release(store) {
                listed = true;
                thread::sleep(BACKOFF);
                continue;
            }
            // a clear the database missed is retried each pass until it lands
            if listed {
                match store.clear_quarantine(&self.slot) {
                    Ok(()) => listed = false,
                    Err(e) => self.error("clear_quarantine", &e),
                }
            }
            dirty = false;
            match store.reconcile() {
                Ok(changes) => changes.iter().for_each(log_change),
                Err(e) => {
                    self.error("reconcile", &e);
                    thread::sleep(BACKOFF);
                    continue;
                }
            }
            if !self.claims_open(&mut paused) {
                thread::sleep(POLL);
                continue;
            }
            match store.claim_except(
                &self.slot,
                self.lease_secs,
                &self.limited_agents(jiff::Timestamp::now().as_second()),
            ) {
                Ok(Some(claim)) => {
                    log_change(&claim.change);
                    dirty = self.attempt(store, &claim);
                }
                Ok(None) => thread::sleep(POLL),
                // an unknown claim is left to expire: leased and never started, it goes back to queued
                Err(e) => {
                    self.error("claim", &e);
                    thread::sleep(BACKOFF);
                }
            }
        }
    }

    fn limited_agents(&self, now: i64) -> BTreeSet<Agent> {
        let mut limits = self.limits.borrow_mut();
        limits.retain(|agent, until| {
            let holds = *until > now;
            if !holds {
                line(&json!({ "msg": "limit_reset", "slot": self.slot.id, "agent": agent }));
            }
            holds
        });
        limits.keys().copied().collect()
    }

    fn limit_wake(
        &self,
        manifest: &Manifest,
        result: Option<&ExecResult>,
        stdout: &str,
        to: TurnSettle,
    ) -> Option<Wake> {
        let settled_for_limit = matches!(
            to,
            TurnSettle::Settle(Settle::Failed) | TurnSettle::Park(ParkReason::TurnEnd)
        );
        let hit = result
            .filter(|r| {
                r.attempt_id == manifest.attempt_id
                    && r.lease_epoch == manifest.lease_epoch
                    && r.stage == Stage::Run
                    && settled_for_limit
            })
            .and_then(|r| {
                let agent = manifest.task.command.agent;
                if manifest.session.is_some() {
                    limit::hit(Agent::Claude, stdout, r.agent_stderr())
                        .map(|h| limit::Hit { agent, ..h })
                } else {
                    limit::hit(agent, stdout, r.agent_stderr())
                }
            })?;
        let until = self.record_limit(&hit);
        manifest.session.as_ref()?;
        hit.wake(until)
            .inspect_err(|e| self.error("limit_wake", e))
            .ok()
    }

    fn record_limit(&self, hit: &limit::Hit) -> i64 {
        let until = hit.until(&jiff::ZonedDateTime::now());
        let until = *self
            .limits
            .borrow_mut()
            .entry(hit.agent)
            .and_modify(|u| *u = (*u).max(until))
            .or_insert(until);
        line(
            &json!({ "msg": "limited", "slot": self.slot.id, "agent": hit.agent, "until": until,
                      "line": hit.line }),
        );
        until
    }

    /// Renews the attempt's lease; once a cancel is asked for, the lease is lost, the host's poweroff is within the
    /// drain lead or, for a session turn, its drain request holds, writes the marker that stops the helper (the drain's own token for the last), and returns why. `stopping` is why it already did, if it did.
    fn beat(
        &self,
        store: &mut Store,
        m: &Manifest,
        stopping: Option<&'static str>,
    ) -> Option<&'static str> {
        let why = match store.heartbeat(&m.attempt_id, m.lease_epoch, self.lease_secs) {
            Ok(false) if self.draining() || (m.session.is_some() && self.drain_requested()) => {
                Some(HOST_DRAINING)
            }
            Ok(false) => None,
            Ok(true) => Some("cancel_requested"),
            Err(e @ (QueueError::NotLive(_) | QueueError::Fenced(_))) => {
                self.error("heartbeat", &e);
                Some("lease_lost")
            }
            // the lease may well still be live: the next beat tries again
            Err(e) => {
                self.error("heartbeat", &e);
                None
            }
        };
        if m.session.is_some() {
            self.hint(store, m);
        }
        if stopping.is_some() || why.is_none() {
            return stopping;
        }
        let tmp = self.runtime.join(format!("{CANCEL}.tmp"));
        let token = if why == Some(HOST_DRAINING) {
            m.drain_token()
        } else {
            m.cancel_token()
        };
        let marked =
            fs::write(&tmp, token).and_then(|()| fs::rename(&tmp, self.runtime.join(CANCEL)));
        match marked {
            Ok(()) => {
                line(
                    &json!({ "msg": "stopping", "slot": self.slot.id, "attempt": m.attempt_id,
                              "lease_epoch": m.lease_epoch, "reason": why }),
                );
                why
            }
            Err(e) => {
                self.error("cancel_marker", &e);
                None
            }
        }
    }

    /// One [`HEARTBEAT`] of the run of `m`: [`Self::beat`], the log tail in `dir` handed over, and a reconcile, as a
    /// slot inside a long turn is no idle slot: with every slot in one, nothing else queues a due timer.
    fn tick(
        &self,
        store: &mut Store,
        m: &Manifest,
        stopping: Option<&'static str>,
        dir: &Path,
        logged: &mut Option<(u64, usize)>,
    ) -> Option<&'static str> {
        let stopping = self.beat(store, m, stopping);
        self.put_log(store, m, dir, logged);
        match store.reconcile() {
            Ok(changes) => changes.iter().for_each(log_change),
            Err(e) => self.error("reconcile", &e),
        }
        stopping
    }

    /// Hands the queue the run's log tail in `dir` if it moved since `logged`, the tail it last took.
    fn put_log(
        &self,
        store: &mut Store,
        m: &Manifest,
        dir: &Path,
        logged: &mut Option<(u64, usize)>,
    ) {
        let Ok(Some((start, log))) = turn_log::read(dir) else {
            return;
        };
        if *logged == Some((start, log.len())) {
            return;
        }
        match store.put_log(&m.attempt_id, m.lease_epoch, start, &log) {
            Ok(()) => *logged = Some((start, log.len())),
            Err(e) => self.error("put_log", &e),
        }
    }

    /// Tells the helper of the session turn `m` its idle grace and the messages sent to it since its claim
    /// ([`TurnHint`]); a queue that does not answer leaves the last hint in place.
    fn hint(&self, store: &mut Store, m: &Manifest) {
        let upto = m.session.as_ref().map_or(0, |s| s.upto);
        let (mail, busy) = match store.during_turn(&m.task.id, upto) {
            Ok(r) => r,
            Err(e) => return self.error("turn_hint", &e),
        };
        let hint = TurnHint {
            schema_version: SchemaVersion::CURRENT,
            grace_secs: if busy {
                self.grace_secs.1
            } else {
                self.grace_secs.0
            },
            mail,
        };
        let tmp = self.runtime.join(format!("{TURN_HINT}.tmp"));
        let written = serde_json::to_string(&hint)
            .map_err(io::Error::other)
            .and_then(|json| fs::write(&tmp, json))
            .and_then(|()| fs::rename(&tmp, self.runtime.join(TURN_HINT)));
        if let Err(e) = written {
            self.error("turn_hint", &e);
        }
    }

    fn event(
        store: &mut Store,
        attempt: &str,
        epoch: u64,
        kind: Kind,
        r: Option<&Receipt>,
    ) -> Result<(), QueueError> {
        let (_, change) = store.apply(attempt, &Event { epoch, kind }, r)?;
        log_change(&change);
        Ok(())
    }

    /// Settles the attempt from its run, or parks its session turn; where it went and whether that landed.
    fn finish(
        &self,
        store: &mut Store,
        manifest: &Manifest,
        result: Option<&ExecResult>,
        stdout: &str,
    ) -> (TurnSettle, bool) {
        let (id, epoch, task) = (
            manifest.attempt_id.as_str(),
            manifest.lease_epoch,
            &manifest.task,
        );
        let native_turn = task.command.agent == Agent::Codex && manifest.session.is_some();
        let task_result = task_result_of(manifest, result, stdout);
        // a park that cannot keep the transcript the helper took would resume the session without its last turn
        let transcript = self
            .take_transcript(result)
            .inspect_err(|e| self.error("transcript", e));
        let native = self
            .take_native(manifest, result)
            .inspect_err(|e| self.error("native state", e));
        let adjusted = native_turn.then(|| result.cloned()).flatten().map(|mut r| {
            r.container_active |= r.native_stopped;
            r
        });
        let observed = adjusted.as_ref().or(result);
        let to = match (&manifest.session, &transcript) {
            (None, _) => TurnSettle::Settle(decide(id, epoch, task.command.agent, result, stdout)),
            (Some(_), Err(_)) => TurnSettle::Settle(Settle::NeedsReview),
            (Some(_), Ok(_)) if native.is_err() => TurnSettle::Settle(Settle::NeedsReview),
            (Some(_), Ok(_)) => decide_turn(id, epoch, observed, stdout),
        };
        let transcript = transcript.ok().flatten();
        let limit_wake = self.limit_wake(manifest, result, stdout, to);
        let native = native.ok().flatten();
        // a queue restarting (its host deployed) is waited out while the lease lasts; no heartbeat renews it here
        let patience = Duration::from_secs(self.lease_secs.into());
        if let (TurnSettle::Settle(_), Some(t)) = (&to, &transcript)
            && let Err(e) =
                while_unavailable(patience, POLL, || store.keep_transcript(id, epoch, t))
        {
            self.error("transcript", &e);
        }
        let settled = match to {
            TurnSettle::Settle(to) => while_unavailable(patience, POLL, || {
                Self::event(store, id, epoch, Kind::Checkpoint, None)
            })
            .and_then(|()| {
                let r = receipt(&task.id, id, epoch, to);
                while_unavailable(patience, POLL, || {
                    Self::event(store, id, epoch, Kind::Settle(to), r.as_ref())
                })
            })
            .map(|()| true),
            TurnSettle::Park(reason) => while_unavailable(patience, POLL, || {
                park(
                    store,
                    (id, epoch, task),
                    (
                        reason,
                        manifest
                            .session
                            .as_ref()
                            .map_or(0, |s| s.upto)
                            .max(result.and_then(|r| r.upto).unwrap_or(0)),
                        result.is_some_and(parks_undelivered),
                    ),
                    (
                        result.and_then(|r| r.parked_at.as_ref()),
                        limit_wake
                            .clone()
                            .or_else(|| result.and_then(|r| r.wake.clone())),
                        transcript.clone(),
                        native.clone(),
                    ),
                    (
                        &task_result,
                        result.map(|r| r.oom_victims.clone()).unwrap_or_default(),
                    ),
                    self.arm.as_ref(),
                )
            })
            .map(|()| false),
        };
        match &settled {
            Err(e) => self.error("settle", e),
            // a park records its result itself
            Ok(true) => {
                if let Err(e) = while_unavailable(patience, POLL, || {
                    store.record_result(id, epoch, &task_result)
                }) {
                    self.error("record_result", &e);
                }
            }
            Ok(false) => {}
        }
        if native_turn && settled.is_ok() && matches!(to, TurnSettle::Park(_)) {
            self.remove_native_body(manifest);
        }
        (to, settled.is_ok())
    }

    fn remove_native_body(&self, manifest: &Manifest) {
        let path = self
            .exec_dir
            .join(manifest.run_dir())
            .join(NATIVE_DIR)
            .join(NATIVE_BODY);
        if let Err(e) = fs::remove_file(&path)
            && e.kind() != io::ErrorKind::NotFound
        {
            self.error("native state cleanup", &e);
        }
    }

    /// The transcript the claimed session turn resumes, beside the manifest as [`TRANSCRIPT_IN`], 0600; the last
    /// turn's of both directions removed first.
    fn put_transcript(&self, claim: &Claim) -> io::Result<()> {
        use std::os::unix::fs::OpenOptionsExt as _;
        for name in [TRANSCRIPT_IN, TRANSCRIPT_OUT, NATIVE_IN] {
            match fs::remove_file(self.runtime.join(name)) {
                Err(e) if e.kind() != io::ErrorKind::NotFound => return Err(e),
                _ => {}
            }
        }
        if let Some(state) = claim.turn.as_ref().and_then(|t| t.codex_state.as_ref()) {
            let mut f = fs::OpenOptions::new()
                .write(true)
                .create_new(true)
                .mode(0o600)
                .open(self.runtime.join(NATIVE_IN))?;
            io::Write::write_all(&mut f, state.body())?;
        }
        let Some(t) = claim.turn.as_ref().and_then(|t| t.transcript.as_ref()) else {
            return Ok(());
        };
        let mut f = fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(self.runtime.join(TRANSCRIPT_IN))?;
        io::Write::write_all(&mut f, &t.body)
    }

    /// The transcript the helper took from the turn for its park, if it took one.
    fn take_transcript(&self, result: Option<&ExecResult>) -> Result<Option<Transcript>, String> {
        let Some(project) = result.and_then(|r| r.transcript.clone()) else {
            return Ok(None);
        };
        let path = self.runtime.join(TRANSCRIPT_OUT);
        let body =
            read_bytes(&path, TRANSCRIPT_BYTES).map_err(|e| format!("{TRANSCRIPT_OUT}: {e}"))?;
        Ok(Some(Transcript { project, body }))
    }

    fn take_native(
        &self,
        manifest: &Manifest,
        result: Option<&ExecResult>,
    ) -> Result<Option<CodexState>, String> {
        if manifest.task.command.agent != Agent::Codex || manifest.session.is_none() {
            return Ok(None);
        }
        let r = result
            .filter(|r| {
                r.attempt_id == manifest.attempt_id && r.lease_epoch == manifest.lease_epoch
            })
            .ok_or("missing native turn result")?;
        let Some(id) = &r.native_session else {
            return if r.stage == Stage::Prepare {
                Ok(None)
            } else {
                Err("native turn left no identity".to_owned())
            };
        };
        if !r.native_stopped {
            return Err("native state has no verified writer shutdown".to_owned());
        }
        if manifest
            .session
            .as_ref()
            .and_then(|s| s.native_session.as_ref())
            .is_some_and(|prior| prior != id)
        {
            return Err("native state changed session identity".to_owned());
        }
        let path = self
            .exec_dir
            .join(manifest.run_dir())
            .join(NATIVE_DIR)
            .join(NATIVE_BODY);
        let body = read_bytes(&path, TRANSCRIPT_BYTES).map_err(|e| e.to_string())?;
        CodexState::new(id.clone(), body)
            .map(Some)
            .map_err(str::to_owned)
    }

    /// One claimed attempt; whether the slot ran anything and needs a reset.
    fn attempt(&self, store: &mut Store, claim: &Claim) -> bool {
        let claimed = Instant::now();
        let (id, epoch) = (claim.attempt.id.as_str(), claim.attempt.lease_epoch);
        let manifest = Manifest {
            schema_version: SchemaVersion::CURRENT,
            slot: self.slot.id.clone(),
            attempt_id: id.to_owned(),
            lease_epoch: epoch,
            task: claim.task.clone(),
            session: session_of(claim),
        };
        // the last attempt's cancel marker and turn hint are not this one's
        let gone = |name: &str| match fs::remove_file(self.runtime.join(name)) {
            Err(e) if e.kind() != io::ErrorKind::NotFound => Err(e),
            _ => Ok(()),
        };
        let written = gone(CANCEL)
            .and_then(|()| gone(TURN_HINT))
            .and_then(|()| serde_json::to_string(&manifest).map_err(io::Error::other))
            .and_then(|json| {
                let tmp = self.runtime.join(format!("{MANIFEST}.tmp"));
                fs::write(&tmp, json)?;
                fs::rename(&tmp, self.runtime.join(MANIFEST))
            });
        if let Err(e) = written.and_then(|()| self.put_transcript(claim)) {
            self.error("manifest", &e);
            return false;
        }
        if let Err(e) = Self::event(store, id, epoch, Kind::Start, None) {
            self.error("start", &e);
            return false;
        }
        self.follow(store, &manifest, false, ms(claimed))
    }

    /// Follows the helper's run of `manifest` to its end, renewing the lease, then settles or parks the attempt from
    /// its result; `adopted`: an earlier runner of this slot started the helper, which runs on. Whether the slot ran
    /// anything and needs a reset.
    fn follow(
        &self,
        store: &mut Store,
        manifest: &Manifest,
        adopted: bool,
        claim_to_exec_ms: u64,
    ) -> bool {
        let exec = Instant::now();
        // a cancel asked for while leased: the helper sees the marker before its first step
        let mut stopping = self.beat(store, manifest, None);
        let dir = self.exec_dir.join(manifest.run_dir());
        let mut logged = None;
        let unit = format!("exec-pool-exec@{}.service", self.slot.id);
        let started = if adopted {
            Ok(None)
        } else {
            spawn_start(&unit).map(Some)
        };
        match started {
            Ok(mut child) => {
                let mut beat = Instant::now();
                let done = loop {
                    match child.as_mut().map(Child::try_wait) {
                        Some(Ok(Some(status))) => break Ok(Some(status)),
                        Some(Err(e)) => break Err(e.to_string()),
                        None if !self.helper_running() => break Ok(None),
                        Some(Ok(None)) | None => {}
                    }
                    if beat.elapsed() >= HEARTBEAT {
                        beat = Instant::now();
                        stopping = self.tick(store, manifest, stopping, &dir, &mut logged);
                    }
                    thread::sleep(Duration::from_secs(1));
                };
                match done {
                    Ok(Some(status)) if !status.success() => {
                        self.error("exec", &format!("systemctl start {unit}: {status}"));
                    }
                    Ok(_) => {}
                    Err(e) => self.error("exec", &e),
                }
            }
            Err(e) => self.error("exec", &e),
        }
        let exec_ms = ms(exec);
        // before the park or settle, so a reader that sees the turn end reads its whole log
        self.put_log(store, manifest, &dir, &mut logged);
        let result = read_regular(&dir.join(RESULT))
            .map_err(|e| e.to_string())
            .and_then(|s| ExecResult::parse(&s).map_err(|e| e.to_string()))
            .inspect_err(|e| self.error("result", e))
            .ok();
        let stdout = String::from_utf8_lossy(&read_capture(&dir.join("stdout"))).into_owned();
        let (to, settled) = self.finish(store, manifest, result.as_ref(), &stdout);
        line(&json!({
            "msg": "run", "task_id": manifest.task.id, "attempt": manifest.attempt_id, "lease_epoch": manifest.lease_epoch, "slot": self.slot.id,
            "settle": format!("{to:?}"), "settled": settled, "output": dir,
            "stopped_for": stopping,
            "exit_code": result.as_ref().and_then(|r| r.exit_code),
            "timed_out": result.as_ref().map(|r| r.timed_out),
            "oom_kills": result.as_ref().and_then(|r| r.oom_kills),
            "oom_victims": result.as_ref().map(|r| r.oom_victims.as_slice()),
            "failed_step": result.as_ref().and_then(|r| r.failed_step.as_deref()),
            "stdout_tail": result.as_ref().map(|r| r.stdout_tail.as_str()),
            "stderr_tail": result.as_ref().map(|r| r.stderr_tail.as_str()),
            "claim_to_exec_ms": claim_to_exec_ms, "exec_ms": exec_ms,
            "prepare_ms": result.as_ref().map(|r| r.prepare_ms), "run_ms": result.as_ref().map(|r| r.run_ms),
        }));
        true
    }
}

/// A session task's turn, as its claim hands it over.
fn session_of(claim: &Claim) -> Option<Session> {
    claim.turn.as_ref().map(|t| Session {
        uuid: t.session_uuid.clone(),
        // the first turn's prompt carries it in its prefix
        input: if t.first {
            t.input.clone()
        } else {
            format!("{}\n\n{}", t.input, agent::SESSION_PARK.trim_end())
        },
        upto: t.upto,
        transcript: t.transcript.as_ref().map(|x| x.project.clone()),
        native_session: t
            .codex_state
            .as_ref()
            .map(|s| s.native_session().to_owned()),
    })
}

/// Parks the session turn `attempt` at `epoch` with its result, the inbox read up to `upto`, the checkpoint that
/// names where the remote holds its work, the turn's `wake`, the agent's transcript, what the OOM killer killed in the
/// slot and the slot's arm.
fn park(
    store: &mut Store,
    (attempt, epoch, task): (&str, u64, &TaskSpec),
    (reason, upto, undelivered): (ParkReason, i64, bool),
    (at, wake, transcript, codex_state): (
        Option<&ParkedAt>,
        Option<Wake>,
        Option<Transcript>,
        Option<CodexState>,
    ),
    (result, memory_killed): (&TaskResult, Vec<String>),
    arm: Option<&Arm>,
) -> Result<(), QueueError> {
    let (_, changes) = store.park(
        attempt,
        epoch,
        &Park {
            reason,
            checkpoint: at.map(|at| session_checkpoint(task, epoch, at)),
            result: result.clone(),
            upto,
            undelivered,
            wake,
            transcript,
            codex_state,
            arm: arm.cloned(),
            memory_killed,
        },
    )?;
    changes.iter().for_each(log_change);
    Ok(())
}

fn run() -> Result<(), String> {
    let runner = Runner::from_env()?;
    let conninfo = var("EXEC_POOL_DB")?;
    // a remote runner's password is its unit's credential (LoadCredential), never in the environment
    let mut store = match std::env::var_os("CREDENTIALS_DIRECTORY") {
        Some(dir) => {
            let password = fs::read(Path::new(&dir).join("db-password"))
                .map_err(|e| format!("db-password credential: {e}"))?;
            Store::open_remote(&conninfo, password.strip_suffix(b"\n").unwrap_or(&password))
        }
        None => Store::open(&conninfo),
    }
    .map_err(|e| e.to_string())?;
    runner.loop_forever(&mut store)
}

struct Guest {
    slot: String,
    user: String,
    /// The runner's cancel marker, and what it holds when it names this attempt: for a cancel, and for a drain.
    cancel: (PathBuf, String, String),
    /// `K=V` for each step: the slot's agent route and a PATH that finds the agent.
    env: Vec<String>,
    /// Where the agent step's streams go as well, as they come; none if the run's log could not be started.
    log: Option<Arc<turn_log::Writer>>,
    pulse: Arc<AtomicU64>,
    bins: (String, String),
}

struct StepEnd {
    exit_code: Option<i32>,
    timed_out: bool,
    cancelled: bool,
    /// The helper stopped it for the runner's marker, whatever its exit.
    stopped: bool,
}

impl Guest {
    /// The marker names this attempt, for a cancel or a drain.
    fn cancelled(&self) -> bool {
        read_regular(&self.cancel.0).is_ok_and(|s| s == self.cancel.1 || s == self.cancel.2)
    }

    /// The marker names this attempt for a drain.
    fn draining(&self) -> bool {
        read_regular(&self.cancel.0).is_ok_and(|s| s == self.cancel.2)
    }

    /// Records in `result` why the marker stopped the attempt.
    fn stopped(&self, result: &mut ExecResult) {
        if self.draining() {
            result.drained = true;
        } else {
            result.cancelled = true;
        }
    }

    /// Copies at most `keep` bytes of `from` into `to` and drains the rest, so a chatty task cannot fill the host;
    /// all of it into `log` as it comes, which keeps the tail.
    fn capture(
        from: impl io::Read + Send + 'static,
        (to, keep): (&File, u64),
        log: Option<Arc<turn_log::Writer>>,
        pulse: Arc<AtomicU64>,
    ) -> io::Result<thread::JoinHandle<io::Result<()>>> {
        let mut to = to.try_clone()?;
        Ok(thread::spawn(move || {
            let mut from = from;
            let (mut buf, mut left) = ([0; 8192], keep);
            loop {
                let n = match from.read(&mut buf) {
                    Ok(0) => return Ok(()),
                    Ok(n) => n,
                    Err(e) if e.kind() == io::ErrorKind::Interrupted => continue,
                    Err(e) => return Err(e),
                };
                let got = buf.get(..n).unwrap_or_default();
                pulse.fetch_add(u64::try_from(n).unwrap_or(1), Ordering::Relaxed);
                let kept = got
                    .get(..usize::try_from(left).unwrap_or(usize::MAX).min(n))
                    .unwrap_or_default();
                io::Write::write_all(&mut to, kept)?;
                left = left.saturating_sub(u64::try_from(kept.len()).unwrap_or(u64::MAX));
                // the log is for watching: a full disk there does not fail the run
                if let Some(log) = &log {
                    let _ = log.write(got);
                }
            }
        }))
    }

    /// One command in the guest as its user, in its home, as a transient unit the helper stops at `timeout`.
    /// `cancellable`: the runner's cancel marker stops it.
    fn step(
        &self,
        unit: (&str, bool),
        argv: &[String],
        timeout: Duration,
        (out, err): (&File, &File),
        log: Option<&Arc<turn_log::Writer>>,
    ) -> io::Result<StepEnd> {
        self.step_watched(
            unit,
            argv,
            (timeout, (out, CAPTURE_BYTES), err),
            log,
            &mut never,
        )
    }

    /// [`Guest::step`], keeping up to `keep` bytes of its stdout and asking `watch` on every poll whether to stop it,
    /// which is neither a timeout nor a cancel, and whether its agent is idle or progressing, which restarts its time
    /// limit ([`limit`]).
    fn step_watched(
        &self,
        (unit, cancellable): (&str, bool),
        argv: &[String],
        (timeout, (out, keep), err): (Duration, (&File, u64), &File),
        log: Option<&Arc<turn_log::Writer>>,
        watch: &mut dyn FnMut() -> Watch,
    ) -> io::Result<StepEnd> {
        let mut child: Child = Command::new(&self.bins.0)
            .args([
                "-M",
                &self.slot,
                &format!("--uid={}", self.user),
                // systemd would otherwise substitute `$X` and `${X}` in the task's argv
                "--expand-environment=no",
                "--wait",
                "--pipe",
                "--quiet",
                "--collect",
                "--service-type=oneshot",
            ])
            .args([
                &format!("--unit={unit}"),
                "-p",
                "WorkingDirectory=~",
                // a stop is the command's SIGTERM alone, so the agent ends its turn before its children are killed
                "-p",
                "KillMode=mixed",
                // the kernel's OOM kill of one process (a nix eval) fails that command, not the agent's whole turn
                "-p",
                "OOMPolicy=continue",
                "-p",
                &format!("TimeoutStopSec={}", STOP_WAIT.as_secs()),
                "-E",
                "GIT_TERMINAL_PROMPT=0",
            ])
            .args(self.env.iter().flat_map(|e| ["-E", e]))
            .arg("--")
            .args(argv)
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()?;
        let readers = [
            child
                .stdout
                .take()
                .map(|s| Self::capture(s, (out, keep), log.cloned(), self.pulse.clone()))
                .transpose()?,
            child
                .stderr
                .take()
                .map(|s| Self::capture(s, (err, CAPTURE_BYTES), log.cloned(), self.pulse.clone()))
                .transpose()?,
        ];
        let mut t = (Instant::now(), Instant::now());
        let mut stopped = false;
        let (mut timed_out, mut cancelled) = (false, false);
        let status = loop {
            if let Some(status) = child.try_wait()? {
                break status;
            }
            let watched = if stopped || timed_out || cancelled {
                Watch::Busy
            } else {
                watch()
            };
            let ran_out;
            (t, ran_out) = limit(t, watched, Instant::now(), timeout);
            if !timed_out && !cancelled {
                timed_out = ran_out;
                cancelled = !timed_out && cancellable && self.cancelled();
            }
            if !stopped && (timed_out || cancelled || watched == Watch::Stop) {
                stopped = true;
                let _ = Command::new(&self.bins.1)
                    .args(["-M", &self.slot, "stop", unit])
                    .status();
            }
            thread::sleep(Duration::from_millis(200));
        };
        for r in readers.into_iter().flatten() {
            r.join()
                .map_err(|_| io::Error::other("a capture thread panicked"))??;
        }
        let exit_code = guest_exit(status.code());
        Ok(StepEnd {
            exit_code,
            timed_out,
            // a command that exited 0 before the stop reached it finished: its run is not cancelled
            cancelled: cancelled && exit_code != Some(0),
            stopped: cancelled,
        })
    }

    /// The task's branch as its repository shows it, listed into the run directory's file `name`; why a listing failed
    /// goes to `err`. A cancel does not stop it, so a cancelled run's push is still found.
    fn remote_head(
        &self,
        m: &Manifest,
        (git, env): (&str, &str),
        (dir, name): (&Path, &str),
        err: &File,
    ) -> Listed {
        let note = |e: &dyn std::fmt::Display| {
            let _ = io::Write::write_all(
                &mut &*err,
                format!("exec-pool-exec: {name}: {e}\n").as_bytes(),
            );
        };
        let Some((argv, branch)) = m
            .pushed_check(git, env)
            .and_then(|argv| agent::branch(&m.task).map(|b| (argv, b)))
            .inspect_err(|e| note(e))
            .ok()
        else {
            return Listed::Unknown;
        };
        let path = dir.join(name);
        match File::create(&path).and_then(|f| {
            self.step(
                ("exec-pool-pushed", false),
                &argv,
                PUSHED_TIMEOUT,
                (&f, err),
                None,
            )
        }) {
            Ok(end) if end.exit_code == Some(0) => {
                remote_head(&String::from_utf8_lossy(&read_capture(&path)), &branch)
                    .map_or(Listed::Absent, Listed::At)
            }
            Ok(end) => {
                note(&format!("git ls-remote exited {:?}", end.exit_code));
                Listed::Unknown
            }
            Err(e) => {
                note(&e);
                Listed::Unknown
            }
        }
    }

    /// Records in `result` what the run handed back once its agent ran: the branch if it pushed to it ([`handed_back`]
    /// against the listing `before`) and the commit it pushed, and whether that branch holds the whole tree ([`holds_tree`] of [`tree_check`],
    /// its output in the run directory's file `tree`).
    fn hand_back(
        &self,
        (m, ws): (&Manifest, &Workspace),
        (git, env): (&str, &str),
        before: &Listed,
        (dir, err): (&Path, &File),
        result: &mut ExecResult,
    ) {
        let after = self.remote_head(m, (git, env), (dir, "pushed"), err);
        result.branch = agent::branch(&m.task)
            .ok()
            .and_then(|b| handed_back(before, &after, &b));
        result.head = match (&result.branch, &after) {
            (Some(_), Listed::At(commit)) => Some(commit.clone()),
            _ => None,
        };
        let checkout = match &m.session {
            Some(_) => SESSION_WORK.to_owned(),
            None => ws.checkout(),
        };
        let path = dir.join("tree");
        let argv = tree_check(git, env, &checkout);
        let status = match File::create(&path).and_then(|f| {
            self.step(
                ("exec-pool-tree", false),
                &argv,
                PUSHED_TIMEOUT,
                (&f, err),
                None,
            )
        }) {
            Ok(end) if end.exit_code == Some(0) => {
                Some(String::from_utf8_lossy(&read_capture(&path)).into_owned())
            }
            end => {
                let _ = io::Write::write_all(
                    &mut &*err,
                    format!("exec-pool-exec: tree: {:?}\n", end.map(|e| e.exit_code)).as_bytes(),
                );
                None
            }
        };
        result.handed_back = Some(holds_tree(&after, status.as_deref()));
        let head = status
            .as_deref()
            .and_then(|s| s.lines().find_map(|l| l.strip_prefix("# branch.oid ")));
        let ahead = self
            .output(
                "exec-pool-ahead",
                &ahead_check(git, env, &checkout),
                (dir, err),
            )
            .ok();
        result.unpushed = unpushed_after(head, ahead.as_deref(), &after);
    }

    fn keep(
        &self,
        (m, ws): (&Manifest, &Workspace),
        tools: (&str, &str),
        (dir, err): (&Path, &File),
        result: &mut ExecResult,
    ) {
        let note = note_to(err);
        let counts = std::env::var_os("EXEC_POOL_TEXTFILE").map(PathBuf::from);
        let bound = push_bound(
            result.drained,
            std::env::var("EXEC_POOL_DRAIN_SECS").ok().as_deref(),
        );
        let kept = Dock::push_retrying(
            counts.as_deref(),
            &self.slot,
            bound,
            (m, ws, self),
            tools,
            (dir, err),
        );
        let branch = match &kept {
            Ok(at) => self.keep_branch((m, ws), tools, (dir, err), at),
            Err(e) => {
                note("snapshot", e);
                None
            }
        };
        record_kept(result, kept, branch);
    }

    fn keep_branch(
        &self,
        (m, ws): (&Manifest, &Workspace),
        tools: (&str, &str),
        (dir, err): (&Path, &File),
        at: &ParkedAt,
    ) -> Option<(String, String)> {
        let note = note_to(err);
        let commit = at.commit.as_ref()?;
        if !at.name.starts_with("refs/pool-wip/") {
            return None;
        }
        let branch = agent::branch(&m.task).ok()?;
        let wip = snapshot::wip_ref(&m.task).ok()?;
        let checkout = ws.checkout();
        let g = Git {
            env: tools.1,
            git: tools.0,
            checkout: &checkout,
        };
        let pushed = self
            .output(
                "exec-pool-push-branch",
                &g.push_branch(&m.task.source.repo, commit, &branch),
                (dir, err),
            )
            .and_then(|_| {
                self.output(
                    "exec-pool-landed-branch",
                    &g.list(&m.task.source.repo, &branch, &wip),
                    (dir, err),
                )
            });
        match pushed {
            Ok(listing)
                if listed(&listing, &format!("refs/heads/{branch}")).as_ref() == Some(commit) =>
            {
                Some((branch, commit.clone()))
            }
            Ok(_) => {
                note("snapshot branch", &"the remote shows another commit");
                None
            }
            Err(e) => {
                note("snapshot branch", &e);
                None
            }
        }
    }

    /// Runs `steps` in order until one fails or times out, recording in `result` where it stopped; `t` is when the
    /// run's preparing began; `watch` as [`Guest::step_watched`]'s, for the run's step. Whether every step ran to
    /// exit 0.
    fn steps(
        &self,
        steps: Vec<Step>,
        (timeout, t): (Duration, Instant),
        (out, err): (&File, &File),
        result: &mut ExecResult,
        watch: &mut dyn FnMut() -> Watch,
    ) -> bool {
        for Step {
            stage,
            unit,
            argv,
            limit_secs,
        } in steps
        {
            // a stop before a step leaves the stage as it was: a turn stopped before its agent ran is still preparing
            if self.cancelled() {
                self.stopped(result);
                break;
            }
            if stage == Stage::Run {
                result.prepare_ms = ms(t);
            }
            result.stage = stage;
            let limit = match (stage, limit_secs) {
                (_, Some(secs)) => Duration::from_secs(secs),
                (Stage::Prepare, None) => PREPARE_TIMEOUT,
                (Stage::Run, None) => timeout,
            };
            let started = Instant::now();
            let log = self.log.as_ref().filter(|_| stage == Stage::Run);
            let end = match stage {
                Stage::Run => self.step_watched(
                    (unit, true),
                    &argv,
                    (limit, (out, CAPTURE_BYTES), err),
                    log,
                    &mut gated(watch, Path::new(GATE_MARK)),
                ),
                Stage::Prepare => self.step((unit, true), &argv, limit, (out, err), log),
            }
            .map_err(|e| format!("{unit}: {e}"));
            let end = end.unwrap_or_else(|e| {
                let _ =
                    io::Write::write_all(&mut &*err, format!("exec-pool-exec: {e}\n").as_bytes());
                StepEnd {
                    exit_code: None,
                    timed_out: false,
                    cancelled: false,
                    stopped: false,
                }
            });
            if stage == Stage::Run {
                result.run_ms = ms(started);
            }
            result.exit_code = end.exit_code;
            result.timed_out = end.timed_out;
            // a drained agent that ends its turn on the SIGTERM and exits 0 was still stopped mid-turn
            if end.cancelled || (end.stopped && self.draining()) {
                self.stopped(result);
                return false;
            }
            if end.exit_code != Some(0) || end.timed_out {
                if stage == Stage::Prepare {
                    result.failed_step = Some(unit.to_owned());
                }
                return false;
            }
        }
        !(result.cancelled || result.drained)
    }

    /// The session turn's agent step: a resume once the transcript probe finds the session, its start before; and
    /// which.
    fn turn(
        &self,
        m: &Manifest,
        ws: &Workspace,
        (dtach, env, find): (Option<&str>, &str, &str),
        (dir, err): (&Path, &File),
    ) -> Result<(Step, agent::Turn), String> {
        let session = m
            .session
            .as_ref()
            .ok_or("a one-shot manifest has no turn")?;
        let has_state = if m.task.command.agent == Agent::Codex {
            session.native_session.is_some()
        } else {
            self.transcript(find, session, (dir, err))?.is_some()
        };
        let turn = if has_state {
            agent::Turn::Resume
        } else {
            agent::Turn::Start
        };
        m.turn(ws, (dtach, env), turn)
            .map(|step| (step, turn))
            .map_err(|e| format!("manifest: {e}"))
    }

    /// Where the session's transcript is in the dock's HOME, by [`agent::transcript_probe`]: found, none (also when
    /// Claude has written no project yet, find's exit 1), or a probe that did not finish, which fails the turn's
    /// preparing rather than start a session that may exist.
    fn transcript(
        &self,
        find: &str,
        session: &Session,
        (dir, err): (&Path, &File),
    ) -> Result<Option<String>, String> {
        let path = dir.join("transcript");
        let argv = agent::transcript_probe(find, SESSION_HOME, &session.uuid);
        let limit = Duration::from_secs(QUICK_SECS);
        let end = File::create(&path)
            .and_then(|f| self.step(("exec-pool-probe", false), &argv, limit, (&f, err), None))
            .map_err(|e| format!("exec-pool-probe: {e}"))?;
        match end.exit_code {
            Some(0) => Ok(Some(
                String::from_utf8_lossy(&read_capture(&path))
                    .trim_end()
                    .to_owned(),
            )
            .filter(|p| !p.is_empty())),
            Some(1) => Ok(None),
            other => Err(format!("exec-pool-probe ended with {other:?}")),
        }
    }

    /// `argv` as the quick step `unit`, its stdout in the run directory's file of the unit's name; that stdout, its
    /// end trimmed, when it exits 0.
    fn output(&self, unit: &str, argv: &[String], dir: (&Path, &File)) -> Result<String, String> {
        self.output_within(unit, argv, PREPARE_TIMEOUT, dir)
    }

    fn output_raw(
        &self,
        unit: &str,
        argv: &[String],
        (dir, err): (&Path, &File),
    ) -> Result<String, String> {
        let path = dir.join(unit);
        let end = File::create(&path)
            .and_then(|f| self.step((unit, false), argv, PREPARE_TIMEOUT, (&f, err), None))
            .map_err(|e| format!("{unit}: {e}"))?;
        let bytes = read_capture(&path);
        match end.exit_code {
            Some(0) if u64::try_from(bytes.len()).is_ok_and(|n| n < CAPTURE_BYTES) => {
                Ok(String::from_utf8_lossy(&bytes).into_owned())
            }
            Some(0) => Err(format!("{unit}: the listing is over {CAPTURE_BYTES} bytes")),
            other => Err(format!("{unit} ended with {other:?}")),
        }
    }

    fn wrote(&self, find: &str, home: &str, limit: Duration, dir: (&Path, &File)) -> bool {
        self.output_within(
            "exec-pool-progress",
            &agent::progress_probe(find, home, PROGRESS_MINUTES),
            limit,
            dir,
        )
        .is_ok_and(|o| !o.is_empty())
    }

    fn output_within(
        &self,
        unit: &str,
        argv: &[String],
        limit: Duration,
        (dir, err): (&Path, &File),
    ) -> Result<String, String> {
        let path = dir.join(unit);
        let end = File::create(&path)
            .and_then(|f| self.step((unit, false), argv, limit, (&f, err), None))
            .map_err(|e| format!("{unit}: {e}"))?;
        match end.exit_code {
            Some(0) => Ok(String::from_utf8_lossy(&read_capture(&path))
                .trim_end()
                .to_owned()),
            other => Err(format!("{unit} ended with {other:?}")),
        }
    }

    /// How the turn's clone gets back to where the last park left the session, from its remote's listing.
    fn resume(
        &self,
        m: &Manifest,
        (git, env): (&str, &str),
        dir: (&Path, &File),
    ) -> Result<Resume, String> {
        let branch = agent::branch(&m.task).map_err(|e| e.to_string())?;
        let wip = snapshot::wip_ref(&m.task).map_err(|e| e.to_string())?;
        let g = Git {
            env,
            git,
            checkout: SESSION_WORK,
        };
        let listing = self.output(
            "exec-pool-listed",
            &g.list(&m.task.source.repo, &branch, &wip),
            dir,
        )?;
        Ok(Resume::of(
            listed(&listing, &format!("refs/heads/{branch}")),
            listed(&listing, &wip),
        ))
    }

    /// The runner's cancel marker names this attempt for a cancel, not a drain.
    fn cancel_asked(&self) -> bool {
        read_regular(&self.cancel.0).is_ok_and(|s| s == self.cancel.1)
    }

    /// Whether the turn's steps are all gone from the guest, waiting up to [`DETACH_WAIT`]: a step's process left
    /// running would follow its tree out of the dock.
    fn steps_gone(&self) -> bool {
        let t = Instant::now();
        loop {
            // a guest that is not running holds no process
            let up = Command::new("systemctl")
                .args([
                    "is-active",
                    "--quiet",
                    &format!("container@{}.service", self.slot),
                ])
                .status()
                .is_ok_and(|s| s.success());
            if !up {
                return true;
            }
            let running = Command::new("systemctl")
                .args([
                    "-M",
                    &self.slot,
                    "list-units",
                    "--no-legend",
                    "--plain",
                    "exec-pool-*",
                ])
                .output()
                .map(|o| !o.stdout.is_empty() || !o.status.success());
            match running {
                Ok(false) => return true,
                _ if t.elapsed() > DETACH_WAIT => return false,
                _ => thread::sleep(Duration::from_secs(1)),
            }
        }
    }

    fn stop_for_native_state(&self) -> Result<(), String> {
        let unit = format!("container@{}.service", self.slot);
        stop_writers(
            &|args: &[&str]| {
                let out = Command::new("systemctl")
                    .args(args)
                    .stdin(Stdio::null())
                    .output()
                    .map_err(|e| format!("systemctl: {e}"))?;
                if out.status.success() {
                    Ok(String::from_utf8_lossy(&out.stdout).into_owned())
                } else {
                    Err(format!(
                        "systemctl {}: {} {}",
                        args.join(" "),
                        out.status,
                        String::from_utf8_lossy(&out.stderr).trim()
                    ))
                }
            },
            &unit,
            &Path::new("/sys/fs/cgroup/environments.slice").join(&unit),
        )
    }
}

/// The largest transcript a turn's verdict reads.
const TRANSCRIPT_LIMIT: u64 = 256 << 20;
/// How long one Herdr call may take beyond the wait it is told.
const HERDR_CALL: Duration = Duration::from_secs(30);
/// How often the turn's pane is read.
const PANE_POLL: Duration = Duration::from_secs(2);
#[cfg(target_arch = "x86_64")]
const O_NOFOLLOW: i32 = 0o400_000;
#[cfg(target_arch = "aarch64")]
const O_NOFOLLOW: i32 = 0o100_000;
const O_NONBLOCK: i32 = 0o4000;
const NATIVE_POLL: Duration = Duration::from_secs(10);
const NATIVE_MISSES: u32 = 5;
/// How long the agent's terminal may take to appear, and Herdr to see the agent in the pane once it did.
const AGENT_START: Duration = Duration::from_secs(60);
const AGENT_SEEN: Duration = Duration::from_secs(180);
/// How long a closed agent may take to exit before its unit is stopped.
const AGENT_CLOSE: Duration = Duration::from_secs(30);
/// How long Herdr may see no agent in the pane (closed, or Herdr restarted) before the pane is opened again.
const PANE_LOST: Duration = Duration::from_secs(30);
/// The Enters sent to a prompt Herdr saw no work start on, and how long Herdr has to see it start after each.
const ENTER_TRIES: u32 = 3;
const ENTER_WAIT: Duration = if cfg!(test) {
    Duration::from_millis(100)
} else {
    Duration::from_secs(4)
};
const ENTER_POLL: Duration = if cfg!(test) {
    Duration::from_millis(25)
} else {
    Duration::from_secs(1)
};

/// The host user's Herdr, where a slot's pane is (`EXEC_POOL_HERDR`: the argv up to and with `herdr`, run as that
/// user), and the command the pane runs to attach to the turn's agent in the guest (`EXEC_POOL_ATTACH`).
struct Herdr {
    argv: Vec<String>,
    attach: String,
    slot: String,
    /// The node-exporter textfile directory a prompt no Enter submitted is counted in.
    counts: Option<PathBuf>,
}

impl Herdr {
    fn from_env(slot: &str) -> Result<Option<Self>, String> {
        let Ok(argv) = std::env::var("EXEC_POOL_HERDR") else {
            return Ok(None);
        };
        let argv: Vec<String> =
            serde_json::from_str(&argv).map_err(|e| format!("EXEC_POOL_HERDR: {e}"))?;
        if argv.is_empty() {
            return Err("EXEC_POOL_HERDR is empty".to_owned());
        }
        Ok(Some(Self {
            argv,
            attach: var("EXEC_POOL_ATTACH")?,
            slot: slot.to_owned(),
            counts: std::env::var_os("EXEC_POOL_TEXTFILE").map(PathBuf::from),
        }))
    }

    /// One call's JSON answer, `Null` for a command that prints nothing on success (`pane run`, `pane send-keys`);
    /// one that does not end within `wait` and [`HERDR_CALL`] is killed.
    fn call(&self, args: &[&str], wait: Duration) -> Result<Value, String> {
        let what = args.iter().take(2).copied().collect::<Vec<_>>().join(" ");
        let (cmd, rest) = self.argv.split_first().ok_or("no herdr")?;
        let mut child = Command::new(cmd)
            .args(rest)
            .args(args)
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|e| format!("herdr {what}: {e}"))?;
        let (out, err) = (
            child.stdout.take().map(drain),
            child.stderr.take().map(drain),
        );
        let limit = wait.saturating_add(HERDR_CALL);
        let t = Instant::now();
        let status = loop {
            match child.try_wait() {
                Ok(Some(status)) => break Ok(status),
                Ok(None) if t.elapsed() > limit => {
                    let _ = child.kill();
                    let _ = child.wait();
                    break Err(format!(
                        "herdr {what} did not answer in {} s",
                        limit.as_secs()
                    ));
                }
                Ok(None) => thread::sleep(Duration::from_millis(50)),
                Err(e) => break Err(format!("herdr {what}: {e}")),
            }
        };
        let join = |h: Option<thread::JoinHandle<Vec<u8>>>| {
            h.and_then(|h| h.join().ok()).unwrap_or_default()
        };
        let (out, err) = (join(out), join(err));
        if !status?.success() {
            return Err(format!("herdr {what}: {}", tail(&err).trim()));
        }
        if out.trim_ascii().is_empty() {
            return Ok(Value::Null);
        }
        serde_json::from_slice(&out).map_err(|e| format!("herdr {what}: {e}"))
    }

    /// Whether the host user's Herdr server is up.
    fn running(&self) -> Result<(), String> {
        let status = self.call(&["status", "--json"], Duration::ZERO)?;
        if status.pointer("/server/running") == Some(&Value::Bool(true)) {
            Ok(())
        } else {
            Err("the host user's Herdr server is not running".to_owned())
        }
    }

    /// Closes every workspace of this slot's, so an idle slot shows none.
    fn close_slots(&self) {
        let Ok(list) = self.call(&["workspace", "list"], Duration::ZERO) else {
            return;
        };
        let ids = list
            .pointer("/result/workspaces")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
            .filter(|w| {
                w.get("label")
                    .and_then(Value::as_str)
                    .is_some_and(|l| pane::is_slots(l, &self.slot))
            })
            .filter_map(|w| w.get("workspace_id").and_then(Value::as_str));
        for id in ids {
            self.close(id);
        }
    }

    /// A new workspace labelled `label` whose pane attaches to the turn's agent: its id and its pane's. One whose pane
    /// could not attach is closed again.
    fn open(&self, label: &str, agent: Agent) -> Result<(String, String), String> {
        self.close_slots();
        let created = self.call(
            &["workspace", "create", "--label", label, "--no-focus"],
            Duration::ZERO,
        )?;
        let id = |at: &str| {
            created
                .pointer(at)
                .and_then(Value::as_str)
                .map(str::to_owned)
        };
        let (Some(workspace), Some(pane)) = (
            id("/result/workspace/workspace_id"),
            id("/result/root_pane/pane_id"),
        ) else {
            return Err(format!(
                "herdr workspace create named no workspace and pane: {created}"
            ));
        };
        let attach = if agent == Agent::Codex {
            format!("{} codex", self.attach)
        } else {
            self.attach.clone()
        };
        if let Err(e) = self.call(&["pane", "run", &pane, &attach], Duration::ZERO) {
            self.close(&workspace);
            return Err(e);
        }
        Ok((workspace, pane))
    }

    fn close(&self, workspace: &str) {
        let _ = self.call(&["workspace", "close", workspace], Duration::ZERO);
    }

    /// Prompts `text` into the agent in `pane`; an Enter it dropped is sent again. A prompt Herdr refused (a blocked
    /// agent, none in the pane) is an error: no Enter answers a dialog. With `confirm`, the Enter is sent up to
    /// [`ENTER_TRIES`] times until Herdr sees the agent's state change, and a prompt none submitted is an error,
    /// counted in [`PROMPTS_UNSUBMITTED`]: its turn ends with its input unread rather than wait out its time limit.
    /// Without it (a message, prompted again while unsubmitted) one Enter goes unchecked, so no copy stacks on another.
    fn prompt(&self, pane: &str, text: &str, confirm: bool) -> Result<(), String> {
        let sent = self.prompt_wait(pane, text);
        match sent {
            // submitted, but Herdr saw no work start in time
            Err(e) if e.contains(r#""code":"timeout""#) || e.contains("agent_prompt_stalled") => {
                let enter = || {
                    let _ = self.call(&["agent", "send-keys", pane, "Enter"], Duration::ZERO);
                };
                if !confirm {
                    enter();
                    return Ok(());
                }
                let mut seen = self.seen(pane).ok().flatten();
                let Some(before) = seen.map(|s| s.seq) else {
                    return Err("Herdr saw no agent in the pane after the prompt".to_owned());
                };
                let started =
                    |seen: Option<pane::Seen>| seen.is_some_and(|s| !s.settled || s.seq != before);
                for _ in 0..ENTER_TRIES {
                    if started(seen) {
                        return Ok(());
                    }
                    enter();
                    let t = Instant::now();
                    while t.elapsed() < ENTER_WAIT && !started(seen) {
                        thread::sleep(ENTER_POLL);
                        seen = self.seen(pane).ok().flatten();
                    }
                }
                if started(seen) {
                    return Ok(());
                }
                if seen.is_none() {
                    return Err("Herdr saw no agent in the pane after the prompt".to_owned());
                }
                self.count_unsubmitted();
                Err(format!(
                    "the prompt was not submitted: Herdr saw no work start after {ENTER_TRIES} Enters"
                ))
            }
            Err(e) => Err(e),
            Ok(_) => Ok(()),
        }
    }

    fn prompt_wait(&self, pane: &str, text: &str) -> Result<Value, String> {
        self.call(
            &[
                "agent",
                "prompt",
                pane,
                text,
                "--wait",
                "--until",
                "working",
                "--until",
                "done",
                "--timeout",
                "15000",
            ],
            Duration::from_secs(15),
        )
    }

    fn count_unsubmitted(&self) {
        let Some(d) = &self.counts else {
            return;
        };
        let file = d.join(format!("exec-pool-prompt-{}.prom", self.slot));
        let labels = format!("slot=\"{}\"", self.slot);
        if let Err(e) = textfile::bump(&file, PROMPTS_UNSUBMITTED, &labels, 1) {
            eprintln!("exec-pool-exec: {}: {e}", file.display());
        }
    }

    /// What Herdr sees of the agent in `pane`; `None`: no agent there.
    fn seen(&self, pane: &str) -> Result<Option<pane::Seen>, String> {
        self.call(&["agent", "list"], Duration::ZERO)
            .map(|list| pane::seen(&list, pane))
    }
}

/// What a step's watch tells it on a poll.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Watch {
    Busy,
    /// Its agent wrote to its session's transcript since the last poll, or waits on its own job or subagent: its time
    /// limit starts again, within [`PROGRESS_BOUND`].
    Progress,
    /// Its agent waits for input, or a one-shot's [`writes`] saw output or a transcript write (never [`Watch::Progress`]):
    /// its time limit starts again, bounded only by [`PROGRESS_CEILING`].
    Idle,
    Stop,
}

/// How many time limits in a row an agent that keeps progressing ([`Watch::Progress`]), never idle, works before it
/// is cut.
const PROGRESS_BOUND: u32 = 4;

/// A step's time limit after a poll at `now` found `watched`, from `(idle, since)`, when it was last idle and last
/// idle or progressing: their new values and whether it ran out.
///
/// It counts the agent's work since it last idled or wrote, not its pause, so an agent that writes nothing for
/// `timeout` is cut then, and one that never idles at `timeout` times [`PROGRESS_BOUND`].
fn limit(
    (idle, since): (Instant, Instant),
    watched: Watch,
    now: Instant,
    timeout: Duration,
) -> ((Instant, Instant), bool) {
    let idle = if watched == Watch::Idle { now } else { idle };
    let since = if matches!(watched, Watch::Idle | Watch::Progress) {
        now
    } else {
        since
    };
    let ran_out = now.saturating_duration_since(since) > timeout
        || now.saturating_duration_since(idle) > timeout.saturating_mul(PROGRESS_BOUND);
    ((idle, since), ran_out)
}

/// `names` in slot order: by the name, its trailing number as a number (`pool2` before `pool10`).
fn slot_order(names: &mut [std::ffi::OsString]) {
    names.sort_by_cached_key(|n| {
        let s = n.to_string_lossy().into_owned();
        let stem = s.trim_end_matches(|c: char| c.is_ascii_digit()).len();
        let (head, num) = (
            s.get(..stem).map(str::to_owned),
            s.get(stem..).and_then(|d| d.parse::<u64>().ok()),
        );
        (head, num, s)
    });
}

/// `watched`, but a poll while the scheduled gate holds its marker counts as idle unless it asks to stop: a step shares
/// the host with the gate, so both of [`limit`]'s clocks start again from its end, a gate as long as
/// [`PROGRESS_BOUND`] times the limit included. A step's limit then counts from the gate's end, up to the gate's own.
fn behind_gate(watched: Watch, held: impl FnOnce() -> bool) -> Watch {
    if watched != Watch::Stop && held() {
        Watch::Idle
    } else {
        watched
    }
}

/// `watch`, each poll read through [`behind_gate`] with the gate's marker at `mark`.
fn gated<'a>(watch: &'a mut dyn FnMut() -> Watch, mark: &'a Path) -> impl FnMut() -> Watch + 'a {
    move || behind_gate(watch(), || gate_holds(mark))
}

/// Whether someone holds `mark` exclusively: a shared take of it would block. One missing or unreadable holds nothing.
fn gate_holds(mark: &Path) -> bool {
    File::open(mark).is_ok_and(|f| matches!(f.try_lock_shared(), Err(fs::TryLockError::WouldBlock)))
}

/// The watch of a step that only its time limit (from a scheduled gate's end, [`behind_gate`], for a run step) and the
/// runner's marker stop.
const fn never() -> Watch {
    Watch::Busy
}

/// Everything `s` gives, read in a thread of its own.
fn drain<R: io::Read + Send + 'static>(mut s: R) -> thread::JoinHandle<Vec<u8>> {
    thread::spawn(move || {
        let mut b = Vec::new();
        let _ = s.read_to_end(&mut b);
        b
    })
}

/// Where the turn's pane is.
enum Phase {
    /// Waiting for the agent's terminal, then opening the pane.
    Open,
    /// The pane is open; waiting for Herdr to see the agent in it.
    Detect(String, Instant),
    /// The agent has its prompt: working, or idle in its pause.
    Watch(String),
    /// The pause's grace ran out and the agent was closed; waiting for it to exit.
    Close(Instant),
}

/// The turn's agent in the slot's Herdr pane: opened, named, prompted as the coordinator prompted a named worker,
/// and watched ([`pane::TurnWatch`]). Idle, it pauses in the pane for the runner's grace ([`TurnHint`]), in which
/// the owner may type to it and a message sent to the session is prompted into it, each making it work on in the same
/// turn; then (at once when it asked for a timer) it is closed as a person would (ctrl+c twice), so Claude writes
/// its transcript's end. `poll` tells the agent's step whether it is idle and when to stop it.
struct PaneTurn<'a> {
    herdr: &'a Herdr,
    /// The slot and the agent step's unit, whose Bash tool commands keep it busy ([`pane::tool_shell`]).
    unit: (&'a str, &'static str),
    label: String,
    name: String,
    home: &'a Path,
    uuid: &'a str,
    agent: Agent,
    native: Option<Native>,
    native_id: Option<String>,
    native_transcript: Option<String>,
    native_children: Vec<String>,
    native_wrote: bool,
    native_io: (&'a Path, &'a File),
    native_read: (Option<Instant>, bool, u32),
    input: &'a str,
    /// The runner's hint for this turn.
    hint: PathBuf,
    grace_secs: u64,
    phase: Phase,
    started: Instant,
    /// When the turn started, against which a subagent's meta is told to be this turn's ([`subagents`]).
    since: SystemTime,
    polled: Option<Instant>,
    last: Watch,
    lost: Option<Instant>,
    watch: Option<pane::TurnWatch>,
    /// The transcript's lines before the first prompt; `None` until it was prompted.
    from: Option<usize>,
    /// The last inbox message prompted: the claim's, then a hint's.
    upto: i64,
    /// The agent was idle at the last poll.
    idle: bool,
    /// The session's last write to its transcript or a subagent's the last poll found ([`written`]).
    written: Option<SystemTime>,
    /// The agent was closed idle, its turn ended.
    ended: bool,
    /// Every workspace the turn opened, closed by id once it ends whatever its label shows by then.
    opened: Vec<String>,
}

impl<'a> PaneTurn<'a> {
    fn new(
        herdr: &'a Herdr,
        (m, hint): (&Manifest, PathBuf),
        (home, unit, dir, err): (&'a Path, (&'a str, &'static str), &'a Path, &'a File),
        uuid: &'a str,
        input: &'a str,
    ) -> Self {
        Self {
            herdr,
            unit,
            label: pane::label(&m.slot, &m.task.idempotency_key),
            name: pane::agent_name(&m.task.id),
            home,
            uuid,
            agent: m.task.command.agent,
            native: (m.task.command.agent == Agent::Codex)
                .then(|| Native::new(home).ok())
                .flatten(),
            native_id: m.session.as_ref().and_then(|s| s.native_session.clone()),
            native_transcript: None,
            native_children: Vec::new(),
            native_wrote: false,
            native_io: (dir, err),
            native_read: (None, false, 0),
            input,
            hint,
            grace_secs: GRACE_SECS,
            phase: Phase::Open,
            started: Instant::now(),
            since: SystemTime::now(),
            polled: None,
            last: Watch::Busy,
            lost: None,
            watch: None,
            from: None,
            upto: m.session.as_ref().map_or(0, |s| s.upto),
            idle: false,
            written: None,
            ended: false,
            opened: Vec::new(),
        }
    }

    /// Moves the pane on at most every [`PANE_POLL`], and between polls tells what the last one found.
    fn poll(&mut self, note: &dyn Fn(&str, &dyn std::fmt::Display)) -> Watch {
        if self.polled.is_some_and(|t| t.elapsed() < PANE_POLL) {
            return self.last;
        }
        self.polled = Some(Instant::now());
        self.last = self.step(note);
        self.last
    }

    fn step(&mut self, note: &dyn Fn(&str, &dyn std::fmt::Display)) -> Watch {
        let fail = |e: &dyn std::fmt::Display| {
            note("pane", e);
            Watch::Stop
        };
        match &self.phase {
            Phase::Open => {
                if home_file(self.home, agent::AGENT_SOCKET)
                    .symlink_metadata()
                    .is_ok()
                {
                    match self.herdr.open(&self.label, self.agent) {
                        Ok((w, p)) => {
                            self.opened.push(w);
                            self.phase = Phase::Detect(p, Instant::now());
                        }
                        Err(e) => return fail(&e),
                    }
                } else if self.started.elapsed() > AGENT_START {
                    return fail(&"the agent's terminal never appeared");
                }
                Watch::Busy
            }
            Phase::Detect(p, since) => {
                let p = p.clone();
                match self.herdr.seen(&p) {
                    Ok(Some(_)) => {
                        if let Err(e) = self
                            .herdr
                            .call(&["agent", "rename", &p, &self.name], Duration::ZERO)
                        {
                            note("pane name", &e);
                        }
                        if self.watch.is_none()
                            && let Err(e) = self.first_prompt(&p)
                        {
                            return fail(&e);
                        }
                        self.phase = Phase::Watch(p);
                        Watch::Busy
                    }
                    _ if since.elapsed() > AGENT_SEEN => fail(&"Herdr saw no agent in the pane"),
                    _ => Watch::Busy,
                }
            }
            Phase::Watch(p) => {
                let p = p.clone();
                let seen = self.herdr.seen(&p).ok().flatten();
                let native_busy = match self.native_poll(seen.is_some_and(|s| s.settled)) {
                    Ok(busy) => busy,
                    Err(_) if self.native_id.is_none() => return Watch::Busy,
                    Err(e) if self.native_read.2 < NATIVE_MISSES => {
                        note("native read", &e);
                        return Watch::Busy;
                    }
                    Err(e) => return fail(&e),
                };
                if seen.is_none() {
                    if self.lost.get_or_insert_with(Instant::now).elapsed() > PANE_LOST {
                        note("pane", &"no agent in the pane: opening it again");
                        self.lost = None;
                        self.phase = Phase::Open;
                    }
                    return Watch::Busy;
                }
                self.lost = None;
                let now = u64::try_from(self.started.elapsed().as_millis()).unwrap_or(u64::MAX);
                // the host's /proc is read only once Herdr shows the agent settled
                let jobs = seen.is_some_and(|s| s.settled)
                    && (self.jobs()
                        || native_busy
                        || (self.agent == Agent::Claude
                            && subagents(self.home, self.uuid, self.since)));
                let idle = self.watch.as_mut().and_then(|w| w.idle_ms(seen, jobs, now));
                let Ok(sent) = self.take_hint(&p, seen, idle.is_some(), note) else {
                    self.idle = false;
                    return Watch::Stop;
                };
                self.idle = idle.is_some() && !sent;
                let idle = if sent { None } else { idle };
                let waiting = self.home.join(wake::FILE).symlink_metadata().is_ok();
                if pane::parks(idle, self.grace_secs, waiting) {
                    self.ended = true;
                    let _ = self
                        .herdr
                        .call(&["agent", "send-keys", &p, "ctrl+c"], Duration::ZERO);
                    thread::sleep(Duration::from_millis(500));
                    let _ = self
                        .herdr
                        .call(&["agent", "send-keys", &p, "ctrl+c"], Duration::ZERO);
                    self.phase = Phase::Close(Instant::now());
                }
                self.activity(jobs)
            }
            Phase::Close(since) if since.elapsed() > AGENT_CLOSE => Watch::Stop,
            Phase::Close(_) => Watch::Idle,
        }
    }

    fn activity(&mut self, jobs: bool) -> Watch {
        let written = if self.agent == Agent::Codex {
            if self.native_wrote {
                Some(SystemTime::now())
            } else {
                self.written
            }
        } else {
            written(self.home, self.uuid)
        };
        let wrote = written > self.written;
        self.written = written.max(self.written);
        if self.idle {
            Watch::Idle
        } else if wrote || jobs {
            Watch::Progress
        } else {
            Watch::Busy
        }
    }

    fn record_result(
        &self,
        result: &mut ExecResult,
        stopped: bool,
        out: &File,
        note: &dyn Fn(&str, &dyn std::fmt::Display),
    ) {
        let transcript = if self.agent == Agent::Codex {
            self.native
                .as_ref()
                .and_then(|native| native.read(self.native_id.as_deref(), self.native_io).ok())
                .map(|read| {
                    result.native_session = Some(read.native_session);
                    read.transcript
                })
        } else {
            transcript_of(self.home, self.uuid)
                .map(|p| read_regular_up_to(&p, TRANSCRIPT_LIMIT))
                .transpose()
                .inspect_err(|e| note("transcript", e))
                .ok()
                .flatten()
        };
        let verdict = if self.agent == Agent::Codex {
            codex::verdict
        } else {
            pane::verdict
        };
        let (line, ran) = verdict(
            transcript.as_deref(),
            self.from.unwrap_or(usize::MAX),
            self.ended,
        );
        if self.agent == Agent::Codex {
            result.native_verdict = Some(line.clone());
        }
        if self.from.is_none() || (!ran && !stopped) {
            if self.agent != Agent::Codex {
                result.stage = Stage::Prepare;
            }
            result.failed_step = Some("prompt".to_owned());
            if self.agent == Agent::Codex {
                result.unkept = Some(
                    "native prompt delivery could not be verified; retained state requires review"
                        .to_owned(),
                );
            }
            note("prompt", &"the turn's input never reached the agent");
            return;
        }
        if let Err(e) = io::Write::write_all(&mut &*out, format!("\n{line}\n").as_bytes()) {
            note("verdict", &e);
        }
    }

    fn native_poll(&mut self, settled: bool) -> Result<bool, String> {
        if !settled
            && self
                .native_read
                .0
                .is_some_and(|t| t.elapsed() < NATIVE_POLL)
        {
            self.native_wrote = false;
            return Ok(self.native_read.1);
        }
        self.native_read.0 = Some(Instant::now());
        match self.native_work() {
            Ok(busy) => {
                self.native_read = (self.native_read.0, busy, 0);
                Ok(busy)
            }
            Err(e) => {
                self.native_read.2 = self.native_read.2.saturating_add(1);
                Err(e)
            }
        }
    }

    fn native_work(&mut self) -> Result<bool, String> {
        let Some(native) = &self.native else {
            return Ok(false);
        };
        let read = native.read(self.native_id.as_deref(), self.native_io)?;
        self.native_wrote = self.native_transcript.as_ref() != Some(&read.transcript)
            || self.native_children != read.children;
        self.native_id = Some(read.native_session);
        self.native_transcript = Some(read.transcript);
        self.native_children = read.children;
        let observed = codex::observation(
            self.native_transcript.as_deref().unwrap_or_default(),
            self.from.unwrap_or(0),
        );
        Ok(!observed.valid
            || observed.active
            || !observed.complete
            || self.native_children.iter().any(|child| {
                let child = codex::observation(child, 0);
                !child.valid || child.active || !child.terminal
            }))
    }

    /// Whether a Bash tool command ([`pane::tool_shell`]) or a detached job ([`pane::detached`]) of the agent runs,
    /// by the host's /proc; a process that exits mid-read is not one.
    fn jobs(&self) -> bool {
        let Ok(procs) = fs::read_dir("/proc") else {
            return false;
        };
        let mut unit = Vec::new();
        for e in procs.filter_map(Result::ok) {
            let p = e.path();
            let Some(pid) = e.file_name().to_str().and_then(|n| n.parse::<u32>().ok()) else {
                continue;
            };
            let Some(cg) = fs::read_to_string(p.join("cgroup"))
                .ok()
                .filter(|cg| pane::in_unit(cg, self.unit))
            else {
                continue;
            };
            if fs::read(p.join("cmdline")).is_ok_and(|c| pane::tool_shell(&cg, &c, self.unit)) {
                return true;
            }
            if let Some(proc) = fs::read_to_string(p.join("stat"))
                .ok()
                .and_then(|s| pane::Proc::of_stat(pid, &s))
            {
                unit.push(proc);
            }
        }
        pane::detached(&unit)
    }

    /// Reads the runner's hint: its grace, and the messages sent to the session since the last one prompted, which
    /// are prompted into the pane now, the agent then watched from the state it was in.
    fn take_hint(
        &mut self,
        p: &str,
        seen: Option<pane::Seen>,
        idle: bool,
        note: &dyn Fn(&str, &dyn std::fmt::Display),
    ) -> Result<bool, ()> {
        let hint = match read_regular(&self.hint) {
            Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(false),
            read => read
                .map_err(|e| e.to_string())
                .and_then(|s| TurnHint::parse(&s).map_err(|e| e.to_string())),
        };
        let hint = match hint {
            Ok(h) => h,
            Err(e) => {
                note("turn hint", &e);
                return Ok(false);
            }
        };
        self.grace_secs = hint.grace_secs;
        // a working or blocked agent is not prompted, as the coordinator never prompted one: the mail waits for it
        if !seen.is_some_and(|s| s.settled) || (self.agent == Agent::Codex && !idle) {
            return Ok(false);
        }
        let Some((text, upto)) = pane::mail(&hint.mail, self.upto) else {
            return Ok(false);
        };
        let delivered = if self.agent == Agent::Codex {
            self.send_native_mail(p, &text)
        } else {
            self.send(p, &text, false)
        };
        if let Err(e) = delivered {
            note("mail", &e);
            return if self.agent == Agent::Codex {
                Err(())
            } else {
                Ok(false)
            };
        }
        self.upto = upto;
        self.watch = Some(pane::TurnWatch::new(seen.map_or(0, |s| s.seq)));
        Ok(true)
    }

    fn send_native_mail(&self, p: &str, input: &str) -> Result<(), String> {
        let (long, text) = pane::prompt(input);
        if let Some(long) = long {
            write_home(
                &home_file(self.home, pane::INPUT_FILE),
                long.as_bytes(),
                owner(self.home)?,
            )?;
        }
        self.herdr.prompt_wait(p, &text).map(|_| ())
    }

    /// Prompts `input` into the pane ([`Herdr::prompt`]), a long one through [`pane::INPUT_FILE`].
    fn send(&self, p: &str, input: &str, confirm: bool) -> Result<(), String> {
        let (long, text) = pane::prompt(input);
        if let Some(long) = long {
            write_home(
                &home_file(self.home, pane::INPUT_FILE),
                long.as_bytes(),
                owner(self.home)?,
            )?;
        }
        self.herdr.prompt(p, &text, confirm)
    }

    /// Prompts the turn's input once the agent draws its prompt box and Herdr calls it idle, as the named workers'
    /// first prompt was sent.
    fn first_prompt(&mut self, p: &str) -> Result<(), String> {
        if self.agent == Agent::Claude {
            self.herdr.call(
                &[
                    "pane",
                    "wait-output",
                    p,
                    "--match",
                    pane::READY_TEXT,
                    "--source",
                    "visible",
                    "--timeout",
                    "120000",
                ],
                Duration::from_secs(120),
            )?;
        }
        self.herdr.call(
            &["agent", "wait", p, "--until", "idle", "--timeout", "30000"],
            Duration::from_secs(30),
        )?;
        let before = self.herdr.seen(p)?.map_or(0, |s| s.seq);
        if let Some(native) = &self.native {
            match native.read(self.native_id.as_deref(), self.native_io) {
                Ok(read) => {
                    self.from = Some(pane::count(&read.transcript));
                    self.native_id = Some(read.native_session);
                    self.native_transcript = Some(read.transcript);
                    self.native_children = read.children;
                }
                Err(e) if self.native_id.is_some() => return Err(e),
                Err(_) => self.from = Some(0),
            }
        } else {
            self.from = Some(
                transcript_of(self.home, self.uuid)
                    .map(|t| read_regular_up_to(&t, TRANSCRIPT_LIMIT).map(|s| pane::count(&s)))
                    .transpose()
                    .map_err(|e| format!("transcript: {e}"))?
                    .unwrap_or(0),
            );
        }
        self.send(p, self.input, true)?;
        self.watch = Some(pane::TurnWatch::new(before));
        Ok(())
    }
}

/// The uid and gid that own the docked tree's `home`.
fn owner(home: &Path) -> Result<(u32, u32), String> {
    use std::os::unix::fs::MetadataExt as _;
    home.symlink_metadata()
        .map(|m| (m.uid(), m.gid()))
        .map_err(|e| format!("{}: {e}", home.display()))
}

/// The host path of a file the guest names under the session's HOME, `home` being the docked tree's.
fn home_file(home: &Path, guest_path: &str) -> PathBuf {
    home.join(
        guest_path
            .strip_prefix(SESSION_HOME)
            .unwrap_or(guest_path)
            .trim_start_matches('/'),
    )
}

/// Whether a subagent the session `uuid`'s agent started since `since` still runs ([`pane::subagent_running`]), by
/// its meta in the transcript directory under the docked tree's `home`. An older meta is a turn's that was closed
/// with it running, which no process carries on.
fn subagents(home: &Path, uuid: &str, since: SystemTime) -> bool {
    let Ok(projects) = fs::read_dir(home.join(".claude").join("projects")) else {
        return false;
    };
    projects
        .filter_map(Result::ok)
        .filter_map(|d| fs::read_dir(d.path().join(uuid).join("subagents")).ok())
        .flat_map(|d| d.filter_map(Result::ok))
        .any(|e| {
            let p = e.path();
            p.file_name()
                .and_then(|n| n.to_str())
                .is_some_and(|n| n.starts_with("agent-") && n.ends_with(".meta.json"))
                && p.symlink_metadata()
                    .and_then(|m| m.modified())
                    .is_ok_and(|t| t >= since)
                && read_regular(&p).is_ok_and(|m| pane::subagent_running(&m))
        })
}

/// The latest write to the session `uuid`'s transcript or one of its subagents' files under the docked tree's `home`.
fn written(home: &Path, uuid: &str) -> Option<SystemTime> {
    let modified = |p: &Path| p.symlink_metadata().and_then(|m| m.modified()).ok();
    let main = transcript_of(home, uuid);
    let subagents = main
        .as_deref()
        .and_then(|t| fs::read_dir(t.with_extension("").join("subagents")).ok())
        .into_iter()
        .flatten()
        .filter_map(|e| modified(&e.ok()?.path()));
    main.as_deref()
        .and_then(modified)
        .into_iter()
        .chain(subagents)
        .max()
}

/// The session's transcript in the docked tree's `home`, if Claude has written one.
fn transcript_of(home: &Path, uuid: &str) -> Option<PathBuf> {
    fs::read_dir(home.join(".claude").join("projects"))
        .ok()?
        .filter_map(Result::ok)
        .map(|d| d.path().join(format!("{uuid}.jsonl")))
        .find(|p| p.symlink_metadata().is_ok_and(|m| m.is_file()))
}

/// Readies the docked tree's `home` for the turn's interactive agent: no stale terminal socket, and the startup
/// dialogs a named worker's home has accepted ([`pane::accept_dialogs`]).
fn prepare_home(home: &Path) -> Result<(), String> {
    let owner = owner(home)?;
    let socket = home_file(home, agent::AGENT_SOCKET);
    match fs::remove_file(&socket) {
        Err(e) if e.kind() != io::ErrorKind::NotFound => {
            return Err(format!("{}: {e}", socket.display()));
        }
        _ => {}
    }
    let state = home.join(".claude.json");
    let current = match read_regular(&state) {
        Ok(s) => Some(Some(s)),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Some(None),
        // not a regular file, or too big: left as it is
        Err(_) => None,
    };
    if let Some(seeded) = current.and_then(|c| pane::accept_dialogs(c.as_deref())) {
        write_home(&state, seeded.as_bytes(), owner)?;
    }
    Ok(())
}

/// Writes `bytes` to `path` in a directory the guest user owns, as root: a new file beside it (created, never
/// opened through a link), owned by `owner` and 0600, renamed over it, so no link the agent left is followed.
fn write_home(path: &Path, bytes: &[u8], (uid, gid): (u32, u32)) -> Result<(), String> {
    use std::os::unix::fs::OpenOptionsExt as _;
    let err = |e: io::Error| format!("{}: {e}", path.display());
    let tmp = path.with_extension("exec-pool");
    match fs::remove_file(&tmp) {
        Err(e) if e.kind() != io::ErrorKind::NotFound => return Err(err(e)),
        _ => {}
    }
    let mut f = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(&tmp)
        .map_err(err)?;
    io::Write::write_all(&mut f, bytes).map_err(err)?;
    std::os::unix::fs::fchown(&f, Some(uid), Some(gid)).map_err(err)?;
    fs::rename(&tmp, path).map_err(err)
}

#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct NativeRead {
    native_session: String,
    transcript: String,
    children: Vec<String>,
}

struct Native {
    tool: String,
    home: PathBuf,
}

impl Native {
    fn new(home: &Path) -> Result<Self, String> {
        Ok(Self {
            tool: var("EXEC_POOL_CODEX_STATE")?,
            home: home.join(".exec-pool-codex"),
        })
    }

    fn call(
        &self,
        action: &str,
        native: Option<&str>,
        (input, output, err): (Option<&Path>, &Path, &File),
    ) -> Result<(), String> {
        use std::os::unix::fs::OpenOptionsExt as _;
        if !matches!(action, "read" | "restore" | "export" | "configure") {
            return Err(format!("unsupported native state operation: {action}"));
        }
        match fs::remove_file(output) {
            Err(e) if e.kind() != io::ErrorKind::NotFound => return Err(e.to_string()),
            _ => {}
        }
        let out = fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(output)
            .map_err(|e| e.to_string())?;
        let mut cmd = Command::new(&self.tool);
        cmd.args([action, "--home"])
            .arg(&self.home)
            .args(["--logical-home", NATIVE_HOME])
            .stdout(out.try_clone().map_err(|e| e.to_string())?)
            .stderr(err.try_clone().map_err(|e| e.to_string())?);
        if let Some(id) = native {
            cmd.args(["--thread-id", id]);
        }
        if action == "export" {
            cmd.arg("--writers-stopped");
        }
        match input {
            Some(path) => {
                let file = fs::OpenOptions::new()
                    .read(true)
                    .custom_flags(O_NOFOLLOW | O_NONBLOCK)
                    .open(path)
                    .map_err(|e| e.to_string())?;
                let meta = file.metadata().map_err(|e| e.to_string())?;
                if !meta.is_file() || meta.len() > (32 << 20) {
                    return Err("unsafe native state input".to_owned());
                }
                cmd.stdin(file);
            }
            None => {
                cmd.stdin(Stdio::null());
            }
        }
        let mut child = cmd.spawn().map_err(|e| e.to_string())?;
        let began = Instant::now();
        let run = (|| loop {
            match child.try_wait().map_err(|e| e.to_string())? {
                Some(status) if status.success() => {
                    out.sync_all().map_err(|e| e.to_string())?;
                    return Ok(());
                }
                Some(status) => return Err(format!("native {action}: {status}")),
                None => {}
            }
            if began.elapsed() > PREPARE_TIMEOUT
                || out.metadata().map_err(|e| e.to_string())?.len() > (64 << 20)
            {
                return Err(format!("native {action} exceeded its time or output bound"));
            }
            thread::sleep(Duration::from_millis(50));
        })();
        if run.is_err() {
            let _ = child.kill();
            let _ = child.wait();
        }
        run
    }

    fn read(&self, native: Option<&str>, (dir, err): (&Path, &File)) -> Result<NativeRead, String> {
        let output = dir.join("native-observation.json");
        self.call("read", native, (None, &output, err))?;
        let body = read_bytes(&output, 64 << 20).map_err(|e| e.to_string())?;
        let observed: NativeRead = serde_json::from_slice(&body).map_err(|e| e.to_string())?;
        CodexState::new(observed.native_session.clone(), vec![0]).map_err(str::to_owned)?;
        if native.is_some_and(|id| id != observed.native_session) {
            return Err("native observation belongs to another session".to_owned());
        }
        Ok(observed)
    }
}

/// The slot's dock for a session turn, and the mark that tells the runner work is in it that is not on its remote.
struct Dock<'a> {
    on_host: workspace::Dock,
    busy: PathBuf,
    /// The runner's runtime directory, where the transcript comes from and goes to.
    runtime: PathBuf,
    slot: &'a str,
    /// `cp`, `find`, `install` and `cat`: the store paths of the relink, the transcript probe and its copy in and out;
    /// `dtach`, the agent's terminal.
    cp: String,
    find: String,
    install: String,
    cat: String,
    dtach: String,
    codex_state: String,
    /// The host user's Herdr the turn's pane is opened in; `None` (the pool's `sessionSurface = "headless"`): the
    /// turn runs in Claude's print mode, with no pane.
    herdr: Option<Herdr>,
    /// The node-exporter textfile directory the park's failed pushes are counted in.
    counts: Option<PathBuf>,
}

impl<'a> Dock<'a> {
    /// The dock of `slot`, whose run directories are in `slot_dir`, as the helper's unit configures it.
    fn from_env(slot: &'a str, slot_dir: &Path) -> Result<Self, String> {
        let [sessions, runtime, cp, find, install, cat] = vars([
            "EXEC_POOL_SESSIONS",
            "EXEC_POOL_RUNTIME",
            "EXEC_POOL_CP",
            "EXEC_POOL_FIND",
            "EXEC_POOL_INSTALL",
            "EXEC_POOL_CAT",
        ])?;
        Ok(Self {
            on_host: workspace::Dock::new(Path::new(&sessions), slot),
            busy: slot_dir.join(DOCK_BUSY),
            runtime: PathBuf::from(runtime),
            slot,
            cp,
            find,
            install,
            cat,
            dtach: var("EXEC_POOL_DTACH")?,
            codex_state: var("EXEC_POOL_CODEX_STATE")?,
            herdr: Herdr::from_env(slot)?,
            counts: std::env::var_os("EXEC_POOL_TEXTFILE").map(PathBuf::from),
        })
    }

    /// What the mark says while the turn's work is in the dock and not on its remote, and how an operator frees it.
    fn held(&self, m: &Manifest, why: &str) -> String {
        format!(
            "the work of task {}'s turn is in the dock at {}, not on its remote: {why}; push it from there or archive \
             it, then rm {} and the slot's quarantine marker",
            m.task.id,
            self.on_host.cur().display(),
            self.busy.display()
        )
    }

    /// Makes the dock afresh for the turn, owned as the slot home is, with the transcript the runner put beside the
    /// manifest. The dock is marked first and stays marked until the turn's work is on its remote, so whatever stops
    /// this helper in between leaves the runner to quarantine the slot with the work kept; a dock still marked is
    /// refused.
    fn open(&self, m: &Manifest, slot_home: &Path) -> Result<(), String> {
        use std::os::unix::fs::MetadataExt as _;
        if let Ok(why) = fs::read_to_string(&self.busy) {
            return Err(format!("the dock is still marked: {}", why.trim_end()));
        }
        let home = slot_home
            .symlink_metadata()
            .map_err(|e| format!("{}: {e}", slot_home.display()))?;
        let transcript = match m.session.as_ref().and_then(|s| s.transcript.as_ref()) {
            Some(_) => Some(
                read_bytes(&self.runtime.join(TRANSCRIPT_IN), TRANSCRIPT_BYTES)
                    .map_err(|e| format!("{TRANSCRIPT_IN}: {e}"))?,
            ),
            None => None,
        };
        fs::write(
            &self.busy,
            format!("{}\n", self.held(m, "its turn runs in it")),
        )
        .map_err(|e| format!("{}: {e}", self.busy.display()))?;
        self.on_host
            .make((home.uid(), home.gid()), transcript.as_deref())
            .map_err(|e| e.to_string())?;
        if m.task.command.agent == Agent::Codex {
            use std::os::unix::fs::DirBuilderExt as _;
            let native = self.on_host.cur().join("home/.exec-pool-codex");
            fs::DirBuilder::new()
                .mode(0o700)
                .create(&native)
                .and_then(|()| {
                    std::os::unix::fs::lchown(&native, Some(home.uid()), Some(home.gid()))
                })
                .map_err(|e| e.to_string())?;
        }
        Ok(())
    }

    fn restore_native(
        &self,
        m: &Manifest,
        guest: &Guest,
        (dir, err): (&Path, &File),
    ) -> Result<(), String> {
        if m.task.command.agent != Agent::Codex {
            return Ok(());
        }
        let version = guest.output(
            "exec-pool-codex-version",
            &["codex".to_owned(), "--version".to_owned()],
            (dir, err),
        )?;
        if version != format!("codex-cli {}", exec_pool::codex_state::HARNESS_VERSION) {
            return Err("the guest Codex version differs from the native-state format".to_owned());
        }
        self.restore_native_home(m, (dir, err))
    }

    fn restore_native_home(&self, m: &Manifest, (dir, err): (&Path, &File)) -> Result<(), String> {
        let native = Native {
            tool: self.codex_state.clone(),
            home: self.on_host.cur().join("home/.exec-pool-codex"),
        };
        if let Some(id) = m.session.as_ref().and_then(|s| s.native_session.as_deref()) {
            let input = self.runtime.join(NATIVE_IN);
            read_bytes(&input, TRANSCRIPT_BYTES).map_err(|e| e.to_string())?;
            native.call(
                "restore",
                Some(id),
                (Some(&input), &dir.join("native-restore"), err),
            )?;
        }
        native.call(
            "configure",
            None,
            (None, &dir.join("native-configure"), err),
        )
    }

    fn hold_native(
        &self,
        m: &Manifest,
        stop: impl FnOnce() -> Result<(), String>,
        result: &mut ExecResult,
    ) -> Result<PathBuf, String> {
        let held = self
            .on_host
            .detach_native(&m.run_dir())
            .map_err(|e| e.to_string());
        let stopped = stop();
        result.native_stopped = stopped.is_ok();
        match (held, stopped) {
            (Ok(path), Ok(())) => Ok(path),
            (Ok(path), Err(error)) => Err(format!(
                "{error}; native state retained at {}; guest must remain quarantined",
                path.display()
            )),
            (Err(error), Ok(())) => Err(format!(
                "{error}; native state remains in the stopped dock; guest must remain quarantined"
            )),
            (Err(retention), Err(stop)) => Err(format!(
                "{retention}; {stop}; native state remains in the dock; guest shutdown is unverified"
            )),
        }
    }

    fn archive_native(
        &self,
        m: &Manifest,
        held: &Path,
        (dir, err): (&Path, &File),
        result: &ExecResult,
    ) -> Result<(), String> {
        use std::os::unix::fs::{DirBuilderExt as _, MetadataExt as _};
        if !result.native_stopped {
            return Err("native checkpoint requires stopped guest writers".to_owned());
        }
        if result.exit_code != Some(0) {
            return Err("native checkpoint retained after an interrupted harness exit".to_owned());
        }
        let id = result
            .native_session
            .as_deref()
            .ok_or("native session identity was not verified")?;
        if m.session
            .as_ref()
            .and_then(|s| s.native_session.as_deref())
            .is_some_and(|prior| prior != id)
        {
            return Err("native state changed identity during the turn".to_owned());
        }
        let state_dir = dir.join(NATIVE_DIR);
        let owner = self.runtime.metadata().map_err(|e| e.to_string())?;
        fs::DirBuilder::new()
            .mode(0o700)
            .create(&state_dir)
            .map_err(|e| e.to_string())?;
        std::os::unix::fs::lchown(&state_dir, Some(owner.uid()), Some(owner.gid()))
            .map_err(|e| e.to_string())?;
        let body = state_dir.join(NATIVE_BODY);
        Native {
            tool: self.codex_state.clone(),
            home: held.to_path_buf(),
        }
        .call("export", Some(id), (None, &body, err))?;
        read_bytes(&body, TRANSCRIPT_BYTES).map_err(|e| e.to_string())?;
        std::os::unix::fs::lchown(&body, Some(owner.uid()), Some(owner.gid()))
            .map_err(|e| e.to_string())?;
        for parent in state_dir.ancestors().take(4) {
            File::open(parent)
                .and_then(|f| f.sync_all())
                .map_err(|e| e.to_string())?;
        }
        fs::remove_dir_all(held).map_err(|e| e.to_string())?;
        let tag = held.parent().ok_or("native hold has no tag directory")?;
        fs::remove_dir(tag).map_err(|e| e.to_string())?;
        let parent = tag.parent().ok_or("native hold has no slot directory")?;
        File::open(parent)
            .and_then(|f| f.sync_all())
            .map_err(|e| e.to_string())?;
        Ok(())
    }

    /// [`Dock::open`], then where the last park left the session's work, which the turn's clone goes back to; whether
    /// the dock was made, and that.
    fn ready(
        &self,
        (m, slot_home, guest): (&Manifest, &Path, &Guest),
        tools: (&str, &str),
        dir: (&Path, &File),
        note: &dyn Fn(&str, &dyn std::fmt::Display),
    ) -> (bool, Option<Resume>) {
        if let Err(e) = self.open(m, slot_home) {
            note("no dock", &e);
            return (false, None);
        }
        let resume = guest
            .resume(m, tools, dir)
            .inspect_err(|e| note("not listed", e))
            .ok();
        (true, resume)
    }

    /// How far the turn got into `result` ([`Reach`]), then once its tree was made: its transcript to the runner, then
    /// its work to the remote ([`ExecResult::transcript`], [`ExecResult::parked_at`]), or why not
    /// ([`ExecResult::unkept`]). The push is made whatever became of the transcript, so the work is not left behind.
    fn park(
        &self,
        (m, ws, guest, prepared): (&Manifest, &Workspace, &Guest, bool),
        tools: (&str, &str),
        (dir, err): (&Path, &File),
        result: &mut ExecResult,
    ) {
        let reach = Reach::of(prepared, result.stage);
        result.reach = Some(reach);
        if !reach.parks() {
            return;
        }
        let note = |what: &str, e: &dyn std::fmt::Display| {
            let _ = io::Write::write_all(
                &mut &*err,
                format!("exec-pool-exec: {what}: {e}\n").as_bytes(),
            );
        };
        let mut unkept = Vec::new();
        if m.task.command.agent == Agent::Codex {
            unkept.extend(result.unkept.take());
            match self.push((m, ws, guest), tools, (dir, err)) {
                Ok(at) => result.parked_at = Some(at),
                Err(e) => unkept.push(e),
            }
            match self.hold_native(m, || guest.stop_for_native_state(), result) {
                Ok(held) => {
                    if let Err(e) = self.archive_native(m, &held, (dir, err), result) {
                        let reason = format!("{e}; native recovery hold: {}", held.display());
                        note("native checkpoint", &reason);
                        unkept.push(reason);
                    }
                    if let Err(e) = systemctl("start", &format!("container@{}.service", guest.slot))
                    {
                        note("native guest restart", &e);
                        unkept.push(e);
                    }
                }
                Err(e) => {
                    note("native state", &e);
                    unkept.push(e);
                }
            }
            result.unkept = (!unkept.is_empty()).then(|| unkept.join("; "));
            return;
        }
        match self.take_transcript(m, guest, (dir, err)) {
            Ok(t) => result.transcript = t,
            Err(e) => {
                note("transcript", &e);
                unkept.push(e);
            }
        }
        match self.push((m, ws, guest), tools, (dir, err)) {
            Ok(at) => result.parked_at = Some(at),
            Err(e) => unkept.push(e),
        }
        result.unkept = (!unkept.is_empty()).then(|| unkept.join("; "));
    }

    /// The turn's transcript, copied out by the guest as its user (so a link the agent left reaches nothing it could
    /// not read itself) into the runner's runtime directory as [`TRANSCRIPT_OUT`], the runner's, 0600; its project,
    /// `None` when the agent wrote none.
    fn take_transcript(
        &self,
        m: &Manifest,
        guest: &Guest,
        (dir, err): (&Path, &File),
    ) -> Result<Option<String>, String> {
        use std::os::unix::fs::{MetadataExt as _, OpenOptionsExt as _};
        let session = m
            .session
            .as_ref()
            .ok_or("a one-shot manifest has no transcript")?;
        let Some(path) = guest.transcript(&self.find, session, (dir, err))? else {
            return Ok(None);
        };
        let project = path
            .strip_prefix(&format!("{SESSION_HOME}/.claude/projects/"))
            .and_then(|p| p.strip_suffix(&format!("/{}.jsonl", session.uuid)))
            .filter(|p| Transcript::valid_project(p))
            .ok_or_else(|| format!("a transcript at {path:?}"))?
            .to_owned();
        let io = |e: io::Error| format!("{TRANSCRIPT_OUT}: {e}");
        let tmp = self.runtime.join(format!("{TRANSCRIPT_OUT}.tmp"));
        let _ = fs::remove_file(&tmp);
        let out = fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(&tmp)
            .map_err(io)?;
        let keep = u64::try_from(TRANSCRIPT_BYTES).map_or(u64::MAX, |n| n.saturating_add(1));
        let argv = [self.cat.clone(), "--".to_owned(), path];
        let end = guest
            .step_watched(
                ("exec-pool-transcript-out", false),
                &argv,
                (PREPARE_TIMEOUT, (&out, keep), err),
                None,
                &mut never,
            )
            .map_err(io)?;
        let size = out.metadata().map_err(io)?.len();
        let owner = self.runtime.metadata().map_err(io)?;
        let taken = match end.exit_code {
            Some(0) if size < keep => {
                std::os::unix::fs::lchown(&tmp, Some(owner.uid()), Some(owner.gid()))
                    .and_then(|()| fs::rename(&tmp, self.runtime.join(TRANSCRIPT_OUT)))
                    .map_err(io)
            }
            Some(0) => Err(format!(
                "the transcript is over the queue's {TRANSCRIPT_BYTES} bytes"
            )),
            other => Err(format!("exec-pool-transcript-out ended with {other:?}")),
        };
        if taken.is_err() {
            let _ = fs::remove_file(&tmp);
        }
        taken.map(|()| Some(project))
    }

    /// The turn's work to its remote ([`Dock::push_once`]), tried again with a growing pause by [`push_within`]; a drain
    /// never stops it. Every failure is noted and counted in the slot's textfile, `exec_pool_park_push_failures_total`.
    fn push(
        &self,
        task: (&Manifest, &Workspace, &Guest),
        tools: (&str, &str),
        dir: (&Path, &File),
    ) -> Result<ParkedAt, String> {
        Self::push_retrying(
            self.counts.as_deref(),
            self.slot,
            PARK_PUSH_WAIT,
            task,
            tools,
            dir,
        )
    }

    fn push_retrying(
        counts: Option<&Path>,
        slot: &str,
        bound: Duration,
        (m, ws, guest): (&Manifest, &Workspace, &Guest),
        tools: (&str, &str),
        (dir, err): (&Path, &File),
    ) -> Result<ParkedAt, String> {
        let t = Instant::now();
        let mut pause = PARK_PUSH_PAUSE;
        let mut cancelled = 0_u32;
        loop {
            let e = match Self::push_once((m, ws, guest), tools, (dir, err)) {
                Ok(at) => return Ok(at),
                Err(e) => e,
            };
            let _ = io::Write::write_all(
                &mut &*err,
                format!("exec-pool-exec: park push: {e}\n").as_bytes(),
            );
            if let Some(d) = counts {
                let file = d.join(format!("exec-pool-park-{slot}.prom"));
                if let Err(e) =
                    textfile::bump(&file, PARK_PUSH_FAILURES, &format!("slot=\"{slot}\""), 1)
                {
                    eprintln!("exec-pool-exec: {}: {e}", file.display());
                }
            }
            if guest.cancel_asked() {
                cancelled = cancelled.saturating_add(1);
            }
            if !push_within(cancelled, t.elapsed().saturating_add(pause), bound) {
                return Err(format!("the park's push: {e}"));
            }
            thread::sleep(pause);
            pause = pause.saturating_mul(2).min(PARK_PUSH_PAUSE_MAX);
        }
    }

    /// One try at the park's [`Plan`]: the snapshot commit pushed to [`snapshot::wip_ref`], or that ref removed, or
    /// nothing; where the remote then holds the turn's work.
    fn push_once(
        (m, ws, guest): (&Manifest, &Workspace, &Guest),
        (git, env): (&str, &str),
        dir: (&Path, &File),
    ) -> Result<ParkedAt, String> {
        let checkout = match &m.session {
            Some(_) => SESSION_WORK.to_owned(),
            None => ws.checkout(),
        };
        let g = Git {
            env,
            git,
            checkout: &checkout,
        };
        let branch = agent::branch(&m.task).map_err(|e| e.to_string())?;
        let wip = snapshot::wip_ref(&m.task).map_err(|e| e.to_string())?;
        let run = |unit: &str, argv: Vec<String>| guest.output(unit, &argv, dir);
        let heads = run("exec-pool-head", g.head())?;
        let (head, head_tree) = heads
            .split_once('\n')
            .ok_or_else(|| format!("rev-parse printed {heads:?}"))?;
        let listing = run(
            "exec-pool-listed",
            g.list(&m.task.source.repo, &branch, &wip),
        )?;
        let [read, add, write] = g.tree(&format!("{}/snapshot.index", ws.tmp()));
        run("exec-pool-index", read)?;
        run("exec-pool-add", add)?;
        let tree = run("exec-pool-write-tree", write)?;
        let on = listed(&listing, &format!("refs/heads/{branch}"));
        // what the remote shows after the push, listed as before: a push the checkout's config sent elsewhere fails
        let check = |want: Option<&str>| {
            let after = run(
                "exec-pool-landed",
                g.list(&m.task.source.repo, &branch, &wip),
            )?;
            if landed(&after, &wip, want) {
                Ok(())
            } else {
                Err(format!(
                    "the remote shows {wip} at {:?}, not {want:?}",
                    listed(&after, &wip)
                ))
            }
        };
        let at_branch = ParkedAt {
            name: format!("refs/heads/{branch}"),
            commit: on.clone(),
        };
        match plan(
            (on.as_deref(), listed(&listing, &wip).as_deref()),
            (head, head_tree),
            &tree,
        ) {
            Plan::Clean => Ok(at_branch),
            Plan::Clear => {
                run("exec-pool-push", g.push(&m.task.source.repo, None, &wip))?;
                check(None).map(|()| at_branch)
            }
            Plan::Snapshot => {
                let message = format!(
                    "pool: what task {} left uncommitted at its park (lease epoch {})\n\nA system checkpoint for \
                     the session's next turn, never merged.",
                    m.task.id, m.lease_epoch
                );
                let commit = run("exec-pool-snapshot", g.commit(&tree, &message))?;
                run(
                    "exec-pool-push",
                    g.push(&m.task.source.repo, Some(&commit), &wip),
                )?;
                check(Some(&commit))?;
                Ok(ParkedAt {
                    name: wip,
                    commit: Some(commit),
                })
            }
        }
    }

    /// The turn after its preparing: its agent step, in the slot's Herdr pane ([`PaneTurn`]) or with no Herdr in
    /// Claude's print mode, and the verdict from its transcript. A turn with no agent step stays in preparing, so it
    /// goes back to the queue; one whose pane or prompt never reached the agent parks with its input unread
    /// ([`parks_undelivered`]).
    fn turn(
        &self,
        (m, ws, guest): (&Manifest, &Workspace, &Guest),
        env: &str,
        (bounds, dir, out, err): ((Duration, Instant), &Path, &File, &File),
        result: &mut ExecResult,
    ) {
        let note = note_to(err);
        if m.session.is_none() {
            result.failed_step = Some("turn".to_owned());
            note("no turn", &"a one-shot manifest has no turn");
            return;
        }
        if let Err(e) = self.restore_native(m, guest, (dir, err)) {
            note("native restore", &e);
            result.failed_step = Some("restore".to_owned());
            result.unkept = Some(e);
            return;
        }
        self.agent_turn((m, ws, guest), env, (bounds, dir, out, err), result, &note);
    }

    /// The turn's agent step and its pane; `m`'s input is all the turn has to deliver.
    fn agent_turn(
        &self,
        (m, ws, guest): (&Manifest, &Workspace, &Guest),
        env: &str,
        (bounds, dir, out, err): ((Duration, Instant), &Path, &File, &File),
        result: &mut ExecResult,
        note: &dyn Fn(&str, &dyn std::fmt::Display),
    ) {
        let Some(session) = &m.session else {
            return;
        };
        let Some(herdr) = &self.herdr else {
            match guest.turn(m, ws, (None, env, &self.find), (dir, err)) {
                Ok((run, _)) => {
                    guest.steps(vec![run], bounds, (out, err), result, &mut never);
                }
                Err(e) => {
                    result.failed_step = Some("turn".to_owned());
                    note("no turn", &e);
                }
            }
            return;
        };
        if let Err(e) = herdr.running() {
            result.failed_step = Some("herdr".to_owned());
            note("herdr", &e);
            return;
        }
        let home = self.on_host.cur().join("home");
        let input = agent::turn_input(&m.task, &session.input, agent::Turn::Start);
        let run = guest.turn(m, ws, (Some(&self.dtach), env, &self.find), (dir, err));
        let prepared = run.and_then(|(run, turn)| {
            let input = match turn {
                agent::Turn::Start => input.map_err(|e| e.to_string())?,
                agent::Turn::Resume => session.input.clone(),
            };
            if m.task.command.agent == Agent::Claude {
                prepare_home(&home)?;
            }
            Ok((run, input))
        });
        let (run, input) = match prepared {
            Ok(p) => p,
            Err(e) => {
                result.failed_step = Some("turn".to_owned());
                note("no turn", &e);
                return;
            }
        };
        let hint = guest.cancel.0.with_file_name(TURN_HINT);
        let step = (guest.slot.as_str(), run.unit);
        let mut pane = PaneTurn::new(
            herdr,
            (m, hint),
            (&home, step, dir, err),
            &session.uuid,
            &input,
        );
        guest.steps(vec![run], bounds, (out, err), result, &mut || {
            pane.poll(note)
        });
        for w in &pane.opened {
            herdr.close(w);
        }
        herdr.close_slots();
        if pane.idle && result.drained && !result.timed_out {
            // drained in its pause, the agent had ended its turn: nothing of it to continue
            result.drained = false;
            pane.ended = true;
        }
        result.upto = Some(pane.upto);
        let stopped = result.timed_out || result.cancelled || result.drained;
        // the agent was waiting for input and was closed: the turn ended, whatever its close's exit
        result.exit_code = closed_turn_exit(pane.ended, stopped, result.exit_code);
        pane.record_result(result, stopped, out, note);
    }

    /// The wake the turn's agent asked for with `pool-wait`, read from the dock's HOME once its steps are gone and
    /// removed from it; a file that is not a regular one or does not parse is dropped and noted, never failing the
    /// park.
    fn take_wake(&self, note: &dyn Fn(&str, &dyn std::fmt::Display)) -> Option<Wake> {
        let path = self.on_host.cur().join("home").join(wake::FILE);
        let read = match read_regular(&path) {
            Err(e) if e.kind() == io::ErrorKind::NotFound => return None,
            read => read,
        };
        if let Err(e) = fs::remove_file(&path) {
            note("pool-wait", &e);
        }
        read.map_err(|e| e.to_string())
            .and_then(|s| Wake::parse(s.trim_end()).map_err(|e| e.to_string()))
            .inspect_err(|e| note("pool-wait dropped", e))
            .ok()
    }

    /// Once the turn's steps are gone from the guest: its wake into `result`, then the dock removed and its mark
    /// cleared when nothing in it is missing from the remote (its park pushed, or its tree was never all made).
    /// Otherwise, a step still in the guest included, the dock is kept and marked, so the runner quarantines the slot
    /// rather than reuse it.
    fn close(
        &self,
        m: &Manifest,
        guest: &Guest,
        note: &dyn Fn(&str, &dyn std::fmt::Display),
        result: &mut ExecResult,
    ) {
        let ran = result.stage == Stage::Run;
        let held = if guest.steps_gone() {
            if ran {
                result.wake = self.take_wake(note);
            }
            result
                .unkept
                .clone()
                .map_or_else(|| self.on_host.clear().map_err(|e| e.to_string()), Err)
        } else {
            Err("a step of the turn is still in the guest".to_owned())
        };
        match held {
            Ok(()) => {
                let _ = fs::remove_file(&self.busy);
            }
            Err(why) => {
                note("dock kept", &why);
                let _ = fs::write(&self.busy, format!("{}\n", self.held(m, &why)));
            }
        }
    }
}

/// What a stream's capture holds, empty if it cannot be read.
fn read_capture(path: &Path) -> Vec<u8> {
    let mut buf = Vec::new();
    let _ = File::open(path).and_then(|f| f.take(CAPTURE_BYTES).read_to_end(&mut buf));
    buf
}

/// Admits an attempt to the slot home at `home` if it is not the one recorded in `seen`, and records it there.
fn admit_home(home: &Path, seen: &Path) -> Result<(), String> {
    let now = HomeId::of(home).map_err(|e| format!("{}: {e}", home.display()))?;
    let last = match read_regular(seen) {
        Ok(s) => Some(serde_json::from_str::<HomeId>(&s).map_err(|e| format!("{LAST_HOME}: {e}"))?),
        Err(e) if e.kind() == io::ErrorKind::NotFound => None,
        Err(e) => return Err(format!("{LAST_HOME}: {e}")),
    };
    admit(last, now).map_err(|e| e.to_string())?;
    let tmp = seen.with_extension("tmp");
    serde_json::to_string(&now)
        .map_err(io::Error::other)
        .and_then(|json| fs::write(&tmp, json))
        .and_then(|()| fs::rename(&tmp, seen))
        .map_err(|e| format!("{LAST_HOME}: {e}"))
}

/// What the helper starts a run with: its manifest, bound, run directory and output files, and the slot's guest.
struct Begun {
    manifest: Manifest,
    timeout: Duration,
    slot_dir: PathBuf,
    dir: PathBuf,
    out: File,
    err: File,
    guest: Guest,
}

/// Reads the slot's manifest and makes the run's directory, which must not exist yet.
fn begin(slot: &str) -> Result<Begun, String> {
    let runtime = PathBuf::from(var("EXEC_POOL_RUNTIME")?);
    let path = runtime.join(MANIFEST);
    let manifest = read_regular(&path)
        .map_err(|e| format!("{}: {e}", path.display()))
        .and_then(|s| Manifest::parse(&s).map_err(|e| format!("manifest: {e}")))?;
    if manifest.slot != slot {
        return Err(format!("the manifest is for {}, not {slot}", manifest.slot));
    }
    let timeout = Duration::from_secs(
        var("EXEC_POOL_TIMEOUT_SECS")?
            .parse()
            .map_err(|_| "EXEC_POOL_TIMEOUT_SECS must be a number".to_owned())?,
    );
    let slot_dir = PathBuf::from(var("EXEC_POOL_EXEC_DIR")?).join(slot);
    let dir = slot_dir.join(manifest.run_dir());
    // create_dir, not _all: a directory already there is this attempt run once already (a restarted helper), not
    // to be run again
    dir.parent()
        .map_or(Ok(()), fs::create_dir_all)
        .and_then(|()| fs::create_dir(&dir))
        .map_err(|e| format!("{}: {e}", dir.display()))?;
    let open = |name: &str| File::create(dir.join(name)).map_err(|e| format!("{name}: {e}"));
    let (out, err) = (open("stdout")?, open("stderr")?);
    let env: BTreeMap<String, String> = serde_json::from_str(&var("EXEC_POOL_AGENT_ENV")?)
        .map_err(|e| format!("EXEC_POOL_AGENT_ENV: {e}"))?;
    let guest = Guest {
        slot: slot.to_owned(),
        user: var("EXEC_POOL_GUEST_USER")?,
        cancel: (
            runtime.join(CANCEL),
            manifest.cancel_token(),
            manifest.drain_token(),
        ),
        env: env.iter().map(|(k, v)| format!("{k}={v}")).collect(),
        log: turn_log::Writer::create(&dir, LOG_BYTES)
            .inspect_err(|e| eprintln!("exec-pool-exec: turn log: {e}"))
            .ok()
            .map(Arc::new),
        pulse: Arc::new(AtomicU64::new(0)),
        bins: ("systemd-run".to_owned(), "systemctl".to_owned()),
    };
    Ok(Begun {
        manifest,
        timeout,
        slot_dir,
        dir,
        out,
        err,
        guest,
    })
}

/// What a helper notes in the run's stderr file, as `exec-pool-exec: <what>: <e>`.
fn note_to(err: &File) -> impl Fn(&str, &dyn std::fmt::Display) + '_ {
    move |what, e| {
        let _ = io::Write::write_all(
            &mut &*err,
            format!("exec-pool-exec: {what}: {e}\n").as_bytes(),
        );
    }
}

/// How long a failed push waits before its next try.
const HAND_OFF_PAUSE: Duration = Duration::from_secs(2);

fn guarded(
    (manifest, ws, guest, check): (&Manifest, &Workspace, &Guest, &exec_pool::Check),
    (git, env): (&str, &str),
    (stdout, whole): (&str, bool),
    (dir, err): (&Path, &File),
) -> Option<String> {
    let verdict = agent::offload(check, stdout)
        .filter(|v| whole && v.status == agent::OffloadStatus::Passed)?;
    let guard = match std::env::var(guard::GUARD_ENV) {
        Ok(raw) => guard::Guard::parse(&raw),
        Err(e) => Err(format!("{}: {e}", guard::GUARD_ENV)),
    };
    let listed = guard.and_then(|g| {
        let argv = manifest
            .patch_files(ws, (git, env), &verdict)
            .map_err(|e| e.to_string())?;
        let out = guest.output_raw(guard::NUMSTAT_UNIT, &argv, (dir, err))?;
        Ok((g, guard::files(&out)))
    });
    match listed {
        Ok((g, files)) => guard::refusal(&files, &g, &manifest.task.command.allowed_files),
        Err(e) => Some(format!("the patch's files could not be checked: {e}")),
    }
}

fn hand_off(
    (manifest, ws, guest, check): (&Manifest, &Workspace, &Guest, &exec_pool::Check),
    (git, env): (&str, &str),
    ((timeout, t), dir, out, err): ((Duration, Instant), &Path, &File, &File),
    result: &mut ExecResult,
) {
    let stdout = dir.join("stdout");
    let whole = fs::metadata(&stdout).is_ok_and(|m| m.len() < CAPTURE_BYTES);
    if let Some(why) = guarded(
        (manifest, ws, guest, check),
        (git, env),
        (&String::from_utf8_lossy(&read_capture(&stdout)), whole),
        (dir, err),
    ) {
        note_to(err)("hand off", &why);
        result.exit_code = Some(1);
        result.hand_off_failed = Some(agent::HandOffFailure::Guarded(why));
        return;
    }
    match manifest.hand_off_after(
        ws,
        (git, env),
        (
            check,
            &String::from_utf8_lossy(&read_capture(&stdout)),
            whole,
        ),
    ) {
        Ok(steps) => {
            let (prepare_ms, run_ms, started) = (result.prepare_ms, result.run_ms, Instant::now());
            let failed = exec_pool::runner::run_hand_off(&steps, |step| {
                if guest.steps(
                    vec![step.clone()],
                    (timeout, t),
                    (out, err),
                    result,
                    &mut never,
                ) {
                    Ran::Passed
                } else if result.cancelled || result.drained {
                    Ran::Stopped
                } else {
                    if step.unit == exec_pool::runner::PUSH_UNIT {
                        thread::sleep(HAND_OFF_PAUSE);
                    }
                    Ran::Failed
                }
            });
            if let Some(unit) = failed {
                result.hand_off_failed = Some(agent::HandOffFailure::Step(unit.to_owned()));
            }
            result.prepare_ms = prepare_ms;
            result.run_ms = run_ms.saturating_add(ms(started));
        }
        Err(e) => {
            note_to(err)("hand off", &e);
            result.exit_code = Some(1);
            result.hand_off_failed = Some(agent::HandOffFailure::Refused(e));
        }
    }
}

#[expect(
    clippy::too_many_lines,
    reason = "the helper's run in its order, each stage one call: split, each part would need the others' state"
)]
fn exec(slot: &str) -> Result<(), String> {
    let Begun {
        manifest,
        timeout,
        slot_dir,
        dir,
        out,
        err,
        guest,
    } = begin(slot)?;
    let mut result = ExecResult::begun(&manifest);
    let t = Instant::now();
    let memory = MemoryWatch::start(slot);
    let guest_home = var("EXEC_POOL_GUEST_HOME")?;
    let ws = manifest
        .workspace(&guest_home)
        .map_err(|e| format!("manifest: {e}"))?;
    let [git, env, mkdir, name, email] = vars([
        "EXEC_POOL_GIT",
        "EXEC_POOL_ENV",
        "EXEC_POOL_MKDIR",
        "EXEC_POOL_GIT_NAME",
        "EXEC_POOL_GIT_EMAIL",
    ])?;
    let note = note_to(&err);
    let slot_home = PathBuf::from(var("EXEC_POOL_SLOT_HOME")?);
    // a home an earlier attempt ran in is refused before anything runs in it: the attempt goes back to the queue
    let admitted = admit_home(&slot_home, &slot_dir.join(LAST_HOME))
        .inspect_err(|e| note("not admitted", e))
        .is_ok();
    // a session turn runs in the slot's dock, made afresh for it; all it reads is read before, and nothing between
    // its making and its close returns early
    let dock = match &manifest.session {
        Some(_) => Some(Dock::from_env(slot, &slot_dir)?),
        None => None,
    };
    let (opened, resume) = match (&dock, admitted) {
        (Some(d), true) => d.ready(
            (&manifest, &slot_home, &guest),
            (&git, &env),
            (&dir, &err),
            &note,
        ),
        _ => (false, None),
    };
    let tools = (git.as_str(), env.as_str(), mkdir.as_str());
    let steps = match (&dock, &resume) {
        (None, _) => manifest.steps(&ws, tools, (&name, &email)),
        (Some(d), Some(r)) => manifest.session_steps(
            &ws,
            tools,
            (&name, &email),
            (r, relink(&d.cp, &guest_home), &d.install),
        ),
        (Some(_), None) => Ok(Vec::new()),
    }
    .inspect_err(|e| note("manifest", e))
    .ok()
    .filter(|s| !s.is_empty());
    let steps = steps.map(|mut s| {
        if dock.is_none()
            && admitted
            && manifest.task.command.agent != Agent::None
            && let Ok(resume) = guest.resume(&manifest, (&git, &env), (&dir, &err))
            && resume != Resume::Rev
            && let (Ok(branch), Ok(wip)) = (
                agent::branch(&manifest.task),
                snapshot::wip_ref(&manifest.task),
            )
        {
            let checkout = ws.checkout();
            let g = Git {
                env: &env,
                git: &git,
                checkout: &checkout,
            };
            let again = resume.steps(&g, (&branch, &manifest.task.source.rev, &wip));
            s = resume_before_run(s, again);
        }
        s
    });
    let refused = manifest.task.refuse_plain_pi().err();
    if let Some(e) = &refused {
        note("refused", e);
    }
    let runs = admitted && refused.is_none() && (manifest.session.is_none() || resume.is_some());
    // an agent task's branch as it was, so an earlier run's push is not taken for this one's
    let agentic = manifest.task.command.agent != Agent::None;
    let before = if runs && agentic {
        guest.remote_head(&manifest, (&git, &env), (&dir, "pushed-before"), &err)
    } else {
        Listed::Unknown
    };
    if let (true, Some(steps)) = (runs, steps) {
        let find = std::env::var("EXEC_POOL_FIND").ok();
        let home = ws.home();
        let probe = || {
            find.as_ref()
                .is_some_and(|f| guest.wrote(f, &home, PROGRESS_PROBE_LIMIT, (&dir, &err)))
        };
        let ceiling = Instant::now().checked_add(timeout.saturating_mul(PROGRESS_CEILING));
        let mut writing = writes(
            guest.pulse.clone(),
            ceiling,
            (Duration::from_secs(PROGRESS_PROBE_SECS), probe),
        );
        let mut silent = never;
        let watch: &mut dyn FnMut() -> Watch = if agentic { &mut writing } else { &mut silent };
        let prepared = guest.steps(steps, (timeout, t), (&out, &err), &mut result, watch);
        if dock.is_none() && result.stage == Stage::Run {
            result.run_stderr_tail = Some(tail(&read_capture(&dir.join("stderr"))));
        }
        if let (None, true, Some(check)) = (&dock, prepared, &manifest.task.command.check) {
            hand_off(
                (&manifest, &ws, &guest, check),
                (&git, &env),
                ((timeout, t), &dir, &out, &err),
                &mut result,
            );
        }
        if let (Some(d), true) = (&dock, prepared) {
            d.turn(
                (&manifest, &ws, &guest),
                &env,
                ((timeout, t), &dir, &out, &err),
                &mut result,
            );
            if result.stage == Stage::Run {
                result.run_stderr_tail = Some(tail(&read_capture(&dir.join("stderr"))));
            }
        }
        // whatever the run's end: a push may have landed before it failed
        if result.stage == Stage::Run && agentic {
            guest.hand_back(
                (&manifest, &ws),
                (&git, &env),
                &before,
                (&dir, &err),
                &mut result,
            );
        }
        if dock.is_none() && agentic && keeps(&result) {
            guest.keep((&manifest, &ws), (&git, &env), (&dir, &err), &mut result);
        }
        if let Some(d) = &dock {
            d.park(
                (&manifest, &ws, &guest, prepared),
                (&git, &env),
                (&dir, &err),
                &mut result,
            );
        }
    }
    if let (Some(d), true) = (&dock, opened) {
        d.close(&manifest, &guest, &note, &mut result);
    }
    if let Some(e) = &refused {
        result
            .failed_step
            .get_or_insert_with(|| format!("refused: {e}"));
    }
    if result.stage == Stage::Prepare {
        result.prepare_ms = ms(t);
        let ready = (admitted, dock.is_some(), opened, resume.is_some());
        failed_preparing(slot, &mut result, ready);
    }
    MemoryWatch::finish(memory, &mut result, &note);
    write_result(slot, &dir, result)
}

/// The slot's OOM kills as a run began: its cgroup on the host (`EXEC_POOL_SLOT_CGROUP`), its `memory.events`
/// `oom_kill` count then, and when; and the thread that counts each kill as its count rises.
struct MemoryWatch {
    cgroup: String,
    kills: u64,
    since: SystemTime,
    stop: mpsc::Sender<()>,
    counter: thread::JoinHandle<u64>,
}

/// How often a run's slot's `memory.events` is read, so a kill is counted within this of it, not at the run's end.
const MEMORY_POLL: Duration = Duration::from_secs(15);

impl MemoryWatch {
    /// `None` without the variable or a count to read: the run's kills go uncounted.
    fn start(slot: &str) -> Option<Self> {
        let cgroup = std::env::var("EXEC_POOL_SLOT_CGROUP").ok()?;
        let events = PathBuf::from(format!("/sys/fs/cgroup{cgroup}/memory.events"));
        let textfile = std::env::var_os("EXEC_POOL_TEXTFILE")
            .map(|d| PathBuf::from(d).join(format!("exec-pool-memory-{slot}.prom")));
        Self::watch(cgroup, events, textfile, slot, MEMORY_POLL)
    }

    /// Counts in `textfile`, `exec_pool_memory_kills_total{slot}`, each rise of `events`' count, read every `every`
    /// until [`Self::end`]. The counter is written at 0 first, so the slot's first kill after a boot is an increase; a
    /// guest restarted since (a lower count) counts none until it passes the highest count read.
    fn watch(
        cgroup: String,
        events: PathBuf,
        textfile: Option<PathBuf>,
        slot: &str,
        every: Duration,
    ) -> Option<Self> {
        let kills = Self::kills(&events)?;
        let labels = format!("slot=\"{slot}\"");
        let count = move |n: u64| {
            if let Some(file) = &textfile
                && let Err(e) = textfile::bump(file, MEMORY_KILLS, &labels, n)
            {
                eprintln!("exec-pool-exec: {}: {e}", file.display());
            }
        };
        count(0);
        let (stop, stopped) = mpsc::channel::<()>();
        let counter = thread::spawn(move || {
            let mut counted = kills;
            loop {
                let ended = !matches!(
                    stopped.recv_timeout(every),
                    Err(mpsc::RecvTimeoutError::Timeout)
                );
                if let Some(now) = Self::kills(&events).filter(|&n| n > counted) {
                    count(now.saturating_sub(counted));
                    counted = now;
                }
                if ended {
                    return counted;
                }
            }
        });
        Some(Self {
            cgroup,
            kills,
            since: SystemTime::now(),
            stop,
            counter,
        })
    }

    fn kills(events: &Path) -> Option<u64> {
        fs::read_to_string(events)
            .ok()?
            .lines()
            .find_map(|l| l.strip_prefix("oom_kill "))
            .and_then(|n| n.trim().parse().ok())
    }

    /// Stops the counting thread after its last read, and gives the kills it counted in the run.
    fn end(self) -> (String, SystemTime, u64) {
        drop(self.stop);
        let now = self.counter.join().unwrap_or(self.kills);
        (self.cgroup, self.since, now.saturating_sub(self.kills))
    }

    /// Records in `result` the kills counted in the run and the names the kernel's log gives them.
    fn finish(
        watch: Option<Self>,
        result: &mut ExecResult,
        note: &dyn Fn(&str, &dyn std::fmt::Display),
    ) {
        let Some((cgroup, since, n)) = watch.map(Self::end) else {
            return;
        };
        if n == 0 {
            return;
        }
        result.oom_kills = Some(n);
        let since = since
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_secs();
        let kmsg = Command::new("journalctl")
            .args([
                "-k",
                "-q",
                "-o",
                "cat",
                "--no-pager",
                &format!("--since=@{since}"),
            ])
            .stdin(Stdio::null())
            .stderr(Stdio::null())
            .output();
        match kmsg {
            Ok(o) => {
                result.oom_victims = oom_victims(&String::from_utf8_lossy(&o.stdout), &cgroup);
            }
            Err(e) => note("kernel log", &e),
        }
        note(
            "memory kill",
            &format!(
                "the OOM killer killed {n} process(es) of the slot: {:?}",
                result.oom_victims
            ),
        );
    }
}

/// Names the step a run that never reached its agent failed at when no prepare step did, from `ready` (the home
/// admitted, a session, its dock made, its remote listed): refused the home, no dock made, the remote not listed, or no
/// steps; and counts it in the slot's textfile, `exec_pool_prepare_failures_total{step}`, if this host has one: the
/// step is a bounded name, never the task's. A run stopped by a cancel or a drain did not fail.
fn failed_preparing(slot: &str, result: &mut ExecResult, ready: (bool, bool, bool, bool)) {
    if result.cancelled || result.drained {
        return;
    }
    let unready = match ready {
        (false, ..) => "admit",
        (true, true, false, _) => "dock",
        (true, true, true, false) => "list",
        _ => "manifest",
    };
    let step = result.failed_step.get_or_insert_with(|| unready.to_owned());
    if let Some(dir) = std::env::var_os("EXEC_POOL_TEXTFILE") {
        let file = PathBuf::from(dir).join(format!("exec-pool-prepare-{slot}.prom"));
        let counted = textfile::bump(&file, PREPARE_FAILURES, &format!("step=\"{step}\""), 1);
        if let Err(e) = counted {
            eprintln!("exec-pool-exec: {}: {e}", file.display());
        }
    }
}

/// Completes `result` with whether the slot's guest is still up and the ends of the run's output, and writes it for
/// the runner.
fn write_result(slot: &str, dir: &Path, mut result: ExecResult) -> Result<(), String> {
    result.container_active = Command::new("systemctl")
        .args(["is-active", "--quiet", &format!("container@{slot}.service")])
        .status()
        .is_ok_and(|s| s.success());
    result.stdout_tail = tail(&read_capture(&dir.join("stdout")));
    result.stderr_tail = tail(&read_capture(&dir.join("stderr")));
    let json = serde_json::to_string(&result).map_err(|e| e.to_string())?;
    let tmp = dir.join(format!("{RESULT}.tmp"));
    fs::write(&tmp, json)
        .and_then(|()| fs::rename(&tmp, dir.join(RESULT)))
        .map_err(|e| format!("{RESULT}: {e}"))
}

/// A slot's running helper as a deploy's drain sees it: its attempt's task and how long since its manifest was
/// written; `None` for a manifest it could not read, waited on as a session turn's.
struct Running {
    slot: String,
    task: Option<RunningTask>,
    secs: Option<u64>,
}

struct RunningTask {
    id: String,
    session: bool,
}

impl std::fmt::Display for Running {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match &self.task {
            Some(RunningTask { id, session }) => {
                let kind = if *session { "session turn" } else { "one-shot" };
                write!(f, "{} task {id} ({kind}", self.slot)?;
            }
            None => write!(f, "{} task unknown (no readable manifest", self.slot)?,
        }
        match self.secs {
            Some(s) => write!(f, ", running {s}s)"),
            None => write!(f, ")"),
        }
    }
}

/// Every slot whose `exec-pool-exec@` unit is active, activating or deactivating, read from its manifest under `dir`.
fn running_helpers(dir: &Path) -> Result<Vec<Running>, String> {
    let out = Command::new("systemctl")
        .args([
            "list-units",
            "--no-legend",
            "--plain",
            "--state=active,activating,deactivating",
            "exec-pool-exec@*",
        ])
        .stdin(Stdio::null())
        .output()
        .map_err(|e| format!("systemctl: {e}"))?;
    if !out.status.success() {
        return Err(format!("systemctl list-units: {}", out.status));
    }
    let now = SystemTime::now();
    Ok(String::from_utf8_lossy(&out.stdout)
        .lines()
        .filter_map(|l| l.split_whitespace().next())
        .filter_map(|u| u.strip_prefix("exec-pool-exec@")?.strip_suffix(".service"))
        .map(|slot| {
            // a unit name holds no `/`, but an odd one is not read as a path either
            let path = (!slot.is_empty() && !slot.contains('/') && slot != "..")
                .then(|| dir.join(slot).join(MANIFEST));
            let task = path
                .as_deref()
                .and_then(|p| read_regular(p).ok())
                .and_then(|s| Manifest::parse(&s).ok())
                .map(|m| RunningTask {
                    id: m.task.id,
                    session: m.session.is_some(),
                });
            let secs = path
                .as_deref()
                .filter(|_| task.is_some())
                .and_then(|p| fs::metadata(p).and_then(|m| m.modified()).ok())
                .and_then(|t| now.duration_since(t).ok())
                .map(|d| d.as_secs());
            Running {
                slot: slot.to_owned(),
                task,
                secs,
            }
        })
        .collect())
}

fn drain_wait(dir: &Path, bound: u64, one_shot_bound: u64) -> Result<(), String> {
    let t = Instant::now();
    let mut said: Option<Instant> = None;
    let list = |r: &[Running]| {
        r.iter()
            .map(ToString::to_string)
            .collect::<Vec<_>>()
            .join(", ")
    };
    loop {
        let listed = running_helpers(dir);
        let waited = t.elapsed().as_secs();
        let running = match listed {
            Ok(running) => running,
            Err(e) if waited < bound => {
                if said.is_none_or(|s| s.elapsed() >= DRAIN_REPORT) {
                    eprintln!(
                        "exec-pool-drain: waited {waited}s of {bound}s, {e}: retrying every {}s",
                        DRAIN_POLL.as_secs()
                    );
                    said = Some(Instant::now());
                }
                thread::sleep(DRAIN_POLL);
                continue;
            }
            Err(e) => return Err(format!("{e} after {waited}s")),
        };
        if running.is_empty() {
            if said.is_some() {
                eprintln!("exec-pool-drain: no attempt runs after {waited}s");
            }
            return Ok(());
        }
        let held = running
            .iter()
            .any(|r| r.task.as_ref().is_none_or(|t| t.session) || waited < one_shot_bound);
        if !held {
            eprintln!(
                "exec-pool-drain: after {waited}s, leaving {} to finish under the new generation: a one-shot run is \
                 not stopped, its restarted runner adopts it",
                list(&running)
            );
            return Ok(());
        }
        if waited >= bound {
            return Err(format!("still running after {waited}s: {}", list(&running)));
        }
        if said.is_none_or(|s| s.elapsed() >= DRAIN_REPORT) {
            eprintln!(
                "exec-pool-drain: waited {waited}s of {bound}s ({one_shot_bound}s for a one-shot run) on {}",
                list(&running)
            );
            said = Some(Instant::now());
        }
        thread::sleep(DRAIN_POLL);
    }
}

fn main() -> ExitCode {
    let cli: Vec<String> = std::env::args().skip(1).collect();
    let outcome = match cli
        .iter()
        .map(String::as_str)
        .collect::<Vec<_>>()
        .as_slice()
    {
        ["run"] => run(),
        ["exec", slot] => exec(slot),
        ["drain-wait", dir, secs, one_shot] => match (secs.parse(), one_shot.parse()) {
            (Ok(secs), Ok(one_shot)) => drain_wait(Path::new(dir), secs, one_shot),
            _ => Err("drain-wait: SECS and ONE_SHOT_SECS must be whole seconds".to_owned()),
        },
        _ => {
            eprintln!("{USAGE}");
            return ExitCode::from(2);
        }
    };
    match outcome {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("exec-pool-runner: {e}");
            ExitCode::FAILURE
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn native_export_declares_stopped_writers_without_claiming_a_durable_shutdown() {
        use std::os::unix::fs::PermissionsExt as _;

        let dir = std::env::temp_dir().join(format!("exec-pool-export-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let err = File::create(dir.join("stderr")).unwrap();
        let tool = dir.join("exporter");
        fs::write(&tool, "#!/bin/sh\nprintf '%s\\n' \"$@\"\n").unwrap();
        fs::set_permissions(&tool, fs::Permissions::from_mode(0o700)).unwrap();
        let native = Native {
            tool: tool.to_str().unwrap().to_owned(),
            home: dir.join("held"),
        };
        let output = dir.join("body");
        native
            .call("export", Some("native-id"), (None, &output, &err))
            .unwrap();
        let argv = fs::read_to_string(output).unwrap();
        assert!(argv.lines().any(|arg| arg == "--writers-stopped"), "{argv}");
        assert!(!argv.contains("--clean-stop"));
        assert!(argv.contains("native-id"));
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn a_cancelled_turns_park_tries_its_push_once_more_and_a_drained_one_until_the_wait_ends() {
        let early = PARK_PUSH_PAUSE;
        assert!(
            push_within(1, early, PARK_PUSH_WAIT),
            "a transient failure at a cancel, however late"
        );
        assert!(!push_within(2, early, PARK_PUSH_WAIT));
        assert!(
            push_within(0, PARK_PUSH_WAIT, PARK_PUSH_WAIT),
            "a drain tries until the wait ends"
        );
        assert!(!push_within(
            0,
            PARK_PUSH_WAIT.saturating_add(Duration::from_millis(1)),
            PARK_PUSH_WAIT
        ));
    }

    #[test]
    fn a_slot_whose_dock_still_holds_a_session_tree_is_never_reset() {
        let ran = std::cell::Cell::new(false);
        let reset = || {
            ran.set(true);
            Ok(())
        };
        assert_eq!(
            released(
                Some("the work of task t-1's turn is in the dock\n".to_owned()),
                reset
            ),
            Err((
                "the work of task t-1's turn is in the dock".to_owned(),
                false
            ))
        );
        assert!(!ran.get(), "the reset was started on a marked dock");
        assert_eq!(released(None, reset), Ok(()));
        assert!(ran.get());
        assert_eq!(
            released(None, || Err("refused".to_owned())),
            Err(("refused".to_owned(), true))
        );
    }

    #[test]
    fn a_reset_that_ended_in_a_nonzero_success_status_is_a_refusal() {
        let unit = "dev-env-reset@pool1.service";
        assert_eq!(reset_status(unit, "0"), Ok(()));
        for status in ["75", "1", ""] {
            assert!(
                reset_status(unit, status).is_err_and(|e| e.contains(status)),
                "{status}"
            );
        }
        let dir = std::env::temp_dir().join(format!("exec-pool-reset-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let file = dir.join("pool1.status");
        assert!(main_status(&file).is_err_and(|e| e.contains("pool1.status")));
        fs::write(&file, "75\n").unwrap();
        assert_eq!(main_status(&file).as_deref(), Ok("75"));
        assert!(
            main_status(&file)
                .and_then(|s| reset_status(unit, &s))
                .is_err()
        );
        fs::write(&file, "0\n").unwrap();
        assert_eq!(
            main_status(&file).and_then(|s| reset_status(unit, &s)),
            Ok(())
        );
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn retained_or_unreadable_docks_quarantine_before_guest_checks_or_reset() {
        let pg = Pg::new("held-dock");
        let mut store = Store::open(&pg.conninfo()).unwrap();
        store.migrate().unwrap();
        let runner = Runner {
            slot: serde_json::from_value(json!({
                "schema_version": 1, "host": "acer-swift", "id": "nonexistent-guest",
                "state": "idle", "capabilities": [], "agents": ["claude", "codex"], "pins": {}
            }))
            .unwrap(),
            lease_secs: 1,
            runtime: pg.root.join("runtime"),
            exec_dir: pg.root.join("exec"),
            quarantine: pg.root.join("quarantine"),
            off_timer: None,
            open_timer: None,
            grace_secs: (GRACE_SECS, GRACE_SECS),
            arm: None,
            gate_mark: pg.root.join("scheduled-gate.lock"),
            limits: RefCell::default(),
        };
        fs::create_dir_all(&runner.exec_dir).unwrap();
        let marker = runner.exec_dir.join(DOCK_BUSY);
        fs::write(&marker, "native recovery hold\n").unwrap();
        assert!(!runner.release(&mut store));
        assert_eq!(
            fs::read_to_string(&runner.quarantine).unwrap(),
            "native recovery hold\n"
        );
        fs::write(&marker, [0xff]).unwrap();
        assert!(!runner.release(&mut store));
        assert!(
            fs::read_to_string(&runner.quarantine)
                .unwrap()
                .contains("marker cannot be read")
        );
        assert_eq!(fs::read(&marker).unwrap(), [0xff]);
    }

    #[test]
    fn native_archive_is_removed_only_after_a_confirmed_park() {
        let pg = Pg::new("native-handoff");
        let mut store = Store::open(&pg.conninfo()).unwrap();
        store.migrate().unwrap();
        let slot: Slot = serde_json::from_value(json!({
            "schema_version": 1, "host": "acer-swift", "id": "pool9", "state": "idle",
            "capabilities": [], "agents": ["claude", "codex"], "pins": {}
        }))
        .unwrap();
        assert!(store.claim(&slot, 60).unwrap().is_none());
        let spec: TaskSpec = serde_json::from_value(json!({
            "schema_version": 1, "id": "ignored", "idempotency_key": "native-handoff",
            "source": {"repo": "https://github.com/sammasak/nixos-config.git", "rev": "6266701"},
            "command": {"agent": "claude", "argv": ["go", "opus"], "workdir": "pkgs/exec-pool"},
            "capabilities": [], "resource_class": "small", "credential_class": "slot",
            "retry": {"max_attempts": 1}
        }))
        .unwrap();
        let (task, _) = store.start_session(&spec, 0).unwrap();
        pg.sql().execute("UPDATE tasks SET spec = jsonb_set(spec, '{command,agent}', '\"codex\"') WHERE id = $1", &[&task]).unwrap();
        let claim = store.claim(&slot, 60).unwrap().unwrap();
        store
            .apply(
                &claim.attempt.id,
                &Event {
                    epoch: claim.attempt.lease_epoch,
                    kind: Kind::Start,
                },
                None,
            )
            .unwrap();
        let runner = Runner {
            slot,
            lease_secs: 1,
            runtime: pg.root.join("runtime"),
            exec_dir: pg.root.join("exec"),
            quarantine: pg.root.join("quarantine"),
            off_timer: None,
            open_timer: None,
            grace_secs: (GRACE_SECS, GRACE_SECS),
            arm: None,
            gate_mark: pg.root.join("scheduled-gate.lock"),
            limits: RefCell::default(),
        };
        let session = session_of(&claim);
        let manifest = Manifest {
            schema_version: SchemaVersion::CURRENT,
            slot: runner.slot.id.clone(),
            attempt_id: claim.attempt.id,
            lease_epoch: claim.attempt.lease_epoch,
            task: claim.task,
            session,
        };
        let archive = runner
            .exec_dir
            .join(manifest.run_dir())
            .join(NATIVE_DIR)
            .join(NATIVE_BODY);
        fs::create_dir_all(archive.parent().unwrap()).unwrap();
        fs::write(&archive, b"native state").unwrap();
        let mut result = ExecResult::begun(&manifest);
        result.stage = Stage::Run;
        result.exit_code = Some(0);
        result.native_session = Some("8c9d0d44-37da-4c21-b266-38fdb6e40430".to_owned());
        result.native_stopped = true;
        result.native_verdict = Some(json!({"is_error": false, "result": "done"}).to_string());
        let mut stale = manifest.clone();
        stale.lease_epoch = stale.lease_epoch.saturating_add(1);
        let mut stale_result = result.clone();
        stale_result.lease_epoch = stale.lease_epoch;
        let stale_archive = runner
            .exec_dir
            .join(stale.run_dir())
            .join(NATIVE_DIR)
            .join(NATIVE_BODY);
        fs::create_dir_all(stale_archive.parent().unwrap()).unwrap();
        fs::write(&stale_archive, b"stale native state").unwrap();
        assert!(!runner.finish(&mut store, &stale, Some(&stale_result), "").1);
        assert!(stale_archive.exists());
        assert!(runner.finish(&mut store, &manifest, Some(&result), "").1);
        assert!(!archive.exists());
        let stored: Vec<u8> = pg
            .sql()
            .query_one("SELECT body FROM codex_states WHERE task_id = $1", &[&task])
            .unwrap()
            .get(0);
        assert_eq!(stored, b"native state");
        assert_eq!(pg.status(&manifest.attempt_id), "waiting");
    }

    #[test]
    fn a_memory_kill_is_counted_while_the_run_goes_on_and_once() {
        let dir = std::env::temp_dir().join(format!("exec-pool-memory-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let (events, prom) = (dir.join("memory.events"), dir.join("memory.prom"));
        let count = || fs::read_to_string(&prom).unwrap_or_default();
        let line = "exec_pool_memory_kills_total{slot=\"pool1\"}";
        fs::write(&events, "oom 3\noom_kill 3\n").unwrap();
        let watch = MemoryWatch::watch(
            "/environments.slice/container@pool1.service".to_owned(),
            events.clone(),
            Some(prom.clone()),
            "pool1",
            Duration::from_millis(10),
        )
        .unwrap();
        assert!(count().contains(&format!("{line} 0")));
        fs::write(&events, "oom 5\noom_kill 5\n").unwrap();
        let t = Instant::now();
        while !count().contains(&format!("{line} 2")) {
            assert!(t.elapsed() < Duration::from_secs(5), "{}", count());
            thread::sleep(Duration::from_millis(10));
        }
        assert_eq!(watch.end().2, 2);
        assert!(count().contains(&format!("{line} 2")), "{}", count());
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn a_one_shot_that_keeps_writing_is_not_cut_and_a_silent_one_is() {
        let timeout = Duration::from_secs(100);
        let base = Instant::now();
        let pulse = Arc::new(AtomicU64::new(0));
        let mut watch = writes(
            pulse.clone(),
            Some(base + Duration::from_secs(86_400)),
            (Duration::from_secs(30), || false),
        );
        let mut t = (base, base);
        let mut at = base;
        for _ in 0..(10 * PROGRESS_BOUND) {
            at += Duration::from_secs(90);
            pulse.fetch_add(10, Ordering::Relaxed);
            let ran_out;
            (t, ran_out) = limit(t, watch(), at, timeout);
            assert!(!ran_out, "writing every 90 s of a 100 s limit");
        }
        assert_eq!(watch(), Watch::Busy, "nothing written since the last poll");
        let mut cut = None;
        for secs in 1..=101_u64 {
            let now = at + Duration::from_secs(secs);
            let (next, ran_out) = limit(t, watch(), now, timeout);
            t = next;
            if ran_out {
                cut = Some(secs);
                break;
            }
        }
        assert_eq!(cut, Some(101), "cut only after the limit with no writes");
        let (_, ran_out) = limit(
            (base, base),
            never(),
            base + Duration::from_secs(101),
            timeout,
        );
        assert!(ran_out, "the never watch cuts at the limit");
    }

    #[test]
    fn a_chatty_one_shot_past_its_ceiling_and_a_transcript_writer_are_told_apart() {
        let pulse = Arc::new(AtomicU64::new(0));
        let now = Instant::now();
        let mut past = writes(pulse.clone(), Some(now), (Duration::ZERO, || true));
        pulse.fetch_add(5, Ordering::Relaxed);
        assert_eq!(past(), Watch::Busy, "writing, but past the ceiling");
        let mut quiet = writes(
            pulse.clone(),
            Some(now + Duration::from_secs(3600)),
            (Duration::ZERO, || false),
        );
        assert_eq!(quiet(), Watch::Busy, "no stream write, no transcript write");
        let mut transcript = writes(
            pulse,
            Some(now + Duration::from_secs(3600)),
            (Duration::ZERO, || true),
        );
        assert_eq!(
            transcript(),
            Watch::Idle,
            "a transcript written in the last minute"
        );
        let mut slow = writes(
            Arc::new(AtomicU64::new(0)),
            Some(now + Duration::from_secs(3600)),
            (Duration::from_secs(3600), || true),
        );
        assert_eq!(slow(), Watch::Busy, "the probe waits its interval");
    }

    fn stub_guest(dir: &Path, run: &str, stop: &str) -> Guest {
        use std::os::unix::fs::PermissionsExt as _;
        let _ = fs::remove_dir_all(dir);
        fs::create_dir_all(dir).unwrap();
        let put = |name: &str, body: &str| {
            let path = dir.join(name);
            fs::write(&path, format!("#!/bin/sh\n{body}\n")).unwrap();
            fs::set_permissions(&path, fs::Permissions::from_mode(0o755)).unwrap();
            path.display().to_string()
        };
        Guest {
            slot: "pool9".to_owned(),
            user: "u".to_owned(),
            cancel: (dir.join("cancel"), "c".to_owned(), "d".to_owned()),
            env: Vec::new(),
            log: None,
            pulse: Arc::new(AtomicU64::new(0)),
            bins: (put("run", run), put("stop", stop)),
        }
    }

    #[test]
    fn a_hung_progress_probe_is_cut_at_its_limit_and_read_as_no_progress() {
        let dir = std::env::temp_dir().join(format!("exec-pool-probe-{}", std::process::id()));
        let pid = dir.join("pid").display().to_string();
        let guest = stub_guest(
            &dir,
            &format!("echo $$ > {pid}; exec sleep 30"),
            &format!("kill $(cat {pid})"),
        );
        let err = File::create(dir.join("err")).unwrap();
        let t = Instant::now();
        let limit = Duration::from_secs(1);
        assert!(!guest.wrote("find", "/h", limit, (&dir, &err)));
        assert!(t.elapsed() >= limit, "not cut before its limit");
        assert!(t.elapsed() < Duration::from_secs(20), "cut at the limit");
        let guest = stub_guest(&dir, "echo /h/.claude/projects/p/s.jsonl", "true");
        assert!(
            guest.wrote("find", "/h", limit, (&dir, &err)),
            "a write is progress"
        );
        let guest = stub_guest(&dir, "true", "true");
        assert!(
            !guest.wrote("find", "/h", limit, (&dir, &err)),
            "nothing printed"
        );
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn the_progress_probe_asks_for_a_transcript_written_in_the_last_minutes() {
        assert_eq!(
            agent::progress_probe("/bin/find", "/h", 1),
            [
                "/bin/find",
                "/h/.claude/projects",
                "-type",
                "f",
                "-name",
                "*.jsonl",
                "-mmin",
                "-1",
                "-print",
                "-quit"
            ]
        );
    }

    #[test]
    fn the_snapshot_retry_ends_with_the_drain_time_left() {
        let early = Duration::from_secs(60);
        assert_eq!(push_bound(true, Some("600")), Duration::from_secs(600));
        assert_eq!(push_bound(true, Some("999999")), PARK_PUSH_WAIT);
        assert_eq!(push_bound(false, Some("600")), PARK_PUSH_WAIT);
        assert_eq!(push_bound(true, None), PARK_PUSH_WAIT);
        assert_eq!(push_bound(true, Some("soon")), PARK_PUSH_WAIT);
        assert_eq!(push_bound(true, Some("")), PARK_PUSH_WAIT);
        let bound = push_bound(true, Some("600"));
        assert!(push_within(0, early, bound));
        assert!(!push_within(0, Duration::from_secs(601), bound));
        assert!(!push_within(2, early, bound));
    }

    #[test]
    fn a_pane_waiting_on_its_background_command_is_not_parked_but_its_turn_bound_still_cuts() {
        let limit_secs = 1800;
        let seen = Some(pane::Seen {
            settled: true,
            seq: 2,
        });
        // polls every 2 s of an agent Herdr shows idle since the prompt: the step's watch, the time limit's start
        let run = |jobs: bool| {
            let mut w = pane::TurnWatch::new(1);
            let t0 = Instant::now();
            let mut since = (t0, t0);
            for ms in (0..=4 * 3_600_000_u64).step_by(2000) {
                let idle = w.idle_ms(seen, jobs, ms);
                if pane::parks(idle, GRACE_SECS, false) {
                    return ("parked", ms);
                }
                let watched = match (idle, jobs) {
                    (Some(_), _) => Watch::Idle,
                    (None, true) => Watch::Progress,
                    (None, false) => Watch::Busy,
                };
                let cut;
                (since, cut) = limit(
                    since,
                    watched,
                    t0 + Duration::from_millis(ms),
                    Duration::from_secs(limit_secs),
                );
                if cut {
                    return ("cut", ms);
                }
            }
            ("running", 0)
        };
        assert_eq!(run(false), ("parked", GRACE_SECS * 1000));
        assert_eq!(
            run(true),
            ("cut", u64::from(PROGRESS_BOUND) * limit_secs * 1000 + 2000)
        );
    }

    #[test]
    fn a_turn_behind_the_scheduled_gate_runs_no_time_limit_out_until_the_gate_ends() {
        let tmp = std::env::temp_dir().join(format!("exec-pool-gate-turn-{}", std::process::id()));
        let _ = fs::remove_dir_all(&tmp);
        fs::create_dir_all(&tmp).unwrap();
        let mark = tmp.join("scheduled-gate.lock");
        assert!(!gate_holds(&mark), "no marker, no gate");
        fs::write(&mark, "").unwrap();
        assert!(!gate_holds(&mark), "a free marker");
        let probe = File::open(&mark).unwrap();
        probe.lock_shared().unwrap();
        assert!(!gate_holds(&mark), "a shared hold is no gate");
        drop(probe);
        let gate = File::open(&mark).unwrap();
        gate.lock().unwrap();
        assert!(gate_holds(&mark), "the gate's exclusive hold");
        assert_eq!(behind_gate(Watch::Progress, || true), Watch::Idle);
        assert_eq!(behind_gate(Watch::Stop, || true), Watch::Stop);
        assert_eq!(behind_gate(Watch::Busy, || false), Watch::Busy);
        drop(gate);
        let timeout = Duration::from_secs(1800);
        let t0 = Instant::now();
        // a step that writes every second or never, the gate held for its first `held` s: the second it is cut at
        let run = |writes: bool, held: u64| {
            let gate = File::open(&mark).unwrap();
            gate.lock().unwrap();
            let mut busy = || Watch::Busy;
            let mut wrote = || Watch::Progress;
            let step: &mut dyn FnMut() -> Watch = if writes { &mut wrote } else { &mut busy };
            let mut watch = gated(step, &mark);
            let mut t = (t0, t0);
            for s in 1..=12 * 3600_u64 {
                if s == held + 1 {
                    gate.unlock().unwrap();
                }
                let cut;
                (t, cut) = limit(t, watch(), t0 + Duration::from_secs(s), timeout);
                if cut {
                    return s;
                }
            }
            0
        };
        // 27 Nov's gate, 7401 s, past PROGRESS_BOUND (7200 s at 1800) since the step's start
        assert_eq!(
            run(false, 7401),
            7401 + 1801,
            "a waiting step is cut a limit after the gate's end"
        );
        assert_eq!(
            run(true, 7401),
            7401 + 4 * 1800 + 1,
            "a writing step gets its whole bound after the gate's end"
        );
        assert_eq!(run(false, 0), 1801, "no gate, the limit as it was");
        fs::remove_dir_all(&tmp).unwrap();
    }

    #[test]
    fn a_fourth_slot_claims_nothing_while_the_scheduled_gate_runs_and_claims_after() {
        let tmp = std::env::temp_dir().join(format!("exec-pool-gate-claim-{}", std::process::id()));
        let _ = fs::remove_dir_all(&tmp);
        let mark = tmp.join("scheduled-gate.lock");
        let runner = |id: &str| {
            let runtime = tmp.join("run").join(id);
            fs::create_dir_all(&runtime).unwrap();
            Runner {
                slot: Slot {
                    schema_version: SchemaVersion::CURRENT,
                    host: "acer-swift".to_owned(),
                    id: id.to_owned(),
                    state: exec_pool::SlotState::Idle,
                    capabilities: std::collections::BTreeSet::new(),
                    agents: [Agent::Claude].into(),
                    pins: exec_pool::Pins::default(),
                    reserved: None,
                },
                lease_secs: 60,
                runtime,
                exec_dir: tmp.join("exec"),
                quarantine: tmp.join(format!("{id}.quarantined")),
                off_timer: None,
                open_timer: None,
                grace_secs: (GRACE_SECS, GRACE_SECS),
                arm: None,
                gate_mark: mark.clone(),
                limits: RefCell::default(),
            }
        };
        let slots: Vec<_> = ["pool1", "pool2", "pool3", "pool4"].map(runner).into();
        fs::write(tmp.join("run").join(DRAIN_REQUEST), "0\n").unwrap();
        fs::write(&mark, "").unwrap();
        let open = |paused: &mut [bool; 4]| {
            let mut out = [false; 4];
            for ((o, s), p) in out.iter_mut().zip(&slots).zip(paused.iter_mut()) {
                *o = s.claims_open(p);
            }
            out
        };
        let mut paused = [false; 4];
        assert_eq!(open(&mut paused), [true; 4], "no gate: every slot claims");
        let gate = File::open(&mark).unwrap();
        gate.lock().unwrap();
        assert_eq!(
            open(&mut paused),
            [true, true, true, false],
            "the gate running: three slots claim, the fourth waits"
        );
        assert_eq!(paused, [false, false, false, true]);
        gate.unlock().unwrap();
        assert_eq!(
            open(&mut paused),
            [true; 4],
            "the gate done: the fourth claims again"
        );
        assert_eq!(paused, [false; 4]);
        fs::remove_dir_all(&tmp).unwrap();
        let mut names =
            ["pool10", "pool2", "pool1", "light", "pool3"].map(std::ffi::OsString::from);
        slot_order(&mut names);
        assert_eq!(
            names,
            ["light", "pool1", "pool2", "pool3", "pool10"].map(std::ffi::OsString::from)
        );
    }

    #[test]
    fn a_turn_that_keeps_writing_runs_past_its_limit_up_to_the_bound_and_one_that_stops_is_cut() {
        let timeout = Duration::from_secs(1800);
        let t0 = Instant::now();
        // writes every `every` s from the start until `until` s, then nothing: the second it is cut at
        let run = |every: u64, until: u64| {
            let mut t = (t0, t0);
            for s in 1..=4 * 3600_u64 {
                let wrote = s <= until && s % every == 0;
                let watched = if wrote { Watch::Progress } else { Watch::Busy };
                let cut;
                (t, cut) = limit(t, watched, t0 + Duration::from_secs(s), timeout);
                if cut {
                    return s;
                }
            }
            0
        };
        assert_eq!(run(60, 0), 1801);
        assert_eq!(run(60, 3000), 3000 + 1801);
        assert_eq!(run(60, u64::MAX), 4 * 1800 + 1);
        let mut t = (t0, t0);
        let cut;
        (t, _) = limit(t, Watch::Idle, t0 + Duration::from_secs(7000), timeout);
        (_, cut) = limit(t, Watch::Progress, t0 + Duration::from_secs(7300), timeout);
        assert!(!cut);
    }

    #[test]
    fn progress_is_the_latest_write_to_the_transcript_or_a_subagents_file() {
        let home = std::env::temp_dir().join(format!("exec-pool-written-{}", std::process::id()));
        let _ = fs::remove_dir_all(&home);
        let uuid = "c3d69fdc-2343-4532-a7dc-46ef64b5040a";
        let project = home.join(".claude/projects/-session-cur-work");
        fs::create_dir_all(project.join(uuid).join("subagents")).unwrap();
        assert_eq!(written(&home, uuid), None);
        let main = project.join(format!("{uuid}.jsonl"));
        fs::write(&main, "{}\n").unwrap();
        let first = written(&home, uuid).unwrap();
        let sub = project.join(uuid).join("subagents").join("agent-a1.jsonl");
        fs::write(&sub, "{}\n").unwrap();
        let later = SystemTime::now() + Duration::from_secs(60);
        fs::File::options()
            .write(true)
            .open(&sub)
            .and_then(|f| f.set_modified(later))
            .unwrap();
        assert!(written(&home, uuid).unwrap() > first);
        assert_eq!(written(&home, uuid), Some(later));
        fs::remove_dir_all(&home).unwrap();
    }

    #[test]
    fn a_subagent_started_this_turn_keeps_the_agent_busy_until_it_finishes() {
        let home = std::env::temp_dir().join(format!("exec-pool-subagents-{}", std::process::id()));
        let _ = fs::remove_dir_all(&home);
        let uuid = "c3d69fdc-2343-4532-a7dc-46ef64b5040a";
        let dir = home
            .join(".claude/projects/-session-cur-work")
            .join(uuid)
            .join("subagents");
        fs::create_dir_all(&dir).unwrap();
        let since = SystemTime::now() - Duration::from_secs(1);
        assert!(!subagents(&home, uuid, since));
        let meta = dir.join("agent-a1.meta.json");
        fs::write(
            &meta,
            r#"{"agentType":"general-purpose","requestShape":"background"}"#,
        )
        .unwrap();
        fs::write(dir.join("agent-a1.jsonl"), "{}\n").unwrap();
        assert!(subagents(&home, uuid, since));
        assert!(!subagents(&home, "another", since));
        assert!(!subagents(
            &home,
            uuid,
            SystemTime::now() + Duration::from_secs(60)
        ));
        fs::write(
            &meta,
            r#"{"agentType":"general-purpose","requestShape":"background","finished":true}"#,
        )
        .unwrap();
        assert!(!subagents(&home, uuid, since));
        let link = dir.join("agent-a2.meta.json");
        std::os::unix::fs::symlink(home.join("elsewhere.json"), &link).unwrap();
        fs::write(home.join("elsewhere.json"), "{}").unwrap();
        assert!(!subagents(&home, uuid, since));
        fs::remove_dir_all(&home).unwrap();
    }

    /// A herdr that answers as Herdr 0.9.5 does: one JSON object for `workspace` and `agent list`, nothing at all
    /// for `pane run` and `pane send-keys`, an error as JSON on stderr with exit 1; each call's argv logged.
    fn fake(name: &str, pane_run_fails: bool) -> (Herdr, PathBuf) {
        fake_with(name, pane_run_fails, ":")
    }

    /// [`fake`], `agent prompt` answering with the shell snippet `prompt`.
    fn fake_with(name: &str, pane_run_fails: bool, prompt: &str) -> (Herdr, PathBuf) {
        fake_listing(name, pane_run_fails, prompt, NO_AGENTS)
    }

    const NO_AGENTS: &str =
        r#"printf '%s' '{"id":"cli:agent:list","result":{"agents":[],"type":"agent_list"}}'"#;

    /// [`fake_with`], `agent list` answering with the shell snippet `list`.
    fn fake_listing(
        name: &str,
        pane_run_fails: bool,
        prompt: &str,
        list: &str,
    ) -> (Herdr, PathBuf) {
        let log =
            std::env::temp_dir().join(format!("exec-pool-herdr-{name}-{}", std::process::id()));
        let _ = fs::remove_file(&log);
        let fail = if pane_run_fails {
            r#"printf '%s' '{"error":{"code":"pane_not_found","message":"pane w1:p1 not found"},"id":"cli:pane:run"}' >&2; exit 1"#
        } else {
            ":"
        };
        let script = format!(
            r#"printf '%s\n' "$*" >> '{}'
case "$1 $2" in
"workspace create") printf '%s' '{{"id":"cli:workspace:create","result":{{"root_pane":{{"pane_id":"w1:p1","workspace_id":"w1"}},"type":"workspace_created","workspace":{{"label":"pool9 k","workspace_id":"w1"}}}}}}' ;;
"workspace list") printf '%s' '{{"id":"cli:workspace:list","result":{{"type":"workspace_list","workspaces":[{{"label":"pool9 k","workspace_id":"w7"}},{{"label":"pool10 k","workspace_id":"w8"}}]}}}}' ;;
"workspace close") printf '%s' '{{"id":"cli:workspace:close","result":{{"type":"ok"}}}}' ;;
"agent list") {list} ;;
"pane run") {fail} ;;
"agent prompt") {prompt} ;;
"agent send-keys") printf '%s' '{{"id":"cli:agent:send-keys","result":{{"type":"ok"}}}}' ;;
esac"#,
            log.display()
        );
        let herdr = Herdr {
            argv: vec!["/bin/sh".into(), "-c".into(), script, "herdr".into()],
            attach: "/run/current-system/sw/bin/pool-pool9 turn".to_owned(),
            slot: "pool9".to_owned(),
            counts: None,
        };
        (herdr, log)
    }

    fn calls(log: &Path) -> Vec<String> {
        fs::read_to_string(log)
            .unwrap()
            .lines()
            .map(str::to_owned)
            .collect()
    }

    #[test]
    fn a_pane_run_that_prints_nothing_opens_the_pane() {
        let (herdr, log) = fake("open", false);
        assert_eq!(
            herdr.open("pool9 k", Agent::Claude).unwrap(),
            ("w1".to_owned(), "w1:p1".to_owned())
        );
        assert_eq!(
            herdr.call(&["pane", "send-keys", "w1:p1", "ctrl+c"], Duration::ZERO),
            Ok(Value::Null)
        );
        assert_eq!(herdr.seen("w1:p1"), Ok(None));
        assert_eq!(
            calls(&log),
            [
                "workspace list",
                "workspace close w7",
                "workspace create --label pool9 k --no-focus",
                "pane run w1:p1 /run/current-system/sw/bin/pool-pool9 turn",
                "pane send-keys w1:p1 ctrl+c",
                "agent list",
            ]
        );
    }

    #[test]
    fn a_codex_pane_attaches_with_its_own_process_identity() {
        let (herdr, log) = fake("codex-attach", false);
        herdr.open("pool9 k", Agent::Codex).unwrap();
        assert_eq!(
            calls(&log).last().unwrap(),
            "pane run w1:p1 /run/current-system/sw/bin/pool-pool9 turn codex"
        );
    }

    #[test]
    fn a_workspace_whose_pane_could_not_attach_is_closed_again() {
        let (herdr, log) = fake("fail", true);
        let e = herdr.open("pool9 k", Agent::Claude).unwrap_err();
        assert!(e.contains("pane_not_found"), "{e}");
        assert_eq!(calls(&log).last().unwrap(), "workspace close w1");
    }

    #[test]
    fn a_refused_prompt_is_an_error_and_a_slow_one_gets_its_enter_again() {
        let err = |code: &str| {
            format!(
                r#"printf '%s' '{{"error":{{"code":"{code}","message":"m"}},"id":"cli:agent:prompt"}}' >&2; exit 1"#
            )
        };
        let (herdr, log) = fake_with("blocked", false, &err("agent_blocked"));
        assert!(herdr.prompt("w1:p1", "go", true).is_err());
        assert!(
            !calls(&log).iter().any(|c| c.starts_with("agent send-keys")),
            "no Enter into a dialog"
        );
        for code in ["timeout", "agent_prompt_stalled"] {
            let (herdr, log) = fake_with(code, false, &err(code));
            assert_eq!(herdr.prompt("w1:p1", "go", false), Ok(()));
            assert_eq!(calls(&log).last().unwrap(), "agent send-keys w1:p1 Enter");
        }
        // work started after Herdr's wait: no Enter into it
        let working = r#"printf '%s' '{"result":{"agents":[{"pane_id":"w1:p1","agent_status":"working","state_change_seq":4}]}}'"#;
        let (herdr, log) = fake_listing("working", false, &err("timeout"), working);
        assert_eq!(herdr.prompt("w1:p1", "go", true), Ok(()));
        assert!(!calls(&log).iter().any(|c| c.starts_with("agent send-keys")));
        let (herdr, _) = fake_with(
            "prompted",
            false,
            r#"printf '%s' '{"id":"cli:agent:prompt","result":{"type":"ok"}}'"#,
        );
        assert_eq!(herdr.prompt("w1:p1", "go", true), Ok(()));
    }

    #[test]
    fn native_mail_waits_for_complete_idle_and_retains_unconfirmed_delivery() {
        let dir =
            std::env::temp_dir().join(format!("exec-pool-native-mail-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        let hint = dir.join("hint");
        fs::write(
            &hint,
            r#"{"schema_version":1,"grace_secs":60,"mail":[[7,"follow up"]]}"#,
        )
        .unwrap();
        let err = File::create(dir.join("stderr")).unwrap();
        let (herdr, log) = fake_with(
            "native-mail",
            false,
            r#"printf '%s' '{"result":{"type":"ok"}}'"#,
        );
        let (stalled, stalled_log) = fake_with(
            "native-mail-stalled",
            false,
            r#"printf '%s' '{"error":{"code":"timeout"}}' >&2; exit 1"#,
        );
        let mut turn = PaneTurn {
            herdr: &herdr,
            unit: ("pool9", "unit"),
            label: String::new(),
            name: String::new(),
            home: &dir,
            uuid: "test",
            agent: Agent::Codex,
            native: None,
            native_id: None,
            native_transcript: None,
            native_children: Vec::new(),
            native_wrote: false,
            native_io: (&dir, &err),
            native_read: (None, false, 0),
            input: "",
            hint,
            grace_secs: 60,
            phase: Phase::Watch("w1:p1".into()),
            started: Instant::now(),
            since: SystemTime::now(),
            polled: None,
            last: Watch::Busy,
            lost: None,
            watch: Some(pane::TurnWatch::new(1)),
            from: None,
            upto: 0,
            idle: false,
            written: None,
            ended: false,
            opened: Vec::new(),
        };
        let seen = Some(pane::Seen {
            settled: true,
            seq: 2,
        });
        let note = |_: &str, _: &dyn std::fmt::Display| {};
        let idle = turn.watch.as_mut().unwrap().idle_ms(seen, true, 10_000);
        assert_eq!(
            turn.take_hint("w1:p1", seen, idle.is_some(), &note),
            Ok(false)
        );
        assert_eq!(turn.upto, 0);
        assert!(!log.exists());
        let watch = turn.watch.as_mut().unwrap();
        assert_eq!(watch.idle_ms(seen, false, 10_001), None);
        let idle = watch.idle_ms(seen, false, 10_001 + pane::SETTLE_MS);
        assert_eq!(
            turn.take_hint("w1:p1", seen, idle.is_some(), &note),
            Ok(true)
        );
        assert_eq!(turn.upto, 7);
        assert_eq!(
            calls(&log)
                .iter()
                .filter(|c| c.starts_with("agent prompt"))
                .count(),
            1
        );

        turn.herdr = &stalled;
        turn.upto = 0;
        assert_eq!(turn.take_hint("w1:p1", seen, true, &note), Err(()));
        assert_eq!(turn.upto, 0);
        assert!(
            !calls(&stalled_log)
                .iter()
                .any(|c| c.starts_with("agent send-keys"))
        );
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn a_prompt_no_enter_submits_ends_the_turn_and_is_counted() {
        let stalled = r#"printf '%s' '{"error":{"code":"timeout","message":"m"},"id":"cli:agent:prompt"}' >&2; exit 1"#;
        let idle = r#"printf '%s' '{"result":{"agents":[{"pane_id":"w1:p1","agent_status":"idle","state_change_seq":3}]}}'"#;
        let (mut herdr, log) = fake_listing("unsubmitted", false, stalled, idle);
        let dir =
            std::env::temp_dir().join(format!("exec-pool-unsubmitted-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        herdr.counts = Some(dir.clone());
        let e = herdr.prompt("w1:p1", "go", true).unwrap_err();
        assert!(e.contains("not submitted"), "{e}");
        let enters = calls(&log)
            .iter()
            .filter(|c| *c == "agent send-keys w1:p1 Enter")
            .count();
        assert_eq!(enters, 3);
        let counted = fs::read_to_string(dir.join("exec-pool-prompt-pool9.prom")).unwrap();
        assert!(
            counted.contains("exec_pool_prompts_unsubmitted_total{slot=\"pool9\"} 1\n"),
            "{counted}"
        );
        let moved = format!(
            r#"if [ -e '{0}' ]; then printf '%s' '{{"result":{{"agents":[{{"pane_id":"w1:p1","agent_status":"done","state_change_seq":5}}]}}}}'; else : > '{0}'; {idle}; fi"#,
            dir.join("listed").display()
        );
        let (herdr, _) = fake_listing("moved", false, stalled, &moved);
        assert_eq!(herdr.prompt("w1:p1", "go", true), Ok(()));
        let (mut herdr, _) = fake_listing("gone", false, stalled, NO_AGENTS);
        herdr.counts = Some(dir.clone());
        let e = herdr.prompt("w1:p1", "go", true).unwrap_err();
        assert!(e.contains("no agent"), "{e}");
        let counted = fs::read_to_string(dir.join("exec-pool-prompt-pool9.prom")).unwrap();
        assert!(counted.ends_with("} 1\n"), "{counted}");
        fs::remove_dir_all(&dir).unwrap();
    }

    /// A throwaway PostgreSQL on a Unix socket in `root`, as tests/queue.rs runs one, stopped when dropped.
    struct Pg {
        root: PathBuf,
        server: Child,
    }

    impl Pg {
        fn new(name: &str) -> Self {
            let root =
                std::env::temp_dir().join(format!("exec-pool-pg-{name}-{}", std::process::id()));
            let _ = fs::remove_dir_all(&root);
            fs::create_dir_all(&root).unwrap();
            let ok = Command::new("initdb")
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
                .arg(root.join("data"))
                .stdout(Stdio::null())
                .status()
                .expect("initdb on PATH")
                .success();
            assert!(ok, "initdb failed");
            let server = Command::new("postgres")
                .arg("-D")
                .arg(root.join("data"))
                .arg("-k")
                .arg(&root)
                .args(["-c", "listen_addresses=", "-c", "fsync=off"])
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .spawn()
                .expect("postgres on PATH");
            let pg = Self { root, server };
            let t = Instant::now();
            while postgres::Client::connect(&pg.conninfo(), postgres::NoTls).is_err() {
                assert!(
                    t.elapsed() < Duration::from_secs(30),
                    "postgres did not start"
                );
                thread::sleep(Duration::from_millis(50));
            }
            pg.sql()
                .batch_execute(
                    "CREATE ROLE exec_pool_submit LOGIN; CREATE ROLE exec_pool_runner LOGIN; CREATE ROLE exec_pool_shipper; GRANT exec_pool_submit TO exec_pool_shipper",
                )
                .unwrap();
            pg
        }

        fn conninfo(&self) -> String {
            format!(
                "host={} dbname=postgres user=exec_pool",
                self.root.display()
            )
        }

        fn sql(&self) -> postgres::Client {
            postgres::Client::connect(&self.conninfo(), postgres::NoTls).unwrap()
        }

        fn status(&self, attempt: &str) -> String {
            self.sql()
                .query_one("SELECT status FROM attempts WHERE id = $1", &[&attempt])
                .unwrap()
                .get(0)
        }
    }

    impl Drop for Pg {
        fn drop(&mut self) {
            let _ = self.server.kill();
            let _ = self.server.wait();
            let _ = fs::remove_dir_all(&self.root);
        }
    }

    #[test]
    #[allow(
        clippy::too_many_lines,
        reason = "one session and one slot turn, built and stepped in order: split, each half would need the other's state"
    )]
    fn a_heartbeat_of_a_running_turn_queues_a_due_waiting_until_session() {
        let pg = Pg::new("tick");
        let mut store = Store::open(&pg.conninfo()).unwrap();
        store.migrate().unwrap();
        let slot = Slot {
            schema_version: SchemaVersion::CURRENT,
            host: "acer-swift".to_owned(),
            id: "pool9".to_owned(),
            state: exec_pool::SlotState::Idle,
            capabilities: std::collections::BTreeSet::new(),
            agents: [Agent::Claude, Agent::None].into(),
            pins: exec_pool::Pins::default(),
            reserved: None,
        };
        let task = |agent: &str, id: &str, credential: &str| -> TaskSpec {
            serde_json::from_value(json!({
                "schema_version": 1, "id": id, "idempotency_key": format!("key-{id}"),
                "source": { "repo": "https://github.com/sammasak/nixos-config.git", "rev": "6266701" },
                "command": { "agent": agent, "argv": ["go", "opus"], "workdir": "pkgs/exec-pool" },
                "capabilities": [], "resource_class": "small", "credential_class": credential,
                "retry": { "max_attempts": 1 }
            }))
            .unwrap()
        };
        assert!(store.claim(&slot, 60).unwrap().is_none());
        store
            .start_session(&task("claude", "ignored", "slot"), 0)
            .unwrap();
        let waiting = store.claim(&slot, 60).unwrap().unwrap().attempt;
        let start = |store: &mut Store, id: &str, epoch| {
            store
                .apply(
                    id,
                    &Event {
                        epoch,
                        kind: Kind::Start,
                    },
                    None,
                )
                .unwrap();
        };
        start(&mut store, &waiting.id, waiting.lease_epoch);
        let due = jiff::Timestamp::now()
            .checked_add(jiff::SignedDuration::from_secs(2))
            .unwrap();
        let (_, changes) = store
            .park(
                &waiting.id,
                waiting.lease_epoch,
                &Park {
                    reason: ParkReason::TurnEnd,
                    checkpoint: None,
                    result: TaskResult::new(Some(exec_pool::Outcome::Succeeded), Some(0), "parked"),
                    upto: 0,
                    undelivered: false,
                    wake: Some(
                        Wake::new(&due.strftime("%Y-%m-%dT%H:%M:%SZ").to_string(), None).unwrap(),
                    ),
                    transcript: None,
                    codex_state: None,
                    arm: None,
                    memory_killed: Vec::new(),
                },
            )
            .unwrap();
        assert_eq!(changes.len(), 1);
        assert_eq!(pg.status(&waiting.id), "waiting");
        store.submit(&task("none", "t-1", "none")).unwrap();
        let claim = store.claim(&slot, 60).unwrap().unwrap();
        start(&mut store, &claim.attempt.id, claim.attempt.lease_epoch);
        let tmp = std::env::temp_dir().join(format!("exec-pool-tick-{}", std::process::id()));
        fs::create_dir_all(&tmp).unwrap();
        let runner = Runner {
            slot,
            lease_secs: 60,
            runtime: tmp.join("runtime"),
            exec_dir: tmp.join("exec"),
            quarantine: tmp.join("pool9.quarantined"),
            off_timer: None,
            open_timer: None,
            grace_secs: (GRACE_SECS, GRACE_SECS),
            arm: None,
            gate_mark: tmp.join("scheduled-gate.lock"),
            limits: RefCell::default(),
        };
        let manifest = Manifest {
            schema_version: SchemaVersion::CURRENT,
            slot: runner.slot.id.clone(),
            attempt_id: claim.attempt.id.clone(),
            lease_epoch: claim.attempt.lease_epoch,
            task: claim.task.clone(),
            session: session_of(&claim),
        };
        thread::sleep(Duration::from_secs(3));
        assert_eq!(pg.status(&waiting.id), "waiting", "nothing else reconciles");
        let stopping = runner.tick(&mut store, &manifest, None, &tmp.join("run"), &mut None);
        assert_eq!(stopping, None);
        assert_eq!(
            pg.status(&waiting.id),
            "queued",
            "the heartbeat of a running turn queues the due timer"
        );
        assert_eq!(pg.status(&claim.attempt.id), "running");
        fs::remove_dir_all(&tmp).unwrap();
    }

    #[test]
    fn a_cancelled_turn_whose_push_failed_keeps_its_transcript_in_review_until_its_owner_cancels_it()
     {
        let pg = Pg::new("settle");
        let mut store = Store::open(&pg.conninfo()).unwrap();
        store.migrate().unwrap();
        let slot = Slot {
            schema_version: SchemaVersion::CURRENT,
            host: "acer-swift".to_owned(),
            id: "pool8".to_owned(),
            state: exec_pool::SlotState::Idle,
            capabilities: std::collections::BTreeSet::new(),
            agents: [Agent::Claude, Agent::None].into(),
            pins: exec_pool::Pins::default(),
            reserved: None,
        };
        let task: TaskSpec = serde_json::from_value(json!({
            "schema_version": 1, "id": "ignored", "idempotency_key": "cli:settle",
            "source": { "repo": "https://github.com/sammasak/nixos-config.git", "rev": "6266701" },
            "command": { "agent": "claude", "argv": ["go", "opus"], "workdir": "pkgs/exec-pool" },
            "capabilities": [], "resource_class": "small", "credential_class": "slot",
            "retry": { "max_attempts": 1 }
        }))
        .unwrap();
        assert!(store.claim(&slot, 60).unwrap().is_none());
        let (task_id, _) = store.start_session(&task, 0).unwrap();
        let claim = store.claim(&slot, 60).unwrap().unwrap();
        let (id, epoch) = (claim.attempt.id.clone(), claim.attempt.lease_epoch);
        store
            .apply(
                &id,
                &Event {
                    epoch,
                    kind: Kind::Start,
                },
                None,
            )
            .unwrap();
        let tmp = std::env::temp_dir().join(format!("exec-pool-settle-{}", std::process::id()));
        let _ = fs::remove_dir_all(&tmp);
        fs::create_dir_all(tmp.join("runtime")).unwrap();
        let body = b"{\"type\":\"user\"}\n";
        fs::write(tmp.join("runtime").join(TRANSCRIPT_OUT), body).unwrap();
        let runner = Runner {
            slot,
            lease_secs: 60,
            runtime: tmp.join("runtime"),
            exec_dir: tmp.join("exec"),
            quarantine: tmp.join("pool8.quarantined"),
            off_timer: None,
            open_timer: None,
            grace_secs: (GRACE_SECS, GRACE_SECS),
            arm: None,
            gate_mark: tmp.join("scheduled-gate.lock"),
            limits: RefCell::default(),
        };
        let manifest = Manifest {
            schema_version: SchemaVersion::CURRENT,
            slot: runner.slot.id.clone(),
            attempt_id: id.clone(),
            lease_epoch: epoch,
            task: claim.task.clone(),
            session: session_of(&claim),
        };
        let result = ExecResult {
            stage: Stage::Run,
            cancelled: true,
            unkept: Some("the park's push: the remote hung up".to_owned()),
            reach: Some(Reach::Ran),
            transcript: Some("-session-cur-work".to_owned()),
            ..ExecResult::begun(&manifest)
        };
        let (to, settled) = runner.finish(&mut store, &manifest, Some(&result), "");
        assert_eq!(
            (to, settled),
            (TurnSettle::Settle(Settle::NeedsReview), true)
        );
        assert_eq!(pg.status(&id), "needs_review", "blocked, its dock kept");
        let kept = |pg: &Pg| -> Vec<Vec<u8>> {
            pg.sql()
                .query("SELECT body FROM transcripts", &[])
                .unwrap()
                .iter()
                .map(|r| r.get(0))
                .collect()
        };
        assert_eq!(
            kept(&pg),
            [body.to_vec()],
            "the settle kept the turn's transcript"
        );
        store.cancel(&task_id).unwrap();
        assert_eq!(
            pg.status(&id),
            "cancelled",
            "its owner settles it once its tree is archived"
        );
        assert_eq!(kept(&pg), [body.to_vec()]);
        fs::remove_dir_all(&tmp).unwrap();
    }

    #[test]
    #[allow(
        clippy::too_many_lines,
        reason = "one slot meeting each agent's limit in turn: each step claims from the state the last left"
    )]
    fn a_limit_parks_or_fails_its_run_and_the_slot_claims_no_task_of_that_agent_until_it_resets() {
        let pg = Pg::new("limit");
        let mut store = Store::open(&pg.conninfo()).unwrap();
        store.migrate().unwrap();
        let slot = Slot {
            schema_version: SchemaVersion::CURRENT,
            host: "acer-swift".to_owned(),
            id: "pool7".to_owned(),
            state: exec_pool::SlotState::Idle,
            capabilities: std::collections::BTreeSet::new(),
            agents: [Agent::Claude, Agent::Codex, Agent::Pi].into(),
            pins: exec_pool::Pins::default(),
            reserved: None,
        };
        let task = |agent: &str, id: &str| -> TaskSpec {
            serde_json::from_value(json!({
                "schema_version": 1, "id": id, "idempotency_key": format!("key-{id}"),
                "source": { "repo": "https://github.com/sammasak/nixos-config.git", "rev": "6266701" },
                "command": { "agent": agent, "argv": ["go"], "workdir": "pkgs/exec-pool",
                             "check": (agent == "pi").then(|| json!({ "cmd": "true", "rounds": 1, "timeout_secs": 60 })) },
                "capabilities": [], "resource_class": "small", "credential_class": "slot",
                "retry": { "max_attempts": 1 }
            }))
            .unwrap()
        };
        assert!(store.claim(&slot, 60).unwrap().is_none());
        let tmp = std::env::temp_dir().join(format!("exec-pool-limit-{}", std::process::id()));
        let _ = fs::remove_dir_all(&tmp);
        fs::create_dir_all(tmp.join("runtime")).unwrap();
        let runner = Runner {
            slot,
            lease_secs: 60,
            runtime: tmp.join("runtime"),
            exec_dir: tmp.join("exec"),
            quarantine: tmp.join("pool7.quarantined"),
            off_timer: None,
            open_timer: None,
            grace_secs: (GRACE_SECS, GRACE_SECS),
            arm: None,
            gate_mark: tmp.join("scheduled-gate.lock"),
            limits: RefCell::default(),
        };
        let now = jiff::Timestamp::now().as_second();
        let claim = |store: &mut Store| {
            let limited = runner.limited_agents(jiff::Timestamp::now().as_second());
            let claim = store.claim_except(&runner.slot, 60, &limited).unwrap()?;
            store
                .apply(
                    &claim.attempt.id,
                    &Event {
                        epoch: claim.attempt.lease_epoch,
                        kind: Kind::Start,
                    },
                    None,
                )
                .unwrap();
            Some(claim)
        };
        let run = |store: &mut Store, claim: &Claim, stdout: &str, stderr: &str| {
            let manifest = Manifest {
                schema_version: SchemaVersion::CURRENT,
                slot: runner.slot.id.clone(),
                attempt_id: claim.attempt.id.clone(),
                lease_epoch: claim.attempt.lease_epoch,
                task: claim.task.clone(),
                session: session_of(claim),
            };
            let result = ExecResult {
                stage: Stage::Run,
                exit_code: Some(0),
                container_active: true,
                reach: Some(Reach::Ran),
                stderr_tail: stderr.to_owned(),
                ..ExecResult::begun(&manifest)
            };
            runner.finish(store, &manifest, Some(&result), stdout)
        };

        let (session, _) = store.start_session(&task("claude", "ignored"), 0).unwrap();
        let turn = claim(&mut store).unwrap();
        let reset = now + 3600;
        let verdict = json!({ "is_error": false, "api_error": true,
                              "result": format!("Claude AI usage limit reached|{reset}") });
        assert_eq!(
            run(&mut store, &turn, &verdict.to_string(), ""),
            (TurnSettle::Park(ParkReason::TurnEnd), true)
        );
        assert_eq!(pg.status(&turn.attempt.id), "waiting");
        let parked = pg
            .sql()
            .query_one(
                "SELECT e.reason, extract(epoch FROM i.due_at)::bigint FROM events e, inbox i \
                 WHERE e.attempt_id = $1 AND e.to_status = 'waiting' AND i.task_id = $2 AND i.kind = 'timer'",
                &[&turn.attempt.id, &session],
            )
            .unwrap();
        assert_eq!(
            (parked.get::<_, String>(0), parked.get::<_, i64>(1)),
            ("waiting_until".to_owned(), reset),
            "the session parks until the reset its limit named"
        );
        assert_eq!(runner.limited_agents(now), [Agent::Claude].into());

        for (agent, id) in [("claude", "c-1"), ("codex", "x-1"), ("pi", "p-1")] {
            store.submit(&task(agent, id)).unwrap();
        }
        let codex = claim(&mut store).unwrap();
        assert_eq!(
            codex.task.id, "x-1",
            "the older claude task waits on its limit"
        );
        let codex_err = "ERROR: You've hit your usage limit. Upgrade to Pro, or try again in 2 hours 5 minutes.";
        assert_eq!(
            run(&mut store, &codex, "done", codex_err),
            (TurnSettle::Settle(Settle::Failed), true),
            "a one-shot that met its limit fails, never succeeds, whatever its exit"
        );
        assert_eq!(pg.status(&codex.attempt.id), "failed");
        let codex_until = runner.limits.borrow()[&Agent::Codex];
        assert!((now + 7500..now + 7520).contains(&codex_until));

        let pi = claim(&mut store).unwrap();
        assert_eq!(pi.task.id, "p-1", "another agent keeps working");
        assert_eq!(
            run(
                &mut store,
                &pi,
                "Error: 429 Too Many Requests (retry-after: 120)",
                ""
            ),
            (TurnSettle::Settle(Settle::Failed), true)
        );
        assert_eq!(pg.status(&pi.attempt.id), "failed");
        assert_eq!(
            runner.limited_agents(now),
            [Agent::Claude, Agent::Codex, Agent::Pi].into()
        );
        assert!(
            claim(&mut store).is_none(),
            "every agent of the slot is limited"
        );
        let held: String = pg
            .sql()
            .query_one(
                "SELECT a.status FROM attempts a WHERE a.task_id = 'c-1'",
                &[],
            )
            .unwrap()
            .get(0);
        assert_eq!(held, "queued", "a limited agent's task stays queued");

        assert_eq!(
            runner.limited_agents(reset),
            [Agent::Codex].into(),
            "claude's and pi's reset"
        );
        store
            .claim_except(&runner.slot, 60, &runner.limited_agents(codex_until))
            .unwrap()
            .filter(|c| c.task.id == "c-1")
            .expect("once its limit resets the slot claims that agent again");
        fs::remove_dir_all(&tmp).unwrap();
    }

    fn native_tool(dir: &Path, fails: &str) -> String {
        use std::os::unix::fs::PermissionsExt as _;
        let tool = dir.join("codex-state");
        fs::write(
            &tool,
            format!(
                "#!/bin/sh\nprintf '%s\\n' \"$*\" >> '{log}'\n[ \"$1\" = '{fails}' ] && exit 1\ncase \"$1\" in\nexport) printf 'native body' ;;\nrestore) cat > '{stdin}' ;;\nesac\nexit 0\n",
                log = dir.join("tool.log").display(),
                stdin = dir.join("restored").display(),
            ),
        )
        .unwrap();
        fs::set_permissions(&tool, fs::Permissions::from_mode(0o700)).unwrap();
        tool.to_str().unwrap().to_owned()
    }

    fn native_dock<'a>(root: &Path, tool: String) -> Dock<'a> {
        let _ = fs::remove_dir_all(root);
        fs::create_dir_all(root.join("runtime")).unwrap();
        let on_host = workspace::Dock::new(root, "pool9");
        let native = on_host.cur().join("home/.exec-pool-codex");
        fs::create_dir_all(&native).unwrap();
        fs::write(native.join("state_5.sqlite"), b"snapshot").unwrap();
        Dock {
            on_host,
            busy: root.join("busy"),
            runtime: root.join("runtime"),
            slot: "pool9",
            cp: String::new(),
            find: String::new(),
            install: String::new(),
            cat: String::new(),
            dtach: String::new(),
            codex_state: tool,
            herdr: None,
            counts: None,
        }
    }

    const NATIVE_ID: &str = "8c9d0d44-37da-4c21-b266-38fdb6e40430";

    fn codex_manifest(native: Option<&str>) -> Manifest {
        serde_json::from_value(json!({
            "schema_version": 1, "slot": "pool9", "attempt_id": "cli-0123456789abcdef.a", "lease_epoch": 3,
            "task": {
                "schema_version": 1, "id": "cli-0123456789abcdef", "idempotency_key": "native",
                "source": {"repo": "https://github.com/sammasak/nixos-config.git", "rev": "6266701"},
                "command": {"agent": "codex", "argv": ["go", "gpt-5"], "workdir": "pkgs/exec-pool"},
                "capabilities": [], "resource_class": "small", "credential_class": "slot",
                "retry": {"max_attempts": 1}
            },
            "session": {"uuid": "u", "input": "go", "upto": 0, "native_session": native}
        }))
        .unwrap()
    }

    fn tool_calls(dir: &Path) -> Vec<String> {
        fs::read_to_string(dir.join("tool.log"))
            .unwrap_or_default()
            .lines()
            .map(|l| l.split(" --home ").next().unwrap().to_owned())
            .collect()
    }

    #[test]
    fn native_state_input_that_is_a_link_is_refused() {
        let dir = std::env::temp_dir().join(format!("exec-pool-input-link-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let err = File::create(dir.join("stderr")).unwrap();
        fs::write(dir.join("bundle"), b"parked bundle").unwrap();
        std::os::unix::fs::symlink(dir.join("bundle"), dir.join("link")).unwrap();
        let native = Native {
            tool: native_tool(&dir, "none"),
            home: dir.join("home"),
        };
        let restore = |input: &str| {
            native.call(
                "restore",
                Some(NATIVE_ID),
                (Some(&dir.join(input)), &dir.join("out"), &err),
            )
        };
        assert!(restore("link").is_err());
        assert!(!dir.join("restored").exists());
        restore("bundle").unwrap();
        assert_eq!(fs::read(dir.join("restored")).unwrap(), b"parked bundle");
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn a_held_native_home_is_kept_and_reported_when_the_guest_stop_fails() {
        let root = std::env::temp_dir().join(format!("exec-pool-hold-{}", std::process::id()));
        let dock = native_dock(&root, String::new());
        let m = codex_manifest(None);
        let mut result = ExecResult::begun(&m);
        let held = dock.hold_native(&m, || Ok(()), &mut result).unwrap();
        assert!(result.native_stopped);
        assert_eq!(
            held,
            root.join("native-state/pool9")
                .join(m.run_dir())
                .join("home")
        );
        assert_eq!(fs::read(held.join("state_5.sqlite")).unwrap(), b"snapshot");

        let dock = native_dock(&root, String::new());
        let e = dock
            .hold_native(&m, || Err("unit still active".to_owned()), &mut result)
            .unwrap_err();
        assert!(!result.native_stopped);
        assert!(
            e.starts_with("unit still active; native state retained at "),
            "{e}"
        );
        assert!(e.ends_with("guest must remain quarantined"), "{e}");

        let dock = native_dock(&root, String::new());
        fs::remove_dir_all(dock.on_host.cur().join("home/.exec-pool-codex")).unwrap();
        let e = dock.hold_native(&m, || Ok(()), &mut result).unwrap_err();
        assert!(result.native_stopped);
        assert!(
            e.contains("native state remains in the stopped dock"),
            "{e}"
        );
        let e = dock
            .hold_native(&m, || Err("stop".to_owned()), &mut result)
            .unwrap_err();
        assert!(e.ends_with("guest shutdown is unverified"), "{e}");
        fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn a_native_archive_needs_a_verified_stop_a_clean_end_and_one_identity() {
        let root = std::env::temp_dir().join(format!("exec-pool-archive-{}", std::process::id()));
        let tool = native_tool(&std::env::temp_dir(), "none");
        let m = codex_manifest(Some(NATIVE_ID));
        let refused = |change: &dyn Fn(&mut ExecResult), why: &str| {
            let dock = native_dock(&root, tool.clone());
            let mut result = ExecResult::begun(&m);
            let held = dock.hold_native(&m, || Ok(()), &mut result).unwrap();
            result.exit_code = Some(0);
            result.native_session = Some(NATIVE_ID.to_owned());
            change(&mut result);
            let run = root.join("run");
            fs::create_dir_all(&run).unwrap();
            let err = File::create(run.join("stderr")).unwrap();
            let e = dock
                .archive_native(&m, &held, (&run, &err), &result)
                .unwrap_err();
            assert!(e.contains(why), "{e}");
            assert!(
                held.join("state_5.sqlite").exists(),
                "the hold stays: {why}"
            );
            assert!(!run.join(NATIVE_DIR).join(NATIVE_BODY).exists());
        };
        refused(
            &|r| r.native_stopped = false,
            "requires stopped guest writers",
        );
        refused(&|r| r.exit_code = Some(130), "interrupted harness exit");
        refused(&|r| r.native_session = None, "identity was not verified");
        refused(
            &|r| r.native_session = Some("0b1c2d3e-0000-4000-8000-000000000000".to_owned()),
            "changed identity",
        );
        fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn a_native_archive_exports_the_stopped_home_then_drops_the_hold_or_keeps_it_on_failure() {
        let root = std::env::temp_dir().join(format!("exec-pool-export-ok-{}", std::process::id()));
        let tools = std::env::temp_dir().join(format!("exec-pool-tools-{}", std::process::id()));
        fs::create_dir_all(&tools).unwrap();
        let m = codex_manifest(Some(NATIVE_ID));
        let archive = |fails: &str| {
            let dock = native_dock(&root, native_tool(&tools, fails));
            let mut result = ExecResult::begun(&m);
            let held = dock.hold_native(&m, || Ok(()), &mut result).unwrap();
            result.exit_code = Some(0);
            result.native_session = Some(NATIVE_ID.to_owned());
            let run = root.join("run");
            fs::create_dir_all(&run).unwrap();
            let err = File::create(run.join("stderr")).unwrap();
            (
                dock.archive_native(&m, &held, (&run, &err), &result),
                held,
                run,
            )
        };
        let (done, held, run) = archive("none");
        done.unwrap();
        assert_eq!(
            fs::read(run.join(NATIVE_DIR).join(NATIVE_BODY)).unwrap(),
            b"native body"
        );
        assert!(!held.exists() && !held.parent().unwrap().exists());
        assert!(root.join("native-state/pool9").is_dir());
        assert_eq!(tool_calls(&tools), ["export"]);

        let _ = fs::remove_file(tools.join("tool.log"));
        let (failed, held, _) = archive("export");
        assert!(failed.unwrap_err().contains("native export"));
        assert_eq!(fs::read(held.join("state_5.sqlite")).unwrap(), b"snapshot");
        fs::remove_dir_all(&root).unwrap();
        fs::remove_dir_all(&tools).unwrap();
    }

    #[test]
    fn a_restore_feeds_the_parked_state_to_the_helper_then_configures() {
        let root = std::env::temp_dir().join(format!("exec-pool-restore-{}", std::process::id()));
        let tools = std::env::temp_dir().join(format!("exec-pool-rtools-{}", std::process::id()));
        fs::create_dir_all(&tools).unwrap();
        let run = |m: &Manifest, fails: &str| {
            let _ = fs::remove_file(tools.join("tool.log"));
            let dock = native_dock(&root, native_tool(&tools, fails));
            let run = root.join("run");
            fs::create_dir_all(&run).unwrap();
            let err = File::create(run.join("stderr")).unwrap();
            (dock.restore_native_home(m, (&run, &err)), dock)
        };
        let (fresh, _) = run(&codex_manifest(None), "none");
        fresh.unwrap();
        assert_eq!(tool_calls(&tools), ["configure"]);

        let parked = codex_manifest(Some(NATIVE_ID));
        let (missing, _) = run(&parked, "none");
        assert!(missing.is_err(), "no parked state beside the manifest");
        assert!(tool_calls(&tools).is_empty());

        let dock = native_dock(&root, native_tool(&tools, "none"));
        fs::write(dock.runtime.join(NATIVE_IN), b"parked bundle").unwrap();
        let run_dir = root.join("run");
        fs::create_dir_all(&run_dir).unwrap();
        let err = File::create(run_dir.join("stderr")).unwrap();
        let _ = fs::remove_file(tools.join("tool.log"));
        dock.restore_native_home(&parked, (&run_dir, &err)).unwrap();
        assert_eq!(tool_calls(&tools), ["restore", "configure"]);
        assert!(
            fs::read_to_string(tools.join("tool.log"))
                .unwrap()
                .contains(&format!("--thread-id {NATIVE_ID}"))
        );
        assert_eq!(fs::read(tools.join("restored")).unwrap(), b"parked bundle");

        let dock = native_dock(&root, native_tool(&tools, "restore"));
        fs::write(dock.runtime.join(NATIVE_IN), b"parked bundle").unwrap();
        fs::create_dir_all(&run_dir).unwrap();
        let err = File::create(run_dir.join("stderr")).unwrap();
        let _ = fs::remove_file(tools.join("tool.log"));
        assert!(dock.restore_native_home(&parked, (&run_dir, &err)).is_err());
        assert_eq!(
            tool_calls(&tools),
            ["restore"],
            "nothing configured over a failed restore"
        );
        fs::remove_dir_all(&root).unwrap();
        fs::remove_dir_all(&tools).unwrap();
    }

    #[test]
    fn a_native_guest_stop_counts_only_once_the_unit_is_inactive_and_its_cgroup_empty() {
        let root = std::env::temp_dir().join(format!("exec-pool-stop-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let cgroup = root.join("container@pool9.service");
        fs::create_dir_all(cgroup.join("payload/sub")).unwrap();
        fs::write(cgroup.join("cgroup.procs"), "").unwrap();
        fs::write(cgroup.join("payload/cgroup.procs"), "").unwrap();
        fs::write(cgroup.join("payload/sub/cgroup.procs"), "").unwrap();
        let unit = "container@pool9.service";
        let calls = std::cell::RefCell::new(Vec::new());
        let ctl = |state: &'static str, stop_fails: bool| {
            let calls = &calls;
            move |args: &[&str]| {
                calls.borrow_mut().push(args.join(" "));
                match args[0] {
                    "stop" if stop_fails => Err("systemctl stop: failed".to_owned()),
                    "stop" => Ok(String::new()),
                    _ => Ok(format!("{state}\n")),
                }
            }
        };
        stop_writers(&ctl("inactive", false), unit, &cgroup).unwrap();
        assert_eq!(
            calls.take(),
            [
                format!("stop {unit}"),
                format!("show -p ActiveState --value {unit}")
            ]
        );
        assert_eq!(
            stop_writers(&ctl("inactive", true), unit, &cgroup),
            Err("systemctl stop: failed".to_owned())
        );
        assert_eq!(calls.take().len(), 1, "no state read after a failed stop");
        assert!(
            stop_writers(&ctl("deactivating", false), unit, &cgroup)
                .unwrap_err()
                .contains("could not be verified")
        );
        fs::write(cgroup.join("payload/sub/cgroup.procs"), "4242\n").unwrap();
        assert!(
            stop_writers(&ctl("inactive", false), unit, &cgroup)
                .unwrap_err()
                .contains("survived its stop")
        );
        fs::remove_dir_all(&cgroup).unwrap();
        stop_writers(&ctl("inactive", false), unit, &cgroup).unwrap();
        fs::remove_dir_all(&root).unwrap();
    }

    #[test]
    fn a_turn_closed_idle_ended_cleanly_whatever_its_close_exited_but_a_stopped_one_keeps_its_exit()
    {
        assert_eq!(closed_turn_exit(true, false, Some(130)), Some(0));
        assert_eq!(closed_turn_exit(true, false, None), Some(0));
        assert_eq!(closed_turn_exit(true, true, Some(130)), Some(130));
        assert_eq!(closed_turn_exit(false, false, Some(130)), Some(130));
        assert_eq!(closed_turn_exit(false, false, None), None);
    }

    fn native_turn<'a>(
        herdr: &'a Herdr,
        dir: &'a Path,
        err: &'a File,
        tool: String,
    ) -> PaneTurn<'a> {
        PaneTurn {
            herdr,
            unit: ("pool9", "unit"),
            label: String::new(),
            name: String::new(),
            home: dir,
            uuid: "test",
            agent: Agent::Codex,
            native: Some(Native {
                tool,
                home: dir.join("codex-home"),
            }),
            native_id: Some(NATIVE_ID.to_owned()),
            native_transcript: None,
            native_children: Vec::new(),
            native_wrote: false,
            native_io: (dir, err),
            native_read: (None, false, 0),
            input: "",
            hint: dir.join("hint"),
            grace_secs: 60,
            phase: Phase::Watch("w1:p1".into()),
            started: Instant::now(),
            since: SystemTime::now(),
            polled: None,
            last: Watch::Busy,
            lost: None,
            watch: Some(pane::TurnWatch::new(1)),
            from: None,
            upto: 0,
            idle: false,
            written: None,
            ended: false,
            opened: Vec::new(),
        }
    }

    fn reading_tool(dir: &Path, outcome: &str) -> String {
        use std::os::unix::fs::PermissionsExt as _;
        let tool = dir.join("reader");
        let count = dir.join("reads");
        fs::write(
            &tool,
            format!("#!/bin/sh\nprintf x >> '{}'\n{outcome}\n", count.display()),
        )
        .unwrap();
        fs::set_permissions(&tool, fs::Permissions::from_mode(0o700)).unwrap();
        tool.to_str().unwrap().to_owned()
    }

    fn reads(dir: &Path) -> usize {
        fs::read(dir.join("reads")).map_or(0, |r| r.len())
    }

    #[test]
    fn a_native_read_that_fails_keeps_the_turn_until_it_fails_five_times_in_a_row() {
        let dir =
            std::env::temp_dir().join(format!("exec-pool-native-misses-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let err = File::create(dir.join("stderr")).unwrap();
        let settled = r#"printf '%s' '{"result":{"agents":[{"pane_id":"w1:p1","agent_status":"idle","state_change_seq":1}]}}'"#;
        let (herdr, _) = fake_listing("native-misses", false, ":", settled);
        let note = |_: &str, _: &dyn std::fmt::Display| {};
        let mut turn = native_turn(&herdr, &dir, &err, reading_tool(&dir, "exit 1"));
        for _ in 1..NATIVE_MISSES {
            assert_eq!(turn.step(&note), Watch::Busy);
        }
        assert_eq!(turn.native_read.2, NATIVE_MISSES - 1);
        let reading = format!(
            "printf '%s' '{}'",
            json!({"native_session": NATIVE_ID, "transcript": "", "children": []})
        );
        turn.native = Some(Native {
            tool: reading_tool(&dir, &reading),
            home: dir.join("codex-home"),
        });
        assert_ne!(turn.step(&note), Watch::Stop);
        assert_eq!(
            turn.native_read.2, 0,
            "a read that succeeds clears the count"
        );
        turn.native = Some(Native {
            tool: reading_tool(&dir, "exit 1"),
            home: dir.join("codex-home"),
        });
        for _ in 1..NATIVE_MISSES {
            assert_eq!(turn.step(&note), Watch::Busy);
        }
        assert_eq!(turn.step(&note), Watch::Stop);
        assert_eq!(reads(&dir), 2 * usize::try_from(NATIVE_MISSES).unwrap());
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn a_working_codex_agents_native_state_is_read_at_most_every_native_poll() {
        let dir =
            std::env::temp_dir().join(format!("exec-pool-native-poll-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let err = File::create(dir.join("stderr")).unwrap();
        let working = r#"printf '%s' '{"result":{"agents":[{"pane_id":"w1:p1","agent_status":"working","state_change_seq":1}]}}'"#;
        let (herdr, _) = fake_listing("native-poll", false, ":", working);
        let note = |_: &str, _: &dyn std::fmt::Display| {};
        let reading = format!(
            "printf '%s' '{}'",
            json!({"native_session": NATIVE_ID, "transcript": "", "children": []})
        );
        let mut turn = native_turn(&herdr, &dir, &err, reading_tool(&dir, &reading));
        turn.step(&note);
        turn.step(&note);
        assert_eq!(
            reads(&dir),
            1,
            "a working agent is read once per NATIVE_POLL"
        );
        turn.native_read.0 = Some(Instant::now().checked_sub(NATIVE_POLL).unwrap());
        turn.step(&note);
        assert_eq!(reads(&dir), 2);
        let settled = r#"printf '%s' '{"result":{"agents":[{"pane_id":"w1:p1","agent_status":"idle","state_change_seq":1}]}}'"#;
        let (idle, _) = fake_listing("native-poll-idle", false, ":", settled);
        turn.herdr = &idle;
        turn.step(&note);
        turn.step(&note);
        assert_eq!(reads(&dir), 4, "a settled agent is read on every poll");
        fs::remove_dir_all(&dir).unwrap();
    }
}
