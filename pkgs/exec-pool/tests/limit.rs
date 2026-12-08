#![allow(
    clippy::unwrap_used,
    clippy::arithmetic_side_effects,
    reason = "a failure here is the test failing"
)]

use exec_pool::Agent;
use exec_pool::limit::{
    GATEWAY_RETRY_SECS, Hit, LINE_BYTES, MAX_SECS, MIN_SECS, UNKNOWN_RESET_SECS, hit,
};
use exec_pool::pane::verdict;
use jiff::ZonedDateTime;
use serde_json::json;

fn monday_10() -> ZonedDateTime {
    "2026-12-07T10:00:00+01:00[+01:00]".parse().unwrap()
}

fn at(s: &str) -> i64 {
    s.parse::<jiff::Timestamp>().unwrap().as_second()
}

fn claude(is_error: bool, api_error: bool, text: &str) -> String {
    if api_error {
        json!({ "is_error": is_error, "api_error": true, "result": text }).to_string()
    } else {
        json!({ "is_error": is_error, "result": text }).to_string()
    }
}

fn until(agent: Agent, stdout: &str, stderr: &str) -> Option<i64> {
    hit(agent, stdout, stderr).map(|h| h.until(&monday_10()))
}

#[test]
fn claudes_limit_is_its_error_result_and_resets_when_it_says() {
    let now = monday_10().timestamp().as_second();
    let epoch = now + 4 * 3600;
    assert_eq!(
        until(
            Agent::Claude,
            &claude(
                true,
                false,
                &format!("Claude AI usage limit reached|{epoch}")
            ),
            ""
        ),
        Some(epoch)
    );
    assert_eq!(
        until(
            Agent::Claude,
            &format!(
                "noise\n{}\n\n",
                claude(false, true, "5-hour limit reached ∙ resets 3pm")
            ),
            ""
        ),
        Some(at("2026-12-07T15:00:00+01:00"))
    );
    assert_eq!(
        until(
            Agent::Claude,
            &claude(
                false,
                true,
                "You've hit your limit · resets 3:30pm (UTC) (upgrade for more)"
            ),
            ""
        ),
        Some(at("2026-12-07T15:30:00+00:00"))
    );
    assert_eq!(
        until(
            Agent::Claude,
            &claude(true, false, "Weekly limit reached ∙ resets Mon 9am"),
            ""
        ),
        Some(at("2026-12-14T09:00:00+01:00")),
        "Monday 9am has passed this Monday"
    );
    assert_eq!(
        until(
            Agent::Claude,
            &claude(true, false, "Session limit reached ∙ resets 9am"),
            ""
        ),
        Some(at("2026-12-08T09:00:00+01:00"))
    );
    assert_eq!(
        until(
            Agent::Claude,
            &claude(
                true,
                false,
                "Claude usage limit reached. Your limit will reset soon."
            ),
            ""
        ),
        Some(now + UNKNOWN_RESET_SECS),
        "no time it can read: tried again after the fallback"
    );
    assert_eq!(
        until(
            Agent::Claude,
            &claude(
                true,
                false,
                "You've hit your limit · resets 3pm (Mars/Olympus)"
            ),
            ""
        ),
        Some(now + UNKNOWN_RESET_SECS),
        "a zone the database does not know"
    );
    assert_eq!(
        until(
            Agent::Claude,
            &claude(
                true,
                false,
                "API Error: 429 {\"type\":\"rate_limit_error\"}"
            ),
            ""
        ),
        Some(now + UNKNOWN_RESET_SECS)
    );
}

#[test]
fn claudes_exact_limit_line_without_is_error_resets_on_the_fallback_not_its_own_time() {
    let now = monday_10().timestamp().as_second();
    let far = now + 7 * 86_400;
    assert_eq!(
        until(
            Agent::Claude,
            &claude(
                false,
                false,
                &format!("Claude AI usage limit reached|{far}")
            ),
            ""
        ),
        Some(now + UNKNOWN_RESET_SECS)
    );
}

#[test]
fn a_claude_answer_that_only_speaks_of_a_limit_is_none() {
    for stdout in [
        claude(
            false,
            false,
            "Done: a usage limit reached at 3pm resets at 8pm.",
        ),
        claude(true, false, "API Error: 500 overloaded"),
        claude(
            true,
            false,
            &format!("usage limit reached, resets 3pm {}", "x".repeat(300)),
        ),
        "Claude AI usage limit reached|1765000000".to_owned(),
        String::new(),
        claude(false, true, ""),
        json!({ "is_error": true, "api_error": false,
                "result": "Claude AI usage limit reached|1765000000" })
        .to_string(),
    ] {
        assert_eq!(hit(Agent::Claude, &stdout, ""), None, "{stdout}");
    }
    assert_eq!(
        hit(
            Agent::Claude,
            &format!(
                "{}\n{}",
                claude(true, false, "Claude AI usage limit reached|1765000000"),
                claude(false, false, "done")
            ),
            ""
        ),
        None,
        "only the last line is the result"
    );
}

#[test]
fn codexs_limit_is_its_error_line_and_resets_at_or_in_what_it_names() {
    assert_eq!(
        until(
            Agent::Codex,
            "",
            "ERROR: You've hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro), or try again at 3:04 PM."
        ),
        Some(at("2026-12-07T15:04:00+01:00"))
    );
    assert_eq!(
        until(
            Agent::Codex,
            "",
            "[2026-12-07T09:59:58] ERROR: You've hit your usage limit. Try again at Dec 8th, 2026 3:04 AM."
        ),
        Some(at("2026-12-08T03:04:00+01:00"))
    );
    assert_eq!(
        until(
            Agent::Codex,
            "\n",
            "ERROR: You've hit your usage limit. Try again in 1 day 2 hours 3 minutes.\n"
        ),
        Some(monday_10().timestamp().as_second() + 86_400 + 7_200 + 180)
    );
    assert_eq!(
        until(
            Agent::Codex,
            "",
            "■ You have hit your usage limit. Try again at 3:04 PM."
        ),
        Some(at("2026-12-07T15:04:00+01:00"))
    );
    assert_eq!(
        until(Agent::Codex, "", "ERROR: You've hit your usage limit."),
        Some(monday_10().timestamp().as_second() + UNKNOWN_RESET_SECS)
    );
}

#[test]
fn a_codex_line_that_is_no_error_or_is_far_from_the_end_is_none() {
    let earlier = format!(
        "ERROR: You've hit your usage limit.\n{}",
        "line\n".repeat(5)
    );
    for (stdout, stderr) in [
        ("The usage limit error: none seen.", ""),
        ("", "warning: near your usage limit"),
        ("Nothing here would hit your quota.", ""),
        ("Done; codex would hit your usage limit at this pace.", ""),
        ("ERROR: You've hit your usage limit.", ""),
        ("Error: usage limit handling added", ""),
        ("", "I saw ERROR: usage limit in the logs"),
        ("", earlier.as_str()),
        ("", ""),
    ] {
        assert_eq!(hit(Agent::Codex, stdout, stderr), None, "{stdout}{stderr}");
    }
}

#[test]
fn a_gateway_429_limits_pi_until_its_retry_after() {
    let now = monday_10().timestamp().as_second();
    assert_eq!(
        until(
            Agent::Pi,
            "",
            "Error: 429 Too Many Requests (retry-after: 120)"
        ),
        Some(now + 120)
    );
    assert_eq!(
        until(Agent::Pi, "", "429 {\"error\":{\"type\":\"rate_limit\"}}"),
        Some(now + GATEWAY_RETRY_SECS)
    );
    assert_eq!(
        until(Agent::Pi, "", "Error: 429 Too Many Requests, Retry-After=5"),
        Some(now + MIN_SECS),
        "a reset sooner than a minute is a minute"
    );
    for line in [
        "Error: 4290 tokens over budget",
        "rate limit reached",
        "wrote 429 lines",
        "Fixed the error handler for HTTP 429 responses.",
        "tests: 429 passed, 0 errors",
        "fixed error on line 429",
        "429 passed, 0 failed",
        "429 lines changed in parser.rs",
        "",
    ] {
        assert_eq!(hit(Agent::Pi, line, ""), None, "{line}");
    }
    assert!(
        hit(Agent::Pi, "", "429 passed, 0 failed").is_some(),
        "the bare form is the gateway's only on stderr"
    );
    let verdict = r#"{"status":"done"}"#;
    assert!(
        hit(Agent::Pi, verdict, "Error: 429 Too Many Requests").is_some(),
        "a JSON line on stdout does not hide the gateway's 429"
    );
    assert_eq!(
        until(
            Agent::Pi,
            "Error: 429 Too Many Requests (retry-after: 691200)",
            ""
        ),
        Some(monday_10().timestamp().as_second() + GATEWAY_RETRY_SECS),
        "a reset named on stdout, the model's, is not taken"
    );
    assert_eq!(hit(Agent::None, "Error: 429 Too Many Requests", ""), None);
}

#[test]
fn a_reset_is_kept_within_its_bounds_and_its_line_to_one_bounded_line() {
    let now = monday_10().timestamp().as_second();
    let past = Hit {
        agent: Agent::Claude,
        line: "Claude AI usage limit reached|0".to_owned(),
    };
    assert_eq!(past.until(&monday_10()), now + MIN_SECS);
    let far = Hit {
        agent: Agent::Claude,
        line: format!("Claude AI usage limit reached|{}", now + 30 * 86_400),
    };
    assert_eq!(far.until(&monday_10()), now + MAX_SECS);
    let long = format!("ERROR: usage limit \0{}", "é".repeat(400));
    let h = hit(Agent::Codex, "", &long).unwrap();
    assert!(h.line.len() <= LINE_BYTES && !h.line.contains('\0'));
}

#[test]
fn the_wake_of_a_limit_is_due_at_its_reset_and_names_it() {
    let h = Hit {
        agent: Agent::Claude,
        line: "Claude AI usage limit reached|1796637600".to_owned(),
    };
    let w = h.wake(1_796_637_600).unwrap();
    assert_eq!(w.due_at, "2026-12-07T10:00:00Z");
    let note = w.note.unwrap();
    assert!(note.contains("claude") && note.contains("2026-12-07T10:00:00Z"));
    assert!(
        !note.contains("usage limit reached"),
        "the line, model text perhaps, is not echoed"
    );
}

#[test]
fn a_pane_turn_that_ended_on_an_api_error_message_reads_as_a_limit() {
    let transcript = [
        json!({ "type": "user", "message": { "content": "go" } }),
        json!({ "type": "assistant", "isApiErrorMessage": true, "message": { "model": "<synthetic>",
            "content": [{ "type": "text", "text": "Claude AI usage limit reached|1796637600" }] } }),
    ]
    .map(|v| v.to_string())
    .join("\n");
    let (line, ran) = verdict(Some(&transcript), 0, true);
    assert!(ran);
    assert_eq!(
        hit(Agent::Claude, &line, "").map(|h| h.line),
        Some("Claude AI usage limit reached|1796637600".to_owned())
    );
    let answer = transcript.replace("\"isApiErrorMessage\":true,", "");
    let (line, _) = verdict(Some(&answer), 0, true);
    assert_eq!(hit(Agent::Claude, &line, ""), None, "the model's own text");
}
