//! The shipper's only door to GitHub.
//!
//! Every read and write ends in one of three outcomes: done, refused by GitHub (a 4xx, with its status and message)
//! or unknown (a 5xx, a timeout, a killed `gh`, output that does not parse). An unknown write is never retried blind:
//! the caller reads what happened first, as [`merge_reconciled`] does for a merge. Only the repositories given at
//! construction are called; any other is refused before a call.

use std::collections::BTreeSet;
use std::fmt::{self, Write as _};
use std::io::{Read as _, Write as _};
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};

use serde_json::{Value, json};

/// A write's outcome.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Write {
    /// GitHub answered 2xx.
    Done,
    /// GitHub answered 4xx: a merge's 405 (not mergeable) and 409 (the head moved) among them. Not retried.
    Refused { status: u16, message: String },
    /// No answer to trust: a 5xx, a timeout, a killed `gh` or output that does not parse. Read before acting again.
    Unknown(String),
}

/// Why a read has no value.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Failure {
    Refused { status: u16, message: String },
    Unknown(String),
}

pub type Read<T> = Result<T, Failure>;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Pr {
    pub number: u64,
    pub state: String,
    pub merged: bool,
    pub head_sha: String,
    pub head_ref: String,
    pub mergeable: Option<bool>,
    pub mergeable_state: String,
    pub labels: Vec<String>,
    pub body: String,
    pub additions: u64,
    pub deletions: u64,
}

/// A pull request's changed paths and line counts, every page read.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PrFiles {
    pub files: Vec<String>,
    pub additions: u64,
    pub deletions: u64,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Issue {
    pub number: u64,
    pub state: String,
    pub title: String,
    pub labels: Vec<String>,
    /// GitHub lists pull requests among issues; this one is one.
    pub pull_request: bool,
}

/// What the shipper reads from and writes to GitHub. `repo` is `owner/name`.
pub trait GitHub {
    /// The newest pull request whose head is `branch` in `repo` itself (a fork's is ignored), open or not.
    ///
    /// # Errors
    /// [`Failure`] when GitHub refused or did not answer.
    fn pr_for_branch(&self, repo: &str, branch: &str) -> Read<Option<Pr>>;
    /// # Errors
    /// [`Failure`] when GitHub refused or did not answer.
    fn pr(&self, repo: &str, n: u64) -> Read<Pr>;
    /// # Errors
    /// [`Failure`] when GitHub refused or did not answer.
    fn pr_files(&self, repo: &str, n: u64) -> Read<PrFiles>;
    /// Whether a comment on `n` contains `marker`, paging until found or exhausted.
    ///
    /// # Errors
    /// [`Failure`] when GitHub refused or did not answer.
    fn comments_with_marker(&self, repo: &str, n: u64, marker: &str) -> Read<bool>;
    fn post_comment(&self, repo: &str, n: u64, body: &str) -> Write;
    /// Merges `n` with a merge commit, only while its head is `sha`.
    fn merge(&self, repo: &str, n: u64, sha: &str) -> Write;
    /// # Errors
    /// [`Failure`] when GitHub refused or did not answer.
    fn issue(&self, repo: &str, n: u64) -> Read<Issue>;
    /// Adds and removes labels, then closes the issue when `close`; the first call that is not done ends it.
    fn set_issue(
        &self,
        repo: &str,
        n: u64,
        labels_add: &[&str],
        labels_remove: &[&str],
        close: bool,
    ) -> Write;
    /// The open issues and pull requests carrying `label`.
    ///
    /// # Errors
    /// [`Failure`] when GitHub refused or did not answer.
    fn issues_labelled(&self, repo: &str, label: &str) -> Read<Vec<Issue>>;
}

/// A merge whose outcome is unknown is followed by a read of the pull request, never by a second merge: merged is
/// done, anything else stays unknown for the caller to look at.
#[must_use]
pub fn merge_reconciled(gh: &impl GitHub, repo: &str, n: u64, sha: &str) -> Write {
    match gh.merge(repo, n, sha) {
        Write::Unknown(why) => match gh.pr(repo, n) {
            Ok(pr) if pr.merged => Write::Done,
            Ok(pr) => Write::Unknown(format!(
                "{why}; read back: not merged, state {}, head {}",
                pr.state, pr.head_sha
            )),
            Err(e) => Write::Unknown(format!("{why}; read back failed: {e:?}")),
        },
        other => other,
    }
}

/// The last line of every comment the shipper posts, so a repeat is found by reading.
#[must_use]
pub fn marker(kind: &str, task: &str, head: &str) -> String {
    format!("<!-- exec-pool-ship kind={kind} task={task} head={head} -->")
}

/// The `oauth_token` under `github.com:` in a gh `hosts.yml`, by the rule `githubTokenFromHosts` in
/// `modules/workers/default.nix` applies: a line starting without a space opens a host's block; trailing whitespace is
/// dropped. None for a keyring login, which stores no token there.
#[must_use]
pub fn token_from_hosts_yml(text: &str) -> Option<String> {
    let mut github = false;
    for line in text.lines() {
        if !line.starts_with(' ') {
            github = line.trim_end() == "github.com:";
            continue;
        }
        if github {
            if let Some(rest) = line.trim_start_matches(' ').strip_prefix("oauth_token:") {
                let token = rest.trim();
                return (!token.is_empty()).then(|| token.to_owned());
            }
        }
    }
    None
}

/// A secret that never prints.
#[derive(Clone)]
pub struct Token(String);

impl fmt::Debug for Token {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("<token>")
    }
}

/// One call to the API: `path` relative to the API root, a query included; `body` the JSON sent.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Request {
    pub method: &'static str,
    pub path: String,
    pub body: Option<Value>,
}

/// GitHub's answer: its status and body.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Response {
    pub status: u16,
    pub body: String,
}

/// How a request reaches GitHub; `Err` is a call with no answer to trust.
pub trait Transport {
    /// # Errors
    /// Why no answer came back: a timeout, a killed child, output that does not parse.
    fn call(&self, req: &Request) -> Result<Response, String>;
}

/// `gh api --include`, with the token in `GH_TOKEN` only and a timeout per call.
#[derive(Debug, Clone)]
pub struct GhCli {
    token: Token,
    program: PathBuf,
    timeout: Duration,
}

impl GhCli {
    #[must_use]
    pub fn new(token: &str) -> Self {
        Self::with_program(token, PathBuf::from("gh"), Duration::from_secs(30))
    }

    /// As [`GhCli::new`], running `program` with `timeout` per call.
    #[must_use]
    pub fn with_program(token: &str, program: PathBuf, timeout: Duration) -> Self {
        Self {
            token: Token(token.to_owned()),
            program,
            timeout,
        }
    }

    /// The arguments `gh` gets for `req`: the token is not among them.
    #[must_use]
    pub fn argv(req: &Request) -> Vec<String> {
        let mut argv = vec![
            "api".to_owned(),
            "--include".to_owned(),
            "-X".to_owned(),
            req.method.to_owned(),
            req.path.clone(),
        ];
        if req.body.is_some() {
            argv.extend(["--input".to_owned(), "-".to_owned()]);
        }
        argv
    }

    fn without_token(&self, text: &str) -> String {
        if self.token.0.is_empty() {
            text.to_owned()
        } else {
            text.replace(&self.token.0, "<token>")
        }
    }
}

fn included(out: &[u8]) -> Option<Response> {
    let text = String::from_utf8_lossy(out);
    let (head, body) = text
        .split_once("\r\n\r\n")
        .or_else(|| text.split_once("\n\n"))
        .unwrap_or((&text, ""));
    let status = head
        .lines()
        .next()?
        .split_whitespace()
        .nth(1)?
        .parse()
        .ok()?;
    Some(Response {
        status,
        body: body.to_owned(),
    })
}

impl Transport for GhCli {
    fn call(&self, req: &Request) -> Result<Response, String> {
        let mut child = Command::new(&self.program)
            .args(Self::argv(req))
            .env("GH_TOKEN", &self.token.0)
            .env("GH_PROMPT_DISABLED", "1")
            .stdin(if req.body.is_some() {
                Stdio::piped()
            } else {
                Stdio::null()
            })
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|e| format!("gh: {e}"))?;
        if let (Some(body), Some(mut stdin)) = (&req.body, child.stdin.take()) {
            let _ = stdin.write_all(body.to_string().as_bytes());
        }
        let mut stdout = child.stdout.take();
        let mut stderr = child.stderr.take();
        let out = thread::spawn(move || {
            let mut v = Vec::new();
            if let Some(s) = stdout.as_mut() {
                let _ = s.read_to_end(&mut v);
            }
            v
        });
        let err = thread::spawn(move || {
            let mut v = Vec::new();
            if let Some(s) = stderr.as_mut() {
                let _ = s.read_to_end(&mut v);
            }
            v
        });
        let deadline = Instant::now().checked_add(self.timeout);
        let status = loop {
            if let Some(status) = child.try_wait().map_err(|e| format!("gh: {e}"))? {
                break status;
            }
            if deadline.is_none_or(|d| Instant::now() >= d) {
                let _ = child.kill();
                let _ = child.wait();
                return Err(format!("gh timed out after {} s", self.timeout.as_secs()));
            }
            thread::sleep(Duration::from_millis(20));
        };
        let out = out.join().unwrap_or_default();
        let err = err.join().unwrap_or_default();
        let Some(code) = status.code() else {
            return Err("gh was killed by a signal".to_owned());
        };
        included(&out).ok_or_else(|| {
            let err = self.without_token(String::from_utf8_lossy(&err).trim());
            format!("gh exited {code} with no HTTP status to read: {err}")
        })
    }
}

/// The client over a transport, for the repositories it may call.
#[derive(Debug)]
pub struct Gh<T: Transport> {
    transport: T,
    repos: BTreeSet<String>,
}

impl Gh<GhCli> {
    /// `gh api` with `token`, for `repos` (`homelab.execPool.repos`, as `owner/name`).
    #[must_use]
    pub fn new(token: &str, repos: impl IntoIterator<Item = String>) -> Self {
        Self::with_transport(GhCli::new(token), repos)
    }
}

const PER_PAGE: usize = 100;

fn refused(status: u16, body: &str) -> (u16, String) {
    let message = serde_json::from_str::<Value>(body)
        .ok()
        .and_then(|v| v.get("message").and_then(Value::as_str).map(str::to_owned))
        .unwrap_or_else(|| body.chars().take(200).collect());
    (status, message)
}

fn labels_of(v: &Value) -> Vec<String> {
    v.get("labels")
        .and_then(Value::as_array)
        .map(|l| {
            l.iter()
                .filter_map(|x| x.get("name").and_then(Value::as_str).map(str::to_owned))
                .collect()
        })
        .unwrap_or_default()
}

fn str_of(v: &Value, pointer: &str) -> String {
    v.pointer(pointer)
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_owned()
}

fn pr_of(v: &Value) -> Option<Pr> {
    Some(Pr {
        number: v.get("number")?.as_u64()?,
        state: str_of(v, "/state"),
        merged: v
            .get("merged")
            .and_then(Value::as_bool)
            .unwrap_or_else(|| v.get("merged_at").is_some_and(Value::is_string)),
        head_sha: str_of(v, "/head/sha"),
        head_ref: str_of(v, "/head/ref"),
        mergeable: v.get("mergeable").and_then(Value::as_bool),
        mergeable_state: v
            .get("mergeable_state")
            .and_then(Value::as_str)
            .unwrap_or("unknown")
            .to_owned(),
        labels: labels_of(v),
        body: str_of(v, "/body"),
        additions: v.get("additions").and_then(Value::as_u64).unwrap_or(0),
        deletions: v.get("deletions").and_then(Value::as_u64).unwrap_or(0),
    })
}

fn issue_of(v: &Value) -> Option<Issue> {
    Some(Issue {
        number: v.get("number")?.as_u64()?,
        state: str_of(v, "/state"),
        title: str_of(v, "/title"),
        labels: labels_of(v),
        pull_request: v.get("pull_request").is_some(),
    })
}

fn enc(s: &str, keep: &str) -> String {
    let mut out = String::new();
    for b in s.bytes() {
        if b.is_ascii_alphanumeric() || b"-._~".contains(&b) || keep.as_bytes().contains(&b) {
            out.push(char::from(b));
        } else {
            let _ = write!(out, "%{b:02X}");
        }
    }
    out
}

impl<T: Transport> Gh<T> {
    #[must_use]
    pub fn with_transport(transport: T, repos: impl IntoIterator<Item = String>) -> Self {
        Self {
            transport,
            repos: repos.into_iter().collect(),
        }
    }

    fn allowed(&self, repo: &str) -> Result<(), Failure> {
        if self.repos.contains(repo) {
            Ok(())
        } else {
            Err(Failure::Refused {
                status: 0,
                message: format!("{repo} is not among the shipper's repositories"),
            })
        }
    }

    fn get(&self, path: String) -> Read<Value> {
        let r = self
            .transport
            .call(&Request {
                method: "GET",
                path,
                body: None,
            })
            .map_err(Failure::Unknown)?;
        match r.status {
            200..=299 => serde_json::from_str(&r.body)
                .map_err(|e| Failure::Unknown(format!("unparsable answer: {e}"))),
            400..=499 => {
                let (status, message) = refused(r.status, &r.body);
                Err(Failure::Refused { status, message })
            }
            s => Err(Failure::Unknown(format!("HTTP {s}"))),
        }
    }

    fn pages(&self, path: &str, mut done: impl FnMut(&Value) -> bool) -> Read<Vec<Value>> {
        let sep = if path.contains('?') { '&' } else { '?' };
        let mut all = Vec::new();
        for page in 1_u32.. {
            let v = self.get(format!("{path}{sep}per_page={PER_PAGE}&page={page}"))?;
            let items = v
                .as_array()
                .ok_or_else(|| Failure::Unknown("a listing that is not a list".to_owned()))?;
            let short = items.len() < PER_PAGE;
            for item in items {
                let stop = done(item);
                all.push(item.clone());
                if stop {
                    return Ok(all);
                }
            }
            if short {
                break;
            }
        }
        Ok(all)
    }

    fn write(&self, method: &'static str, path: String, body: Option<Value>) -> Write {
        match self.transport.call(&Request { method, path, body }) {
            Err(why) => Write::Unknown(why),
            Ok(r) => match r.status {
                200..=299 => Write::Done,
                400..=499 => {
                    let (status, message) = refused(r.status, &r.body);
                    Write::Refused { status, message }
                }
                s => Write::Unknown(format!("HTTP {s}")),
            },
        }
    }

    fn write_to(
        &self,
        repo: &str,
        method: &'static str,
        path: String,
        body: Option<Value>,
    ) -> Write {
        self.allowed(repo)
            .map_or_else(as_write, |()| self.write(method, path, body))
    }
}

fn as_write(e: Failure) -> Write {
    match e {
        Failure::Refused { status, message } => Write::Refused { status, message },
        Failure::Unknown(why) => Write::Unknown(why),
    }
}

fn unparsable<T>(what: &str) -> Read<T> {
    Err(Failure::Unknown(format!("unparsable {what}")))
}

impl<T: Transport> GitHub for Gh<T> {
    fn pr_for_branch(&self, repo: &str, branch: &str) -> Read<Option<Pr>> {
        self.allowed(repo)?;
        let owner = repo.split('/').next().unwrap_or_default();
        let listing = self.pages(
            &format!(
                "repos/{repo}/pulls?head={}&state=all",
                enc(&format!("{owner}:{branch}"), "/:")
            ),
            |_| false,
        )?;
        Ok(listing
            .iter()
            .filter(|p| {
                str_of(p, "/head/repo/full_name") == repo && str_of(p, "/head/ref") == branch
            })
            .filter_map(pr_of)
            .max_by_key(|p| p.number))
    }

    fn pr(&self, repo: &str, n: u64) -> Read<Pr> {
        self.allowed(repo)?;
        pr_of(&self.get(format!("repos/{repo}/pulls/{n}"))?)
            .map_or_else(|| unparsable("pull request"), Ok)
    }

    fn pr_files(&self, repo: &str, n: u64) -> Read<PrFiles> {
        self.allowed(repo)?;
        let mut files = PrFiles {
            files: Vec::new(),
            additions: 0,
            deletions: 0,
        };
        for f in self.pages(&format!("repos/{repo}/pulls/{n}/files"), |_| false)? {
            files.files.push(str_of(&f, "/filename"));
            files.additions = files
                .additions
                .saturating_add(f.get("additions").and_then(Value::as_u64).unwrap_or(0));
            files.deletions = files
                .deletions
                .saturating_add(f.get("deletions").and_then(Value::as_u64).unwrap_or(0));
        }
        Ok(files)
    }

    fn comments_with_marker(&self, repo: &str, n: u64, marker: &str) -> Read<bool> {
        self.allowed(repo)?;
        let has = |c: &Value| {
            c.get("body")
                .and_then(Value::as_str)
                .is_some_and(|b| b.contains(marker))
        };
        Ok(self
            .pages(&format!("repos/{repo}/issues/{n}/comments"), has)?
            .last()
            .is_some_and(has))
    }

    fn post_comment(&self, repo: &str, n: u64, body: &str) -> Write {
        self.write_to(
            repo,
            "POST",
            format!("repos/{repo}/issues/{n}/comments"),
            Some(json!({ "body": body })),
        )
    }

    fn merge(&self, repo: &str, n: u64, sha: &str) -> Write {
        self.write_to(
            repo,
            "PUT",
            format!("repos/{repo}/pulls/{n}/merge"),
            Some(json!({ "merge_method": "merge", "sha": sha })),
        )
    }

    fn issue(&self, repo: &str, n: u64) -> Read<Issue> {
        self.allowed(repo)?;
        issue_of(&self.get(format!("repos/{repo}/issues/{n}"))?)
            .map_or_else(|| unparsable("issue"), Ok)
    }

    fn set_issue(
        &self,
        repo: &str,
        n: u64,
        labels_add: &[&str],
        labels_remove: &[&str],
        close: bool,
    ) -> Write {
        if let Err(e) = self.allowed(repo) {
            return as_write(e);
        }
        if !labels_add.is_empty() {
            let w = self.write(
                "POST",
                format!("repos/{repo}/issues/{n}/labels"),
                Some(json!({ "labels": labels_add })),
            );
            if w != Write::Done {
                return w;
            }
        }
        for label in labels_remove {
            match self.write(
                "DELETE",
                format!("repos/{repo}/issues/{n}/labels/{}", enc(label, "")),
                None,
            ) {
                Write::Done | Write::Refused { status: 404, .. } => {}
                other => return other,
            }
        }
        if close {
            return self.write(
                "PATCH",
                format!("repos/{repo}/issues/{n}"),
                Some(json!({ "state": "closed" })),
            );
        }
        Write::Done
    }

    fn issues_labelled(&self, repo: &str, label: &str) -> Read<Vec<Issue>> {
        self.allowed(repo)?;
        Ok(self
            .pages(
                &format!("repos/{repo}/issues?labels={}&state=open", enc(label, "")),
                |_| false,
            )?
            .iter()
            .filter_map(issue_of)
            .collect())
    }
}
