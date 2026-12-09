//! The check lane (#1208): one command of a repository at a commit, run with no agent in the slot its capabilities
//! name, and what it returned as a gate record devenv-platform's `gate:verify` reads.

use std::collections::BTreeSet;
use std::ffi::OsString;
use std::path::{Path, PathBuf};

use jiff::Timestamp;
use serde_json::{Value, json};

use crate::{Agent, Command, Pins, RelPath, RetryPolicy, SchemaVersion, Source, TaskSpec};

/// The longest `--timeout`; the slot's own `homelab.execPool.timeoutSecs` stops the run first when it is shorter.
pub const MAX_TIMEOUT_SECS: u64 = 86_400;
/// The SHA-256 of no input: `gate:verify`'s inputs digest of a checkout without ignored lock or override files, as
/// the lane's fresh clone is.
pub const NO_INPUTS: &str = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855";
const GATE_BYTES: usize = 64;
const SETTLED: [&str; 4] = ["succeeded", "failed", "needs_review", "cancelled"];

/// A check as submitted: the repository by its URL and by `gate:verify`'s slug of it, the 40-hex head, the gate it is
/// recorded under and the argv the slot runs, its timeout first.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct GateCheck {
    pub repo: String,
    pub slug: String,
    pub head: String,
    pub gate: String,
    pub argv: Vec<String>,
}

impl GateCheck {
    /// The check of `gate` at `head`: `devenv tasks run GATE`, or `command` under a gate named `check:...`, stopped by
    /// coreutils `timeout` after `timeout_secs` (exit 124).
    ///
    /// # Errors
    /// The first input refused, named: a repository with no slug, a head that is not 40 lowercase hex, a gate that is
    /// not a task name, a command of its own under a gate outside `check:`, a timeout out of 1 to [`MAX_TIMEOUT_SECS`].
    pub fn new(
        repo: &str,
        head: &str,
        gate: &str,
        timeout_secs: u64,
        command: &[String],
    ) -> Result<Self, String> {
        if !repo.starts_with("https://") {
            return Err(format!(
                "--repo {repo:?} is not an https:// URL, the one the queue takes"
            ));
        }
        let slug = slug(repo).ok_or_else(|| {
            format!("--repo {repo:?} names no host/owner/repo of a-z, 0-9, '.', '_' and '-'")
        })?;
        if head.len() != 40 || !head.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')) {
            return Err(format!("--rev {head:?} is not a 40-hex lowercase commit"));
        }
        if !gate_name(gate) {
            return Err(format!(
                "--gate {gate:?} is not a task name (a-z, 0-9 and -, parts joined by ':', from a letter, at most {GATE_BYTES})"
            ));
        }
        if !command.is_empty() && !gate.starts_with("check:") {
            return Err(format!(
                "--gate {gate:?}: a command of your own records under check:NAME, so no record claims a gate task that did not run"
            ));
        }
        if !(1..=MAX_TIMEOUT_SECS).contains(&timeout_secs) {
            return Err(format!("--timeout must be 1 to {MAX_TIMEOUT_SECS} seconds"));
        }
        let default = ["devenv", "tasks", "run", gate].map(str::to_owned);
        let command = if command.is_empty() {
            default.as_slice()
        } else {
            command
        };
        let argv = ["timeout", "--kill-after=30", &timeout_secs.to_string()]
            .into_iter()
            .map(str::to_owned)
            .chain(command.iter().cloned())
            .collect();
        Ok(Self {
            repo: repo.to_owned(),
            slug,
            head: head.to_owned(),
            gate: gate.to_owned(),
            argv,
        })
    }

    /// The one-attempt agentless task that runs it in `workdir` on a slot offering every one of `requires`.
    #[must_use]
    pub fn task(&self, workdir: RelPath, requires: BTreeSet<String>, key: String) -> TaskSpec {
        TaskSpec {
            schema_version: SchemaVersion::CURRENT,
            id: "cli".to_owned(),
            idempotency_key: key,
            source: Source {
                repo: self.repo.clone(),
                rev: self.head.clone(),
            },
            command: Command {
                agent: Agent::None,
                argv: self.argv.clone(),
                workdir,
                check: None,
                allowed_files: Vec::new(),
            },
            capabilities: requires,
            resource_class: "small".to_owned(),
            credential_class: "slot".to_owned(),
            retry: RetryPolicy { max_attempts: 1 },
            pins: Pins::default(),
            quota: None,
        }
    }

    /// The gate record of the task's result (`Store::result`) and events (`Store::task`'s), as `gate:record` writes
    /// one and with the run's host, seconds from its start to its settle, outcome and a log pointer; `None` before
    /// the runner recorded a result. Its `exit` is the command's, null when it had none (a signal) or when it
    /// exited 0 but the task did not settle succeeded (the slot's own time limit stopped it).
    #[must_use]
    pub fn record(&self, shown: &Value, events: &[Value], now: Timestamp) -> Option<Value> {
        let result = shown.get("result").filter(|r| r.is_object())?;
        let task = shown.get("task").and_then(Value::as_str)?;
        let started = events.iter().rposition(|e| e["to"] == "running");
        let settled = started.and_then(|i| {
            events
                .iter()
                .skip(i)
                .find(|e| e["to"].as_str().is_some_and(|s| SETTLED.contains(&s)))
        });
        let at = |e: &Value| e["at"].as_str().and_then(|s| s.parse::<Timestamp>().ok());
        let seconds = started
            .and_then(|i| Some((at(events.get(i)?)?, at(settled?)?)))
            .map(|(from, to)| to.duration_since(from).as_secs());
        let status = shown.get("status").and_then(Value::as_str);
        let exit = match (&result["exit_code"], status) {
            (code, _) if code != &json!(0) => code.clone(),
            (code, Some("succeeded")) => code.clone(),
            _ => Value::Null,
        };
        Some(json!({
            "schema_version": 1,
            "kind": "gate-record",
            "repo": self.slug,
            "head": self.head,
            "gate": self.gate,
            "exit": exit,
            "status": status,
            "host": started.and_then(|i| events.get(i)).map_or(&Value::Null, |e| &e["host"]),
            "recorded_at": now.strftime("%Y-%m-%dT%H:%M:%SZ").to_string(),
            "seconds": seconds,
            "outcome": result["outcome"],
            "task": task,
            "attempt": shown["attempt"],
            "log": format!("exec-pool logs {task}"),
            "lane": "exec-pool",
            "argv": self.argv,
            "workdir": shown["workdir"],
            "inputs": { "digest": NO_INPUTS, "files": [] },
        }))
    }

    /// Where `gate:verify` looks for it under `records`: `<slug>/<head>/<gate, ':' as '_'>.json`.
    #[must_use]
    pub fn path(&self, records: &Path) -> PathBuf {
        records
            .join(&self.slug)
            .join(&self.head)
            .join(format!("{}.json", self.gate.replace(':', "_")))
    }
}

/// `gate:verify`'s records directory: `$XDG_STATE_HOME`, else `$HOME/.local/state`, then
/// `devenv-platform/gate-records`; `None` unless that is absolute.
#[must_use]
pub fn records_dir(state: Option<OsString>, home: Option<OsString>) -> Option<PathBuf> {
    let base = match state.filter(|s| !s.is_empty()) {
        Some(s) => PathBuf::from(s),
        None => PathBuf::from(home?).join(".local/state"),
    };
    Some(base.join("devenv-platform/gate-records")).filter(|d| d.is_absolute())
}

/// The repository as devenv-platform's `repo_slug` names its origin.
///
/// `host/owner/repo` lower-cased with scheme, user and `.git` dropped; `None` for one with an empty, `.` or `..` part,
/// a character out of a-z, 0-9, `.`, `_` and `-`, or fewer than two parts.
#[must_use]
pub fn slug(repo: &str) -> Option<String> {
    let rest = match repo.split_once("://") {
        Some((scheme, rest))
            if !scheme.is_empty()
                && scheme.bytes().all(|b| b.is_ascii_lowercase() || b == b'+') =>
        {
            rest
        }
        _ => repo,
    };
    let rest = rest
        .split_once('@')
        .map_or(rest, |(_, r)| r)
        .replacen(':', "/", 1);
    let rest = rest.strip_suffix('/').unwrap_or(&rest);
    let rest = rest
        .strip_suffix(".git")
        .unwrap_or(rest)
        .trim_end_matches('/');
    let slug = rest.to_ascii_lowercase();
    let parts: Vec<&str> = slug.split('/').collect();
    (parts.len() >= 2
        && parts.iter().all(|p| {
            !matches!(*p, "" | "." | "..")
                && p.bytes()
                    .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b"._-".contains(&b))
        }))
    .then_some(slug)
}

fn gate_name(gate: &str) -> bool {
    gate.len() <= GATE_BYTES
        && gate.starts_with(|c: char| c.is_ascii_lowercase())
        && gate.split(':').all(|p| {
            !p.is_empty()
                && p.bytes()
                    .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
        })
}

#[cfg(test)]
mod tests {
    #![allow(
        clippy::unwrap_used,
        clippy::indexing_slicing,
        reason = "a failure is the test failing"
    )]

    use super::*;

    const HEAD: &str = "881f311ff728f31921f3b7247a467d7a38a70ad1";

    fn check(repo: &str, head: &str, gate: &str, secs: u64) -> Result<GateCheck, String> {
        GateCheck::new(repo, head, gate, secs, &[])
    }

    #[test]
    fn a_repository_is_named_as_gate_verify_names_its_origin() {
        for (url, want) in [
            (
                "https://github.com/sammasak/nixos-config",
                "github.com/sammasak/nixos-config",
            ),
            (
                "https://github.com/Sammasak/nixos-config.git",
                "github.com/sammasak/nixos-config",
            ),
            (
                "git@github.com:sammasak/nixos-config.git",
                "github.com/sammasak/nixos-config",
            ),
            (
                "ssh://git@github.com/sammasak/nixos-config/",
                "github.com/sammasak/nixos-config",
            ),
            (
                "git+ssh://git@github.com/sammasak/skills",
                "github.com/sammasak/skills",
            ),
            (
                "http://127.0.0.1:4102/sammasak/nixos-config",
                "127.0.0.1/4102/sammasak/nixos-config",
            ),
        ] {
            assert_eq!(slug(url).as_deref(), Some(want), "{url}");
        }
        for url in [
            "",
            "nixos-config",
            "https://github.com/../etc",
            "https://github.com//x",
            "https://github.com/a b/c",
            "https://github.com/a/c\n",
            "https://github.com/ä/c",
        ] {
            assert_eq!(slug(url), None, "{url:?}");
        }
    }

    #[test]
    fn head_gate_and_timeout_are_bounded() {
        let repo = "https://github.com/sammasak/nixos-config";
        assert!(check(repo, HEAD, "nixos:qa-push-test", 1).is_ok());
        assert!(check(repo, HEAD, "nixos:qa-push-test", MAX_TIMEOUT_SECS).is_ok());
        assert!(check(repo, HEAD, "a", 60).is_ok());
        let upper = HEAD.to_ascii_uppercase();
        let long = "a".repeat(GATE_BYTES + 1);
        for (head, gate, secs, refused) in [
            ("", "g", 60, "--rev"),
            ("881f311", "g", 60, "--rev"),
            (upper.as_str(), "g", 60, "--rev"),
            (HEAD, "", 60, "--gate"),
            (HEAD, "nixos:", 60, "--gate"),
            (HEAD, "Nixos:qa", 60, "--gate"),
            (HEAD, "nixos:qa/../x", 60, "--gate"),
            (HEAD, long.as_str(), 60, "--gate"),
            (HEAD, "g", 0, "--timeout"),
            (HEAD, "g", MAX_TIMEOUT_SECS + 1, "--timeout"),
        ] {
            let e = check(repo, head, gate, secs).unwrap_err();
            assert!(e.starts_with(refused), "{head} {gate} {secs}: {e}");
        }
    }

    #[test]
    fn the_command_runs_under_its_timeout_and_defaults_to_the_gates_task() {
        let repo = "https://github.com/sammasak/nixos-config";
        let c = check(repo, HEAD, "nixos:qa-push-test", 900).unwrap();
        assert_eq!(
            c.argv,
            [
                "timeout",
                "--kill-after=30",
                "900",
                "devenv",
                "tasks",
                "run",
                "nixos:qa-push-test"
            ]
        );
        let own = ["python3".to_owned(), "scripts/test-qa-push.py".to_owned()];
        assert!(
            GateCheck::new(repo, HEAD, "nixos:qa", 60, &own)
                .unwrap_err()
                .starts_with("--gate")
        );
        assert!(
            GateCheck::new(
                "git@github.com:sammasak/nixos-config.git",
                HEAD,
                "qa",
                60,
                &[]
            )
            .unwrap_err()
            .starts_with("--repo")
        );
        let c = GateCheck::new(repo, HEAD, "check:qa-push", 60, &own).unwrap();
        assert_eq!(c.argv[3..], own);
        let t = c.task(
            RelPath::try_from(".".to_owned()).unwrap(),
            BTreeSet::from(["host-msi-ms7758".to_owned()]),
            "k".to_owned(),
        );
        assert_eq!(t.command.agent, Agent::None);
        assert_eq!(t.source.rev, HEAD);
        assert!(t.validate(&t.capabilities).is_ok());
        assert_eq!(
            c.path(Path::new("/r")),
            Path::new("/r/github.com/sammasak/nixos-config")
                .join(HEAD)
                .join("check_qa-push.json")
        );
    }

    #[test]
    fn the_records_directory_is_gate_verifys_and_absolute() {
        let d =
            |s: Option<&str>, h: Option<&str>| records_dir(s.map(Into::into), h.map(Into::into));
        assert_eq!(
            d(Some("/s"), Some("/h")),
            Some(PathBuf::from("/s/devenv-platform/gate-records"))
        );
        assert_eq!(
            d(Some(""), Some("/h")),
            Some(PathBuf::from(
                "/h/.local/state/devenv-platform/gate-records"
            ))
        );
        assert_eq!(d(None, None), None);
        assert_eq!(d(None, Some("rel")), None);
        assert_eq!(d(Some("rel"), Some("/h")), None);
    }

    #[test]
    fn a_result_becomes_a_record_with_its_host_seconds_and_log() {
        let c = check(
            "https://github.com/sammasak/nixos-config",
            HEAD,
            "nixos:x",
            60,
        )
        .unwrap();
        let now: Timestamp = "2026-12-07T09:00:00Z".parse().unwrap();
        let events = [
            json!({ "at": "2026-12-07T08:00:00+01:00", "to": "queued", "host": null }),
            json!({ "at": "2026-12-07T08:30:00+01:00", "to": "running", "host": "msi-ms7758" }),
            json!({ "at": "2026-12-07T08:31:05.5+01:00", "to": "failed", "host": "msi-ms7758" }),
        ];
        let mut shown = json!({ "task": "t1", "attempt": "t1.a", "result": null });
        assert_eq!(c.record(&shown, &events, now), None);
        shown["result"] = json!({ "outcome": "failed", "exit_code": 124 });
        let r = c.record(&shown, &events, now).unwrap();
        assert_eq!(r["kind"], "gate-record");
        assert_eq!(r["repo"], "github.com/sammasak/nixos-config");
        assert_eq!((&r["exit"], &r["seconds"]), (&json!(124), &json!(65)));
        assert_eq!(r["host"], "msi-ms7758");
        assert_eq!(r["log"], "exec-pool logs t1");
        assert_eq!(r["recorded_at"], "2026-12-07T09:00:00Z");
        assert_eq!(r["inputs"]["digest"], NO_INPUTS);
        assert_eq!(r["argv"], json!(c.argv));
        let r = c.record(&shown, &events[..1], now).unwrap();
        assert_eq!((&r["host"], &r["seconds"]), (&Value::Null, &Value::Null));
        shown["result"] = json!({ "outcome": "succeeded", "exit_code": 0 });
        shown["status"] = json!("needs_review");
        let mut later = events.to_vec();
        later.push(json!({ "at": "2026-12-07T10:00:00+01:00", "to": "failed", "host": null }));
        let r = c.record(&shown, &later, now).unwrap();
        assert_eq!(
            r["exit"],
            Value::Null,
            "exit 0 at a settle that did not succeed is no pass"
        );
        assert_eq!(r["seconds"], 65, "up to the first settle after the run");
        shown["status"] = json!("succeeded");
        assert_eq!(c.record(&shown, &later, now).unwrap()["exit"], 0);
    }
}
