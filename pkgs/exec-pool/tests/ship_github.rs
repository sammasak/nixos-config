//! The shipper's GitHub client (`ship::github`) without a network: fixtures through a fake transport, the trait
//! through a fake client, and `gh` itself replaced by a script.

#![allow(
    clippy::unnecessary_wraps,
    clippy::unwrap_used,
    clippy::expect_used,
    clippy::arithmetic_side_effects,
    clippy::panic,
    reason = "the fixtures' helpers: a failure there is the test failing"
)]

use std::cell::RefCell;
use std::os::unix::fs::PermissionsExt;
use std::path::PathBuf;
use std::time::Duration;

use exec_pool::ship::github::{
    Failure, Gh, GhCli, GitHub, Issue, Pr, PrFiles, Read, Request, Response, Transport, Write,
    marker, merge_reconciled, token_from_hosts_yml,
};

const REPO: &str = "sammasak/nixos-config";
const HEAD: &str = "0123456789abcdef0123456789abcdef01234567";

type Answer = Box<dyn Fn(&Request) -> Result<Response, String>>;

struct Fake {
    calls: RefCell<Vec<Request>>,
    answer: Answer,
}

impl Transport for &Fake {
    fn call(&self, req: &Request) -> Result<Response, String> {
        self.calls.borrow_mut().push(req.clone());
        (self.answer)(req)
    }
}

fn fake(answer: impl Fn(&Request) -> Result<Response, String> + 'static) -> Fake {
    Fake {
        calls: RefCell::new(Vec::new()),
        answer: Box::new(answer),
    }
}

fn ok(status: u16, body: &str) -> Result<Response, String> {
    Ok(Response {
        status,
        body: body.to_owned(),
    })
}

fn gh(f: &Fake) -> Gh<&Fake> {
    Gh::with_transport(f, [REPO.to_owned()])
}

fn pr_json(number: u64, extra: &str) -> String {
    format!(
        r#"{{"number": {number}, "state": "open", "head": {{"sha": "{HEAD}", "ref": "pool/cli-1",
        "repo": {{"full_name": "{REPO}"}}}}, "labels": [{{"name": "pool"}}], "body": "Part of #1137"{extra}}}"#
    )
}

#[test]
fn an_open_pr_with_mergeable_null_reads_as_unknown_mergeability() {
    let f = fake(|_| {
        ok(
            200,
            &pr_json(
                1145,
                r#", "merged": false, "mergeable": null, "mergeable_state": "unknown", "additions": 300, "deletions": 20"#,
            ),
        )
    });
    let pr = gh(&f).pr(REPO, 1145).unwrap();
    assert_eq!(
        pr,
        Pr {
            number: 1145,
            state: "open".to_owned(),
            merged: false,
            head_sha: HEAD.to_owned(),
            head_ref: "pool/cli-1".to_owned(),
            mergeable: None,
            mergeable_state: "unknown".to_owned(),
            labels: vec!["pool".to_owned()],
            body: "Part of #1137".to_owned(),
            additions: 300,
            deletions: 20,
        }
    );
    assert_eq!(
        f.calls.borrow()[0].path,
        "repos/sammasak/nixos-config/pulls/1145"
    );
}

#[test]
fn a_merged_pr_reads_merged() {
    let f = fake(|_| {
        ok(
            200,
            &pr_json(
                7,
                r#", "state": "closed", "merged": true, "mergeable": null"#,
            ),
        )
    });
    assert!(gh(&f).pr(REPO, 7).unwrap().merged);
}

#[test]
fn an_empty_listing_has_no_pr_and_a_forks_pr_is_ignored() {
    let empty = fake(|_| ok(200, "[]"));
    assert_eq!(gh(&empty).pr_for_branch(REPO, "pool/cli-1").unwrap(), None);
    assert!(empty.calls.borrow()[0].path.starts_with(
        "repos/sammasak/nixos-config/pulls?head=sammasak:pool/cli-1&state=all&per_page=100&page=1"
    ));
    let fork = format!(
        r#"{{"number": 9, "state": "open", "head": {{"sha": "{HEAD}", "ref": "pool/cli-1", "repo": {{"full_name": "someone/nixos-config"}}}}}}"#
    );
    let listing = format!(
        "[{}, {}, {fork}]",
        pr_json(3, r#", "merged_at": "2026-12-01T10:00:00Z""#),
        pr_json(5, "")
    );
    let f = fake(move |_| ok(200, &listing));
    let pr = gh(&f).pr_for_branch(REPO, "pool/cli-1").unwrap().unwrap();
    assert_eq!(
        (pr.number, pr.merged),
        (5, false),
        "the newest of the repo's own, never the fork's 9"
    );
}

#[test]
fn a_merge_refused_405_or_409_is_refused_and_a_502_is_unknown() {
    let f405 = fake(|_| ok(405, r#"{"message": "Pull Request is not mergeable"}"#));
    assert_eq!(
        gh(&f405).merge(REPO, 1145, HEAD),
        Write::Refused {
            status: 405,
            message: "Pull Request is not mergeable".to_owned()
        }
    );
    let req = &f405.calls.borrow()[0];
    assert_eq!(
        (req.method, req.path.as_str()),
        ("PUT", "repos/sammasak/nixos-config/pulls/1145/merge")
    );
    assert_eq!(
        req.body,
        Some(serde_json::json!({ "merge_method": "merge", "sha": HEAD }))
    );
    let f409 = fake(|_| {
        ok(
            409,
            r#"{"message": "Head branch was modified. Review and try the merge again."}"#,
        )
    });
    assert!(matches!(
        gh(&f409).merge(REPO, 1145, HEAD),
        Write::Refused { status: 409, .. }
    ));
    let html = "<html><body><h1>502 Bad Gateway</h1></body></html>";
    let f502 = fake(move |_| ok(502, html));
    assert_eq!(
        gh(&f502).merge(REPO, 1145, HEAD),
        Write::Unknown("HTTP 502".to_owned())
    );
    assert_eq!(
        gh(&f502).pr(REPO, 1145),
        Err(Failure::Unknown("HTTP 502".to_owned()))
    );
    let garbled = fake(|_| ok(200, "<html>not json</html>"));
    assert!(matches!(gh(&garbled).pr(REPO, 1), Err(Failure::Unknown(_))));
    let lost = fake(|_| Err("gh timed out after 30 s".to_owned()));
    assert_eq!(
        gh(&lost).post_comment(REPO, 1, "x"),
        Write::Unknown("gh timed out after 30 s".to_owned())
    );
}

#[test]
fn a_repo_not_in_the_list_is_refused_before_any_call() {
    let f = fake(|_| panic!("no call may be made"));
    let c = gh(&f);
    assert!(matches!(
        c.pr("other/repo", 1),
        Err(Failure::Refused { .. })
    ));
    assert!(matches!(
        c.merge("other/repo", 1, HEAD),
        Write::Refused { .. }
    ));
    assert!(matches!(
        c.set_issue("other/repo", 1, &["a"], &["b"], true),
        Write::Refused { .. }
    ));
    assert!(matches!(
        c.issues_labelled("other/repo", "x"),
        Err(Failure::Refused { .. })
    ));
    assert!(f.calls.borrow().is_empty());
}

#[test]
fn hosts_yml_gives_github_coms_token_only() {
    let two = "gitlab.com:\n    oauth_token: glpat-not-this\n    user: me\ngithub.com:\n    git_protocol: ssh\n    oauth_token: gho_right\n    user: me\n";
    assert_eq!(token_from_hosts_yml(two), Some("gho_right".to_owned()));
    let keyring = "github.com:\n    git_protocol: ssh\n    user: me\n";
    assert_eq!(token_from_hosts_yml(keyring), None);
    let trailing = "github.com:\n    oauth_token: gho_spaces   \n";
    assert_eq!(
        token_from_hosts_yml(trailing),
        Some("gho_spaces".to_owned())
    );
    assert_eq!(
        token_from_hosts_yml("github.com:\n    oauth_token:\n"),
        None
    );
}

#[test]
fn the_marker_is_found_on_the_second_page_and_paging_stops_there() {
    let filler: Vec<String> = (0..100)
        .map(|i| format!(r#"{{"body": "comment {i}"}}"#))
        .collect();
    let page1 = format!("[{}]", filler.join(","));
    let mark = marker("review", "cli-1", HEAD);
    assert_eq!(
        mark,
        format!("<!-- exec-pool-ship kind=review task=cli-1 head={HEAD} -->")
    );
    let page2 = format!(r#"[{{"body": "graded\n{mark}"}}, {{"body": "after"}}]"#);
    let f = fake(move |r| {
        if r.path.ends_with("page=1") {
            ok(200, &page1)
        } else {
            ok(200, &page2)
        }
    });
    assert!(gh(&f).comments_with_marker(REPO, 1145, &mark).unwrap());
    assert_eq!(f.calls.borrow().len(), 2);
    let none = fake(|_| ok(200, r#"[{"body": "no marker"}]"#));
    assert!(!gh(&none).comments_with_marker(REPO, 1145, &mark).unwrap());
    assert_eq!(
        none.calls.borrow().len(),
        1,
        "a short page ends the listing"
    );
}

#[test]
fn files_issues_and_labels_read_and_write_as_github_takes_them() {
    let f = fake(|r| match (r.method, r.path.as_str()) {
        ("GET", p) if p.contains("/files") => ok(
            200,
            r#"[{"filename": "a.rs", "additions": 3, "deletions": 1}, {"filename": "b.sql", "additions": 10, "deletions": 0}]"#,
        ),
        ("GET", p) if p.contains("issues?labels=") => ok(
            200,
            r#"[{"number": 1, "state": "open", "title": "t", "labels": [{"name": "pool ready"}]}, {"number": 2, "state": "open", "title": "p", "pull_request": {}}]"#,
        ),
        ("DELETE", _) => ok(404, r#"{"message": "Label does not exist"}"#),
        _ => ok(200, "{}"),
    });
    let c = gh(&f);
    assert_eq!(
        c.pr_files(REPO, 1).unwrap(),
        PrFiles {
            files: vec!["a.rs".to_owned(), "b.sql".to_owned()],
            additions: 13,
            deletions: 1
        }
    );
    let issues: Read<Vec<Issue>> = c.issues_labelled(REPO, "pool ready");
    let issues = issues.unwrap();
    assert_eq!(
        issues
            .iter()
            .map(|i| (i.number, i.pull_request))
            .collect::<Vec<_>>(),
        [(1, false), (2, true)]
    );
    assert_eq!(
        c.set_issue(REPO, 1, &["shipped"], &["pool ready"], true),
        Write::Done
    );
    let calls: Vec<(&str, String)> = f
        .calls
        .borrow()
        .iter()
        .map(|r| (r.method, r.path.clone()))
        .collect();
    assert!(
        calls.contains(&(
            "GET",
            "repos/sammasak/nixos-config/issues?labels=pool%20ready&state=open&per_page=100&page=1"
                .to_owned()
        ))
    );
    assert!(calls.contains(&(
        "DELETE",
        "repos/sammasak/nixos-config/issues/1/labels/pool%20ready".to_owned()
    )));
    assert!(calls.contains(&("PATCH", "repos/sammasak/nixos-config/issues/1".to_owned())));
}

struct FakeGitHub {
    merges: RefCell<u32>,
    merged_after: bool,
}

impl GitHub for FakeGitHub {
    fn pr_for_branch(&self, _: &str, _: &str) -> Read<Option<Pr>> {
        Ok(None)
    }
    fn pr(&self, _: &str, n: u64) -> Read<Pr> {
        Ok(Pr {
            number: n,
            state: if self.merged_after { "closed" } else { "open" }.to_owned(),
            merged: self.merged_after,
            head_sha: HEAD.to_owned(),
            head_ref: "pool/cli-1".to_owned(),
            mergeable: None,
            mergeable_state: "unknown".to_owned(),
            labels: Vec::new(),
            body: String::new(),
            additions: 0,
            deletions: 0,
        })
    }
    fn pr_files(&self, _: &str, _: u64) -> Read<PrFiles> {
        Err(Failure::Unknown("unused".to_owned()))
    }
    fn comments_with_marker(&self, _: &str, _: u64, _: &str) -> Read<bool> {
        Ok(false)
    }
    fn post_comment(&self, _: &str, _: u64, _: &str) -> Write {
        Write::Done
    }
    fn merge(&self, _: &str, _: u64, _: &str) -> Write {
        *self.merges.borrow_mut() += 1;
        Write::Unknown("gh timed out after 30 s".to_owned())
    }
    fn issue(&self, _: &str, _: u64) -> Read<Issue> {
        Err(Failure::Unknown("unused".to_owned()))
    }
    fn set_issue(&self, _: &str, _: u64, _: &[&str], _: &[&str], _: bool) -> Write {
        Write::Done
    }
    fn issues_labelled(&self, _: &str, _: &str) -> Read<Vec<Issue>> {
        Ok(Vec::new())
    }
}

#[test]
fn an_unknown_merge_is_read_back_never_merged_again() {
    let merged = FakeGitHub {
        merges: RefCell::new(0),
        merged_after: true,
    };
    assert_eq!(merge_reconciled(&merged, REPO, 1145, HEAD), Write::Done);
    assert_eq!(*merged.merges.borrow(), 1);
    let open = FakeGitHub {
        merges: RefCell::new(0),
        merged_after: false,
    };
    assert!(
        matches!(merge_reconciled(&open, REPO, 1145, HEAD), Write::Unknown(w) if w.contains("not merged"))
    );
    assert_eq!(*open.merges.borrow(), 1);
}

fn script(name: &str, text: &str) -> (PathBuf, PathBuf) {
    let dir = std::env::temp_dir().join(format!("exec-pool-gh-{}-{name}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    let path = dir.join("gh");
    std::fs::write(&path, format!("#!/bin/sh\nD={}\n{text}", dir.display())).unwrap();
    std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o755)).unwrap();
    (dir, path)
}

const SECRET: &str = "ghp_test_secret_never_printed";

#[test]
fn the_token_reaches_gh_through_its_environment_only_and_never_prints() {
    let (dir, path) = script(
        "env",
        r#"printf '%s\n' "$@" > "$D/argv"
cat > "$D/stdin"
if [ "$GH_TOKEN" = ghp_test_secret_never_printed ]; then
  printf 'HTTP/2.0 201 Created\r\nContent-Type: application/json\r\n\r\n{"id": 1}'
else
  printf 'HTTP/2.0 401 Unauthorized\r\n\r\n{"message": "Bad credentials"}'
fi
"#,
    );
    let cli = GhCli::with_program(SECRET, path, Duration::from_secs(30));
    let c = Gh::with_transport(cli.clone(), [REPO.to_owned()]);
    assert_eq!(c.post_comment(REPO, 1145, "graded"), Write::Done);
    let argv = std::fs::read_to_string(dir.join("argv")).unwrap();
    let stdin = std::fs::read_to_string(dir.join("stdin")).unwrap();
    assert_eq!(
        argv.lines().collect::<Vec<_>>(),
        [
            "api",
            "--include",
            "-X",
            "POST",
            "repos/sammasak/nixos-config/issues/1145/comments",
            "--input",
            "-"
        ]
    );
    assert!(!argv.contains(SECRET) && !stdin.contains(SECRET));
    assert_eq!(stdin, r#"{"body":"graded"}"#);
    for shown in [
        format!("{cli:?}"),
        format!("{c:?}"),
        format!("{:?}", Gh::new(SECRET, [REPO.to_owned()])),
    ] {
        assert!(
            !shown.contains(SECRET) && shown.contains("<token>"),
            "{shown}"
        );
    }
    let _ = std::fs::remove_dir_all(dir);
}

#[test]
fn a_killed_gh_a_slow_gh_and_a_gh_without_a_status_are_unknown() {
    let (killed_dir, killed) = script("killed", "kill -9 $$\n");
    let c = Gh::with_transport(
        GhCli::with_program(SECRET, killed, Duration::from_secs(30)),
        [REPO.to_owned()],
    );
    assert_eq!(
        c.merge(REPO, 1, HEAD),
        Write::Unknown("gh was killed by a signal".to_owned())
    );
    let (slow_dir, slow) = script("slow", "cat > /dev/null\nexec sleep 5\n");
    let c = Gh::with_transport(
        GhCli::with_program(SECRET, slow, Duration::from_millis(300)),
        [REPO.to_owned()],
    );
    assert!(matches!(c.merge(REPO, 1, HEAD), Write::Unknown(w) if w.contains("timed out")));
    let (mute_dir, mute) = script("mute", "echo \"gh: $GH_TOKEN went wrong\" >&2\nexit 1\n");
    let c = Gh::with_transport(
        GhCli::with_program(SECRET, mute, Duration::from_secs(30)),
        [REPO.to_owned()],
    );
    match c.pr(REPO, 1) {
        Err(Failure::Unknown(why)) => {
            assert!(why.contains("<token>") && !why.contains(SECRET), "{why}");
        }
        other => panic!("{other:?}"),
    }
    for d in [killed_dir, slow_dir, mute_dir] {
        let _ = std::fs::remove_dir_all(d);
    }
}
