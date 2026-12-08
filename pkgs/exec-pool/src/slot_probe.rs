//! The pool slots' path probe (#1230), with no model call.
//!
//! From inside a slot, as its user: whether github.com resolves and whether the slot's model and GitHub proxies
//! answer. `exec-pool-slot-probe` runs it in each running slot
//! through `systemd-run -M` and renders the results for node-exporter's textfile directory, which
//! `ExecPoolSlotProbeFailed` reads.

use std::collections::BTreeMap;
use std::fmt::Write as _;
use std::fs;
use std::io::{self, Read as _, Write as _};
use std::net::{SocketAddr, TcpStream, ToSocketAddrs as _};
use std::path::Path;
use std::sync::mpsc;
use std::thread;
use std::time::Duration;

use serde::{Deserialize, Serialize};

/// The metric each result is a sample of.
pub const METRIC: &str = "exec_pool_slot_probe_ok";
/// How long one check may take in the guest.
pub const CHECK_TIMEOUT: Duration = Duration::from_secs(10);
/// The most of a guest's detail the host logs.
pub const DETAIL_CHARS: usize = 200;
/// The most of the guest's report the host reads.
pub const REPORT_BYTES: u64 = 64 << 10;

/// One path a slot's work depends on.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Check {
    /// github.com resolves through the slot's resolver.
    Dns,
    /// The model proxy lists the models upstream: the host's credential and route work.
    Model,
    /// The GitHub proxy serves the repository's refs.
    Github,
    /// The probe ran in the slot and reported every check it was given; host side only.
    Run,
}

impl Check {
    #[must_use]
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Dns => "dns",
            Self::Model => "model",
            Self::Github => "github",
            Self::Run => "run",
        }
    }

    /// # Errors
    /// A name other than `dns`, `model` or `github`.
    pub fn parse(name: &str) -> Result<Self, String> {
        match name {
            "dns" => Ok(Self::Dns),
            "model" => Ok(Self::Model),
            "github" => Ok(Self::Github),
            other => Err(format!("unknown check {other:?}: dns, model or github")),
        }
    }
}

/// One check's result, one JSON line of the guest's report.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Outcome {
    pub check: Check,
    pub ok: bool,
    /// For the journal; never a label.
    pub detail: String,
}

/// Where the checks look, as the slot sees it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Targets {
    /// A `host:port` the dns check resolves.
    pub name: String,
    pub model: SocketAddr,
    pub github: SocketAddr,
    /// `owner/name`, whose refs the github check lists.
    pub repo: String,
}

/// Whether `repo` is `owner/name` of letters, digits, `.`, `_` and `-`: it goes into a request line.
#[must_use]
pub fn valid_repo(repo: &str) -> bool {
    let part = |p: &str| {
        !p.is_empty()
            && p != "."
            && p != ".."
            && p.bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
    };
    repo.split_once('/')
        .is_some_and(|(owner, name)| part(owner) && part(name))
}

/// Whether `slot` can be a label value and a machine name: 1 to 32 lower-case letters, digits and `-`.
#[must_use]
pub fn valid_slot(slot: &str) -> bool {
    (1..=32).contains(&slot.len())
        && slot
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
}

/// `f`'s value if it returns within `timeout`; its thread is left behind otherwise.
#[must_use]
pub fn within<T: Send + 'static>(
    timeout: Duration,
    f: impl FnOnce() -> T + Send + 'static,
) -> Option<T> {
    let (tx, rx) = mpsc::channel();
    thread::spawn(move || {
        let _ = tx.send(f());
    });
    rx.recv_timeout(timeout).ok()
}

/// `name` resolved within `timeout`.
#[must_use]
pub fn resolve(name: &str, timeout: Duration) -> Outcome {
    let owned = name.to_owned();
    let (ok, detail) = match within(timeout, move || {
        owned.to_socket_addrs().map(Iterator::count)
    }) {
        Some(Ok(0)) => (false, format!("{name}: no address")),
        Some(Ok(n)) => (true, format!("{name}: {n} address(es)")),
        Some(Err(e)) => (false, format!("{name}: {e}")),
        None => (
            false,
            format!("{name}: no answer in {}s", timeout.as_secs()),
        ),
    };
    Outcome {
        check: Check::Dns,
        ok,
        detail,
    }
}

/// The status code of an HTTP/1.x response's first line.
#[must_use]
pub fn status_line(head: &str) -> Option<u16> {
    let mut words = head.lines().next()?.split(' ');
    let version = words.next()?;
    let code = words.next()?;
    (version.starts_with("HTTP/1.") && code.len() == 3)
        .then(|| code.parse().ok())
        .flatten()
}

/// `GET path` to `addr`, its status code; the connection, the write and the read each within `timeout`.
///
/// # Errors
/// The connection or I/O error, or a reply that is not an HTTP status line.
pub fn get(
    addr: SocketAddr,
    path: &str,
    headers: &[(&str, &str)],
    timeout: Duration,
) -> io::Result<u16> {
    let mut stream = TcpStream::connect_timeout(&addr, timeout)?;
    stream.set_read_timeout(Some(timeout))?;
    stream.set_write_timeout(Some(timeout))?;
    let mut request = format!("GET {path} HTTP/1.1\r\nHost: {addr}\r\nConnection: close\r\n");
    for (k, v) in headers {
        let _ = write!(request, "{k}: {v}\r\n");
    }
    request.push_str("\r\n");
    stream.write_all(request.as_bytes())?;
    let mut head = Vec::new();
    stream.take(256).read_to_end(&mut head)?;
    status_line(&String::from_utf8_lossy(&head))
        .ok_or_else(|| io::Error::other("no HTTP status line in the reply"))
}

fn answered(check: Check, what: &str, reply: io::Result<u16>) -> Outcome {
    let (ok, detail) = match reply {
        Ok(200) => (true, format!("{what}: 200")),
        Ok(code) => (false, format!("{what}: {code}")),
        Err(e) => (false, format!("{what}: {e}")),
    };
    Outcome { check, ok, detail }
}

/// The model proxy's model list: 200 only when the host reached the provider with its credential. No model runs.
#[must_use]
pub fn model(addr: SocketAddr, timeout: Duration) -> Outcome {
    let path = "/v1/models";
    let reply = get(addr, path, &[("anthropic-version", "2023-06-01")], timeout);
    answered(Check::Model, &format!("{addr}{path}"), reply)
}

/// The GitHub proxy's ref advertisement for `repo`, as a fetch starts.
#[must_use]
pub fn github(addr: SocketAddr, repo: &str, timeout: Duration) -> Outcome {
    let path = format!("/{repo}/info/refs?service=git-upload-pack");
    let reply = get(addr, &path, &[], timeout);
    answered(Check::Github, &format!("{addr}{path}"), reply)
}

/// Each of `checks` against `targets`, in order, each failed when it takes over `timeout` in all.
#[must_use]
pub fn run_checks(checks: &[Check], targets: &Targets, timeout: Duration) -> Vec<Outcome> {
    checks
        .iter()
        .filter(|c| **c != Check::Run)
        .map(|&check| {
            let t = targets.clone();
            within(timeout, move || match check {
                Check::Dns => resolve(&t.name, timeout),
                Check::Model => model(t.model, timeout),
                Check::Github | Check::Run => github(t.github, &t.repo, timeout),
            })
            .unwrap_or_else(|| Outcome {
                check,
                ok: false,
                detail: format!("no result in {}s", timeout.as_secs()),
            })
        })
        .collect()
}

/// `detail` for one journal line: at most [`DETAIL_CHARS`] characters, escaped.
#[must_use]
pub fn shown(detail: &str) -> String {
    format!(
        "{:?}",
        detail.chars().take(DETAIL_CHARS).collect::<String>()
    )
}

/// The guest's report: each of `wanted` exactly once, nothing else.
///
/// # Errors
/// A line that is not an [`Outcome`], a check not wanted or repeated, or one missing.
pub fn parse_report(report: &str, wanted: &[Check]) -> Result<Vec<Outcome>, String> {
    let mut seen: BTreeMap<Check, Outcome> = BTreeMap::new();
    for line in report.lines().filter(|l| !l.trim().is_empty()) {
        let o: Outcome = serde_json::from_str(line)
            .map_err(|e| format!("a report line is not a result: {e}"))?;
        if !wanted.contains(&o.check) {
            return Err(format!("{} was not asked for", o.check.as_str()));
        }
        if seen.insert(o.check, o.clone()).is_some() {
            return Err(format!("{} reported twice", o.check.as_str()));
        }
    }
    wanted
        .iter()
        .map(|c| {
            seen.remove(c)
                .ok_or_else(|| format!("{} not reported", c.as_str()))
        })
        .collect()
}

/// Replaces `file` with `text` whole.
///
/// Written beside it under a name node-exporter does not read, then renamed over it, so a reader sees the old file or
/// the new one. On a failure the temporary file is removed and `file` is untouched.
///
/// # Errors
/// What writing or renaming reports.
pub fn publish(file: &Path, text: &str) -> io::Result<()> {
    let tmp = file.with_extension("prom.tmp");
    let written = fs::write(&tmp, text).and_then(|()| fs::rename(&tmp, file));
    if written.is_err() {
        let _ = fs::remove_file(&tmp);
    }
    written
}

/// The textfile: per slot, its `run` sample and each check's, `1` passed, `0` failed.
#[must_use]
pub fn render(slots: &BTreeMap<String, BTreeMap<Check, bool>>) -> String {
    let mut text = format!(
        "# HELP {METRIC} A pool slot's last probe from inside it: 1 passed, 0 failed (check=\"run\": the probe ran and reported).\n# TYPE {METRIC} gauge\n"
    );
    for (slot, checks) in slots {
        for (check, ok) in checks {
            let _ = writeln!(
                text,
                "{METRIC}{{slot=\"{slot}\",check=\"{}\"}} {}",
                check.as_str(),
                u8::from(*ok)
            );
        }
    }
    text
}

#[cfg(test)]
mod tests {
    use std::net::TcpListener;

    use super::*;

    const T: Duration = Duration::from_secs(2);

    fn serve(reply: &'static str) -> (SocketAddr, thread::JoinHandle<String>) {
        let l = TcpListener::bind("127.0.0.1:0").unwrap();
        let addr = l.local_addr().unwrap();
        let h = thread::spawn(move || {
            let (mut s, _) = l.accept().unwrap();
            let mut buf = [0u8; 1024];
            let n = s.read(&mut buf).unwrap();
            s.write_all(reply.as_bytes()).unwrap();
            String::from_utf8_lossy(&buf[..n]).into_owned()
        });
        (addr, h)
    }

    fn closed_port() -> SocketAddr {
        TcpListener::bind("127.0.0.1:0")
            .unwrap()
            .local_addr()
            .unwrap()
    }

    #[test]
    fn status_lines() {
        assert_eq!(status_line("HTTP/1.1 200 OK\r\n"), Some(200));
        assert_eq!(status_line("HTTP/1.0 502 Bad Gateway"), Some(502));
        assert_eq!(status_line("HTTP/1.1 200"), Some(200));
        assert_eq!(status_line(""), None);
        assert_eq!(status_line("SSH-2.0-OpenSSH"), None);
        assert_eq!(status_line("HTTP/2 200"), None);
        assert_eq!(status_line("HTTP/1.1 2000 OK"), None);
        assert_eq!(status_line("HTTP/1.1 abc OK"), None);
    }

    #[test]
    fn model_passes_on_200_only() {
        let (addr, h) = serve("HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n");
        let o = model(addr, T);
        let req = h.join().unwrap();
        assert!(o.ok, "{o:?}");
        assert!(req.starts_with("GET /v1/models HTTP/1.1\r\n"), "{req}");
        assert!(req.contains("anthropic-version: 2023-06-01\r\n"), "{req}");
        let (addr, h) = serve("HTTP/1.1 502 Bad Gateway\r\n\r\n");
        let o = model(addr, T);
        h.join().unwrap();
        assert!(!o.ok);
        assert!(o.detail.ends_with(": 502"), "{o:?}");
        let o = model(closed_port(), T);
        assert!(!o.ok, "{o:?}");
    }

    #[test]
    fn github_asks_for_the_refs() {
        let (addr, h) = serve("HTTP/1.1 200 OK\r\n\r\n");
        let o = github(addr, "sammasak/nixos-config", T);
        let req = h.join().unwrap();
        assert!(o.ok, "{o:?}");
        assert!(
            req.starts_with(
                "GET /sammasak/nixos-config/info/refs?service=git-upload-pack HTTP/1.1\r\n"
            ),
            "{req}"
        );
        let (addr, h) = serve("HTTP/1.1 403 Forbidden\r\n\r\n");
        assert!(!github(addr, "sammasak/nixos-config", T).ok);
        h.join().unwrap();
    }

    #[test]
    fn a_silent_proxy_times_out() {
        let l = TcpListener::bind("127.0.0.1:0").unwrap();
        let o = model(l.local_addr().unwrap(), Duration::from_millis(200));
        assert!(!o.ok, "{o:?}");
    }

    #[test]
    fn a_reply_that_is_not_http_fails() {
        let (addr, h) = serve("garbage\r\n");
        assert!(!model(addr, T).ok);
        h.join().unwrap();
        let (addr, h) = serve("");
        assert!(!model(addr, T).ok);
        h.join().unwrap();
    }

    #[test]
    fn resolution() {
        assert!(resolve("localhost:443", T).ok);
        let o = resolve("nothing.invalid:443", T);
        assert!(!o.ok, "{o:?}");
        assert!(!resolve("no-port", T).ok);
    }

    #[test]
    fn repos_and_slots() {
        assert!(valid_repo("sammasak/nixos-config"));
        assert!(valid_repo("a.b/c_d-1"));
        for bad in [
            "",
            "/",
            "a/",
            "/b",
            "a/b/c",
            "a b/c",
            "a/b?x",
            "a/b\r\nX: y",
            "../b",
            "a/..",
            "ä/b",
        ] {
            assert!(!valid_repo(bad), "{bad:?}");
        }
        assert!(valid_slot("pool1"));
        assert!(valid_slot(&"a".repeat(32)));
        for bad in ["", "Pool1", "pool\"1", "pool 1", "pool/1", &"a".repeat(33)] {
            assert!(!valid_slot(bad), "{bad:?}");
        }
    }

    #[test]
    fn a_check_past_its_deadline_fails() {
        let l = TcpListener::bind("127.0.0.1:0").unwrap();
        let addr = l.local_addr().unwrap();
        let slow = thread::spawn(move || {
            let (mut s, _) = l.accept().unwrap();
            for _ in 0..30 {
                if s.write_all(b"H").is_err() {
                    break;
                }
                thread::sleep(Duration::from_millis(100));
            }
        });
        let t = Targets {
            name: "localhost:443".to_owned(),
            model: addr,
            github: addr,
            repo: "a/b".to_owned(),
        };
        let start = std::time::Instant::now();
        let got = run_checks(&[Check::Model, Check::Run], &t, Duration::from_millis(500));
        assert!(
            start.elapsed() < Duration::from_secs(2),
            "{:?}",
            start.elapsed()
        );
        assert_eq!(got.len(), 1);
        assert_eq!(got[0].check, Check::Model);
        assert!(!got[0].ok);
        assert!(got[0].detail.starts_with("no result in"), "{:?}", got[0]);
        slow.join().unwrap();
        assert_eq!(within(Duration::from_secs(1), || 7), Some(7));
    }

    #[test]
    fn details_are_one_bounded_line() {
        assert_eq!(shown("pool2: dns ok\nforged"), "\"pool2: dns ok\\nforged\"");
        assert_eq!(shown(&"x".repeat(1000)).len(), DETAIL_CHARS + 2);
    }

    #[test]
    fn checks_parse() {
        assert_eq!(Check::parse("dns"), Ok(Check::Dns));
        assert_eq!(Check::parse("github"), Ok(Check::Github));
        assert!(Check::parse("run").is_err());
        assert!(Check::parse("").is_err());
    }

    #[test]
    fn reports() {
        let wanted = [Check::Dns, Check::Github];
        let line = |c: Check, ok: bool| {
            serde_json::to_string(&Outcome {
                check: c,
                ok,
                detail: String::new(),
            })
            .unwrap()
        };
        let good = format!(
            "{}\n{}\n",
            line(Check::Github, true),
            line(Check::Dns, false)
        );
        let parsed = parse_report(&good, &wanted).unwrap();
        assert_eq!(
            parsed.iter().map(|o| (o.check, o.ok)).collect::<Vec<_>>(),
            [(Check::Dns, false), (Check::Github, true)]
        );
        assert!(
            parse_report("", &wanted)
                .unwrap_err()
                .contains("not reported")
        );
        assert!(
            parse_report(&line(Check::Dns, true), &wanted)
                .unwrap_err()
                .contains("github not reported")
        );
        let twice = format!(
            "{}\n{}\n{}",
            line(Check::Dns, true),
            line(Check::Dns, true),
            line(Check::Github, true)
        );
        assert!(parse_report(&twice, &wanted).unwrap_err().contains("twice"));
        let extra = format!("{good}{}", line(Check::Model, true));
        assert!(
            parse_report(&extra, &wanted)
                .unwrap_err()
                .contains("not asked")
        );
        let run = format!("{good}{}", line(Check::Run, true));
        assert!(parse_report(&run, &wanted).is_err());
        assert!(
            parse_report(
                "{\"check\":\"dns\",\"ok\":1,\"detail\":\"\"}",
                &[Check::Dns]
            )
            .is_err()
        );
        assert!(
            parse_report(
                "{\"check\":\"dns\",\"ok\":true,\"detail\":\"\",\"x\":1}",
                &[Check::Dns]
            )
            .is_err()
        );
        assert!(parse_report("not json", &[Check::Dns]).is_err());
    }

    #[test]
    fn publication_is_whole_or_nothing() {
        let dir = std::env::temp_dir().join(format!("slot-probe-publish-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        let file = dir.join("p.prom");
        publish(&file, "old\n").unwrap();
        publish(&file, "new\n").unwrap();
        assert_eq!(fs::read_to_string(&file).unwrap(), "new\n");
        let blocked = dir.join("blocked.prom");
        fs::create_dir(&blocked).unwrap();
        fs::write(blocked.join("keep"), "x").unwrap();
        assert!(publish(&blocked, "new\n").is_err());
        assert!(blocked.join("keep").exists());
        assert!(publish(&dir.join("missing").join("p.prom"), "new\n").is_err());
        let left: Vec<_> = fs::read_dir(&dir)
            .unwrap()
            .map(|e| e.unwrap().file_name().into_string().unwrap())
            .filter(|n| n.contains("tmp"))
            .collect();
        assert!(left.is_empty(), "{left:?}");
        assert_eq!(fs::read_to_string(&file).unwrap(), "new\n");
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn one_hung_check_does_not_hold_the_others() {
        let hung = TcpListener::bind("127.0.0.1:0").unwrap();
        let (ok, h) = serve("HTTP/1.1 200 OK\r\n\r\n");
        let t = Targets {
            name: "localhost:443".to_owned(),
            model: hung.local_addr().unwrap(),
            github: ok,
            repo: "a/b".to_owned(),
        };
        let got = run_checks(
            &[Check::Model, Check::Github, Check::Dns],
            &t,
            Duration::from_millis(400),
        );
        h.join().unwrap();
        assert_eq!(
            got.iter().map(|o| (o.check, o.ok)).collect::<Vec<_>>(),
            [
                (Check::Model, false),
                (Check::Github, true),
                (Check::Dns, true)
            ]
        );
    }

    #[test]
    fn rendering() {
        let mut slots = BTreeMap::new();
        slots.insert("pool2".to_owned(), BTreeMap::from([(Check::Run, false)]));
        slots.insert(
            "pool1".to_owned(),
            BTreeMap::from([
                (Check::Run, true),
                (Check::Dns, false),
                (Check::Github, true),
            ]),
        );
        let text = render(&slots);
        assert!(text.contains("# TYPE exec_pool_slot_probe_ok gauge\n"));
        let samples: Vec<&str> = text.lines().filter(|l| !l.starts_with('#')).collect();
        assert_eq!(
            samples,
            [
                "exec_pool_slot_probe_ok{slot=\"pool1\",check=\"dns\"} 0",
                "exec_pool_slot_probe_ok{slot=\"pool1\",check=\"github\"} 1",
                "exec_pool_slot_probe_ok{slot=\"pool1\",check=\"run\"} 1",
                "exec_pool_slot_probe_ok{slot=\"pool2\",check=\"run\"} 0",
            ]
        );
        assert_eq!(render(&BTreeMap::new()).lines().count(), 2);
    }
}
