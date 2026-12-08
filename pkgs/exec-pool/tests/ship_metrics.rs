//! The shipper's metrics (`ship::metrics`, `exec-pool-queue metrics`) against a real PostgreSQL, one throwaway
//! cluster per test, as `tests/ship_ledger.rs` runs them.

#![allow(
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::arithmetic_side_effects,
    clippy::float_cmp,
    clippy::panic,
    clippy::too_many_lines,
    reason = "the fixture's helpers: a failure there is the test failing"
)]

use std::collections::BTreeSet;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::thread;
use std::time::{Duration, Instant};

use exec_pool::queue::Store;
use exec_pool::ship::ledger::{QueueAction, ShipEvent, ShipStage, ShipState, Transition};
use exec_pool::{Agent, Pins, SchemaVersion, Slot, SlotState, TaskSpec};
use postgres::{Client, NoTls};
use serde_json::json;

static CLUSTERS: AtomicUsize = AtomicUsize::new(0);

struct Pg {
    root: PathBuf,
    server: Option<Child>,
}

impl Pg {
    fn new() -> Self {
        let n = CLUSTERS.fetch_add(1, Ordering::SeqCst);
        let root = std::env::temp_dir().join(format!("exec-pool-shipm-{}-{n}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(&root).unwrap();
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
        let pg = Self {
            root,
            server: Some(server),
        };
        let deadline = Instant::now() + Duration::from_secs(30);
        while Client::connect(&pg.conninfo(), NoTls).is_err() {
            assert!(Instant::now() < deadline, "postgres did not start");
            thread::sleep(Duration::from_millis(50));
        }
        pg.sql()
            .batch_execute(
                "CREATE ROLE exec_pool_submit LOGIN; CREATE ROLE exec_pool_runner LOGIN; \
                 CREATE ROLE exec_pool_shipper; GRANT exec_pool_submit TO exec_pool_shipper",
            )
            .unwrap();
        pg
    }

    fn conninfo(&self) -> String {
        format!(
            "host={} dbname=postgres user=exec_pool options='-c lock_timeout=5s'",
            self.root.display()
        )
    }

    fn migrated(&self) -> Store {
        let mut s = Store::open(&self.conninfo()).unwrap();
        s.migrate().unwrap();
        s
    }

    fn sql(&self) -> Client {
        Client::connect(&self.conninfo(), NoTls).unwrap()
    }
}

impl Drop for Pg {
    fn drop(&mut self) {
        if self.server.is_some() {
            let _ = Command::new("pg_ctl")
                .args(["-m", "immediate", "-w", "stop", "-D"])
                .arg(self.root.join("data"))
                .stdout(Stdio::null())
                .status();
            if let Some(mut s) = self.server.take() {
                let _ = s.wait();
            }
        }
        let _ = std::fs::remove_dir_all(&self.root);
    }
}

fn claude_slot() -> Slot {
    Slot {
        schema_version: SchemaVersion::CURRENT,
        host: "acer-swift".to_owned(),
        id: "pool1".to_owned(),
        state: SlotState::Idle,
        capabilities: BTreeSet::new(),
        agents: BTreeSet::from([Agent::Claude]),
        pins: Pins::default(),
        reserved: None,
    }
}

fn ready(pg: &Pg) -> Store {
    let mut s = pg.migrated();
    assert!(s.claim(&claude_slot(), 60).unwrap().is_none());
    s
}

fn task(key: &str) -> TaskSpec {
    serde_json::from_value(json!({
        "schema_version": 1, "id": "ignored", "idempotency_key": key,
        "source": { "repo": "https://github.com/sammasak/nixos-config.git", "rev": "6266701" },
        "command": { "agent": "claude", "argv": ["write it", "opus"], "workdir": "pkgs/exec-pool" },
        "capabilities": [], "resource_class": "small", "credential_class": "slot",
        "retry": { "max_attempts": 1 }
    }))
    .unwrap()
}

fn session(s: &mut Store, key: &str) -> String {
    s.start_session(&task(key), 0).unwrap().0
}

const HEAD: &str = "0123456789abcdef0123456789abcdef01234567";

fn step(
    s: &mut Store,
    task: &str,
    from: ShipState,
    to: ShipState,
    ev: &ShipEvent,
    actions: &[QueueAction<'_>],
) {
    assert_eq!(
        s.ship_transition(task, from, to, ev, actions).unwrap(),
        Transition::Moved
    );
}

fn line<'a>(out: &'a str, series: &str) -> Option<&'a str> {
    out.lines()
        .find(|l| l.starts_with(series) && l.as_bytes().get(series.len()) == Some(&b' '))
}

fn value(out: &str, series: &str) -> f64 {
    line(out, series)
        .unwrap_or_else(|| panic!("no {series} in\n{out}"))
        .rsplit(' ')
        .next()
        .unwrap()
        .parse()
        .unwrap()
}

#[test]
fn empty_tables_render_every_fixed_series_at_zero_and_no_reason_or_host() {
    let pg = Pg::new();
    let mut s = pg.migrated();
    let out = s.ship_metrics().unwrap();
    for stage in ShipStage::ALL {
        for dry in ["false", "true"] {
            assert_eq!(
                value(
                    &out,
                    &format!(
                        "exec_pool_ship_events_total{{stage=\"{}\",dry_run=\"{dry}\"}}",
                        stage.as_str()
                    )
                ),
                0.0
            );
        }
    }
    let states: Vec<&str> = out
        .lines()
        .filter_map(|l| l.strip_prefix("exec_pool_ship_oldest_seconds{state=\""))
        .map(|l| l.split('"').next().unwrap())
        .collect();
    assert_eq!(
        states,
        [
            "running",
            "sent_back",
            "review_queued",
            "reviewing",
            "merge_ready",
            "merging",
            "parked",
            "exception"
        ]
    );
    assert!(
        out.lines()
            .filter(|l| l.starts_with("exec_pool_ship_oldest_seconds{"))
            .all(|l| l.ends_with(" 0"))
    );
    for series in [
        "exec_pool_ship_review_wait_24h_count",
        "exec_pool_ship_review_wait_24h_sum_seconds",
        "exec_pool_ship_review_wait_24h_max_seconds",
        "exec_pool_ship_merged_rounds_7d_bucket{le=\"1\"}",
        "exec_pool_ship_merged_rounds_7d_bucket{le=\"+Inf\"}",
        "exec_pool_ship_merged_rounds_7d_count",
        "exec_pool_ship_merged_rounds_7d_unknown",
    ] {
        assert_eq!(value(&out, series), 0.0, "{series}");
    }
    assert!(out.contains("# TYPE exec_pool_ship_exceptions_open gauge\n"));
    assert!(!out.contains("exec_pool_ship_exceptions_open{"));
    assert!(!out.contains("exec_pool_ship_owed_deploys{"));
    assert!(!out.contains("task"), "no task id label");
}

#[test]
fn a_queue_before_0032_renders_its_metrics_byte_for_byte() {
    let pg = Pg::new();
    let mut s = pg.migrated();
    pg.sql()
        .batch_execute(include_str!("../migrations/0032_ship.down.sql"))
        .unwrap();
    let queue = s.metrics().unwrap();
    assert_eq!(s.ship_metrics().unwrap(), "");
    assert_eq!(
        format!("{queue}{}", s.ship_metrics().unwrap()),
        s.metrics().unwrap()
    );
    assert!(!queue.contains("exec_pool_ship_"));
}

#[test]
fn an_open_session_before_0032_has_empty_ship_labels_and_an_unsafe_task_id_has_no_row() {
    let pg = Pg::new();
    let mut s = ready(&pg);
    let id = session(&mut s, "cli:pre-0032");
    pg.sql()
        .batch_execute(include_str!("../migrations/0032_ship.down.sql"))
        .unwrap();
    pg.sql()
        .batch_execute(
            "INSERT INTO tasks (id, idempotency_key, spec, max_attempts, session) \
             VALUES ('bad\"id', 'key:bad', '{}', 1, true); \
             INSERT INTO attempts (id, task_id) VALUES ('bad\"id.a', 'bad\"id')",
        )
        .unwrap();
    let out = s.metrics().unwrap();
    assert!(
        out.contains(&format!(
            "exec_pool_session_open_age_seconds{{task=\"{id}\",host=\"none\",slot=\"none\",state=\"queued\",\
             repo=\"\",issue=\"\",pr=\"\",ship=\"\"}} "
        )),
        "{out}"
    );
    assert_eq!(
        out.lines()
            .filter(|l| l.starts_with("exec_pool_session_open_turns{"))
            .count(),
        1,
        "the unsafe id has no row: {out}"
    );
    assert!(!out.contains("bad\""), "{out}");
}

#[test]
fn a_shipped_session_shows_its_wait_rounds_exception_and_owed_hosts() {
    let pg = Pg::new();
    let mut s = ready(&pg);
    let merged = session(&mut s, "cli:merged");
    let broken = session(&mut s, "cli:broken");
    s.ship_enrol(&merged, "sammasak/nixos-config", None)
        .unwrap();
    s.ship_enrol(&broken, "sammasak/nixos-config", None)
        .unwrap();
    let mut queued = ShipEvent::at(ShipStage::ReviewQueued);
    queued.pr = Some(1149);
    queued.head = Some(HEAD.to_owned());
    queued.round = Some(2);
    let reviewer = task("cli:reviewer");
    step(
        &mut s,
        &merged,
        ShipState::Running,
        ShipState::ReviewQueued,
        &queued,
        &[QueueAction::SubmitReview {
            spec: &reviewer,
            key: "ship-review:1149:0123456789abcdef",
            priority: 1,
        }],
    );
    let reviewer_id: String = pg
        .sql()
        .query_one(
            "SELECT review_task_id FROM ship_reviews WHERE writer_task_id = $1",
            &[&merged],
        )
        .unwrap()
        .get(0);
    pg.sql()
        .execute(
            "UPDATE ship_reviews SET submitted_at = now() - interval '90 seconds' WHERE review_task_id = $1",
            &[&reviewer_id],
        )
        .unwrap();
    let attempt_id: String = pg
        .sql()
        .query_one(
            "SELECT id FROM attempts WHERE task_id = $1",
            &[&reviewer_id],
        )
        .unwrap()
        .get(0);
    pg.sql()
        .execute(
            "INSERT INTO events (task_id, attempt_id, lease_epoch, to_status, reason, in_state_ms, since_submit_ms) \
             VALUES ($1, $2, 0, 'running', 'test_start', 0, 0)",
            &[&reviewer_id, &attempt_id],
        )
        .unwrap();
    let mut done = ShipEvent::at(ShipStage::Merged);
    done.round = Some(2);
    done.pr = Some(1149);
    done.head = Some(HEAD.to_owned());
    step(
        &mut s,
        &merged,
        ShipState::ReviewQueued,
        ShipState::Merged,
        &done,
        &[QueueAction::RecordOwed(&["acer-swift", "msi-ms7758"])],
    );
    let mut dry = ShipEvent::at(ShipStage::Exception);
    dry.detail = Some("ci_red: the gate failed on the head".to_owned());
    dry.dry_run = true;
    step(
        &mut s,
        &broken,
        ShipState::Running,
        ShipState::Exception,
        &dry,
        &[],
    );
    pg.sql()
        .execute(
            "INSERT INTO ship_events (task_id, stage, pr, head, round, dry_run, wait_ms, at) \
             VALUES ($1, 'review_queued', 1149, $2, 1, true, 0, now() - interval '20 minutes')",
            &[&broken, &HEAD],
        )
        .unwrap();
    pg.sql()
        .execute(
            "UPDATE ship_tasks SET round = 9 WHERE task_id = $1",
            &[&merged],
        )
        .unwrap();
    pg.sql()
        .execute(
            "INSERT INTO ship_events (task_id, stage, pr, head, round, dry_run, wait_ms) \
             VALUES ($1, 'merged', 1149, $2, 8, true, 0)",
            &[&broken, &HEAD],
        )
        .unwrap();
    let unknown_round = session(&mut s, "cli:unknown-round");
    s.ship_enrol(&unknown_round, "sammasak/nixos-config", None)
        .unwrap();
    let mut unknown_merge = ShipEvent::at(ShipStage::Merged);
    unknown_merge.pr = Some(1149);
    unknown_merge.head = Some(HEAD.to_owned());
    step(
        &mut s,
        &unknown_round,
        ShipState::Running,
        ShipState::Merged,
        &unknown_merge,
        &[],
    );
    let out = s.ship_metrics().unwrap();
    assert_eq!(
        value(
            &out,
            "exec_pool_ship_events_total{stage=\"review_queued\",dry_run=\"false\"}"
        ),
        1.0
    );
    assert_eq!(
        value(
            &out,
            "exec_pool_ship_events_total{stage=\"exception\",dry_run=\"true\"}"
        ),
        1.0
    );
    assert_eq!(
        value(
            &out,
            "exec_pool_ship_events_total{stage=\"exception\",dry_run=\"false\"}"
        ),
        0.0
    );
    assert!(out.contains("# TYPE exec_pool_ship_review_wait_24h_count gauge\n"));
    assert!(out.contains("# TYPE exec_pool_ship_merged_rounds_7d_bucket gauge\n"));
    assert_eq!(value(&out, "exec_pool_ship_review_wait_24h_count"), 1.0);
    let wait = value(&out, "exec_pool_ship_review_wait_24h_sum_seconds");
    assert!((90.0..120.0).contains(&wait), "{wait}");
    assert!((value(&out, "exec_pool_ship_review_wait_24h_max_seconds") - wait).abs() < 1e-6);
    assert_eq!(
        value(&out, "exec_pool_ship_merged_rounds_7d_bucket{le=\"1\"}"),
        0.0
    );
    assert_eq!(
        value(&out, "exec_pool_ship_merged_rounds_7d_bucket{le=\"2\"}"),
        1.0
    );
    assert_eq!(
        value(&out, "exec_pool_ship_merged_rounds_7d_bucket{le=\"+Inf\"}"),
        1.0
    );
    assert_eq!(value(&out, "exec_pool_ship_merged_rounds_7d_sum"), 2.0);
    assert_eq!(value(&out, "exec_pool_ship_merged_rounds_7d_count"), 1.0);
    assert_eq!(value(&out, "exec_pool_ship_merged_rounds_7d_unknown"), 1.0);
    assert_eq!(
        value(&out, "exec_pool_ship_exceptions_open{reason=\"ci_red\"}"),
        1.0
    );
    assert_eq!(
        value(&out, "exec_pool_ship_owed_deploys{host=\"acer-swift\"}"),
        1.0
    );
    assert_eq!(
        value(&out, "exec_pool_ship_owed_deploys{host=\"msi-ms7758\"}"),
        1.0
    );
    pg.sql()
        .execute("UPDATE ship_tasks SET updated_at = now() - interval '700 seconds' WHERE state = 'exception'", &[])
        .unwrap();
    let out = s.ship_metrics().unwrap();
    assert!(value(&out, "exec_pool_ship_oldest_seconds{state=\"exception\"}") >= 700.0);
    assert_eq!(
        value(&out, "exec_pool_ship_oldest_seconds{state=\"running\"}"),
        0.0
    );
    assert!(
        !out.contains(&merged) && !out.contains(&broken),
        "no task id in any series"
    );
}

#[test]
fn ten_thousand_events_render_in_under_a_second() {
    let pg = Pg::new();
    let mut s = ready(&pg);
    let id = session(&mut s, "cli:many");
    s.ship_enrol(&id, "sammasak/nixos-config", None).unwrap();
    pg.sql()
        .execute(
            "INSERT INTO ship_events (task_id, stage, dry_run, wait_ms, at) \
             SELECT $1, (ARRAY['review_queued', 'review_started', 'graded', 'sent_back'])[1 + i % 4], i % 2 = 0, 0, \
               now() - make_interval(secs => 10000 - i) FROM generate_series(1, 10000) i",
            &[&id],
        )
        .unwrap();
    let start = Instant::now();
    let out = s.ship_metrics().unwrap();
    let took = start.elapsed();
    assert!(took < Duration::from_secs(1), "{took:?}");
    let total: f64 = ShipStage::ALL
        .iter()
        .flat_map(|st| {
            ["false", "true"].map(|d| {
                value(
                    &out,
                    &format!(
                        "exec_pool_ship_events_total{{stage=\"{}\",dry_run=\"{d}\"}}",
                        st.as_str()
                    ),
                )
            })
        })
        .sum();
    assert_eq!(total, 10000.0);
    assert_eq!(value(&out, "exec_pool_ship_review_wait_24h_count"), 0.0);
}
