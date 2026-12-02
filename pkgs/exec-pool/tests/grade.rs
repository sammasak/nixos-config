use std::fmt::Write as _;

use exec_pool::ship::grade::{
    CRITERIA, Criteria, END_MARKER, ReviewRequest, Verdict, parse, review_prompt,
};

const HEAD: &str = "0123456789abcdef0123456789abcdef01234567";

fn reply(grade: &str, scores: &[(&str, &str)]) -> String {
    let mut r = format!("Grade: {grade}\n");
    for (name, n) in scores {
        let _ = writeln!(r, "{name}: {n}");
    }
    let _ = write!(
        r,
        "BLOCKING:\n- src/a.rs:3 wrong bound (correctness)\nNON-BLOCKING:\n- none\n{END_MARKER}\n"
    );
    r
}

fn scores(n: &str) -> Vec<(&'static str, &str)> {
    CRITERIA.iter().map(|c| (*c, n)).collect()
}

fn at(grade: &str) -> String {
    format!("{grade}/10 (head {HEAD})")
}

const fn all(n: u8) -> Criteria {
    Criteria {
        correctness: n,
        readability: n,
        simplicity: n,
        reusability: n,
        maintainability: n,
    }
}

#[track_caller]
fn invalid(output: &str, why: &str) {
    let got = parse(output, HEAD);
    assert!(
        matches!(&got, Verdict::Invalid(reason) if reason.contains(why)),
        "{why}: {got:?}"
    );
}

#[test]
fn nine_with_every_criterion_at_eight_passes() {
    assert_eq!(
        parse(&reply(&at("9"), &scores("8")), HEAD),
        Verdict::Pass {
            grade: 9,
            criteria: all(8)
        }
    );
}

#[test]
fn a_preamble_before_the_grade_line_is_dropped() {
    let out = format!(
        "Read the rubric.\n\nGrade: is below.\n{}",
        reply(&at("9"), &scores("9"))
    );
    invalid(&out, "Grade line is not");
    let out = format!("\n\nI ran the tests.\n{}", reply(&at("8"), &scores("9")));
    let Verdict::Fail { text, blocking, .. } = parse(&out, HEAD) else {
        panic!()
    };
    assert!(text.starts_with("Grade: 8/10"), "{text}");
    assert!(text.ends_with(&format!("\n{END_MARKER}")), "{text}");
    assert_eq!(blocking, "- src/a.rs:3 wrong bound (correctness)");
}

#[test]
fn text_is_the_reply_from_grade_to_end_marker_unchanged() {
    let body = reply(&at("7"), &scores("7"));
    let out = format!("preamble\n{body}trailing chatter\n");
    let Verdict::Fail {
        grade,
        criteria,
        text,
        ..
    } = parse(&out, HEAD)
    else {
        panic!()
    };
    assert_eq!((grade, criteria), (7, all(7)));
    assert_eq!(text, body.trim_end());
}

#[test]
fn ten_with_a_criterion_at_seven_fails() {
    let mut s = scores("10");
    s[2].1 = "7";
    let Verdict::Fail {
        grade, criteria, ..
    } = parse(&reply(&at("10"), &s), HEAD)
    else {
        panic!()
    };
    assert_eq!(grade, 10);
    assert_eq!(criteria.simplicity, 7);
}

#[test]
fn the_head_must_be_the_full_sha_asked_for() {
    invalid(&reply("9/10", &scores("9")), "Grade line is not");
    invalid(
        &reply(
            &format!("9/10 (head {})", HEAD.get(..39).unwrap()),
            &scores("9"),
        ),
        "not 40 hex",
    );
    invalid(
        &reply(
            &format!("9/10 (head {}g)", HEAD.get(..39).unwrap()),
            &scores("9"),
        ),
        "not 40 hex",
    );
    let other = HEAD.replace('0', "f");
    invalid(
        &reply(&format!("9/10 (head {other})"), &scores("9")),
        "is not 0123",
    );
    let upper = format!("9/10 (head {})", HEAD.to_uppercase());
    assert!(matches!(
        parse(&reply(&upper, &scores("9")), HEAD),
        Verdict::Pass { .. }
    ));
}

#[test]
fn grades_and_scores_are_integers_from_0_to_10() {
    invalid(&reply(&at("9.5"), &scores("9")), "grade: \"9.5\"");
    invalid(&reply(&at("11"), &scores("9")), "grade: \"11\"");
    invalid(&reply(&at("+9"), &scores("9")), "grade: \"+9\"");
    invalid(&reply(&at(""), &scores("9")), "grade: \"\"");
    invalid(&reply(&at("9"), &scores("11")), "correctness: \"11\"");
    invalid(&reply(&at("9"), &scores("")), "correctness: \"\"");
    invalid(&reply(&at("9"), &scores("eight")), "correctness: \"eight\"");
    assert!(matches!(
        parse(&reply(&at("0"), &scores("0")), HEAD),
        Verdict::Fail { grade: 0, .. }
    ));
    assert!(matches!(
        parse(&reply(&at("10"), &scores("10")), HEAD),
        Verdict::Pass { grade: 10, .. }
    ));
}

#[test]
fn criteria_in_any_order_and_case_but_each_once() {
    let mut s = scores("9");
    s.reverse();
    s[0].0 = "Maintainability";
    s[4].0 = "CORRECTNESS";
    assert_eq!(
        parse(&reply(&at("9"), &s), HEAD),
        Verdict::Pass {
            grade: 9,
            criteria: all(9)
        }
    );
    let mut twice = scores("9");
    twice.push(("readability", "9"));
    invalid(&reply(&at("9"), &twice), "readability twice");
    invalid(&reply(&at("9"), &scores("9")[1..]), "no correctness line");
}

#[test]
fn a_cut_or_empty_reply_is_invalid() {
    invalid("", "no Grade line");
    invalid("I could not finish.\n", "no Grade line");
    let full = reply(&at("9"), &scores("9"));
    invalid(
        full.trim_end_matches(&format!("{END_MARKER}\n")),
        "reply was cut",
    );
    let mut long = full.replace(
        "NON-BLOCKING:\n",
        &format!("NON-BLOCKING:\n{}", "- a long finding\n".repeat(1100)),
    );
    long.truncate(16 * 1024 - 7);
    assert!(!long.ends_with('\n'));
    invalid(&long, "reply was cut");
}

#[test]
fn the_finding_lists_need_both_headers_in_order() {
    let full = reply(&at("7"), &scores("7"));
    let headers = "no `BLOCKING:` line followed by a `NON-BLOCKING:` line";
    invalid(&full.replace("NON-BLOCKING:\n", ""), headers);
    invalid(
        &full.replacen("BLOCKING:\n", "BLOCKING: none\n", 1),
        headers,
    );
    invalid(&full.replacen("BLOCKING:\n", "**BLOCKING:**\n", 1), headers);
}

#[test]
fn two_grade_lines_are_invalid() {
    let one = reply(&at("9"), &scores("9"));
    invalid(&format!("{one}{one}"), "two Grade lines");
    invalid(
        &one.replace("BLOCKING:\n", "BLOCKING:\n  Grade: 3/10\n"),
        "two Grade lines",
    );
}

fn request(round: u32, docs_only: bool, previous: Option<&str>) -> String {
    review_prompt(&ReviewRequest {
        repo: "sammasak/nixos-config",
        pr: 1150,
        head: HEAD,
        base: "main",
        docs_only,
        round,
        previous_findings: previous,
    })
}

#[test]
fn the_prompt_names_the_diff_the_rules_and_the_exact_format() {
    let p = request(1, false, None);
    for rule in [
        "pull request #1150 of sammasak/nixos-config",
        "You did not write this diff",
        "Your checkout is the pull request head",
        "`git fetch origin main`",
        "`git diff origin/main...HEAD`",
        "Read docs/review-rubric.md first",
        "Push nothing, post nothing, open no pull request",
        "Give every finding in this round",
        "BLOCKING or NON-BLOCKING",
        "at most 12 KiB",
    ] {
        assert!(p.contains(rule), "{rule}: {p}");
    }
    for name in CRITERIA {
        assert!(p.contains(name), "{name}");
    }
    let format = format!(
        "\n\nGrade: N/10 (head {HEAD})\ncorrectness: N\nreadability: N\nsimplicity: N\nreusability: N\n\
         maintainability: N\nBLOCKING:\n- ...\nNON-BLOCKING:\n- ...\n-- pool reviewer\n"
    );
    assert!(p.ends_with(&format), "{p}");
    assert!(!p.contains("accuracy"));
    assert!(!p.contains("previous round"));
}

#[test]
fn a_docs_only_prompt_asks_for_accuracy_on_the_same_criteria() {
    let p = request(1, true, None);
    for rule in [
        "accuracy",
        "against the tree at HEAD",
        "em dash",
        "same five criteria",
        "Push nothing",
    ] {
        assert!(p.contains(rule), "{rule}: {p}");
    }
}

#[test]
fn a_later_round_quotes_the_previous_findings_first() {
    let previous = "BLOCKING:\n- src/a.rs:3 wrong bound";
    let p = request(2, false, Some(previous));
    let quoted = "> BLOCKING:\n> - src/a.rs:3 wrong bound\n";
    assert!(p.contains(&format!("previous round's findings first, quoted below, and say for each whether this head fixes or answers it:\n{quoted}")), "{p}");
    assert!(p.contains("round 2"));
    assert!(!request(1, false, Some(previous)).contains(quoted));
}
