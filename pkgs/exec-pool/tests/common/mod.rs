#![allow(
    dead_code,
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::arithmetic_side_effects,
    clippy::panic,
    reason = "a fixture shared by the PostgreSQL tests: each uses part of it, and a failure here is the test failing"
)]

use std::collections::BTreeSet;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::thread;
use std::time::{Duration, Instant};

use exec_pool::queue::Store;
use exec_pool::{Agent, Pins, SchemaVersion, Slot, SlotState};
use postgres::{Client, NoTls};

static CLUSTERS: AtomicUsize = AtomicUsize::new(0);

pub struct Pg {
    root: PathBuf,
    server: Option<Child>,
}

impl Pg {
    pub fn new() -> Self {
        let n = CLUSTERS.fetch_add(1, Ordering::SeqCst);
        let root = std::env::temp_dir().join(format!("exec-pool-pg-{}-{n}", std::process::id()));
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

    pub fn conninfo(&self) -> String {
        format!(
            "host={} dbname=exec_pool user=exec_pool options='-c lock_timeout=5s'",
            self.root.display()
        )
    }

    pub fn admin(&self) -> String {
        format!("host={} dbname=postgres user=postgres", self.root.display())
    }

    pub fn superuser(&self) -> Client {
        Client::connect(&self.admin(), NoTls).unwrap()
    }

    pub fn migrated(&self) -> Store {
        let mut s = Store::open(&self.conninfo()).unwrap();
        s.migrate().unwrap();
        s
    }

    pub fn sql(&self) -> Client {
        Client::connect(&self.conninfo(), NoTls).unwrap()
    }

    pub fn root(&self) -> Client {
        Client::connect(
            &self.conninfo().replace("user=exec_pool ", "user=postgres "),
            NoTls,
        )
        .unwrap()
    }

    pub fn count(&self, query: &str) -> i64 {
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

pub fn claude_slot() -> Slot {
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
