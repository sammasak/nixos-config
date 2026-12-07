use exec_pool::ship::decide::{
    Action, CONFLICT_TEXT, Pr, Reason, Review, ReviewStatus, Rules, Snapshot, Writer, decide,
    hook_bypass,
};
use exec_pool::ship::evidence::{Evidence, Missing, send_back};
use exec_pool::ship::grade::{Criteria, Verdict};
use exec_pool::ship::ledger::ShipState;
use exec_pool::{ParkReason, Status};

const HEAD: &str = "0123456789abcdef0123456789abcdef01234567";
const NEW_HEAD: &str = "fedcba9876543210fedcba9876543210fedcba98";
const SCORES: Criteria = Criteria {
    correctness: 9,
    readability: 9,
    simplicity: 9,
    reusability: 9,
    maintainability: 9,
};

const fn pass() -> ReviewStatus {
    ReviewStatus::Done(Verdict::Pass {
        grade: 9,
        criteria: SCORES,
    })
}

fn fail() -> ReviewStatus {
    ReviewStatus::Done(Verdict::Fail {
        grade: 6,
        criteria: SCORES,
        blocking: "x".to_owned(),
        text: "Grade: 6/10\nBLOCKING: x\n-- pool reviewer".to_owned(),
    })
}

fn evidence() -> Evidence {
    Evidence {
        movers: vec!["acer-swift".to_owned()],
        checks: vec![],
    }
}

fn base(labels: &[String]) -> Snapshot<'_> {
    Snapshot {
        state: ShipState::Reviewing,
        round: 0,
        writer: Writer {
            status: Status::Waiting,
            park_reason: Some(ParkReason::TurnEnd),
            unread: false,
            memory_killed_since_head: false,
            result_text: "Opened PR 7; the block is current.",
        },
        pr: Some(Pr {
            number: 7,
            state: "open",
            merged: false,
            head: HEAD,
            mergeable: Some(true),
            conflicting: false,
            labels,
        }),
        evidence: Some(Ok(evidence())),
        review: Some(Review {
            head: HEAD,
            status: pass(),
            failures: 0,
        }),
        conflict_sends_for_head: 0,
        mergeable_asks: 0,
    }
}

fn run(s: &Snapshot) -> Action {
    decide(s, &Rules::default())
}

fn with_pr(s: &mut Snapshot, f: impl FnOnce(&mut Pr)) {
    if let Some(pr) = s.pr.as_mut() {
        f(pr);
    }
}

fn with_review(s: &mut Snapshot, status: ReviewStatus, failures: u32) {
    if let Some(r) = s.review.as_mut() {
        r.status = status;
        r.failures = failures;
    }
}

#[test]
fn rule_01_a_writer_running_or_queued_gets_nothing() {
    for status in [
        Status::Queued,
        Status::Leased,
        Status::Running,
        Status::Checkpointing,
    ] {
        let mut s = base(&[]);
        s.writer.status = status;
        assert_eq!(run(&s), Action::Nothing, "{status:?}");
    }
}

#[test]
fn rule_02_a_writer_needing_review_or_failed_is_an_exception() {
    for status in [
        Status::NeedsReview,
        Status::Failed,
        Status::Succeeded,
        Status::Cancelled,
    ] {
        let mut s = base(&[]);
        s.writer.status = status;
        assert_eq!(
            run(&s),
            Action::Exception(Reason::WriterState(status)),
            "{status:?}"
        );
    }
}

#[test]
fn rule_03_a_park_other_than_turn_end_is_left_to_the_queue() {
    for reason in ParkReason::ALL
        .into_iter()
        .filter(|r| *r != ParkReason::TurnEnd)
        .map(Some)
        .chain([None])
    {
        let mut s = base(&[]);
        s.writer.park_reason = reason;
        assert_eq!(run(&s), Action::Nothing, "{reason:?}");
    }
}

#[test]
fn rule_04_a_turn_end_without_a_pr_is_an_exception() {
    let mut s = base(&[]);
    s.pr = None;
    assert_eq!(run(&s), Action::Exception(Reason::NoPr));
}

#[test]
fn rule_05_a_hook_bypass_in_the_reply_is_an_exception() {
    for text in [
        "pushed with git push --no-verify",
        "ran `SKIP=comment-ban git commit`",
        "--no-verify",
        "SKIP=x",
    ] {
        let mut s = base(&[]);
        s.writer.result_text = text;
        assert_eq!(run(&s), Action::Exception(Reason::HookBypass), "{text}");
    }
    for text in [
        "no bypass here",
        "--no-verifying",
        "x--no-verify",
        "NOSKIP=1",
        "PRE_SKIP=1",
        "skip=1",
    ] {
        assert!(!hook_bypass(text), "{text}");
    }
}

#[test]
fn rule_06_a_merged_pr_records_owed_then_closes_the_issue() {
    let mut s = base(&[]);
    with_pr(&mut s, |p| {
        p.merged = true;
        p.state = "closed";
    });
    assert_eq!(run(&s), Action::RecordOwed(vec!["acer-swift".to_owned()]));
    s.state = ShipState::Merged;
    assert_eq!(run(&s), Action::CloseIssue);
    s.state = ShipState::Done;
    assert_eq!(run(&s), Action::Nothing);
    s.state = ShipState::Running;
    for evidence in [None, Some(Err(vec![Missing::NoBlock]))] {
        s.evidence = evidence;
        assert_eq!(
            run(&s),
            Action::Exception(Reason::OwedUnknown),
            "a merge without evidence owes unknown hosts, not none"
        );
    }
}

#[test]
fn rule_07_a_pr_closed_unmerged_is_an_exception() {
    let mut s = base(&[]);
    with_pr(&mut s, |p| p.state = "closed");
    assert_eq!(run(&s), Action::Exception(Reason::PrClosed));
}

#[test]
fn rule_08_a_conflict_is_sent_twice_then_an_exception() {
    let mut s = base(&[]);
    with_pr(&mut s, |p| p.conflicting = true);
    for sends in [0, 1] {
        s.conflict_sends_for_head = sends;
        assert_eq!(run(&s), Action::SendConflict, "{sends}");
    }
    s.conflict_sends_for_head = 2;
    assert_eq!(run(&s), Action::Exception(Reason::ConflictLoop));
    assert_eq!(
        CONFLICT_TEXT,
        "Pool: your branch conflicts with main. Merge origin/main into it (merge, never rebase), renumber a clashing migration or ADR to the next free number, re-run only your narrow check, update the pool-evidence block, push, end your turn."
    );
}

#[test]
fn rule_09_missing_evidence_is_sent_back() {
    let mut s = base(&[]);
    s.evidence = Some(Err(vec![Missing::NoBlock]));
    assert_eq!(run(&s), Action::SendBack(send_back(&[Missing::NoBlock])));
}

#[test]
fn rule_10_a_memory_kill_since_the_head_is_an_exception() {
    let mut s = base(&[]);
    s.writer.memory_killed_since_head = true;
    assert_eq!(run(&s), Action::Exception(Reason::MemoryKillParity));
}

#[test]
fn rule_11_no_review_for_this_head_queues_one() {
    let mut s = base(&[]);
    s.review = None;
    with_pr(&mut s, |p| p.mergeable = Some(true));
    assert_eq!(
        run(&s),
        Action::QueueReview {
            head: HEAD.to_owned()
        }
    );
}

#[test]
fn an_unreviewed_pr_waits_for_mergeability_before_queueing_a_review() {
    let mut s = base(&[]);
    s.review = None;
    with_pr(&mut s, |p| p.mergeable = None);
    assert_eq!(run(&s), Action::AskMergeableLater);
    s.mergeable_asks = 5;
    assert_eq!(run(&s), Action::Exception(Reason::MergeableUnknown));
}

#[test]
fn a_stale_head_review_waits_for_mergeability_before_queueing_a_review() {
    let mut s = base(&[]);
    with_pr(&mut s, |p| {
        p.head = NEW_HEAD;
        p.mergeable = None;
    });
    assert_eq!(run(&s), Action::AskMergeableLater);
}

#[test]
fn a_failed_or_invalid_review_waits_for_mergeability_before_retrying() {
    for status in [
        ReviewStatus::Failed,
        ReviewStatus::Done(Verdict::Invalid("no Grade line".to_owned())),
    ] {
        let mut s = base(&[]);
        with_review(&mut s, status.clone(), 1);
        with_pr(&mut s, |p| p.mergeable = None);
        assert_eq!(run(&s), Action::AskMergeableLater, "{status:?}");
    }
}

#[test]
fn a_nonmergeable_pr_without_a_review_uses_the_unmatched_exception() {
    let mut s = base(&[]);
    s.review = None;
    with_pr(&mut s, |p| p.mergeable = Some(false));
    assert_eq!(
        run(&s),
        Action::Exception(Reason::Unmatched(
            "state=reviewing writer=Waiting pr=open mergeable=Some(false) evidence=ok".to_owned()
        ))
    );
}

#[test]
fn rule_12_a_review_queued_or_running_gets_nothing() {
    for status in [ReviewStatus::Queued, ReviewStatus::Running] {
        let mut s = base(&[]);
        with_review(&mut s, status, 0);
        assert_eq!(run(&s), Action::Nothing);
    }
}

#[test]
fn rule_13_a_failed_or_invalid_review_is_queued_once_more_then_an_exception() {
    for status in [
        ReviewStatus::Failed,
        ReviewStatus::Done(Verdict::Invalid("no Grade line".to_owned())),
    ] {
        let mut s = base(&[]);
        with_review(&mut s, status.clone(), 1);
        assert_eq!(
            run(&s),
            Action::QueueReview {
                head: HEAD.to_owned()
            },
            "{status:?}"
        );
        with_review(&mut s, status.clone(), 2);
        assert_eq!(
            run(&s),
            Action::Exception(Reason::ReviewInvalid),
            "{status:?}"
        );
    }
}

#[test]
fn rule_14_a_failed_review_sends_findings_until_the_last_round_parks() {
    let mut s = base(&[]);
    with_review(&mut s, fail(), 0);
    for round in [0, 1] {
        s.round = round;
        let Action::SendFindings { text, round: next } = run(&s) else {
            panic!("round {round}: {:?}", run(&s));
        };
        assert_eq!(next, round + 1);
        assert_eq!(
            text,
            format!(
                "Pool review round {} of 3 on {HEAD}: fix every BLOCKING finding, answer each NON-BLOCKING one in the PR or fix it, push, update the block, end your turn.\n\nGrade: 6/10\nBLOCKING: x\n-- pool reviewer",
                round + 1
            )
        );
    }
    s.round = 2;
    assert_eq!(
        run(&s),
        Action::Park {
            reason: Reason::ReviewRounds
        }
    );
}

#[test]
fn rule_15_a_pass_on_hold_is_an_exception() {
    let labels = ["agent:pool-hold".to_owned()];
    assert_eq!(run(&base(&labels)), Action::Exception(Reason::Held));
}

#[test]
fn rule_16_unknown_mergeable_is_asked_five_times_then_an_exception() {
    let mut s = base(&[]);
    with_pr(&mut s, |p| p.mergeable = None);
    for asks in 0..5 {
        s.mergeable_asks = asks;
        assert_eq!(run(&s), Action::AskMergeableLater, "{asks}");
    }
    s.mergeable_asks = 5;
    assert_eq!(run(&s), Action::Exception(Reason::MergeableUnknown));
}

#[test]
fn rule_17_a_pass_on_the_parked_head_with_evidence_merges() {
    assert_eq!(
        run(&base(&[])),
        Action::Merge {
            head: HEAD.to_owned()
        }
    );
}

#[test]
fn rule_18_anything_else_is_an_unmatched_exception_naming_the_state() {
    let mut s = base(&[]);
    with_pr(&mut s, |p| p.mergeable = Some(false));
    let Action::Exception(Reason::Unmatched(names)) = run(&s) else {
        panic!("{:?}", run(&s));
    };
    assert_eq!(
        names,
        "state=reviewing writer=Waiting pr=open mergeable=Some(false) evidence=ok"
    );
    let mut s = base(&[]);
    s.evidence = None;
    s.review = None;
    assert_eq!(
        run(&s),
        Action::Nothing,
        "no reviewer before the evidence is checked"
    );
}

#[test]
fn a_head_moved_after_the_grade_queues_a_review_of_the_new_head() {
    let mut s = base(&[]);
    with_pr(&mut s, |p| p.head = NEW_HEAD);
    assert_eq!(
        run(&s),
        Action::QueueReview {
            head: NEW_HEAD.to_owned()
        }
    );
}

#[test]
fn an_unread_message_with_a_pass_gets_nothing() {
    let mut s = base(&[]);
    s.writer.unread = true;
    assert_eq!(run(&s), Action::Nothing);
}

#[test]
fn a_round_two_fail_parks() {
    let mut s = base(&[]);
    s.round = 2;
    with_review(&mut s, fail(), 0);
    assert_eq!(
        run(&s),
        Action::Park {
            reason: Reason::ReviewRounds
        }
    );
}

#[test]
fn skip_inside_a_code_span_still_counts() {
    let mut s = base(&[]);
    s.writer.result_text = "I never ran `SKIP=` or `--no-verify`.";
    assert_eq!(run(&s), Action::Exception(Reason::HookBypass));
}

#[test]
fn a_held_pr_with_failing_evidence_is_sent_back_first() {
    let labels = ["agent:pool-hold".to_owned()];
    let mut s = base(&labels);
    s.evidence = Some(Err(vec![Missing::NoCheck]));
    assert_eq!(run(&s), Action::SendBack(send_back(&[Missing::NoCheck])));
}
