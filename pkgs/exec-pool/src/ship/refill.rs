//! Refill: which labelled issues the shipper starts a session for, so slots do not sit idle while ready work exists.

use std::collections::{BTreeMap, BTreeSet};

/// The most bytes of issue body a session's first prompt carries.
pub const BODY_MAX: usize = 64 * 1024;
/// The highest priority refill gives: 20 is the urgent fix's.
pub const PRIORITY_MAX: i32 = 19;
const PART_OF: &str = "Part of #";

/// An open issue as the issues API lists it, body included.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Issue {
    pub repo: String,
    pub number: u64,
    pub title: String,
    pub body: String,
    pub labels: Vec<String>,
    pub pull_request: bool,
}

/// What the queue holds now.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Live {
    /// Hosts with a slot seen in the last five minutes.
    pub seen_hosts: BTreeSet<String>,
    /// Enrolled writer sessions queued or running.
    pub running: u32,
    /// The idempotency keys of the sessions already enrolled.
    pub enrolled_keys: BTreeSet<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Refill {
    pub label: String,
    pub repos: Vec<String>,
    /// Epic issue numbers, highest priority first.
    pub epics: Vec<u64>,
    pub sessions_per_host: BTreeMap<String, u32>,
    pub base_priority: i32,
}

/// A session to start for one issue.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Session {
    pub repo: String,
    pub issue: u64,
    pub epic: u64,
    pub key: String,
    pub priority: i32,
    pub prompt: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Start {
    Session(Session),
    /// An issue whose body is over [`BODY_MAX`]: refused, it takes no start.
    TooLong {
        repo: String,
        issue: u64,
        bytes: usize,
    },
}

/// The idempotency key of `repo`'s issue `n`'s session: a second start of it is a duplicate, never a second session.
#[must_use]
pub fn key(repo: &str, n: u64) -> String {
    format!("issue-{}-{n}", repo.replace('/', "-"))
}

/// The first `Part of #E` in `body` whose E is one of `epics`, with E's position there.
#[must_use]
pub fn epic_of(body: &str, epics: &[u64]) -> Option<(usize, u64)> {
    body.match_indices(PART_OF).find_map(|(at, _)| {
        let rest = body.get(at.saturating_add(PART_OF.len())..)?;
        let digits: String = rest.chars().take_while(char::is_ascii_digit).collect();
        let e: u64 = digits.parse().ok()?;
        epics.iter().position(|&x| x == e).map(|pos| (pos, e))
    })
}

/// The first prompt of the session for `issue`.
#[must_use]
pub fn prompt(issue: &Issue) -> String {
    let n = issue.number;
    format!(
        "{}\n\n{}\n\nCloses #{n} goes in your PR body's pool-evidence block (closes: #{n}).",
        issue.title, issue.body
    )
}

/// The sessions to start now: as many as the seen hosts' slots want beyond the sessions already live, for the labelled
/// issues of configured repos and epics, by epic order then issue number.
#[must_use]
pub fn plan(issues: &[Issue], live: &Live, cfg: &Refill) -> Vec<Start> {
    let desired: u32 = live
        .seen_hosts
        .iter()
        .filter_map(|h| cfg.sessions_per_host.get(h))
        .fold(0, |a, &n| a.saturating_add(n));
    let mut left = desired.saturating_sub(live.running);
    let mut candidates: Vec<(usize, u64, &Issue)> = issues
        .iter()
        .filter(|i| !i.pull_request && i.labels.contains(&cfg.label) && cfg.repos.contains(&i.repo))
        .filter(|i| !live.enrolled_keys.contains(&key(&i.repo, i.number)))
        .filter_map(|i| epic_of(&i.body, &cfg.epics).map(|(pos, e)| (pos, e, i)))
        .collect();
    candidates.sort_by(|a, b| (a.0, &a.2.repo, a.2.number).cmp(&(b.0, &b.2.repo, b.2.number)));
    let mut out = Vec::new();
    for (pos, epic, issue) in candidates {
        if left == 0 {
            break;
        }
        if issue.body.len() > BODY_MAX {
            out.push(Start::TooLong {
                repo: issue.repo.clone(),
                issue: issue.number,
                bytes: issue.body.len(),
            });
            continue;
        }
        let rank = i32::try_from(cfg.epics.len().saturating_sub(pos)).unwrap_or(i32::MAX);
        out.push(Start::Session(Session {
            repo: issue.repo.clone(),
            issue: issue.number,
            epic,
            key: key(&issue.repo, issue.number),
            priority: cfg.base_priority.saturating_add(rank).min(PRIORITY_MAX),
            prompt: prompt(issue),
        }));
        left = left.saturating_sub(1);
    }
    out
}
