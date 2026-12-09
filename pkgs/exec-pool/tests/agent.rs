use std::collections::BTreeSet;

use exec_pool::agent::{
    AGENT_SOCKET, Error, OFFLOAD_LIST_MAX, OFFLOAD_TEXT_BYTES, OffloadStatus, PI_CHECK_MODEL,
    PI_CHECK_PREFIX, PREFIX, RunEnd, SESSION_WAIT, Turn, argv, branch, codex_session_argv, offload,
    outcome, session_argv, settled_offload, transcript_probe, turn_input,
};
use exec_pool::{Agent, Outcome, TaskSpec};
use serde_json::json;

fn task(agent: &str, args: &[&str]) -> TaskSpec {
    let v = json!({
        "schema_version": 1,
        "id": "t-655",
        "idempotency_key": "issue-655",
        "source": { "repo": "sammasak/nixos-config", "rev": "55b0086" },
        "command": { "agent": agent, "argv": args, "workdir": "." },
        "capabilities": [],
        "resource_class": "small",
        "credential_class": "claude",
        "retry": { "max_attempts": 1 }
    });
    if agent == "pi" {
        return serde_json::from_value(v).unwrap_or_else(|e| unreachable!("{e}"));
    }
    TaskSpec::parse(&v.to_string(), &BTreeSet::new()).unwrap_or_else(|e| unreachable!("{e}"))
}

/// The prompt an agent gets for task `t-655`'s `prompt`.
fn told(prompt: &str) -> String {
    format!("{}{prompt}", PREFIX.replace("{branch}", "pool/t-655"))
}

#[test]
fn every_agent_is_told_to_push_its_own_branch_alone() {
    let t = task("claude", &["go"]);
    assert_eq!(branch(&t).unwrap(), "pool/t-655");
    let prompt = argv(&t).unwrap().pop().unwrap();
    assert!(prompt.ends_with("The task:\n\ngo"), "{prompt}");
    for rule in [
        "on branch pool/t-655",
        "`Why:` line",
        "Elsewhere, `git push origin pool/t-655`",
        "commit and push only through its shell",
        "devenv shell -- git commit",
        "devenv shell -- git push origin pool/t-655",
        "Never push main",
        "never force-push",
        "no --no-verify",
    ] {
        assert!(prompt.contains(rule), "{rule}: {prompt}");
    }
    assert!(!prompt.contains("{branch}"));
    // a plain push is no alternative where a devenv.nix exists: it runs no hook in a fresh clone
    assert!(!prompt.contains(", or `devenv shell"), "{prompt}");
    let long = "x".repeat(101);
    for id in ["-x", "a/b", "a..b", "a b", "ä", &long] {
        let mut bad = t.clone();
        bad.id = id.to_owned();
        assert_eq!(argv(&bad), Err(Error::Branch(id.to_owned())), "{id}");
        assert_eq!(
            bad.validate(&BTreeSet::new()),
            Err(exec_pool::Error::BranchId(id.to_owned())),
            "refused at submit: {id}"
        );
    }
    assert_eq!(
        argv(&task("none", &["true"])).unwrap(),
        ["true"],
        "a none task gets no prompt"
    );
}

#[test]
fn claude_runs_print_mode_with_the_prompt_after_the_options() {
    assert_eq!(
        argv(&task("claude", &["-fix the lint"])),
        Ok(vec![
            "claude".into(),
            "-p".into(),
            "--output-format".into(),
            "json".into(),
            "--dangerously-skip-permissions".into(),
            "--".into(),
            told("-fix the lint"),
        ])
    );
}

#[test]
fn a_named_model_goes_before_the_prompt() {
    let got = argv(&task("claude", &["Read BRIEF.md and do it", "opus"])).unwrap();
    assert_eq!(
        got.get(5..),
        Some(
            &[
                "--model".to_owned(),
                "opus".to_owned(),
                "--".to_owned(),
                told("Read BRIEF.md and do it")
            ][..]
        )
    );
}

#[test]
fn codex_and_pi_take_the_same_shape() {
    let codex = argv(&task("codex", &["go", "gpt-5"])).unwrap();
    assert_eq!(
        codex.get(..2),
        Some(&["codex".to_owned(), "exec".to_owned()][..])
    );
    assert!(codex.ends_with(&["--model".into(), "gpt-5".into(), "--".into(), told("go")]));
    assert_eq!(
        argv(&task("pi", &["go"])),
        Ok(vec!["pi".into(), "-p".into(), "--".into(), told("go")])
    );
}

#[test]
fn a_none_task_runs_its_own_argv() {
    assert_eq!(
        argv(&task("none", &["cargo", "test"])),
        Ok(vec!["cargo".into(), "test".into()])
    );
}

#[test]
fn a_malformed_agent_argv_is_refused() {
    assert_eq!(
        argv(&task("claude", &[""])),
        Err(Error::Argv(Agent::Claude))
    );
    assert_eq!(
        argv(&task("claude", &["a", "b", "c"])),
        Err(Error::Argv(Agent::Claude))
    );
    assert_eq!(
        argv(&task("claude", &["go", "--mcp-config=x"])),
        Err(Error::Model("--mcp-config=x".into()))
    );
    assert_eq!(
        argv(&task("pi", &["go", ""])),
        Err(Error::Model(String::new()))
    );
}

#[test]
fn claude_outcome_follows_its_result_not_its_subtype() {
    let ok = r#"{"type":"result","subtype":"success","is_error":false,"result":"done"}"#;
    let err = r#"{"type":"result","subtype":"success","is_error":true,"result":"Not logged in"}"#;
    assert_eq!(outcome(Agent::Claude, Some(0), ok, ""), Outcome::Succeeded);
    assert_eq!(
        outcome(Agent::Claude, Some(1), &format!("{err}\n\n"), ""),
        Outcome::Failed
    );
}

#[test]
fn an_unknown_result_needs_review() {
    assert_eq!(
        outcome(Agent::Claude, Some(0), "", ""),
        Outcome::NeedsReview
    );
    assert_eq!(
        outcome(Agent::Claude, Some(1), "panic: oom", ""),
        Outcome::NeedsReview
    );
    for agent in [Agent::None, Agent::Claude, Agent::Codex, Agent::Pi] {
        assert_eq!(outcome(agent, None, "", ""), Outcome::NeedsReview);
    }
}

#[test]
fn other_agents_follow_the_exit_code() {
    assert_eq!(outcome(Agent::Codex, Some(0), "", ""), Outcome::Succeeded);
    assert_eq!(outcome(Agent::Pi, Some(1), "", ""), Outcome::Failed);
    assert_eq!(outcome(Agent::None, Some(127), "", ""), Outcome::Failed);
}

#[test]
fn a_run_that_met_a_provider_limit_failed_whatever_its_exit() {
    let limit = r#"{"is_error":true,"result":"Claude AI usage limit reached|1796637600"}"#;
    assert_eq!(outcome(Agent::Claude, Some(0), limit, ""), Outcome::Failed);
    assert_eq!(
        outcome(
            Agent::Codex,
            Some(0),
            "done",
            "ERROR: You've hit your usage limit."
        ),
        Outcome::Failed
    );
    assert_eq!(
        outcome(Agent::Pi, Some(0), "Error: 429 Too Many Requests", ""),
        Outcome::Failed
    );
    assert_eq!(
        outcome(
            Agent::Pi,
            Some(0),
            "Fixed the error handler for HTTP 429 responses.",
            ""
        ),
        Outcome::Succeeded,
        "prose about a 429 is no limit"
    );
}

const UUID: &str = "a3a7c578-9125-8a32-a933-73a095d4a27b";

const TOOLS: (&str, &str) = ("/dtach", "/env");

#[test]
fn a_session_turn_runs_interactive_claude_as_a_named_worker_did_and_resumes_it() {
    let t = task("claude", &["fix the lint", "opus"]);
    let start = session_argv(&t, UUID, Turn::Start, TOOLS).unwrap();
    assert_eq!(
        start,
        [
            "/dtach",
            "-N",
            AGENT_SOCKET,
            "/env",
            "TERM=xterm-256color",
            "HERDR_AUTOATTACH_DISABLED=1",
            "fish",
            "-c",
            "claude $argv",
            "--",
            "--dangerously-skip-permissions",
            "--model",
            "opus",
            "--session-id",
            UUID
        ]
    );
    assert!(
        !start.iter().any(|a| a == "-p" || a == "--output-format"),
        "no print mode"
    );
    let resume = session_argv(&t, UUID, Turn::Resume, TOOLS).unwrap();
    assert_eq!(resume[resume.len() - 2..], ["--resume", UUID]);
    let plain = session_argv(&task("claude", &["go"]), UUID, Turn::Start, TOOLS).unwrap();
    assert!(!plain.iter().any(|a| a == "--model"));
}

#[test]
fn an_agent_on_github_is_told_the_rest_calls_for_its_own_pull_request() {
    let mut t = task("claude", &["go"]);
    t.source.repo = "https://github.com/sammasak/nixos-config.git".to_owned();
    let prompt = argv(&t).unwrap().pop().unwrap();
    for call in [
        "gh api repos/sammasak/nixos-config/pulls -f head=pool/t-655 -f base=BASE",
        "gh api repos/sammasak/nixos-config/issues/NUMBER/comments -F body=@FILE",
    ] {
        assert!(prompt.contains(call), "{call}: {prompt}");
    }
    assert!(prompt.ends_with("The task:\n\ngo"), "{prompt}");
    assert!(!prompt.contains("{repo}") && !prompt.contains("{branch}"));
    for rule in [
        "a review by a subagent of this session is a self-check only, and posts nothing with a `Grade:` line",
        "The pool starts the independent review once your pull request body carries one pool-evidence block on its exact head",
        "```pool-evidence\nhead: <40 hex, the PR head>\ncheck: <command> rc=<int> seconds=<int>\nparity: same | moved <host> [<host>...] | n/a\ncloses: #<N> | none\n```\n\n",
        "End your turn when the pull request is open and the block is current.",
        "parity `n/a` only for a docs-only change or a repository without drv parity",
        "when the diff adds or changes a parser, flag handling or a module option, a table of the shapes you tried",
        "at least an empty value, a wrong type, the smallest and largest accepted value and, where a file is read, a path that is not UTF-8 or holds a newline",
        "each row backed by a test or a command with its output; otherwise one line saying the diff adds none",
        "grep the repository's docs, READMEs, trackers and the pull request body for every option, file and command name the diff adds, renames or removes",
        "list what you updated, or that none named it; then read each comment and doc line about the code you changed against what it now does",
        "every sibling call site",
        "Run the task's acceptance check and put its command and output in the body",
    ] {
        assert!(prompt.contains(rule), "{rule}: {prompt}");
    }
    for gone in [
        "until a 9 or more",
        "post that text unchanged",
        "Grade: N/10",
        "-- pool/t-655 reviewer",
    ] {
        assert!(!prompt.contains(gone), "{gone}: {prompt}");
    }
    assert!(
        !prompt.contains("markdown"),
        "every pull request gets the graded review, a markdown-only one too"
    );
    assert!(
        !prompt.contains("odd input shapes for any parser")
            && !prompt.contains("docs, comments and the pull request body against the code"),
        "the two checks reviewers fail most are shown in the body, not only named: {prompt}"
    );
    let session = turn_input(&t, "go", Turn::Start).unwrap();
    assert!(session.contains("repos/sammasak/nixos-config/pulls") && session.contains("pool-wait"));
    assert_eq!(
        session.matches("The task:").count(),
        1,
        "the spliced rules hold no second \"The task:\": {session}"
    );
    assert!(
        !argv(&task("claude", &["go"]))
            .unwrap()
            .concat()
            .contains("gh api"),
        "a repository not on GitHub is told nothing of it"
    );
}

#[test]
fn a_session_turn_is_told_the_prefix_when_it_starts_and_its_input_alone_after() {
    let t = task("claude", &["fix the lint", "opus"]);
    assert_eq!(
        turn_input(&t, "fix the lint", Turn::Start).unwrap(),
        format!(
            "{}fix the lint",
            PREFIX.replace("{branch}", "pool/t-655").replace(
                "The task:",
                &format!("{SESSION_WAIT}{}The task:", exec_pool::agent::SESSION_PARK)
            )
        )
    );
    assert!(
        SESSION_WAIT.contains("pool-wait")
            && SESSION_WAIT.contains("What does not: running processes")
            && SESSION_WAIT.contains("Before you stop or wait, commit and push")
            && SESSION_WAIT.contains("While you wait, send no status messages")
    );
    assert!(
        exec_pool::agent::PULL_REQUEST.contains("not the independent review"),
        "a task that may open a pull request is told to check its own diff first"
    );
    assert!(
        !argv(&t).unwrap().concat().contains("pool-wait"),
        "a one-shot run is not told of pool-wait"
    );
    assert_eq!(
        turn_input(&t, "and the test", Turn::Resume).unwrap(),
        "and the test"
    );
}

#[test]
fn a_session_is_claude_only_with_a_uuid_and_some_input() {
    let t = task("claude", &["go"]);
    for agent in ["codex", "pi", "none"] {
        let other = task(agent, if agent == "none" { &["true"] } else { &["go"] });
        assert!(matches!(
            session_argv(&other, UUID, Turn::Start, TOOLS),
            Err(Error::NoSession(_))
        ));
    }
    for bad in [
        "",
        "not-a-uuid",
        "a3a7c578-9125-8a32-a933-73a095d4a27",
        "--resume",
    ] {
        assert_eq!(
            session_argv(&t, bad, Turn::Start, TOOLS),
            Err(Error::SessionId(bad.to_owned()))
        );
    }
    assert_eq!(turn_input(&t, "", Turn::Resume), Err(Error::Input));
}

#[test]
fn standalone_codex_interactive_start_and_resume_use_the_native_uuid_only() {
    let t = task("codex", &["prompt sent by Herdr", "gpt-6-luna"]);
    let start = codex_session_argv(&t, None, TOOLS).unwrap();
    assert_eq!(
        start,
        [
            "/dtach",
            "-N",
            AGENT_SOCKET,
            "/env",
            "TERM=xterm-256color",
            "HERDR_AUTOATTACH_DISABLED=1",
            "CODEX_HOME=/session/cur/home/.exec-pool-codex",
            "fish",
            "-c",
            "codex $argv",
            "--",
            "--no-daemon",
            "--dangerously-bypass-approvals-and-sandbox",
            "--dangerously-bypass-hook-trust",
            "--model",
            "gpt-6-luna",
        ]
    );
    assert!(!start.iter().any(|arg| arg == "prompt sent by Herdr"));

    let resume = codex_session_argv(&t, Some(UUID), TOOLS).unwrap();
    assert_eq!(
        resume,
        [
            "/dtach",
            "-N",
            AGENT_SOCKET,
            "/env",
            "TERM=xterm-256color",
            "HERDR_AUTOATTACH_DISABLED=1",
            "CODEX_HOME=/session/cur/home/.exec-pool-codex",
            "fish",
            "-c",
            "codex $argv",
            "--",
            "--no-daemon",
            "--dangerously-bypass-approvals-and-sandbox",
            "--dangerously-bypass-hook-trust",
            "--model",
            "gpt-6-luna",
            "resume",
            UUID,
        ]
    );
    assert!(
        !resume
            .iter()
            .any(|arg| arg == "--last" || arg == "prompt sent by Herdr")
    );
}

#[test]
fn standalone_codex_session_rejects_bad_agent_model_and_native_uuid() {
    let codex = task("codex", &["go"]);
    let other = task("claude", &["go"]);
    assert_eq!(
        codex_session_argv(&other, None, TOOLS),
        Err(Error::NoSession(Agent::Claude))
    );
    for bad in [
        "",
        "not-a-uuid",
        "A3A7C578-9125-8A32-A933-73A095D4A27B",
        UUID.trim_end_matches('b'),
    ] {
        assert_eq!(
            codex_session_argv(&codex, Some(bad), TOOLS),
            Err(Error::SessionId(bad.to_owned()))
        );
    }
    assert_eq!(
        codex_session_argv(&task("codex", &["go", "--model"]), None, TOOLS),
        Err(Error::Model("--model".to_owned()))
    );
    assert_eq!(
        codex_session_argv(&task("codex", &[""]), None, TOOLS),
        Err(Error::Argv(Agent::Codex))
    );
}

#[test]
fn the_probe_looks_for_the_transcript_by_the_session_id_only() {
    assert_eq!(
        transcript_probe("/find", "/session/cur/home", UUID),
        [
            "/find",
            "/session/cur/home/.claude/projects",
            "-mindepth",
            "2",
            "-maxdepth",
            "2",
            "-type",
            "f",
            "-name",
            &format!("{UUID}.jsonl"),
            "-print",
            "-quit"
        ]
    );
}

fn checked(agent: &str, args: &[&str]) -> Result<TaskSpec, exec_pool::Error> {
    let v = json!({
        "schema_version": 1,
        "id": "t-655",
        "idempotency_key": "issue-655",
        "source": { "repo": "sammasak/nixos-config", "rev": "55b0086" },
        "command": { "agent": agent, "argv": args, "workdir": ".",
                     "check": { "cmd": "cargo test -p x", "rounds": 4, "timeout_secs": 600 } },
        "capabilities": [],
        "resource_class": "small",
        "credential_class": "claude",
        "retry": { "max_attempts": 1 }
    });
    TaskSpec::parse(&v.to_string(), &BTreeSet::new())
}

#[test]
fn a_pi_task_with_a_check_runs_pi_offload_on_the_local_route() {
    let t = checked("pi", &["-fix the lint"]).unwrap();
    let got = argv(&t).unwrap();
    let task_text = format!(
        "{}-fix the lint",
        PI_CHECK_PREFIX.replace("{branch}", "pool/t-655")
    );
    assert_eq!(
        got,
        [
            "pi-offload",
            "--class",
            "other",
            "--via",
            "exec-pool",
            "--repo",
            ".",
            "--model",
            PI_CHECK_MODEL,
            "--rounds",
            "4",
            "--check-timeout",
            "600",
            "--check",
            "cargo test -p x",
            "--task",
            &task_text,
        ]
    );
    assert_eq!(PI_CHECK_MODEL, "homelab/local");
    assert!(task_text.contains("Do not commit, push"), "{task_text}");
    for model in ["homelab/best", "-x"] {
        assert!(
            matches!(
                checked("pi", &["go", model]),
                Err(exec_pool::Error::Check(_))
            ),
            "a check names no model: {model}"
        );
    }
    let mut two = t.clone();
    two.command.argv.push("homelab/best".to_owned());
    assert_eq!(
        argv(&two),
        Err(Error::Argv(Agent::Pi)),
        "unvalidated, still no model"
    );
    let mut nested = t;
    nested.command.workdir = "crates/x".to_owned().try_into().unwrap();
    let got = argv(&nested).unwrap();
    assert_eq!(got[got.len() - 2..], ["--project", "crates/x"]);
}

#[test]
fn a_check_on_any_agent_but_pi_is_refused() {
    for agent in ["claude", "codex", "none"] {
        assert!(
            matches!(
                checked(agent, &["go"]),
                Err(exec_pool::Error::CheckAgent(_))
            ),
            "{agent}"
        );
    }
}

#[test]
fn pi_offload_s_verdict_is_read_bounded_and_names_why_it_failed() {
    let check = exec_pool::Check {
        cmd: "true".to_owned(),
        rounds: 3,
        timeout_secs: 60,
    };
    let line = |status: &str, rounds: u32, summary: &str| {
        format!(
            "noise\n{}\n",
            json!({ "status": status, "rounds": rounds, "pi_tokens": 10, "served_models": ["qwen"],
                    "models": ["homelab/local"], "summary": summary, "patch": "/h/p", "extra": 1 })
        )
    };
    let passed = offload(&check, &line("passed", 1, "done")).unwrap();
    assert_eq!(passed.status, OffloadStatus::Passed);
    assert_eq!(passed.reason, None);
    assert_eq!(passed.served_models, ["qwen"]);
    assert_eq!(passed.patch.as_deref(), Some("/h/p"));
    let cases = [
        ("failed", 1, "HTTP 429 rate limited", "rate limited"),
        ("failed", 3, "test x failed", "after all 3 rounds"),
        ("failed", 2, "timeout", "round 2 of 3"),
        ("invalid", 1, "", "no change"),
        ("error", 0, "", "internal error"),
    ];
    for (status, rounds, summary, want) in cases {
        let o = offload(&check, &line(status, rounds, summary)).unwrap();
        let reason = o.reason.unwrap();
        assert!(reason.contains(want), "{status} {rounds}: {reason}");
    }
    let digits = offload(&check, &line("failed", 3, "4290 tests ran, 1 failed")).unwrap();
    assert!(
        digits.reason.unwrap().contains("after all 3 rounds"),
        "429 is a number of its own"
    );
    let long = format!("{} HTTP 429", "x".repeat(400));
    let late = offload(&check, &line("failed", 1, &long)).unwrap();
    assert!(
        late.reason.unwrap().starts_with("rate limited"),
        "read before the summary is cut"
    );
    assert_eq!(
        offload(&check, &format!("{}trailing\n", line("passed", 1, "done"))),
        None,
        "the verdict is the last line or none"
    );
    assert_eq!(offload(&check, ""), None);
    assert_eq!(offload(&check, "{\"status\":\"maybe\"}\n"), None);
    assert_eq!(offload(&check, "[1]\n"), None);
    let many: Vec<String> = (0..40)
        .map(|i| format!("m{i}\n{}", "é".repeat(400)))
        .collect();
    let big = json!({ "status": "failed", "rounds": 1, "served_models": many, "summary": "é".repeat(400) });
    let o = offload(&check, &big.to_string()).unwrap();
    assert_eq!(o.served_models.len(), OFFLOAD_LIST_MAX);
    assert!(
        o.served_models
            .iter()
            .all(|m| m.len() <= OFFLOAD_TEXT_BYTES && !m.contains('\n'))
    );
    assert!(o.summary.len() <= OFFLOAD_TEXT_BYTES);
}

#[test]
fn a_check_task_s_result_names_why_it_did_not_succeed() {
    let check = exec_pool::Check {
        cmd: "true".to_owned(),
        rounds: 2,
        timeout_secs: 60,
    };
    let passed = json!({ "status": "passed", "rounds": 1, "served_models": ["qwen"] }).to_string();
    let kept = settled_offload(&check, &passed, true, (RunEnd::Exit(Some(0)), None));
    assert_eq!((kept.status, kept.reason), (OffloadStatus::Passed, None));
    let refused = settled_offload(&check, &passed, false, (RunEnd::Exit(Some(1)), None));
    assert_eq!(refused.status, OffloadStatus::Passed);
    assert!(
        refused.reason.unwrap().contains("did not succeed (exit 1)"),
        "a passed check whose hand-off failed names it"
    );
    let silent = settled_offload(&check, "Traceback\n", false, (RunEnd::Exit(Some(64)), None));
    assert_eq!(silent.status, OffloadStatus::Error);
    assert!(
        silent
            .reason
            .unwrap()
            .contains("no verdict as its last line (exit 64)")
    );
    let killed = settled_offload(&check, "", false, (RunEnd::Exit(None), None));
    assert!(killed.reason.unwrap().contains("(exit none)"));
    for (end, named) in [
        (
            RunEnd::TimedOut,
            "(timed_out: stopped at the slot's run timeout)",
        ),
        (RunEnd::Cancelled, "(cancelled)"),
        (RunEnd::Drained, "(drained: stopped as its host drained)"),
    ] {
        let stopped = settled_offload(&check, "", false, (end, None));
        assert_eq!(stopped.status, OffloadStatus::Error);
        let reason = stopped.reason.unwrap();
        assert!(
            reason.contains(named),
            "a run the slot stopped says how: {reason}"
        );
    }
    let cut = settled_offload(&check, &passed, false, (RunEnd::TimedOut, None));
    assert!(
        cut.reason
            .unwrap()
            .contains("did not succeed (timed_out: stopped at the slot's run timeout)")
    );
}

#[test]
fn a_plain_pi_task_with_no_check_is_refused() {
    let v = json!({
        "schema_version": 1, "id": "t-656", "idempotency_key": "issue-656",
        "source": { "repo": "sammasak/nixos-config", "rev": "55b0086" },
        "command": { "agent": "pi", "argv": ["-fix the lint"], "workdir": "." },
        "capabilities": [], "resource_class": "small", "credential_class": "claude",
        "retry": { "max_attempts": 1 }
    });
    assert_eq!(
        TaskSpec::parse(&v.to_string(), &BTreeSet::new()),
        Err(exec_pool::Error::PiNeedsCheck)
    );
}
