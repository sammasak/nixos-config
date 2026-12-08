//! `exec-pool-slot-probe` (#1230): whether each pool slot can reach what its work needs, with no model call.
//!
//! `run` (root, from `exec-pool-slot-probe.service`) runs `check` in every running slot whose system has booted, as
//! the slot's user through `systemd-run -M`, and writes `exec_pool_slot_probe_ok{slot,check}` to the textfile `PATH`
//! ([`publish`]: whole or not at all): `check="run"` 0 when the probe did not run there, its report did not parse or
//! came late, or the slot runs but its manager does not answer, else one sample per check. A slot that is not running,
//! or is starting or stopping, has no sample. Each slot is probed on its own thread under its own deadline, so one
//! slot's hang or failure costs only its own samples. The details go to stderr, the unit's journal. Exit 0 whether or
//! not the file was published, so a failed write never fails the unit or degrades the host: a file left unwritten
//! ages, which `ExecPoolSlotProbeStale` reports. Exit 2 usage.
//!
//! `check` (in the slot) prints one JSON [`Outcome`] line per check: dns resolves github.com, model lists the model
//! proxy's models, github lists the repository's refs through the GitHub proxy.

use std::collections::{BTreeMap, BTreeSet};
use std::io::Read as _;
use std::net::{Ipv4Addr, SocketAddr};
use std::path::Path;
use std::process::{Command, ExitCode, Stdio};
use std::sync::mpsc;
use std::thread;
use std::time::{Duration, Instant};

use exec_pool::slot_probe::{
    CHECK_TIMEOUT, Check, Outcome, REPORT_BYTES, Targets, parse_report, publish, render,
    run_checks, shown, valid_repo, valid_slot,
};

const USAGE: &str = "usage: exec-pool-slot-probe check --checks C[,C...] --model-port N --github-port N --repo OWNER/NAME
       exec-pool-slot-probe run --user USER --textfile PATH --model-port N --github-port N --repo OWNER/NAME SLOT=C[,C...]...
  C: dns, model or github";
const RESOLVE: &str = "github.com:443";
const GUEST_LIMIT: &str = "TimeoutStartSec=60";
const SLOT_DEADLINE: Duration = Duration::from_secs(75);

#[derive(Clone)]
struct Common {
    model_port: u16,
    github_port: u16,
    repo: String,
}

impl Common {
    fn targets(&self) -> Targets {
        let local = |port| SocketAddr::from((Ipv4Addr::LOCALHOST, port));
        Targets {
            name: RESOLVE.to_owned(),
            model: local(self.model_port),
            github: local(self.github_port),
            repo: self.repo.clone(),
        }
    }

    fn args(&self) -> [String; 6] {
        [
            "--model-port".to_owned(),
            self.model_port.to_string(),
            "--github-port".to_owned(),
            self.github_port.to_string(),
            "--repo".to_owned(),
            self.repo.clone(),
        ]
    }
}

fn checks(list: &str) -> Result<Vec<Check>, String> {
    let mut out = Vec::new();
    for c in list.split(',').map(Check::parse) {
        let c = c?;
        if out.contains(&c) {
            return Err(format!("{} given twice", c.as_str()));
        }
        out.push(c);
    }
    Ok(out)
}

fn parse<'a>(
    args: &'a [String],
    flags: &[&str],
) -> Result<(BTreeMap<String, &'a str>, Vec<&'a str>), String> {
    let mut values = BTreeMap::new();
    let mut rest = Vec::new();
    let mut it = args.iter();
    while let Some(a) = it.next() {
        if !a.starts_with("--") {
            rest.push(a.as_str());
            continue;
        }
        if !flags.contains(&a.as_str()) {
            return Err(format!("unexpected {a:?}"));
        }
        let v = it.next().ok_or_else(|| format!("{a} needs a value"))?;
        if values.insert(a.clone(), v.as_str()).is_some() {
            return Err(format!("{a} given twice"));
        }
    }
    for f in flags {
        if !values.contains_key(*f) {
            return Err(format!("{f} is required"));
        }
    }
    Ok((values, rest))
}

fn common(values: &BTreeMap<String, &str>) -> Result<Common, String> {
    let port = |f: &str| {
        values
            .get(f)
            .and_then(|v| v.parse::<u16>().ok())
            .filter(|p| *p > 0)
            .ok_or_else(|| format!("{f} must be a port, 1 to 65535"))
    };
    let repo = values.get("--repo").copied().unwrap_or_default();
    if !valid_repo(repo) {
        return Err(format!("--repo {repo:?} is not OWNER/NAME"));
    }
    Ok(Common {
        model_port: port("--model-port")?,
        github_port: port("--github-port")?,
        repo: repo.to_owned(),
    })
}

const COMMON: [&str; 3] = ["--model-port", "--github-port", "--repo"];

fn check(args: &[String]) -> Result<(Common, Vec<Check>), String> {
    let (values, rest) = parse(args, &[COMMON.as_slice(), &["--checks"]].concat())?;
    if let Some(r) = rest.first() {
        return Err(format!("unexpected {r:?}"));
    }
    Ok((
        common(&values)?,
        checks(values.get("--checks").copied().unwrap_or_default())?,
    ))
}

#[derive(Debug, PartialEq, Eq)]
enum Reach {
    Skip,
    Probe,
    Unreachable(String),
}

fn reach(active: bool, state: Result<&str, String>) -> Reach {
    if !active {
        return Reach::Skip;
    }
    match state {
        Ok("running" | "degraded") => Reach::Probe,
        Ok("initializing" | "starting" | "stopping") => Reach::Skip,
        Ok("") => Reach::Unreachable("is-system-running printed nothing".to_owned()),
        Ok(other) => Reach::Unreachable(format!("is-system-running: {}", shown(other))),
        Err(e) => Reach::Unreachable(e),
    }
}

fn booted(slot: &str) -> Reach {
    let active = Command::new("systemctl")
        .args(["is-active", "--quiet", &format!("container@{slot}.service")])
        .status()
        .is_ok_and(|s| s.success());
    let state = Command::new("systemctl")
        .args(["-M", slot, "is-system-running"])
        .stdin(Stdio::null())
        .stderr(Stdio::null())
        .output()
        .map(|o| String::from_utf8_lossy(&o.stdout).trim().to_owned())
        .map_err(|e| format!("systemctl -M {slot}: {e}"));
    reach(active, state.as_deref().map_err(Clone::clone))
}

fn guest_argv(slot: &str, user: &str, exe: &str, c: &Common, wanted: &[Check]) -> Vec<String> {
    let list: Vec<&str> = wanted.iter().map(|c| c.as_str()).collect();
    [
        "-M",
        slot,
        &format!("--uid={user}"),
        "--expand-environment=no",
        "--wait",
        "--pipe",
        "--quiet",
        "--collect",
        "--service-type=oneshot",
        "-p",
        GUEST_LIMIT,
        "--",
        exe,
        "check",
        "--checks",
        &list.join(","),
    ]
    .iter()
    .map(|a| (*a).to_owned())
    .chain(c.args())
    .collect()
}

fn probe(slot: &str, user: &str, c: &Common, wanted: &[Check]) -> Result<Vec<Outcome>, String> {
    let exe = std::env::current_exe().map_err(|e| format!("own path: {e}"))?;
    let mut child = Command::new("systemd-run")
        .args(guest_argv(slot, user, &exe.to_string_lossy(), c, wanted))
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| format!("systemd-run: {e}"))?;
    let mut report = String::new();
    let read = child
        .stdout
        .take()
        .ok_or_else(|| "systemd-run: no stdout".to_owned())?
        .take(REPORT_BYTES)
        .read_to_string(&mut report);
    let status = child.wait().map_err(|e| format!("systemd-run: {e}"))?;
    read.map_err(|e| format!("its report: {e}"))?;
    if !status.success() {
        return Err(format!("systemd-run: {status}"));
    }
    parse_report(&report, wanted)
}

struct Run<'a> {
    common: Common,
    user: &'a str,
    textfile: &'a Path,
    slots: BTreeMap<String, Vec<Check>>,
}

fn run_args(args: &[String]) -> Result<Run<'_>, String> {
    let (values, rest) = parse(
        args,
        &[COMMON.as_slice(), &["--user", "--textfile"]].concat(),
    )?;
    let common = common(&values)?;
    let user = values.get("--user").copied().unwrap_or_default();
    if user.is_empty()
        || !user
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"_-".contains(&b))
    {
        return Err(format!("--user {user:?} is not a user name"));
    }
    let textfile = Path::new(values.get("--textfile").copied().unwrap_or_default());
    if textfile.file_name().is_none() {
        return Err(format!("--textfile {:?} names no file", textfile.display()));
    }
    let mut slots = BTreeMap::new();
    for s in rest {
        let (slot, list) = s
            .split_once('=')
            .ok_or_else(|| format!("{s:?} is not SLOT=CHECKS"))?;
        if !valid_slot(slot) {
            return Err(format!("slot {slot:?}: 1 to 32 of a-z, 0-9 and -"));
        }
        if slots.insert(slot.to_owned(), checks(list)?).is_some() {
            return Err(format!("slot {slot} given twice"));
        }
    }
    if slots.is_empty() {
        return Err("no SLOT=CHECKS".to_owned());
    }
    Ok(Run {
        common,
        user,
        textfile,
        slots,
    })
}

fn samples(slot: &str, got: Result<Vec<Outcome>, String>) -> BTreeMap<Check, bool> {
    match got {
        Ok(outcomes) => {
            let mut m = BTreeMap::from([(Check::Run, true)]);
            for o in outcomes {
                let verdict = if o.ok { "ok" } else { "FAILED" };
                eprintln!(
                    "{slot}: {} {verdict}: {}",
                    o.check.as_str(),
                    shown(&o.detail)
                );
                m.insert(o.check, o.ok);
            }
            m
        }
        Err(e) => {
            eprintln!("{slot}: run FAILED: {e}");
            BTreeMap::from([(Check::Run, false)])
        }
    }
}

type Reported = (String, Option<Result<Vec<Outcome>, String>>);

fn gather<'a>(
    rx: &mpsc::Receiver<Reported>,
    slots: impl Iterator<Item = &'a String>,
    limit: Duration,
) -> BTreeMap<String, BTreeMap<Check, bool>> {
    let mut pending: BTreeSet<&String> = slots.collect();
    let mut results: BTreeMap<String, BTreeMap<Check, bool>> = BTreeMap::new();
    let deadline = Instant::now()
        .checked_add(limit)
        .unwrap_or_else(Instant::now);
    while let Some(left) = deadline.checked_duration_since(Instant::now()) {
        let Ok((slot, got)) = rx.recv_timeout(left) else {
            break;
        };
        pending.remove(&slot);
        if let Some(got) = got {
            results.insert(slot.clone(), samples(&slot, got));
        }
    }
    for slot in pending {
        let late = Err(format!("no result in {}s", limit.as_secs()));
        results.insert(slot.clone(), samples(slot, late));
    }
    results
}

fn run(
    Run {
        common: c,
        user,
        textfile: file,
        slots,
    }: &Run,
) -> Result<(), String> {
    let (tx, rx) = mpsc::channel();
    for (slot, wanted) in slots {
        let (tx, slot, user, c, wanted) = (
            tx.clone(),
            slot.clone(),
            (*user).to_owned(),
            c.clone(),
            wanted.clone(),
        );
        thread::spawn(move || {
            let got = match booted(&slot) {
                Reach::Skip => None,
                Reach::Probe => Some(probe(&slot, &user, &c, &wanted)),
                Reach::Unreachable(why) => Some(Err(why)),
            };
            let _ = tx.send((slot, got));
        });
    }
    drop(tx);
    let results = gather(&rx, slots.keys(), SLOT_DEADLINE);
    publish(file, &render(&results)).map_err(|e| format!("{}: not published: {e}", file.display()))
}

fn main() -> ExitCode {
    let Ok(args) = std::env::args_os()
        .skip(1)
        .map(std::ffi::OsString::into_string)
        .collect::<Result<Vec<String>, _>>()
    else {
        eprintln!("exec-pool-slot-probe: an argument is not UTF-8\n{USAGE}");
        return ExitCode::from(2);
    };
    let outcome = match args.split_first() {
        Some((cmd, rest)) if cmd == "check" => check(rest).map(|(c, list)| {
            for o in run_checks(&list, &c.targets(), CHECK_TIMEOUT) {
                println!("{}", serde_json::to_string(&o).unwrap_or_default());
            }
            Ok(())
        }),
        Some((cmd, rest)) if cmd == "run" => run_args(rest).map(|r| run(&r)),
        _ => Err("check or run".to_owned()),
    };
    match outcome {
        Ok(Ok(())) => ExitCode::SUCCESS,
        Ok(Err(e)) => {
            eprintln!("exec-pool-slot-probe: {e}");
            ExitCode::SUCCESS
        }
        Err(e) => {
            eprintln!("exec-pool-slot-probe: {e}\n{USAGE}");
            ExitCode::from(2)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn args(a: &str) -> Vec<String> {
        a.split(' ').map(str::to_owned).collect()
    }

    const BASE: &str = "--user lukas --textfile /run/t/p.prom --model-port 4100 --github-port 4102 --repo sammasak/nixos-config";

    #[test]
    fn run_arguments() {
        let a = args(&format!("{BASE} pool1=dns,model,github pool2=dns"));
        let r = run_args(&a).unwrap();
        assert_eq!(r.user, "lukas");
        assert_eq!(r.textfile, Path::new("/run/t/p.prom"));
        assert_eq!(r.common.model_port, 4100);
        assert_eq!(r.slots["pool1"], [Check::Dns, Check::Model, Check::Github]);
        assert_eq!(r.slots["pool2"], [Check::Dns]);
        assert!(
            r.common
                .args()
                .join(" ")
                .contains("--repo sammasak/nixos-config")
        );
    }

    #[test]
    fn run_refusals() {
        let refused = |a: &str, why: &str| {
            let v = args(a);
            let e = run_args(&v).err().unwrap_or_default();
            assert!(e.contains(why), "{a:?}: {e:?}");
        };
        refused(BASE, "no SLOT=CHECKS");
        refused(&format!("{BASE} pool1"), "is not SLOT=CHECKS");
        refused(&format!("{BASE} pool1="), "unknown check");
        refused(&format!("{BASE} pool1=dns,dns"), "dns given twice");
        refused(&format!("{BASE} pool1=run"), "unknown check");
        refused(
            &format!("{BASE} pool1=dns pool1=github"),
            "pool1 given twice",
        );
        refused(&format!("{BASE} Pool1=dns"), "slot \"Pool1\"");
        refused(&format!("{BASE} =dns"), "slot \"\"");
        refused(&format!("{BASE} pool1=dns --user x"), "--user given twice");
        refused(&format!("{BASE} pool1=dns --bogus x"), "unexpected");
        refused(&format!("{BASE} pool1=dns --repo"), "--repo needs a value");
        refused("--user lukas pool1=dns", "is required");
        let swap = |from: &str, to: &str| format!("{} pool1=dns", BASE.replace(from, to));
        refused(
            &swap("--model-port 4100", "--model-port 0"),
            "--model-port must be a port",
        );
        refused(
            &swap("--model-port 4100", "--model-port 65536"),
            "--model-port must be a port",
        );
        refused(
            &swap("--model-port 4100", "--model-port x"),
            "--model-port must be a port",
        );
        refused(
            &swap("--model-port 4100", "--model-port -1"),
            "--model-port must be a port",
        );
        refused(
            &swap("--repo sammasak/nixos-config", "--repo sammasak"),
            "is not OWNER/NAME",
        );
        refused(&swap("--user lukas", "--user lu;kas"), "is not a user name");
        refused(&swap("/run/t/p.prom", "/"), "names no file");
        for (port, n) in [("1", 1), ("65535", 65535)] {
            let r = run_args(&args(&swap(
                "--github-port 4102",
                &format!("--github-port {port}"),
            )))
            .map(|r| r.common.github_port);
            assert_eq!(r, Ok(n));
        }
        let mut odd = args(&format!("{BASE} pool1=dns"));
        odd[3] = "/run/t/a\nb.prom".to_owned();
        assert_eq!(
            run_args(&odd).unwrap().textfile,
            Path::new("/run/t/a\nb.prom")
        );
        odd[1] = String::new();
        assert!(
            run_args(&odd)
                .err()
                .unwrap_or_default()
                .contains("is not a user name")
        );
    }

    #[test]
    fn check_arguments() {
        let ok = args("--checks dns,github --model-port 4100 --github-port 4102 --repo a/b");
        let (c, list) = check(&ok).unwrap();
        assert_eq!(list, [Check::Dns, Check::Github]);
        assert_eq!(
            c.targets().github,
            SocketAddr::from((Ipv4Addr::LOCALHOST, 4102))
        );
        assert_eq!(c.targets().name, "github.com:443");
        let extra = args("--checks dns --model-port 4100 --github-port 4102 --repo a/b pool1");
        assert!(check(&extra).is_err());
        assert!(check(&args("--checks dns")).is_err());
    }

    #[test]
    fn a_slot_past_the_deadline_is_a_failed_run() {
        let slots = ["pool1".to_owned(), "pool2".to_owned(), "pool3".to_owned()];
        let (tx, rx) = mpsc::channel();
        tx.send(("pool1".to_owned(), Some(Ok(Vec::new())))).unwrap();
        tx.send(("pool2".to_owned(), None)).unwrap();
        let start = Instant::now();
        let got = gather(&rx, slots.iter(), Duration::from_millis(300));
        assert!(start.elapsed() < Duration::from_secs(2));
        drop(tx);
        assert_eq!(
            got,
            BTreeMap::from([
                ("pool1".to_owned(), BTreeMap::from([(Check::Run, true)])),
                ("pool3".to_owned(), BTreeMap::from([(Check::Run, false)])),
            ])
        );
    }

    #[test]
    fn a_running_slot_the_probe_cannot_reach_is_a_failed_run() {
        assert_eq!(reach(false, Ok("running")), Reach::Skip);
        assert_eq!(reach(false, Err("no bus".to_owned())), Reach::Skip);
        assert_eq!(reach(true, Ok("running")), Reach::Probe);
        assert_eq!(reach(true, Ok("degraded")), Reach::Probe);
        for booting in ["initializing", "starting", "stopping"] {
            assert_eq!(reach(true, Ok(booting)), Reach::Skip, "{booting}");
        }
        for broken in ["", "offline", "maintenance", "unknown", "running\nforged"] {
            assert!(
                matches!(reach(true, Ok(broken)), Reach::Unreachable(_)),
                "{broken:?}"
            );
        }
        assert_eq!(
            reach(true, Err("systemctl -M pool1: denied".to_owned())),
            Reach::Unreachable("systemctl -M pool1: denied".to_owned())
        );
    }

    #[test]
    fn the_guest_unit_is_bounded_as_a_oneshot() {
        let c = check(&args(
            "--checks dns --model-port 4100 --github-port 4102 --repo a/b",
        ))
        .unwrap()
        .0;
        let argv = guest_argv(
            "pool1",
            "lukas",
            "/nix/store/x/bin/p",
            &c,
            &[Check::Dns, Check::Github],
        );
        let unit_type = argv.iter().position(|a| a == "--service-type=oneshot");
        let limit = argv
            .windows(2)
            .position(|w| w == ["-p", "TimeoutStartSec=60"]);
        assert!(unit_type.is_some() && limit.is_some(), "{argv:?}");
        assert!(
            !argv.iter().any(|a| a.starts_with("RuntimeMaxSec")),
            "{argv:?}"
        );
        let sep = argv.iter().position(|a| a == "--").unwrap();
        assert!(limit.unwrap() < sep);
        assert_eq!(
            argv[sep + 1..].join(" "),
            "/nix/store/x/bin/p check --checks dns,github --model-port 4100 --github-port 4102 --repo a/b"
        );
        assert_eq!(argv[..2], ["-M", "pool1"]);
        assert!(argv.contains(&"--uid=lukas".to_owned()));
    }

    #[test]
    fn samples_mark_the_run() {
        let o = |check, ok| Outcome {
            check,
            ok,
            detail: String::new(),
        };
        assert_eq!(
            samples(
                "pool1",
                Ok(vec![o(Check::Dns, false), o(Check::Github, true)])
            ),
            BTreeMap::from([
                (Check::Run, true),
                (Check::Dns, false),
                (Check::Github, true)
            ])
        );
        assert_eq!(
            samples("pool1", Err("systemd-run: exit status: 1".to_owned())),
            BTreeMap::from([(Check::Run, false)])
        );
    }
}
