use std::collections::{BTreeMap, BTreeSet};

use exec_pool::ship::refill::{
    BODY_MAX, Issue, Live, PRIORITY_MAX, Refill, Session, Start, epic_of, key, plan,
};

const REPO: &str = "sammasak/nixos-config";
const LABEL: &str = "agent:pool-ready";

fn cfg(epics: &[u64]) -> Refill {
    Refill {
        label: LABEL.to_owned(),
        repos: vec![REPO.to_owned()],
        epics: epics.to_vec(),
        sessions_per_host: BTreeMap::from([
            ("acer-swift".to_owned(), 3),
            ("msi-ms7758".to_owned(), 4),
        ]),
        base_priority: 10,
    }
}

fn issue(n: u64, body: &str) -> Issue {
    Issue {
        repo: REPO.to_owned(),
        number: n,
        title: format!("Brief {n}"),
        body: body.to_owned(),
        labels: vec![LABEL.to_owned()],
        pull_request: false,
    }
}

fn seen(hosts: &[&str]) -> Live {
    Live {
        seen_hosts: hosts.iter().map(|&h| h.to_owned()).collect(),
        ..Live::default()
    }
}

fn started(starts: &[Start]) -> Vec<u64> {
    starts
        .iter()
        .filter_map(|s| match s {
            Start::Session(s) => Some(s.issue),
            Start::TooLong { .. } => None,
        })
        .collect()
}

fn many() -> Vec<Issue> {
    (1..=10).map(|n| issue(n, "Part of #1137.")).collect()
}

#[test]
fn no_host_seen_wants_no_session() {
    assert_eq!(plan(&many(), &seen(&[]), &cfg(&[1137])), []);
}

#[test]
fn acer_seen_and_msi_not_wants_acers_three() {
    assert_eq!(
        started(&plan(&many(), &seen(&["acer-swift"]), &cfg(&[1137]))),
        [1, 2, 3]
    );
    assert_eq!(
        started(&plan(
            &many(),
            &seen(&["acer-swift", "msi-ms7758"]),
            &cfg(&[1137])
        ))
        .len(),
        7
    );
    assert_eq!(
        plan(&many(), &seen(&["black-pi"]), &cfg(&[1137])),
        [],
        "a host with no sessionsPerHost entry wants none"
    );
}

#[test]
fn three_live_of_three_wanted_starts_none_and_two_live_starts_one() {
    let mut live = seen(&["acer-swift"]);
    live.running = 3;
    assert_eq!(plan(&many(), &live, &cfg(&[1137])), []);
    live.running = 5;
    assert_eq!(
        plan(&many(), &live, &cfg(&[1137])),
        [],
        "more live than wanted is none, not a wrap"
    );
    live.running = 2;
    assert_eq!(started(&plan(&many(), &live, &cfg(&[1137]))), [1]);
}

#[test]
fn an_issue_with_no_configured_epic_line_is_skipped() {
    let issues = [
        issue(1, "no epic here"),
        issue(2, "Part of #999."),
        issue(3, "part of #1137, lower case"),
        issue(4, "Part of #1137"),
    ];
    assert_eq!(
        started(&plan(&issues, &seen(&["acer-swift"]), &cfg(&[1137]))),
        [4]
    );
}

#[test]
fn of_two_part_of_lines_the_first_configured_epic_wins() {
    assert_eq!(
        epic_of("Part of #5.\nPart of #1137.", &[1137, 5]),
        Some((1, 5))
    );
    assert_eq!(
        epic_of("Part of #999.\nPart of #1137.", &[1137, 5]),
        Some((0, 1137))
    );
    assert_eq!(epic_of("Part of #", &[1137]), None);
    assert_eq!(epic_of("Part of #99999999999999999999999", &[1137]), None);
    let issues = [
        issue(7, "Part of #5.\nPart of #1137."),
        issue(8, "Part of #1137."),
    ];
    let starts = plan(&issues, &seen(&["acer-swift"]), &cfg(&[1137, 5]));
    assert_eq!(
        started(&starts),
        [8, 7],
        "issue 8 is under the first epic, 7 under the second"
    );
    let Start::Session(Session { epic, priority, .. }) = &starts[1] else {
        panic!("{starts:?}");
    };
    assert_eq!((*epic, *priority), (5, 11));
}

#[test]
fn an_enrolled_issue_is_skipped() {
    let mut live = seen(&["acer-swift"]);
    live.enrolled_keys = BTreeSet::from([key(REPO, 1), key(REPO, 2)]);
    assert_eq!(key(REPO, 1), "issue-sammasak-nixos-config-1");
    assert_eq!(started(&plan(&many(), &live, &cfg(&[1137]))), [3, 4, 5]);
}

#[test]
fn a_pull_request_an_unlabelled_issue_and_another_repo_are_skipped() {
    let mut pr = issue(1, "Part of #1137.");
    pr.pull_request = true;
    let mut unlabelled = issue(2, "Part of #1137.");
    unlabelled.labels = vec!["agent:pool-running".to_owned()];
    let mut other = issue(3, "Part of #1137.");
    other.repo = "sammasak/skills".to_owned();
    let issues = [pr, unlabelled, other, issue(4, "Part of #1137.")];
    assert_eq!(
        started(&plan(&issues, &seen(&["acer-swift"]), &cfg(&[1137]))),
        [4]
    );
}

#[test]
fn no_epic_configured_starts_nothing() {
    assert_eq!(
        plan(&many(), &seen(&["acer-swift", "msi-ms7758"]), &cfg(&[])),
        []
    );
}

#[test]
fn a_body_over_64_kib_is_refused_and_takes_no_start() {
    let long = format!("Part of #1137.\n{}", "x".repeat(BODY_MAX));
    let mut exact = "Part of #1137.".to_owned();
    exact.push_str(&"y".repeat(BODY_MAX - exact.len()));
    let issues = [
        issue(1, &long),
        issue(2, &exact),
        issue(3, "Part of #1137."),
    ];
    let starts = plan(&issues, &seen(&["acer-swift"]), &cfg(&[1137]));
    assert_eq!(
        starts[0],
        Start::TooLong {
            repo: REPO.to_owned(),
            issue: 1,
            bytes: long.len()
        }
    );
    assert_eq!(started(&starts), [2, 3], "a body of exactly 64 KiB starts");
}

#[test]
fn priority_follows_the_epic_order_and_stays_below_the_urgent_fix() {
    let epics: Vec<u64> = (1..=15).collect();
    let issues = [issue(1, "Part of #1."), issue(2, "Part of #15.")];
    let starts = plan(&issues, &seen(&["acer-swift"]), &cfg(&epics));
    let priorities: Vec<i32> = starts
        .iter()
        .map(|s| match s {
            Start::Session(s) => s.priority,
            Start::TooLong { .. } => panic!("{s:?}"),
        })
        .collect();
    assert_eq!(
        priorities,
        [PRIORITY_MAX, 11],
        "10 + 15 is capped at 19; the last epic is 10 + 1"
    );
}

#[test]
fn the_prompt_is_title_body_and_the_closes_line() {
    let starts = plan(
        &[issue(42, "Part of #1137.\nDo it.")],
        &seen(&["acer-swift"]),
        &cfg(&[1137]),
    );
    let Start::Session(s) = &starts[0] else {
        panic!("{starts:?}");
    };
    assert_eq!(
        s.prompt,
        "Brief 42\n\nPart of #1137.\nDo it.\n\nCloses #42 goes in your PR body's pool-evidence block (closes: #42)."
    );
    assert_eq!(s.key, "issue-sammasak-nixos-config-42");
}
