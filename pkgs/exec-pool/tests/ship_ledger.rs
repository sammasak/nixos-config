//! The shipper's ledger (migration 0032, `ship::ledger`) against a real PostgreSQL, one throwaway cluster per test,
//! as tests/queue.rs runs them: `initdb`, `postgres` and `pg_ctl` must be on PATH.

#![allow(
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::arithmetic_side_effects,
    clippy::panic,
    reason = "the fixture's helpers: a failure there is the test failing"
)]

use std::collections::BTreeSet;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::thread;
use std::time::{Duration, Instant};

use exec_pool::queue::{Park, QueueError, Store};
use exec_pool::ship::ledger::{Mode, QueueAction, ShipEvent, ShipStage, ShipState, Transition};
use exec_pool::task_result::TaskResult;
use exec_pool::{
    Agent, CheckpointRef, Event, Kind, Outcome, ParkReason, Pins, SchemaVersion, Slot, SlotState,
    Status, TaskSpec,
};
use postgres::fallible_iterator::FallibleIterator;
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
        let root = std::env::temp_dir().join(format!("exec-pool-ship-{}-{n}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        std::fs::create_dir_all(&root).unwrap();
        let ok = Command::new("initdb")
            .args([
                "-U",
                "postgres",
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
        while Client::connect(&pg.admin(), NoTls).is_err() {
            assert!(Instant::now() < deadline, "postgres did not start");
            thread::sleep(Duration::from_millis(50));
        }
        let mut admin = pg.superuser();
        for sql in [
            "CREATE ROLE exec_pool LOGIN",
            "CREATE DATABASE exec_pool OWNER exec_pool",
            "CREATE ROLE exec_pool_submit LOGIN; CREATE ROLE exec_pool_runner LOGIN; CREATE ROLE exec_pool_shipper",
            "GRANT exec_pool_submit TO exec_pool_shipper",
        ] {
            admin.batch_execute(sql).unwrap();
        }
        pg
    }

    fn conninfo(&self) -> String {
        format!(
            "host={} dbname=exec_pool user=exec_pool options='-c lock_timeout=5s'",
            self.root.display()
        )
    }

    fn admin(&self) -> String {
        format!("host={} dbname=postgres user=postgres", self.root.display())
    }

    fn superuser(&self) -> Client {
        Client::connect(&self.admin(), NoTls).unwrap()
    }

    fn migrated(&self) -> Store {
        let mut s = Store::open(&self.conninfo()).unwrap();
        s.migrate().unwrap();
        s
    }

    fn sql(&self) -> Client {
        Client::connect(&self.conninfo(), NoTls).unwrap()
    }

    fn count(&self, query: &str) -> i64 {
        self.sql().query_one(query, &[]).unwrap().get(0)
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

fn session(s: &mut Store, key: &str) -> String {
    let task: TaskSpec = serde_json::from_value(json!({
        "schema_version": 1, "id": "ignored", "idempotency_key": key,
        "source": { "repo": "https://github.com/sammasak/nixos-config.git", "rev": "6266701" },
        "command": { "agent": "claude", "argv": ["write it", "opus"], "workdir": "pkgs/exec-pool" },
        "capabilities": [], "resource_class": "small", "credential_class": "slot",
        "retry": { "max_attempts": 1 }
    }))
    .unwrap();
    s.start_session(&task, 0).unwrap().0
}

fn db_code(r: Result<impl std::fmt::Debug, QueueError>) -> String {
    match r {
        Err(QueueError::Db { code, .. }) => code,
        other => panic!("expected a database refusal, got {other:?}"),
    }
}

const HEAD: &str = "0123456789abcdef0123456789abcdef01234567";

#[test]
fn enrolling_twice_keeps_one_row_and_an_unknown_task_is_refused() {
    let pg = Pg::new();
    let mut s = ready(&pg);
    let id = session(&mut s, "cli:enrol");
    let first = s
        .ship_enrol(&id, "sammasak/nixos-config", Some(1137))
        .unwrap();
    assert_eq!(first.state, ShipState::Running);
    assert_eq!(first.issue, Some(1137));
    let again = s.ship_enrol(&id, "other/repo", None).unwrap();
    assert_eq!(again, first, "a second enrolment returns the row it has");
    assert_eq!(pg.count("SELECT count(*) FROM ship_tasks"), 1);
    assert_eq!(
        db_code(s.ship_enrol("no-such-task", "sammasak/nixos-config", None)),
        "23503"
    );
    let other = session(&mut s, "cli:enrol-2");
    assert_eq!(
        db_code(s.ship_enrol(&other, "sammasak/nixos-config", Some(0))),
        "23514"
    );
}

#[test]
fn a_stale_transition_writes_nothing_and_sends_nothing() {
    let pg = Pg::new();
    let mut s = ready(&pg);
    let id = session(&mut s, "cli:stale");
    s.ship_enrol(&id, "sammasak/nixos-config", None).unwrap();
    let ev = ShipEvent::at(ShipStage::SentBack);
    assert_eq!(
        s.ship_transition(&id, ShipState::Running, ShipState::SentBack, &ev, &[])
            .unwrap(),
        Transition::Moved
    );
    let inbox = pg.count("SELECT count(*) FROM inbox");
    assert_eq!(
        s.ship_transition(
            &id,
            ShipState::Running,
            ShipState::SentBack,
            &ev,
            &[QueueAction::Send("again")]
        )
        .unwrap(),
        Transition::Stale(ShipState::SentBack)
    );
    assert_eq!(pg.count("SELECT count(*) FROM ship_events"), 1);
    assert_eq!(pg.count("SELECT count(*) FROM inbox"), inbox);
    assert!(matches!(
        s.ship_transition(
            "not-enrolled",
            ShipState::Running,
            ShipState::Done,
            &ev,
            &[]
        ),
        Err(QueueError::NotFound(_))
    ));
}

#[test]
fn a_send_commits_with_its_transition_or_not_at_all() {
    let pg = Pg::new();
    let mut s = ready(&pg);
    let id = session(&mut s, "cli:send");
    s.ship_enrol(&id, "sammasak/nixos-config", None).unwrap();
    let unread = "SELECT count(*) FROM inbox WHERE kind = 'message' AND body = 'fix the head'";
    let mut bad = ShipEvent::at(ShipStage::SentBack);
    bad.detail = Some("x".repeat(4097));
    assert_eq!(
        db_code(s.ship_transition(
            &id,
            ShipState::Running,
            ShipState::SentBack,
            &bad,
            &[QueueAction::Send("fix the head")]
        )),
        "23514"
    );
    assert_eq!(pg.count(unread), 0, "the send rolled back with the event");
    assert_eq!(pg.count("SELECT count(*) FROM ship_events"), 0);
    assert_eq!(
        pg.count("SELECT count(*) FROM ship_tasks WHERE state = 'running'"),
        1
    );
    let mut ok = ShipEvent::at(ShipStage::SentBack);
    ok.detail = Some("x".repeat(4096));
    ok.pr = Some(1145);
    ok.head = Some(HEAD.to_owned());
    assert_eq!(
        s.ship_transition(
            &id,
            ShipState::Running,
            ShipState::SentBack,
            &ok,
            &[QueueAction::Send("fix the head")]
        )
        .unwrap(),
        Transition::Moved
    );
    assert_eq!(pg.count(unread), 1);
    let events = s.ship_events(Some(&id), 10).unwrap();
    assert_eq!(events.len(), 1);
    assert_eq!(events[0].stage, ShipStage::SentBack);
    assert_eq!(events[0].pr, Some(1145));
    let pending = s.ship_pending().unwrap();
    assert_eq!(pending.len(), 1);
    assert_eq!(pending[0].task.state, ShipState::SentBack);
    assert_eq!(pending[0].task.head.as_deref(), Some(HEAD));
}

#[test]
fn a_bad_head_a_grade_of_11_and_a_detail_of_4097_bytes_are_refused() {
    let pg = Pg::new();
    let mut s = ready(&pg);
    let id = session(&mut s, "cli:checks");
    s.ship_enrol(&id, "sammasak/nixos-config", None).unwrap();
    let mut head = ShipEvent::at(ShipStage::Graded);
    head.head = Some("0123456789ABCDEF".to_owned());
    let mut grade = ShipEvent::at(ShipStage::Graded);
    grade.grade = Some(11);
    let mut detail = ShipEvent::at(ShipStage::Graded);
    detail.detail = Some("é".repeat(2049));
    for ev in [&head, &grade, &detail] {
        assert_eq!(
            db_code(s.ship_transition(&id, ShipState::Running, ShipState::Reviewing, ev, &[])),
            "23514",
            "{ev:?}"
        );
    }
    assert_eq!(pg.count("SELECT count(*) FROM ship_events"), 0);
    let mut fine = ShipEvent::at(ShipStage::Graded);
    fine.grade = Some(10);
    fine.criteria = Some(json!({ "correctness": 9 }));
    assert_eq!(
        s.ship_transition(&id, ShipState::Running, ShipState::Reviewing, &fine, &[])
            .unwrap(),
        Transition::Moved
    );
}

#[test]
fn a_park_notifies_the_shipper_and_a_running_turn_does_not() {
    let pg = Pg::new();
    let mut s = ready(&pg);
    let id = session(&mut s, "cli:notify");
    let mut listener = pg.sql();
    listener.batch_execute("LISTEN exec_pool_ship").unwrap();
    let heard = |c: &mut Client| -> Vec<String> {
        let mut out = Vec::new();
        let mut notifications = c.notifications();
        let mut it = notifications.timeout_iter(Duration::from_millis(500));
        while let Some(n) = it.next().unwrap() {
            assert_eq!(n.channel(), "exec_pool_ship");
            out.push(n.payload().to_owned());
        }
        out
    };
    let claim = s.claim(&claude_slot(), 60).unwrap().unwrap();
    let (a, epoch) = (claim.attempt.id, claim.attempt.lease_epoch);
    s.apply(
        &a,
        &Event {
            epoch,
            kind: Kind::Start,
        },
        None,
    )
    .unwrap();
    assert!(
        heard(&mut listener).is_empty(),
        "leased and running notify nothing"
    );
    let park = Park {
        reason: ParkReason::TurnEnd,
        checkpoint: Some(CheckpointRef {
            schema_version: SchemaVersion::CURRENT,
            uri: "checkpoint://s/1".to_owned(),
            digest: "sha256-x".to_owned(),
            generation: 0,
            legacy_hosts: exec_pool::Ignored,
        }),
        result: TaskResult::new(Some(Outcome::Succeeded), Some(0), "the turn's answer"),
        upto: claim.turn.expect("a session's turn").upto,
        undelivered: false,
        wake: None,
        transcript: None,
        arm: None,
        memory_killed: Vec::new(),
    };
    s.park(&a, epoch, &park).unwrap();
    assert_eq!(heard(&mut listener), vec![id.clone()]);
    s.ship_enrol(&id, "sammasak/nixos-config", None).unwrap();
    let pending = s.ship_pending().unwrap();
    assert_eq!(pending[0].writer_status, Status::Waiting);
    assert_eq!(pending[0].park_reason.as_deref(), Some("turn_end"));
}

#[test]
fn owed_deploys_and_switches_round_trip() {
    let pg = Pg::new();
    let mut s = ready(&pg);
    let id = session(&mut s, "cli:owed");
    s.ship_enrol(&id, "sammasak/nixos-config", None).unwrap();
    let mut merged = ShipEvent::at(ShipStage::Merged);
    merged.pr = Some(1145);
    merged.head = Some(HEAD.to_owned());
    s.ship_transition(
        &id,
        ShipState::Running,
        ShipState::Merged,
        &merged,
        &[QueueAction::RecordOwed(&["acer-swift", "msi-ms7758"])],
    )
    .unwrap();
    let owed = s.ship_owed(true).unwrap();
    assert_eq!(
        owed.iter().map(|o| o.host.as_str()).collect::<Vec<_>>(),
        ["acer-swift", "msi-ms7758"]
    );
    assert!(
        owed.iter()
            .all(|o| o.pr == Some(1145) && o.head.as_deref() == Some(HEAD))
    );
    assert!(s.ship_clear_owed(owed[0].id).unwrap());
    assert!(!s.ship_clear_owed(owed[0].id).unwrap());
    assert_eq!(s.ship_owed(true).unwrap().len(), 1);
    assert_eq!(s.ship_owed(false).unwrap().len(), 2);
    assert_eq!(s.ship_switch(ShipStage::Posted).unwrap(), None);
    let mut submit = Client::connect(
        &pg.conninfo()
            .replace("user=exec_pool ", "user=exec_pool_submit "),
        NoTls,
    )
    .unwrap();
    submit
        .execute(
            "INSERT INTO ship_switches (stage, mode) VALUES ('posted', 'dry-run')",
            &[],
        )
        .unwrap();
    assert!(
        submit
            .execute(
                "INSERT INTO ship_tasks (task_id, repo, state) VALUES ('x', 'r', 'running')",
                &[]
            )
            .is_err()
    );
    assert_eq!(
        s.ship_switch(ShipStage::Posted).unwrap(),
        Some(Mode::DryRun)
    );
    let mut shipper = Client::connect(
        &pg.conninfo().replace("user=exec_pool ", "user=postgres "),
        NoTls,
    )
    .unwrap();
    shipper
        .batch_execute(
            "SET ROLE exec_pool_shipper; SELECT count(*) FROM ship_tasks, attempts, inbox",
        )
        .unwrap();
}

#[test]
fn the_ship_migration_goes_down_and_up_again() {
    let pg = Pg::new();
    let mut s = pg.migrated();
    let tables = "SELECT count(*) FROM pg_tables WHERE tablename LIKE 'ship\\_%'";
    let role = "SELECT count(*) FROM pg_roles WHERE rolname = 'exec_pool_shipper'";
    let trigger = "SELECT count(*) FROM pg_trigger WHERE tgname = 'ship_notify'";
    assert_eq!(
        (pg.count(tables), pg.count(role), pg.count(trigger)),
        (5, 1, 1)
    );
    s.migrate_down().unwrap();
    assert_eq!((pg.count(role), pg.count(trigger)), (1, 0));
    s.migrate().unwrap();
    assert_eq!(
        (pg.count(tables), pg.count(role), pg.count(trigger)),
        (5, 1, 1)
    );
    let version: i32 = pg
        .sql()
        .query_one("SELECT max(version) FROM schema_migrations", &[])
        .unwrap()
        .get(0);
    assert_eq!(version, 32);
}

#[test]
fn no_migration_creates_drops_or_grants_a_role() {
    let dir = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("migrations");
    let mut offenders = Vec::new();
    for entry in std::fs::read_dir(dir).unwrap() {
        let path = entry.unwrap().path();
        let sql = std::fs::read_to_string(&path).unwrap().to_uppercase();
        if [
            "CREATE ROLE",
            "DROP ROLE",
            "ALTER ROLE",
            "CREATE USER",
            "GRANT EXEC_POOL_",
            "REVOKE EXEC_POOL_",
        ]
        .iter()
        .any(|s| sql.contains(s))
        {
            offenders.push(path);
        }
    }
    assert_eq!(offenders, Vec::<PathBuf>::new());
}

#[test]
fn every_enum_name_parses_back() {
    for v in ShipState::ALL {
        assert_eq!(ShipState::parse(v.as_str()), Some(v));
    }
    for v in ShipStage::ALL {
        assert_eq!(ShipStage::parse(v.as_str()), Some(v));
    }
    for v in Mode::ALL {
        assert_eq!(Mode::parse(v.as_str()), Some(v));
    }
    assert_eq!(ShipState::parse("nope"), None);
}
