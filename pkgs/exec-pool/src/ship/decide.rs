//! The shipper's rule table: one pure function from what it observed of a session and its pull request to the one
//! action it takes next. The daemon only executes the action.

use crate::ship::evidence::{Evidence, Missing, send_back};
use crate::ship::grade::Verdict;
use crate::ship::ledger::ShipState;
use crate::{ParkReason, Status};

pub const CONFLICT_TEXT: &str = "Pool: your branch conflicts with main. Merge origin/main into it (merge, never \
rebase), renumber a clashing migration or ADR to the next free number, re-run only your narrow check, update the \
pool-evidence block, push, end your turn.";

/// The writer session's attempt, as the queue holds it.
#[derive(Debug, Clone, Copy)]
pub struct Writer<'a> {
    pub status: Status,
    pub park_reason: Option<ParkReason>,
    pub unread: bool,
    pub memory_killed_since_head: bool,
    pub result_text: &'a str,
}

/// The pull request as GitHub reports it.
#[derive(Debug, Clone, Copy)]
pub struct Pr<'a> {
    pub number: u64,
    pub state: &'a str,
    pub merged: bool,
    pub head: &'a str,
    pub mergeable: Option<bool>,
    pub conflicting: bool,
    pub labels: &'a [String],
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ReviewStatus {
    Queued,
    Running,
    Done(Verdict),
    Failed,
}

/// The latest review of the session's pull request; `failures` counts its reviews on `head` that ended Failed or
/// Invalid, this one included.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Review<'a> {
    pub head: &'a str,
    pub status: ReviewStatus,
    pub failures: u32,
}

#[derive(Debug, Clone)]
pub struct Snapshot<'a> {
    pub state: ShipState,
    pub round: u32,
    pub writer: Writer<'a>,
    pub pr: Option<Pr<'a>>,
    pub evidence: Option<Result<Evidence, Vec<Missing>>>,
    pub review: Option<Review<'a>>,
    pub conflict_sends_for_head: u32,
    pub mergeable_asks: u32,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Rules {
    pub max_rounds: u32,
    pub max_conflict_sends: u32,
    pub max_mergeable_asks: u32,
    pub max_review_failures: u32,
    pub hold_label: &'static str,
}

impl Default for Rules {
    fn default() -> Self {
        Self {
            max_rounds: 3,
            max_conflict_sends: 2,
            max_mergeable_asks: 5,
            max_review_failures: 2,
            hold_label: "agent:pool-hold",
        }
    }
}

/// Why the shipper stops and hands a session to its owner.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Reason {
    WriterState(Status),
    NoPr,
    OwedUnknown,
    HookBypass,
    PrClosed,
    ConflictLoop,
    MemoryKillParity,
    ReviewInvalid,
    ReviewRounds,
    Held,
    MergeableUnknown,
    Unmatched(String),
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Action {
    Nothing,
    SendBack(String),
    SendConflict,
    QueueReview { head: String },
    PostReview { text: String },
    SendFindings { text: String, round: u32 },
    Park { reason: Reason },
    MergeReady { head: String },
    Merge { head: String },
    AskMergeableLater,
    CloseIssue,
    RecordOwed(Vec<String>),
    Exception(Reason),
}

/// The text that sends review round `round` of `max_rounds` on `head` back to its writer, the reviewer's text after.
#[must_use]
pub fn findings_text(round: u32, max_rounds: u32, head: &str, review: &str) -> String {
    format!(
        "Pool review round {round} of {max_rounds} on {head}: fix every BLOCKING finding, answer each NON-BLOCKING \
one in the PR or fix it, push, update the block, end your turn.\n\n{review}"
    )
}

/// Whether `text` passes `--no-verify` or `SKIP=` to a hook, as a whole word anywhere, code spans included.
#[must_use]
pub fn hook_bypass(text: &str) -> bool {
    bounded(text, "--no-verify", true) || bounded(text, "SKIP=", false)
}

fn bounded(text: &str, needle: &str, check_after: bool) -> bool {
    let joins =
        |c: Option<char>| c.is_some_and(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-');
    text.match_indices(needle).any(|(at, _)| {
        let before = text.get(..at).and_then(|t| t.chars().next_back());
        let after = text
            .get(at.saturating_add(needle.len())..)
            .and_then(|t| t.chars().next());
        !joins(before) && (!check_after || !joins(after))
    })
}

/// The one action the shipper takes on `s`: the first rule that matches, in the contract's order.
#[must_use]
pub fn decide(s: &Snapshot, cfg: &Rules) -> Action {
    let w = &s.writer;
    match w.status {
        Status::Queued | Status::Leased | Status::Running | Status::Checkpointing => {
            return Action::Nothing;
        }
        Status::Waiting => {}
        other => return Action::Exception(Reason::WriterState(other)),
    }
    if w.park_reason != Some(ParkReason::TurnEnd) {
        return Action::Nothing;
    }
    let Some(pr) = &s.pr else {
        return Action::Exception(Reason::NoPr);
    };
    if hook_bypass(w.result_text) {
        return Action::Exception(Reason::HookBypass);
    }
    if pr.merged {
        return match s.state {
            ShipState::Merged => Action::CloseIssue,
            ShipState::Done => Action::Nothing,
            _ => match &s.evidence {
                Some(Ok(e)) => Action::RecordOwed(e.movers.clone()),
                _ => Action::Exception(Reason::OwedUnknown),
            },
        };
    }
    if pr.state == "closed" {
        return Action::Exception(Reason::PrClosed);
    }
    if pr.conflicting {
        return if s.conflict_sends_for_head < cfg.max_conflict_sends {
            Action::SendConflict
        } else {
            Action::Exception(Reason::ConflictLoop)
        };
    }
    if let Some(Err(missing)) = &s.evidence {
        return Action::SendBack(send_back(missing));
    }
    if w.memory_killed_since_head {
        return Action::Exception(Reason::MemoryKillParity);
    }
    if s.evidence.is_none() {
        return Action::Nothing;
    }
    let review = match &s.review {
        Some(r) if r.head == pr.head => r,
        _ => {
            if let Some(action) = pre_review_mergeable(s, pr, cfg) {
                return action;
            }
            return Action::QueueReview {
                head: pr.head.to_owned(),
            };
        }
    };
    match &review.status {
        ReviewStatus::Queued | ReviewStatus::Running => Action::Nothing,
        ReviewStatus::Failed | ReviewStatus::Done(Verdict::Invalid(_)) => {
            if review.failures >= cfg.max_review_failures {
                Action::Exception(Reason::ReviewInvalid)
            } else if let Some(action) = pre_review_mergeable(s, pr, cfg) {
                action
            } else {
                Action::QueueReview {
                    head: pr.head.to_owned(),
                }
            }
        }
        ReviewStatus::Done(Verdict::Fail { text, .. }) => {
            let round = s.round.saturating_add(1);
            if round >= cfg.max_rounds {
                Action::Park {
                    reason: Reason::ReviewRounds,
                }
            } else {
                Action::SendFindings {
                    text: findings_text(round, cfg.max_rounds, pr.head, text),
                    round,
                }
            }
        }
        ReviewStatus::Done(Verdict::Pass { .. }) => passed(s, pr, cfg),
    }
}

fn pre_review_mergeable(s: &Snapshot, pr: &Pr<'_>, cfg: &Rules) -> Option<Action> {
    match pr.mergeable {
        None => Some(unknown_mergeable(s, cfg)),
        Some(false) => Some(unmatched(s, pr)),
        Some(true) => None,
    }
}

const fn unknown_mergeable(s: &Snapshot, cfg: &Rules) -> Action {
    if s.mergeable_asks < cfg.max_mergeable_asks {
        Action::AskMergeableLater
    } else {
        Action::Exception(Reason::MergeableUnknown)
    }
}

fn passed(s: &Snapshot, pr: &Pr, cfg: &Rules) -> Action {
    if pr.labels.iter().any(|l| l == cfg.hold_label) {
        return Action::Exception(Reason::Held);
    }
    if pr.mergeable.is_none() {
        return unknown_mergeable(s, cfg);
    }
    if s.writer.unread {
        return Action::Nothing;
    }
    if pr.mergeable == Some(true) {
        return Action::Merge {
            head: pr.head.to_owned(),
        };
    }
    unmatched(s, pr)
}

fn unmatched(s: &Snapshot, pr: &Pr) -> Action {
    Action::Exception(Reason::Unmatched(format!(
        "state={} writer={:?} pr={} mergeable={:?} evidence={}",
        s.state.as_str(),
        s.writer.status,
        pr.state,
        pr.mergeable,
        match &s.evidence {
            Some(Ok(_)) => "ok",
            Some(Err(_)) => "missing",
            None => "unchecked",
        }
    )))
}
