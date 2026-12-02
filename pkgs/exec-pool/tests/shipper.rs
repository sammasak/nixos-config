//! The shipper daemon (`exec-pool-shipper`) against a real PostgreSQL, one throwaway cluster per test as
//! `tests/ship_ledger.rs` runs them, and a fake GitHub that records every write.

#![allow(
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::arithmetic_side_effects,
    clippy::panic,
    clippy::significant_drop_tightening,
    reason = "the fixtures' helpers: a failure there is the test failing"
)]

mod common;

#[path = "../src/bin/exec-pool-shipper.rs"]
#[allow(
    dead_code,
    reason = "the bin's main and its live transport are not called from its tests"
)]
mod shipper;

use std::collections::{BTreeSet, VecDeque};
use std::path::PathBuf;
use std::process::Command;
use std::sync::Mutex;
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::{Duration, Instant};

use common::{Pg, claude_slot};
use exec_pool::queue::{Park, Store};
use exec_pool::ship::github::{
    Failure, GitHub, Issue, Pr, PrFiles, Read, Request, Response, Transport, Write,
};
use exec_pool::ship::ledger::Mode;
use exec_pool::task_result::TaskResult;
use exec_pool::{CheckpointRef, Event, Kind, Outcome, ParkReason, SchemaVersion, Slot, TaskSpec};
use serde_json::json;
use shipper::{Config, GhReads, GitHubReads, Shipper, StageMode, effective};

const REPO: &str = "sammasak/nixos-config";
const HEAD: &str = "0123456789abcdef0123456789abcdef01234567";
const HEAD2: &str = "1111111111111111111111111111111111111111";
const HEAD3: &str = "2222222222222222222222222222222222222222";

struct Writer {
    id: String,
    attempt: String,
    epoch: u64,
    upto: i64,
}

fn writer(pg: &Pg) -> Writer {
    let mut s = pg.migrated();
    let task: TaskSpec = serde_json::from_value(json!({
        "schema_version": 1, "id": "ignored", "idempotency_key": "cli:writer",
        "source": { "repo": "https://github.com/sammasak/nixos-config.git", "rev": "6266701" },
        "command": { "agent": "claude", "argv": ["write it", "opus"], "workdir": "pkgs/exec-pool" },
        "capabilities": [], "resource_class": "small", "credential_class": "slot",
        "retry": { "max_attempts": 1 }
    }))
    .unwrap();
    let review_slot = Slot {
        id: "pool2".to_owned(),
        capabilities: BTreeSet::from(["review".to_owned()]),
        ..claude_slot()
    };
    assert!(s.claim(&review_slot, 60).unwrap().is_none());
    assert!(s.claim(&claude_slot(), 60).unwrap().is_none());
    let id = s.start_session(&task, 0).unwrap().0;
    let claim = s.claim(&claude_slot(), 60).unwrap().unwrap();
    let (attempt, epoch) = (claim.attempt.id.clone(), claim.attempt.lease_epoch);
    s.apply(
        &attempt,
        &Event {
            epoch,
            kind: Kind::Start,
        },
        None,
    )
    .unwrap();
    s.ship_enrol(&id, REPO, Some(1137)).unwrap();
    Writer {
        id,
        attempt,
        epoch,
        upto: claim.turn.expect("a session's turn").upto,
    }
}

fn park(pg: &Pg, w: &Writer, answer: &str) {
    let mut s = Store::open(&pg.conninfo()).unwrap();
    let park = Park {
        reason: ParkReason::TurnEnd,
        checkpoint: Some(CheckpointRef {
            schema_version: SchemaVersion::CURRENT,
            uri: "checkpoint://s/1".to_owned(),
            digest: "sha256-x".to_owned(),
            generation: 0,
            legacy_hosts: exec_pool::Ignored,
        }),
        result: TaskResult::new(Some(Outcome::Succeeded), Some(0), answer),
        upto: w.upto,
        undelivered: false,
        wake: None,
        transcript: None,
        arm: None,
        memory_killed: Vec::new(),
    };
    s.park(&w.attempt, w.epoch, &park).unwrap();
}

fn parked(pg: &Pg) -> Writer {
    let w = writer(pg);
    park(pg, &w, "Opened the pull request; the block is current.");
    w
}

fn body(head: &str) -> String {
    format!(
        "Part of #1137.\n\n```pool-evidence\nhead: {head}\ncheck: devenv tasks run nixos:exec-pool-test rc=0 seconds=300\n\
         parity: moved acer-swift msi-ms7758\ncloses: #1137\n```\n"
    )
}

fn pr(head: &str) -> Pr {
    Pr {
        number: 1170,
        state: "open".to_owned(),
        merged: false,
        head_sha: head.to_owned(),
        head_ref: "pool/x".to_owned(),
        mergeable: Some(true),
        mergeable_state: "clean".to_owned(),
        labels: vec!["agent:pool-running".to_owned()],
        body: body(head),
        additions: 300,
        deletions: 20,
    }
}

fn merged(head: &str) -> Pr {
    Pr {
        merged: true,
        state: "closed".to_owned(),
        ..pr(head)
    }
}

#[derive(Default)]
struct World {
    pr: Option<Pr>,
    after_merge: Option<Pr>,
    merge: VecDeque<Write>,
    post: VecDeque<Write>,
    marker_fails: bool,
    label_fails: bool,
    issues: Vec<exec_pool::ship::refill::Issue>,
    writes: Vec<String>,
    comments: Vec<String>,
    issue_closed: bool,
}

struct Fake(Mutex<World>);

impl Fake {
    fn new(head: &str) -> Self {
        Self(Mutex::new(World {
            pr: Some(pr(head)),
            ..World::default()
        }))
    }

    fn with(&self, f: impl FnOnce(&mut World)) {
        f(&mut self.0.lock().unwrap());
    }

    fn writes(&self) -> Vec<String> {
        self.0.lock().unwrap().writes.clone()
    }
}

impl GitHub for Fake {
    fn pr_for_branch(&self, _: &str, _: &str) -> Read<Option<Pr>> {
        Ok(self.0.lock().unwrap().pr.clone())
    }

    fn pr(&self, _: &str, _: u64) -> Read<Pr> {
        self.0
            .lock()
            .unwrap()
            .pr
            .clone()
            .ok_or_else(|| Failure::Refused {
                status: 404,
                message: "no pr".to_owned(),
            })
    }

    fn pr_files(&self, _: &str, _: u64) -> Read<PrFiles> {
        Ok(PrFiles {
            files: vec!["pkgs/exec-pool/src/bin/exec-pool-shipper.rs".to_owned()],
            additions: 300,
            deletions: 20,
        })
    }

    fn comments_with_marker(&self, _: &str, _: u64, marker: &str) -> Read<bool> {
        if self.0.lock().unwrap().marker_fails {
            return Err(Failure::Unknown("timeout".to_owned()));
        }
        Ok(self
            .0
            .lock()
            .unwrap()
            .comments
            .iter()
            .any(|c| c.contains(marker)))
    }

    fn post_comment(&self, _: &str, n: u64, body: &str) -> Write {
        let mut w = self.0.lock().unwrap();
        w.writes.push(format!("comment {n}"));
        w.comments.push(body.to_owned());
        w.post.pop_front().unwrap_or(Write::Done)
    }

    fn merge(&self, _: &str, n: u64, sha: &str) -> Write {
        let mut w = self.0.lock().unwrap();
        w.writes.push(format!("merge {n} {sha}"));
        w.pr = Some(w.after_merge.take().unwrap_or_else(|| merged(sha)));
        w.merge.pop_front().unwrap_or(Write::Done)
    }

    fn issue(&self, _: &str, n: u64) -> Read<Issue> {
        Ok(Issue {
            number: n,
            state: if self.0.lock().unwrap().issue_closed {
                "closed"
            } else {
                "open"
            }
            .to_owned(),
            title: "the shipper".to_owned(),
            labels: Vec::new(),
            pull_request: false,
        })
    }

    fn set_issue(&self, _: &str, n: u64, add: &[&str], remove: &[&str], close: bool) -> Write {
        let mut w = self.0.lock().unwrap();
        w.writes
            .push(format!("set_issue {n} +{add:?} -{remove:?} close={close}"));
        if w.label_fails && !add.is_empty() {
            return Write::Unknown("502".to_owned());
        }
        if close {
            w.issue_closed = true;
        }
        Write::Done
    }

    fn issues_labelled(&self, _: &str, _: &str) -> Read<Vec<Issue>> {
        Ok(Vec::new())
    }
}

impl GitHubReads for Fake {
    fn comment_bodies(&self, _: &str, _: u64) -> Read<Vec<String>> {
        Ok(self.0.lock().unwrap().comments.clone())
    }

    fn labelled_issues(&self, _: &str, _: &str) -> Read<Vec<exec_pool::ship::refill::Issue>> {
        Ok(self.0.lock().unwrap().issues.clone())
    }
}

fn cfg(mode: &str, sweep: u64) -> Config {
    Config::parse(
        &json!({
            "repos": [REPO], "hosts": ["acer-swift", "msi-ms7758", "lenovo"],
            "stages": { "evidence": mode, "sendBack": mode, "review": mode, "post": mode, "merge": mode,
                        "close": mode, "refill": "off" },
            "reviewModel": "opus", "maxRounds": 3, "maxChangedLines": 2000, "sweepSecs": sweep
        })
        .to_string(),
    )
    .unwrap()
}

fn ship<'a>(pg: &Pg, fake: &'a Fake, cfg: Config, token: bool) -> Shipper<'a, Fake, Fake> {
    Shipper::connect(&pg.conninfo(), fake, fake, cfg, token).unwrap()
}

fn reply(head: &str, grade: u8) -> String {
    let score = if grade >= 9 { 9 } else { 6 };
    let blocking = if grade >= 9 {
        "- none"
    } else {
        "- src/x.rs:1 wrong (correctness)"
    };
    format!(
        "Grade: {grade}/10 (head {head})\ncorrectness: {score}\nreadability: 9\nsimplicity: 9\nreusability: 9\n\
         maintainability: 9\nBLOCKING:\n{blocking}\nNON-BLOCKING:\n- none\n-- pool reviewer\n"
    )
}

fn finish_review(pg: &Pg, writer: &str, output: &str) {
    let mut c = pg.root();
    c.batch_execute("SET session_replication_role = replica")
        .unwrap();
    let review: String = c
        .query_one(
            "SELECT review_task_id FROM ship_reviews WHERE writer_task_id = $1 ORDER BY submitted_at DESC LIMIT 1",
            &[&writer],
        )
        .unwrap()
        .get(0);
    c.execute(
        "UPDATE attempts SET status = 'succeeded' WHERE task_id = $1",
        &[&review],
    )
    .unwrap();
    c.execute(
        "INSERT INTO results (attempt_id, lease_epoch, outcome, exit_code, output) \
         SELECT id, lease_epoch, 'succeeded', 0, $2 FROM attempts WHERE task_id = $1",
        &[&review, &output],
    )
    .unwrap();
}

fn state(pg: &Pg, task: &str) -> String {
    pg.root()
        .query_one("SELECT state FROM ship_tasks WHERE task_id = $1", &[&task])
        .unwrap()
        .get(0)
}

fn stages(pg: &Pg) -> Vec<(String, Option<String>, bool)> {
    pg.root()
        .query(
            "SELECT stage, detail, dry_run FROM ship_events ORDER BY id",
            &[],
        )
        .unwrap()
        .iter()
        .map(|r| (r.get(0), r.get(1), r.get(2)))
        .collect()
}

fn next_turn(pg: &Pg, w: &mut Writer) {
    let mut s = Store::open(&pg.conninfo()).unwrap();
    let claim = s
        .claim(&claude_slot(), 60)
        .unwrap()
        .expect("the writer's next turn");
    w.attempt.clone_from(&claim.attempt.id);
    w.epoch = claim.attempt.lease_epoch;
    w.upto = claim.turn.expect("a session's turn").upto;
    s.apply(
        &w.attempt,
        &Event {
            epoch: w.epoch,
            kind: Kind::Start,
        },
        None,
    )
    .unwrap();
    park(pg, w, "pushed the fixes");
}

fn new_head(fake: &Fake, head: &str) {
    fake.with(|w| w.pr = Some(pr(head)));
}

#[test]
fn a_parked_pr_with_a_good_block_submits_one_review_and_a_second_sweep_none() {
    let pg = Pg::new();
    let w = parked(&pg);
    let fake = Fake::new(HEAD);
    let mut s = ship(&pg, &fake, cfg("on", 60), true);
    s.sweep().unwrap();
    s.sweep().unwrap();
    assert_eq!(pg.count("SELECT count(*) FROM ship_reviews"), 1);
    assert_eq!(
        pg.count(&format!(
            "SELECT count(*) FROM tasks WHERE idempotency_key = 'review-{}-{HEAD}'",
            w.id
        )),
        1
    );
    assert_eq!(
        pg.count("SELECT count(*) FROM tasks WHERE spec->'capabilities' ? 'review'"),
        1,
        "the review requires the review capability"
    );
    assert_eq!(state(&pg, &w.id), "review_queued");
    assert!(fake.writes().is_empty());
}

#[test]
fn a_failed_review_is_posted_then_its_findings_are_sent_as_round_one() {
    let pg = Pg::new();
    let w = parked(&pg);
    let fake = Fake::new(HEAD);
    let mut s = ship(&pg, &fake, cfg("on", 60), true);
    s.sweep().unwrap();
    finish_review(&pg, &w.id, &reply(HEAD, 6));
    s.sweep().unwrap();
    assert_eq!(fake.writes(), ["comment 1170"]);
    s.sweep().unwrap();
    s.sweep().unwrap();
    assert_eq!(fake.writes(), ["comment 1170"], "posted once");
    assert_eq!(
        pg.count(
            "SELECT count(*) FROM inbox WHERE kind = 'message' AND body LIKE 'Pool review round 1 of 3 on %'"
        ),
        1,
        "the findings are sent once while unread"
    );
    let round: i32 = pg
        .root()
        .query_one("SELECT round FROM ship_tasks", &[])
        .unwrap()
        .get(0);
    assert_eq!(round, 1);
}

#[test]
fn a_third_failed_review_parks_with_the_parked_label() {
    let pg = Pg::new();
    let mut w = parked(&pg);
    let fake = Fake::new(HEAD);
    let mut s = ship(&pg, &fake, cfg("on", 60), true);
    for head in [HEAD, HEAD2, HEAD3] {
        if head != HEAD {
            new_head(&fake, head);
            next_turn(&pg, &mut w);
        }
        s.sweep().unwrap();
        finish_review(&pg, &w.id, &reply(head, 6));
        s.sweep().unwrap();
        s.sweep().unwrap();
    }
    assert_eq!(state(&pg, &w.id), "parked");
    let writes = fake.writes();
    assert!(
        writes.contains(
            &r#"set_issue 1170 +["agent:pool-parked"] -["agent:pool-running"] close=false"#
                .to_owned()
        ),
        "{writes:?}"
    );
    assert_eq!(
        pg.count("SELECT count(*) FROM inbox WHERE kind = 'message'"),
        2,
        "rounds 1 and 2 sent findings, round 3 parked"
    );
}

#[test]
fn a_pass_waits_out_mergeable_null_then_merges_once_records_owed_and_closes() {
    let pg = Pg::new();
    let w = parked(&pg);
    let fake = Fake::new(HEAD);
    fake.with(|w| w.pr.as_mut().unwrap().mergeable = None);
    let mut s = ship(&pg, &fake, cfg("on", 60), true);
    s.sweep().unwrap();
    finish_review(&pg, &w.id, &reply(HEAD, 9));
    s.sweep().unwrap();
    s.sweep().unwrap();
    assert_eq!(
        pg.count("SELECT count(*) FROM ship_events WHERE detail = 'mergeable_unknown'"),
        1
    );
    fake.with(|w| w.pr.as_mut().unwrap().mergeable = Some(true));
    for _ in 0..4 {
        s.sweep().unwrap();
    }
    let writes = fake.writes();
    assert_eq!(
        writes
            .iter()
            .filter(|w| w.starts_with("merge "))
            .collect::<Vec<_>>(),
        [&format!("merge 1170 {HEAD}")]
    );
    assert!(
        writes.contains(&"set_issue 1137 +[] -[] close=true".to_owned()),
        "{writes:?}"
    );
    assert_eq!(state(&pg, &w.id), "done");
    assert_eq!(
        pg.count("SELECT count(*) FROM ship_owed WHERE host IN ('acer-swift', 'msi-ms7758')"),
        2
    );
    assert_eq!(
        pg.count(&format!(
            "SELECT count(*) FROM attempts WHERE task_id = '{}' AND status = 'cancelled'",
            w.id
        )),
        1,
        "the writer session is cancelled after the merge"
    );
}

fn to_pass(pg: &Pg, w: &Writer, s: &mut Shipper<'_, Fake, Fake>) {
    s.sweep().unwrap();
    finish_review(pg, &w.id, &reply(HEAD, 9));
    s.sweep().unwrap();
}

#[test]
fn an_unknown_merge_read_back_as_merged_is_not_merged_again() {
    let pg = Pg::new();
    let w = parked(&pg);
    let fake = Fake::new(HEAD);
    let mut s = ship(&pg, &fake, cfg("on", 60), true);
    to_pass(&pg, &w, &mut s);
    fake.with(|w| {
        w.merge.push_back(Write::Unknown("502".to_owned()));
        w.after_merge = Some(merged(HEAD));
    });
    s.sweep().unwrap();
    s.sweep().unwrap();
    assert_eq!(
        fake.writes()
            .iter()
            .filter(|w| w.starts_with("merge "))
            .count(),
        1
    );
    assert!(
        stages(&pg)
            .iter()
            .any(|(st, _, dry)| st == "merged" && !dry)
    );
}

#[test]
fn a_merge_refused_409_with_a_moved_head_queues_a_review_of_the_new_head() {
    let pg = Pg::new();
    let w = parked(&pg);
    let fake = Fake::new(HEAD);
    let mut s = ship(&pg, &fake, cfg("on", 60), true);
    to_pass(&pg, &w, &mut s);
    fake.with(|w| {
        w.merge.push_back(Write::Refused {
            status: 409,
            message: "Head branch was modified".to_owned(),
        });
        w.after_merge = Some(pr(HEAD2));
    });
    s.sweep().unwrap();
    assert!(stages(&pg).iter().any(|(_, d, _)| d.as_deref()
        == Some(format!("merge refused 409: head moved to {HEAD2}").as_str())));
    s.sweep().unwrap();
    assert_eq!(
        pg.count(&format!(
            "SELECT count(*) FROM ship_reviews WHERE head = '{HEAD2}'"
        )),
        1
    );
}

#[test]
fn dry_run_everything_writes_nothing_and_records_dry_events_only() {
    let pg = Pg::new();
    let w = parked(&pg);
    let fake = Fake::new(HEAD);
    fake.with(|world| world.comments.push(reply(HEAD, 9)));
    let mut s = ship(&pg, &fake, cfg("dry-run", 60), true);
    for _ in 0..3 {
        s.sweep().unwrap();
    }
    assert!(fake.writes().is_empty());
    assert_eq!(pg.count("SELECT count(*) FROM inbox"), 0);
    assert_eq!(pg.count("SELECT count(*) FROM ship_reviews"), 0);
    let events = stages(&pg);
    assert!(
        !events.is_empty() && events.iter().all(|(_, _, dry)| *dry),
        "{events:?}"
    );
    assert!(
        events
            .iter()
            .any(|(_, d, _)| d.as_deref()
                == Some(format!("merge_ready PR 1170 head {HEAD}").as_str())),
        "the shadow verdict from the PR's Grade comment drives the later stages: {events:?}"
    );
    assert_eq!(state(&pg, &w.id), "running", "a dry run moves no state");
    assert_eq!(events.len(), 1, "a repeated dry run records once");
}

#[test]
fn a_merge_dry_run_switch_overrides_a_config_of_on() {
    let pg = Pg::new();
    let w = parked(&pg);
    pg.root()
        .execute(
            "INSERT INTO ship_switches (stage, mode) VALUES ('merged', 'dry-run')",
            &[],
        )
        .unwrap();
    let fake = Fake::new(HEAD);
    let mut s = ship(&pg, &fake, cfg("on", 60), true);
    to_pass(&pg, &w, &mut s);
    s.sweep().unwrap();
    assert!(!fake.writes().iter().any(|w| w.starts_with("merge ")));
    assert!(stages(&pg).iter().any(|(st, d, dry)| st == "exception"
        && *dry
        && d.as_deref().unwrap_or("").starts_with("merge_ready")));
}

#[test]
fn a_notify_wakes_the_shipper_within_a_second_of_an_hourly_sweep() {
    let pg = Pg::new();
    let w = writer(&pg);
    let fake = Fake::new(HEAD);
    let stop = AtomicBool::new(false);
    thread::scope(|scope| {
        let mut s = ship(&pg, &fake, cfg("on", 3600), true);
        let stop = &stop;
        scope.spawn(move || s.serve(&|| stop.load(Ordering::SeqCst)));
        thread::sleep(Duration::from_millis(600));
        assert_eq!(
            pg.count("SELECT count(*) FROM ship_reviews"),
            0,
            "running: nothing yet"
        );
        let parked_at = Instant::now();
        park(&pg, &w, "done");
        while pg.count("SELECT count(*) FROM ship_reviews") == 0 {
            assert!(
                parked_at.elapsed() < Duration::from_secs(1),
                "no wake within 1 s"
            );
            thread::sleep(Duration::from_millis(20));
        }
        stop.store(true, Ordering::SeqCst);
    });
}

#[test]
fn without_a_token_github_stages_run_dry_with_one_exception() {
    let pg = Pg::new();
    let w = parked(&pg);
    let fake = Fake::new(HEAD);
    let mut s = ship(&pg, &fake, cfg("on", 60), false);
    to_pass(&pg, &w, &mut s);
    s.sweep().unwrap();
    s.sweep().unwrap();
    assert!(fake.writes().is_empty(), "{:?}", fake.writes());
    let events = stages(&pg);
    assert_eq!(
        events
            .iter()
            .filter(
                |(_, d, _)| d.as_deref() == Some("no GitHub token: post, merge and close run dry")
            )
            .count(),
        1
    );
    assert!(
        events
            .iter()
            .any(|(_, d, dry)| *dry && d.as_deref().unwrap_or("").starts_with("merge_ready"))
    );
    assert_eq!(
        pg.count("SELECT count(*) FROM ship_reviews"),
        1,
        "the queue-side review still runs"
    );
}

#[test]
fn the_config_refuses_unknown_keys_and_bad_values() {
    let good = || {
        json!({
            "repos": [REPO], "hosts": [], "reviewModel": "opus", "maxRounds": 3, "maxChangedLines": null,
            "stages": { "evidence": "on", "sendBack": "dry-run", "review": "off", "post": "on", "merge": "on",
                        "close": "on", "refill": "off" }
        })
    };
    let c = Config::parse(&good().to_string()).unwrap();
    assert_eq!(c.sweep_secs, 60, "sweepSecs defaults to 60");
    assert_eq!(c.stages.send_back, StageMode::DryRun);
    for (path, value) in [
        ("/extra", json!(1)),
        ("/stages/deploy", json!("on")),
        ("/repos", json!([])),
        ("/repos", json!(["noslash"])),
        ("/repos", json!(["a/b/c"])),
        ("/repos", json!(["a/ b"])),
        ("/reviewModel", json!("")),
        ("/reviewModel", json!("-p")),
        ("/maxRounds", json!(0)),
        ("/maxRounds", json!(11)),
        ("/maxRounds", json!("3")),
        ("/sweepSecs", json!(0)),
        ("/stages/merge", json!("maybe")),
        ("/stages/merge", json!(null)),
    ] {
        let mut v = good();
        let (parent, key) = path.rsplit_once('/').unwrap();
        let target = if parent.is_empty() {
            &mut v
        } else {
            v.pointer_mut(parent).unwrap()
        };
        target[key] = value.clone();
        assert!(Config::parse(&v.to_string()).is_err(), "{path} = {value}");
    }
    assert!(Config::parse("").is_err() && Config::parse("{").is_err());
    let mut v = good();
    v["maxRounds"] = json!(10);
    v["sweepSecs"] = json!(1);
    assert!(
        Config::parse(&v.to_string()).is_ok(),
        "the largest rounds, the smallest sweep"
    );
}

#[test]
fn a_switch_and_a_missing_token_lower_a_stage_never_raise_it() {
    use StageMode::{DryRun, Off, On};
    for (configured, switch, github, token, want) in [
        (On, None, true, true, On),
        (On, Some(Mode::DryRun), false, true, DryRun),
        (On, Some(Mode::Off), false, true, Off),
        (Off, Some(Mode::DryRun), false, true, DryRun),
        (On, None, true, false, DryRun),
        (On, None, false, false, On),
        (Off, None, true, false, Off),
    ] {
        assert_eq!(
            effective(configured, switch, github, token),
            want,
            "{configured:?} {switch:?} {github} {token}"
        );
    }
}

struct Pages(Mutex<Vec<String>>);

impl Transport for &Pages {
    fn call(&self, req: &Request) -> Result<Response, String> {
        self.0.lock().unwrap().push(req.path.clone());
        let page: usize = req.path.rsplit_once("page=").unwrap().1.parse().unwrap();
        let n = if page == 1 { 100 } else { 3 };
        let items: Vec<_> = (0..n)
            .map(|i| json!({ "body": format!("p{page} c{i}") }))
            .collect();
        Ok(Response {
            status: 200,
            body: json!(items).to_string(),
        })
    }
}

#[test]
fn comments_are_read_page_by_page_on_configured_repos_only() {
    let pages = Pages(Mutex::new(Vec::new()));
    let c = GhReads {
        transport: &pages,
        repos: vec![REPO.to_owned()],
    };
    let bodies = c.comment_bodies(REPO, 1170).unwrap();
    assert_eq!(bodies.len(), 103);
    assert_eq!(bodies.last().map(String::as_str), Some("p2 c2"));
    assert_eq!(pages.0.lock().unwrap().len(), 2);
    assert!(matches!(
        c.comment_bodies("other/repo", 1),
        Err(Failure::Refused { status: 0, .. })
    ));
    assert_eq!(pages.0.lock().unwrap().len(), 2, "no call for another repo");
}

#[test]
fn the_binary_exits_75_without_a_database_and_78_on_a_bad_config() {
    let dir = std::env::temp_dir().join(format!("exec-pool-shipper-bin-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let good = dir.join("good.json");
    std::fs::write(
        &good,
        json!({ "repos": [REPO], "hosts": [], "reviewModel": "opus", "maxRounds": 3, "maxChangedLines": 400,
                "stages": { "evidence": "on", "sendBack": "on", "review": "on", "post": "on", "merge": "off",
                            "close": "on", "refill": "off" } })
        .to_string(),
    )
    .unwrap();
    let bad = dir.join("bad.json");
    std::fs::write(&bad, r#"{"repos": [], "unknown": 1}"#).unwrap();
    let run = |config: &PathBuf| {
        Command::new(env!("CARGO_BIN_EXE_exec-pool-shipper"))
            .env("EXEC_POOL_SHIPPER_CONFIG", config)
            .env(
                "EXEC_POOL_DB",
                format!(
                    "host={} dbname=none user=none connect_timeout=2",
                    dir.display()
                ),
            )
            .env_remove("CREDENTIALS_DIRECTORY")
            .output()
            .unwrap()
    };
    let out = run(&good);
    assert_eq!(
        out.status.code(),
        Some(75),
        "{}",
        String::from_utf8_lossy(&out.stdout)
    );
    assert!(String::from_utf8_lossy(&out.stdout).contains("\"db_unreachable\""));
    assert_eq!(run(&bad).status.code(), Some(78));
    let _ = std::fs::remove_dir_all(&dir);
}

fn fail_review(pg: &Pg, writer: &str) {
    let mut c = pg.root();
    c.batch_execute("SET session_replication_role = replica")
        .unwrap();
    c.execute(
        "UPDATE attempts SET status = 'failed' WHERE task_id = (SELECT review_task_id FROM ship_reviews \
         WHERE writer_task_id = $1 ORDER BY submitted_at DESC LIMIT 1)",
        &[&writer],
    )
    .unwrap();
}

#[test]
fn a_failed_review_is_retried_once_under_a_new_key_then_is_an_exception() {
    let pg = Pg::new();
    let w = parked(&pg);
    let fake = Fake::new(HEAD);
    let mut s = ship(&pg, &fake, cfg("on", 60), true);
    s.sweep().unwrap();
    fail_review(&pg, &w.id);
    s.sweep().unwrap();
    s.sweep().unwrap();
    assert_eq!(
        pg.count(&format!(
            "SELECT count(*) FROM tasks WHERE idempotency_key = 'review-{}-{HEAD}-1'",
            w.id
        )),
        1,
        "the retry is a new task, not the failed one again"
    );
    assert_eq!(pg.count("SELECT count(*) FROM ship_reviews"), 2);
    assert_eq!(
        pg.count("SELECT count(*) FROM ship_events WHERE stage = 'review_queued'"),
        2,
        "a queued retry records once"
    );
    fail_review(&pg, &w.id);
    s.sweep().unwrap();
    assert_eq!(state(&pg, &w.id), "exception");
    assert!(
        stages(&pg)
            .iter()
            .any(|(_, d, _)| d.as_deref() == Some("ReviewInvalid"))
    );
}

#[test]
fn a_shadow_verdict_never_drives_a_live_stage() {
    let pg = Pg::new();
    let w = parked(&pg);
    let fake = Fake::new(HEAD);
    fake.with(|world| world.comments.push(reply(HEAD, 10)));
    let mut c = cfg("on", 60);
    c.stages.review = StageMode::DryRun;
    let mut s = ship(&pg, &fake, c, true);
    s.sweep().unwrap();
    s.sweep().unwrap();
    assert!(fake.writes().is_empty(), "{:?}", fake.writes());
    assert_eq!(state(&pg, &w.id), "running");
    assert!(stages(&pg).iter().all(|(st, d, dry)| *dry
        && st == "exception"
        && d.as_deref().unwrap_or("").starts_with("merge_ready")));
}

#[test]
fn an_unknown_post_is_read_back_before_any_retry_and_a_failed_read_posts_nothing() {
    let pg = Pg::new();
    let w = parked(&pg);
    let fake = Fake::new(HEAD);
    fake.with(|world| world.post.push_back(Write::Unknown("502".to_owned())));
    let mut s = ship(&pg, &fake, cfg("on", 60), true);
    s.sweep().unwrap();
    finish_review(&pg, &w.id, &reply(HEAD, 6));
    s.sweep().unwrap();
    fake.with(|world| world.marker_fails = true);
    s.sweep().unwrap();
    assert_eq!(
        fake.writes(),
        ["comment 1170"],
        "no second post while the read fails"
    );
    fake.with(|world| world.marker_fails = false);
    s.sweep().unwrap();
    assert_eq!(fake.writes(), ["comment 1170"]);
    assert!(
        stages(&pg)
            .iter()
            .any(|(st, d, _)| st == "posted" && d.as_deref() == Some("found posted"))
    );
}

#[test]
fn a_body_without_the_block_is_sent_back_once_and_no_reviewer_is_queued() {
    let pg = Pg::new();
    let w = parked(&pg);
    let fake = Fake::new(HEAD);
    fake.with(|world| world.pr.as_mut().unwrap().body = "Part of #1137.".to_owned());
    let mut s = ship(&pg, &fake, cfg("on", 60), true);
    s.sweep().unwrap();
    s.sweep().unwrap();
    assert_eq!(
        pg.count(
            "SELECT count(*) FROM inbox WHERE body LIKE 'Pool: before review your PR body needs:%'"
        ),
        1
    );
    assert_eq!(pg.count("SELECT count(*) FROM ship_reviews"), 0);
    assert_eq!(state(&pg, &w.id), "sent_back");
}

#[test]
fn a_dry_run_send_moves_no_round() {
    let pg = Pg::new();
    let w = parked(&pg);
    let fake = Fake::new(HEAD);
    let mut c = cfg("on", 60);
    c.stages.send_back = StageMode::DryRun;
    let mut s = ship(&pg, &fake, c, true);
    s.sweep().unwrap();
    finish_review(&pg, &w.id, &reply(HEAD, 6));
    for _ in 0..4 {
        s.sweep().unwrap();
    }
    let round: i32 = pg
        .root()
        .query_one("SELECT round FROM ship_tasks", &[])
        .unwrap()
        .get(0);
    assert_eq!(round, 0, "a dry findings round is not counted");
    assert_eq!(pg.count("SELECT count(*) FROM inbox"), 0);
    assert_eq!(
        pg.count("SELECT count(*) FROM ship_events WHERE stage = 'sent_back' AND dry_run"),
        1
    );
    assert!(!stages(&pg).iter().any(|(st, _, _)| st == "parked"));
}

#[test]
fn with_merge_off_a_hand_merge_still_records_owed_and_closes() {
    let pg = Pg::new();
    let w = parked(&pg);
    let fake = Fake::new(HEAD);
    let mut c = cfg("on", 60);
    c.stages.merge = StageMode::Off;
    let mut s = ship(&pg, &fake, c, true);
    to_pass(&pg, &w, &mut s);
    s.sweep().unwrap();
    assert_eq!(state(&pg, &w.id), "merge_ready");
    s.sweep().unwrap();
    assert_eq!(
        pg.count("SELECT count(*) FROM ship_events WHERE detail LIKE 'merge_ready%'"),
        1,
        "the hand-off is recorded once"
    );
    fake.with(|world| world.pr = Some(merged(HEAD)));
    s.sweep().unwrap();
    s.sweep().unwrap();
    assert_eq!(state(&pg, &w.id), "done");
    assert_eq!(pg.count("SELECT count(*) FROM ship_owed"), 2);
    assert!(!fake.writes().iter().any(|w| w.starts_with("merge ")));
    assert!(
        fake.writes()
            .contains(&"set_issue 1137 +[] -[] close=true".to_owned())
    );
}

#[test]
fn merge_ready_with_the_merge_stage_on_records_the_hand_off_and_never_merges() {
    let pg = Pg::new();
    let w = parked(&pg);
    let fake = Fake::new(HEAD);
    let mut s = ship(&pg, &fake, cfg("on", 60), true);
    s.act(
        &w.id,
        exec_pool::ship::decide::Action::MergeReady {
            head: HEAD.to_owned(),
        },
    )
    .unwrap();
    assert!(fake.writes().is_empty(), "{:?}", fake.writes());
    assert_eq!(state(&pg, &w.id), "merge_ready");
    assert!(stages(&pg).iter().any(|(st, d, dry)| st == "exception"
        && !dry
        && d.as_deref() == Some(format!("merge_ready PR 1170 head {HEAD}").as_str())));
}

#[test]
fn a_park_whose_label_write_fails_is_an_exception() {
    let pg = Pg::new();
    let w = parked(&pg);
    let fake = Fake::new(HEAD);
    fake.with(|world| world.label_fails = true);
    let mut s = ship(&pg, &fake, cfg("on", 60), true);
    s.act(
        &w.id,
        exec_pool::ship::decide::Action::Park {
            reason: exec_pool::ship::decide::Reason::ReviewRounds,
        },
    )
    .unwrap();
    assert_eq!(state(&pg, &w.id), "exception");
}

fn ready_issue(n: u64) -> exec_pool::ship::refill::Issue {
    exec_pool::ship::refill::Issue {
        repo: REPO.to_owned(),
        number: n,
        title: format!("Brief {n}"),
        body: "Part of #1137.".to_owned(),
        labels: vec!["agent:pool-ready".to_owned()],
        pull_request: false,
    }
}

fn refill_cfg(mode: StageMode) -> Config {
    let mut c = cfg("on", 60);
    c.stages.refill = mode;
    c.refill.epics = vec![1137];
    c.refill.sessions_per_host = std::collections::BTreeMap::from([("acer-swift".to_owned(), 3)]);
    c
}

fn slot_seen(pg: &Pg) {
    let mut s = pg.migrated();
    assert!(s.claim(&claude_slot(), 60).unwrap().is_none());
}

#[test]
fn refill_starts_one_enrolled_session_per_ready_issue_once() {
    let pg = Pg::new();
    slot_seen(&pg);
    let fake = Fake::new(HEAD);
    fake.with(|w| w.issues = vec![ready_issue(1201), ready_issue(1202)]);
    let mut s = ship(&pg, &fake, refill_cfg(StageMode::On), true);
    s.sweep().unwrap();
    s.sweep().unwrap();
    assert_eq!(
        pg.count("SELECT count(*) FROM tasks WHERE idempotency_key IN ('issue-sammasak-nixos-config-1201', 'issue-sammasak-nixos-config-1202')"),
        2
    );
    assert_eq!(
        pg.count(
            "SELECT count(*) FROM ship_tasks WHERE issue IN (1201, 1202) AND state = 'running'"
        ),
        2
    );
    assert_eq!(
        pg.count("SELECT count(*) FROM ship_events WHERE stage = 'refill' AND NOT dry_run"),
        2
    );
    assert_eq!(
        pg.count("SELECT count(*) FROM tasks t JOIN attempts a ON a.task_id = t.id WHERE t.spec->'command'->'argv'->>0 LIKE 'Brief 1201%(closes: #1201).' AND a.status = 'queued'"),
        1
    );
    let mut writes = fake.writes();
    writes.sort();
    assert_eq!(
        writes,
        [
            r#"set_issue 1201 +["agent:pool-running"] -["agent:pool-ready"] close=false"#,
            r#"set_issue 1202 +["agent:pool-running"] -["agent:pool-ready"] close=false"#
        ],
        "one label call per start, none on the second sweep"
    );
}

#[test]
fn a_dry_run_refill_starts_nothing_and_writes_nothing() {
    let pg = Pg::new();
    slot_seen(&pg);
    let fake = Fake::new(HEAD);
    fake.with(|w| w.issues = vec![ready_issue(1201)]);
    let mut s = ship(&pg, &fake, refill_cfg(StageMode::DryRun), true);
    s.sweep().unwrap();
    assert_eq!(
        pg.count("SELECT count(*) FROM tasks WHERE idempotency_key LIKE 'issue-%'"),
        0
    );
    assert_eq!(pg.count("SELECT count(*) FROM ship_tasks"), 0);
    assert!(fake.writes().is_empty());
}

#[test]
fn a_host_whose_slots_are_all_busy_still_counts_as_seen() {
    let pg = Pg::new();
    let _busy = writer(&pg);
    pg.root()
        .execute("UPDATE slots SET seen_at = now() - interval '10 minutes'", &[])
        .unwrap();
    let fake = Fake::new(HEAD);
    fake.with(|w| w.issues = vec![ready_issue(1201), ready_issue(1202), ready_issue(1203), ready_issue(1204)]);
    let mut s = ship(&pg, &fake, refill_cfg(StageMode::On), true);
    s.sweep().unwrap();
    assert_eq!(
        pg.count("SELECT count(*) FROM tasks WHERE idempotency_key LIKE 'issue-%'"),
        2,
        "acer runs an attempt, so it wants its 3; the enrolled running writer is one of them"
    );
}
