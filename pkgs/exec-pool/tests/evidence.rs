use std::time::{Duration, Instant};

use exec_pool::ship::evidence::{Check, Ctx, Evidence, Missing, check, docs_only, send_back};

const HEAD: &str = "0123456789abcdef0123456789abcdef01234567";
const OTHER: &str = "fedcba9876543210fedcba9876543210fedcba98";
const HOSTS: &[&str] = &["acer-swift", "msi-ms7758", "lenovo"];

fn paths(p: &[&str]) -> Vec<String> {
    p.iter().map(|&s| s.to_owned()).collect()
}

const fn ctx(changed: &[String]) -> Ctx<'_> {
    Ctx {
        head: HEAD,
        changed_paths: changed,
        changed_lines: 120,
        max_lines: Some(400),
        hosts: HOSTS,
        parity_required: true,
        issue: Some(13),
    }
}

fn body(lines: &[&str]) -> String {
    format!(
        "Part of #1137.\n\n```pool-evidence\n{}\n```\n\ntrailing text\n",
        lines.join("\n")
    )
}

fn good() -> Vec<String> {
    vec![
        format!("head: {HEAD}"),
        "check: devenv tasks run nixos:exec-pool-test rc=0 seconds=312".to_owned(),
        "parity: moved acer-swift msi-ms7758".to_owned(),
        "closes: #13".to_owned(),
    ]
}

fn with(replace: &str, by: Option<&str>) -> String {
    let lines: Vec<String> = good()
        .into_iter()
        .filter_map(|l| {
            if l.starts_with(replace) {
                by.map(str::to_owned)
            } else {
                Some(l)
            }
        })
        .collect();
    body(&lines.iter().map(String::as_str).collect::<Vec<_>>())
}

fn full() -> String {
    with("none of them", None)
}

fn code() -> Vec<String> {
    paths(&["pkgs/exec-pool/src/ship/evidence.rs"])
}

fn missing(body: &str, ctx: &Ctx) -> Vec<Missing> {
    check(body, ctx).err().unwrap_or_default()
}

#[test]
fn a_full_block_on_the_head_passes_with_its_movers_and_checks() {
    let changed = code();
    assert_eq!(
        check(&full(), &ctx(&changed)),
        Ok(Evidence {
            movers: vec!["acer-swift".to_owned(), "msi-ms7758".to_owned()],
            checks: vec![Check {
                command: "devenv tasks run nixos:exec-pool-test".to_owned(),
                rc: 0,
                seconds: 312,
            }],
        })
    );
}

#[test]
fn an_empty_body_needs_the_block() {
    let changed = code();
    assert_eq!(missing("", &ctx(&changed)), [Missing::NoBlock]);
}

#[test]
fn an_unclosed_block_is_no_block() {
    let changed = code();
    let open = format!("```pool-evidence\nhead: {HEAD}\n");
    assert_eq!(missing(&open, &ctx(&changed)), [Missing::NoBlock]);
}

#[test]
fn crlf_line_ends_parse_as_lf() {
    let changed = code();
    let crlf = full().replace('\n', "\r\n");
    assert!(check(&crlf, &ctx(&changed)).is_ok(), "{crlf:?}");
}

#[test]
fn two_blocks_are_one_too_many() {
    let changed = code();
    let one = full();
    assert_eq!(
        missing(&format!("{one}{one}"), &ctx(&changed)),
        [Missing::ManyBlocks(2)]
    );
}

#[test]
fn the_head_must_be_the_full_lowercase_pr_head() {
    let changed = code();
    for got in ["01234567", &HEAD.to_uppercase(), OTHER] {
        assert_eq!(
            missing(
                &with("head:", Some(&format!("head: {got}"))),
                &ctx(&changed)
            ),
            [Missing::Head {
                want: HEAD.to_owned(),
                got: Some(got.to_owned()),
            }],
            "{got}"
        );
    }
    let gone = missing(&with("head:", None), &ctx(&changed));
    assert_eq!(
        gone,
        [Missing::Head {
            want: HEAD.to_owned(),
            got: None
        }]
    );
    let text = Missing::Head {
        want: HEAD.to_owned(),
        got: Some(OTHER.to_owned()),
    }
    .to_string();
    assert!(text.contains(HEAD) && text.contains(OTHER), "{text}");
}

#[test]
fn a_repeated_line_is_named() {
    let changed = code();
    let twice = with("closes:", Some("closes: #13\ncloses: #13"));
    assert_eq!(
        missing(&twice, &ctx(&changed)),
        [Missing::Repeated("closes")]
    );
}

#[test]
fn every_check_must_pass_and_parse() {
    let changed = code();
    let two = with(
        "check:",
        Some("check: just lint rc=0 seconds=4\ncheck: just test rc=1 seconds=9"),
    );
    assert_eq!(
        missing(&two, &ctx(&changed)),
        [Missing::CheckFailed {
            command: "just test".to_owned(),
            rc: 1
        }]
    );
    assert_eq!(
        missing(
            &with("check:", Some("check: just test rc=-1 seconds=9")),
            &ctx(&changed)
        ),
        [Missing::CheckFailed {
            command: "just test".to_owned(),
            rc: -1
        }]
    );
    for bad in [
        "check: just test rc= seconds=9",
        "check: just test rc=x seconds=9",
        "check: just test rc=+0 seconds=9",
        "check: just test rc=0 seconds=+9",
        "check: just test rc=0",
        "check: rc=0 seconds=9",
        "check: just test rc=0 seconds=-3",
        "check: just test seconds=9 rc=0",
    ] {
        assert_eq!(
            missing(&with("check:", Some(bad)), &ctx(&changed)),
            [Missing::Unparsed(bad.to_owned()), Missing::NoCheck],
            "{bad}"
        );
    }
    assert_eq!(
        missing(&with("check:", None), &ctx(&changed)),
        [Missing::NoCheck]
    );
}

#[test]
fn parity_is_required_off_docs_and_names_known_hosts() {
    let changed = code();
    assert_eq!(
        missing(&with("parity:", None), &ctx(&changed)),
        [Missing::ParityMissing]
    );
    assert_eq!(
        missing(&with("parity:", Some("parity: n/a")), &ctx(&changed)),
        [Missing::ParityNa]
    );
    assert_eq!(
        missing(
            &with("parity:", Some("parity: moved acer-swift pi-zero")),
            &ctx(&changed)
        ),
        [Missing::UnknownHost("pi-zero".to_owned())]
    );
    for bad in ["parity: moved", "parity: same acer-swift", "parity: maybe"] {
        assert_eq!(
            missing(&with("parity:", Some(bad)), &ctx(&changed)),
            [Missing::Unparsed(bad.to_owned())],
            "{bad}"
        );
    }
    assert_eq!(
        check(&with("parity:", Some("parity: same")), &ctx(&changed)).map(|e| e.movers),
        Ok(vec![])
    );
}

#[test]
fn a_docs_only_change_needs_no_parity() {
    let docs = paths(&["docs/shipping.md", "pkgs/exec-pool/README.md"]);
    assert!(docs_only(&docs) && !docs_only(&code()) && !docs_only(&[]));
    assert_eq!(
        missing(&with("parity:", None), &ctx(&[])),
        [Missing::ParityMissing],
        "no changed paths is not docs-only"
    );
    for parity in [None, Some("parity: same"), Some("parity: n/a")] {
        assert!(
            check(&with("parity:", parity), &ctx(&docs)).is_ok(),
            "{parity:?}"
        );
    }
    let changed = code();
    let no_drv = Ctx {
        parity_required: false,
        ..ctx(&changed)
    };
    assert!(check(&with("parity:", None), &no_drv).is_ok());
}

#[test]
fn closes_must_name_the_issue() {
    let changed = code();
    for got in ["#12", "#0", "#+13", "#-1", "13", "none"] {
        assert_eq!(
            missing(
                &with("closes:", Some(&format!("closes: {got}"))),
                &ctx(&changed)
            ),
            [Missing::Closes {
                want: Some(13),
                got: Some(got.to_owned()),
            }],
            "{got}"
        );
    }
    assert_eq!(
        missing(&with("closes:", None), &ctx(&changed)),
        [Missing::Closes {
            want: Some(13),
            got: None
        }]
    );
    let none = Ctx {
        issue: None,
        ..ctx(&changed)
    };
    assert!(check(&with("closes:", Some("closes: none")), &none).is_ok());
    assert_eq!(
        missing(&full(), &none),
        [Missing::Closes {
            want: None,
            got: Some("#13".to_owned()),
        }]
    );
}

#[test]
fn over_the_line_limit_is_sent_back_to_split() {
    let changed = code();
    let big = Ctx {
        changed_lines: 401,
        ..ctx(&changed)
    };
    let got = missing(&full(), &big);
    assert_eq!(
        got,
        [Missing::TooLarge {
            lines: 401,
            max: 400
        }]
    );
    assert!(
        got[0]
            .to_string()
            .contains("split by directory into PRs of about 400 changed lines")
    );
    assert!(
        check(
            &full(),
            &Ctx {
                changed_lines: 400,
                ..big
            }
        )
        .is_ok()
    );
    assert!(
        check(
            &full(),
            &Ctx {
                max_lines: None,
                ..big
            }
        )
        .is_ok()
    );
    assert_eq!(
        missing("", &big),
        [
            Missing::NoBlock,
            Missing::TooLarge {
                lines: 401,
                max: 400
            }
        ]
    );
}

#[test]
fn a_mebibyte_body_and_a_nul_neither_panic_nor_stall() {
    let changed = code();
    let start = Instant::now();
    let huge = "x".repeat(1 << 20);
    assert_eq!(missing(&huge, &ctx(&changed)), [Missing::NoBlock]);
    let long_lines = full() + &format!("{}\n", "y".repeat(1 << 20));
    assert!(check(&long_lines, &ctx(&changed)).is_ok());
    let junk = body(&vec!["junk"; 100_000]);
    let many = missing(&junk, &ctx(&changed));
    assert_eq!(many.len(), 100_000 + 4);
    assert!(send_back(&many).len() <= 1500);
    assert!(start.elapsed() < Duration::from_secs(10));
    let nul = with("head:", Some(&format!("head: {HEAD}\0")));
    assert_eq!(
        missing(&nul, &ctx(&changed)),
        [Missing::Head {
            want: HEAD.to_owned(),
            got: Some(format!("{HEAD}\0")),
        }]
    );
    let msg = send_back(&[
        Missing::Head {
            want: HEAD.to_owned(),
            got: Some(format!("{HEAD}\0")),
        },
        Missing::Unparsed("a\rb\u{1b}[31mc".to_owned()),
    ]);
    assert!(
        !msg.contains(['\0', '\r', '\u{1b}']) && msg.lines().count() == 4,
        "{msg:?}"
    );
}

#[test]
fn send_back_lists_each_item_on_its_own_line_within_1500_bytes() {
    let msg = send_back(&[Missing::NoBlock, Missing::NoCheck]);
    let lines: Vec<&str> = msg.lines().collect();
    assert_eq!(lines.len(), 4, "{msg}");
    assert_eq!(lines[0], "Pool: before review your PR body needs:");
    assert_eq!(
        lines[3],
        "Run them in the foreground on your head, update the pool-evidence block, push, end your turn."
    );
    let long = vec![Missing::Unparsed("é".repeat(5000)); 40];
    let msg = send_back(&long);
    assert!(msg.len() <= 1500, "{}", msg.len());
    assert!(
        msg.contains("more\n") && msg.ends_with("end your turn."),
        "{msg}"
    );
    assert!(msg.lines().all(|l| l.len() <= 210), "{msg}");
    for item in [
        Missing::NoBlock,
        Missing::ManyBlocks(2),
        Missing::Repeated("head"),
        Missing::Unparsed("x".to_owned()),
        Missing::Head {
            want: HEAD.to_owned(),
            got: None,
        },
        Missing::NoCheck,
        Missing::CheckFailed {
            command: "c".to_owned(),
            rc: 2,
        },
        Missing::ParityMissing,
        Missing::ParityNa,
        Missing::UnknownHost("h".to_owned()),
        Missing::Closes {
            want: None,
            got: Some("#4".to_owned()),
        },
        Missing::TooLarge {
            lines: 900,
            max: 400,
        },
    ] {
        assert_eq!(item.to_string().lines().count(), 1, "{item:?}");
    }
}
