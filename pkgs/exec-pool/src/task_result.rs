//! What a settled attempt hands back to its submitter.
//!
//! The adapter's verdict, the exit code and at most [`OUTPUT_BYTES`] of output. The runner records it with [`crate::queue::Store::record_result`]; the run directory
//! on the host keeps the whole capture.

use serde::{Deserialize, Serialize};

use crate::runner::{ExecResult, Stage};
use crate::{Agent, Outcome, agent};

/// The `results.output` bound in migration 0003.
pub const OUTPUT_BYTES: usize = 16 * 1024;

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct TaskResult {
    /// [`agent::outcome`] of the run, `needs_review` for one stopped at its time limit or whose guest went away, as
    /// [`crate::runner::decide`] settles it; `None` when the task's argv never started or the helper left no result.
    pub outcome: Option<Outcome>,
    pub exit_code: Option<i32>,
    /// Claude's `result` text, from its start; for any other agent, or a Claude run with none, the end of stdout
    /// (of its first `CAPTURE_BYTES`: the runner keeps the head of the capture), or of stderr when stdout is blank.
    /// No NUL, which `text` cannot hold.
    output: String,
    /// The task's branch, `pool/<task id>`, when its repository showed it after the run: the code it handed back.
    pub branch: Option<String>,
    /// The commit the run pushed `branch` at.
    #[serde(default)]
    pub head: Option<String>,
    /// What the agent reported the run cost, from Claude's result JSON; `None` for any other agent or none reported.
    #[serde(default)]
    pub usage: Option<Usage>,
    /// `branch` holds everything the run's checkout had, nothing left for a snapshot: `None` when the runner cannot
    /// tell.
    #[serde(default)]
    pub handed_back: Option<bool>,
    /// The subagents the turn's agent called, read from its transcript ([`crate::pane::verdict`]): at most
    /// [`SUBAGENT_CALLS_MAX`], no prompt or output. `None` when the runner read no transcript
    /// (a one-shot or headless run, or one it could not read) or the verdict's fields had another shape.
    #[serde(default)]
    pub subagent_calls: Option<Vec<SubagentCall>>,
    /// How many there were, `subagent_calls` bounded or not.
    #[serde(default)]
    pub subagent_call_count: Option<u32>,
    /// A `pi` task's pi-offload verdict ([`agent::offload`]); `None` for any other task or a run that printed none.
    #[serde(default)]
    pub offload: Option<agent::Offload>,
}

/// The most subagent calls a result lists; its count goes on past it.
pub const SUBAGENT_CALLS_MAX: usize = 100;
/// The most bytes of a call's description or subagent type a result keeps.
const SUBAGENT_FIELD_BYTES: usize = 200;

/// One Agent tool call: its short description and the subagent type it named, as the agent wrote them.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct SubagentCall {
    pub description: Option<String>,
    pub subagent_type: Option<String>,
}

impl SubagentCall {
    /// A call of `description` and `subagent_type`, each cut to [`SUBAGENT_FIELD_BYTES`] at a character boundary,
    /// with no NUL.
    #[must_use]
    pub fn new(description: Option<&str>, subagent_type: Option<&str>) -> Self {
        let cut = |s: &str| {
            let s = s.replace('\0', "");
            let at = (0..=SUBAGENT_FIELD_BYTES.min(s.len()))
                .rev()
                .find(|&i| s.is_char_boundary(i))
                .unwrap_or(0);
            s.get(..at).unwrap_or_default().to_owned()
        };
        Self {
            description: description.map(cut),
            subagent_type: subagent_type.map(cut),
        }
    }
}

/// A run's tokens and cost as Claude reports them; no content.
#[derive(Debug, Clone, Copy, Default, PartialEq, Serialize, Deserialize)]
pub struct Usage {
    pub input_tokens: u64,
    pub output_tokens: u64,
    pub cache_read_tokens: u64,
    pub cache_creation_tokens: u64,
    /// `None`: not reported, which is not free.
    pub cost_usd: Option<f64>,
}

#[derive(Deserialize)]
struct ClaudeText {
    result: String,
    #[serde(default)]
    usage: Option<ClaudeUsage>,
    #[serde(default)]
    total_cost_usd: Option<f64>,
    /// Values, not types: a result line whose fields are not the verdict's shape loses them alone, not its text.
    #[serde(default)]
    subagent_calls: Option<serde_json::Value>,
    #[serde(default)]
    subagent_call_count: Option<serde_json::Value>,
}

#[derive(Deserialize)]
#[expect(clippy::struct_field_names, reason = "Claude's result JSON names them")]
struct ClaudeUsage {
    #[serde(default)]
    input_tokens: u64,
    #[serde(default)]
    output_tokens: u64,
    #[serde(default)]
    cache_read_input_tokens: u64,
    #[serde(default)]
    cache_creation_input_tokens: u64,
}

impl TaskResult {
    /// A result whose output is the end of `output`, bounded and with any NUL dropped.
    #[must_use]
    pub fn new(outcome: Option<Outcome>, exit_code: Option<i32>, output: &str) -> Self {
        Self {
            outcome,
            exit_code,
            output: end(&output.replace('\0', "")),
            branch: None,
            head: None,
            usage: None,
            handed_back: None,
            subagent_calls: None,
            subagent_call_count: None,
            offload: None,
        }
    }

    #[must_use]
    pub fn output(&self) -> &str {
        &self.output
    }

    /// The result of a run from the helper's `result` and the attempt's captured `stdout`.
    #[must_use]
    pub fn of(agent: Agent, result: Option<&ExecResult>, stdout: &str) -> Self {
        // a run stopped for a cancel has no verdict, whatever its exit
        let ran = result.filter(|r| r.stage == Stage::Run && !r.cancelled);
        let exit_code = result.and_then(|r| r.exit_code);
        let native = agent == Agent::Codex && result.is_some_and(|r| r.native_verdict.is_some());
        let stdout = if native {
            result
                .and_then(|r| r.native_verdict.as_deref())
                .unwrap_or("")
        } else {
            stdout
        };
        let mut claude = (agent == Agent::Claude || native)
            .then(|| stdout.lines().rev().find(|l| !l.trim().is_empty()))
            .flatten()
            .and_then(|l| serde_json::from_str::<ClaudeText>(l).ok());
        let usage = claude.as_ref().and_then(|c| {
            c.usage.as_ref().map(|u| Usage {
                input_tokens: u.input_tokens,
                output_tokens: u.output_tokens,
                cache_read_tokens: u.cache_read_input_tokens,
                cache_creation_tokens: u.cache_creation_input_tokens,
                cost_usd: c.total_cost_usd,
            })
        });
        let (subagent_calls, subagent_call_count) = claude.as_mut().map_or((None, None), |c| {
            let calls = c
                .subagent_calls
                .take()
                .and_then(|v| serde_json::from_value(v).ok());
            let count = c
                .subagent_call_count
                .take()
                .and_then(|v| serde_json::from_value(v).ok());
            // one without the other is no record
            calls.zip(count).unzip()
        });
        // a run that failed preparing printed nothing to stdout worth handing back: its step and stderr say why
        let failed = result.and_then(|r| r.failed_step.as_deref().map(|step| (step, r)));
        let output = match (failed, claude) {
            (Some((step, r)), _) => end(&format!(
                "prepare failed at {step} (exit {}):\n{}",
                r.exit_code
                    .map_or_else(|| "none".to_owned(), |c| c.to_string()),
                r.stderr_tail
            )
            .replace('\0', "")),
            (None, Some(c)) => start(&c.result.replace('\0', "")),
            // an agent that stopped before printing (no model, no key) said why on stderr alone
            (None, None) if stdout.trim().is_empty() => end(&result
                .map_or("", |r| r.stderr_tail.as_str())
                .replace('\0', "")),
            (None, None) => end(&stdout.replace('\0', "")),
        };
        Self {
            outcome: ran.map(|r| {
                if r.timed_out
                    || !r.container_active
                    || matches!(
                        r.hand_off_failed,
                        Some(agent::HandOffFailure::Step(_) | agent::HandOffFailure::Guarded(_))
                    )
                {
                    Outcome::NeedsReview
                } else if native {
                    agent::verdict_outcome(r.exit_code, stdout)
                } else {
                    match agent::outcome(agent, r.exit_code, stdout, r.agent_stderr()) {
                        Outcome::Succeeded if r.unpushed => Outcome::NeedsReview,
                        o => o,
                    }
                }
            }),
            exit_code,
            output,
            branch: result.and_then(|r| r.branch.clone()),
            head: result.and_then(|r| r.head.clone()),
            usage,
            handed_back: result.and_then(|r| r.handed_back),
            subagent_calls,
            subagent_call_count,
            offload: None,
        }
    }
}

/// The first [`OUTPUT_BYTES`] of `s`, cut at a character boundary.
fn start(s: &str) -> String {
    let cut = (0..=OUTPUT_BYTES.min(s.len()))
        .rev()
        .find(|&i| s.is_char_boundary(i))
        .unwrap_or(0);
    s.get(..cut).unwrap_or_default().to_owned()
}

/// The last [`OUTPUT_BYTES`] of `s`, cut at a character boundary.
fn end(s: &str) -> String {
    let cut = (s.len().saturating_sub(OUTPUT_BYTES)..=s.len())
        .find(|&i| s.is_char_boundary(i))
        .unwrap_or(s.len());
    s.get(cut..).unwrap_or_default().to_owned()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::SchemaVersion;

    #[test]
    fn native_verdict_reports_failure_and_leaves_unreported_usage_unknown() {
        let mut result = exec(Stage::Run, Some(0));
        result.native_verdict = Some(
            serde_json::json!({"is_error": true, "result": "usage limit reached"}).to_string(),
        );
        let parsed = TaskResult::of(Agent::Codex, Some(&result), "terminal escape sequences");
        assert_eq!(parsed.outcome, Some(Outcome::Failed));
        assert_eq!(parsed.output(), "usage limit reached");
        assert_eq!(parsed.usage, None);
        result.native_verdict =
            Some(serde_json::json!({"is_error": false, "result": "completed"}).to_string());
        assert_eq!(
            TaskResult::of(Agent::Codex, Some(&result), "").outcome,
            Some(Outcome::Succeeded)
        );
        result.native_verdict = None;
        assert_eq!(
            TaskResult::of(Agent::Codex, Some(&result), "raw").output(),
            "raw"
        );
    }

    fn exec(stage: Stage, exit_code: Option<i32>) -> ExecResult {
        ExecResult {
            schema_version: SchemaVersion::CURRENT,
            attempt_id: "t1.a".to_owned(),
            lease_epoch: 1,
            stage,
            exit_code,
            timed_out: false,
            cancelled: false,
            branch: None,
            head: None,
            failed_step: None,
            hand_off_failed: None,
            parked_at: None,
            unkept: None,
            reach: None,
            transcript: None,
            native_session: None,
            native_stopped: false,
            native_verdict: None,
            handed_back: None,
            unpushed: false,
            wake: None,
            upto: None,
            drained: false,
            oom_kills: None,
            oom_victims: Vec::new(),
            container_active: true,
            stdout_tail: String::new(),
            stderr_tail: String::new(),
            run_stderr_tail: None,
            prepare_ms: 1,
            run_ms: 1,
        }
    }

    #[test]
    fn claude_hands_back_its_result_text_and_verdict() {
        let stdout = "noise\n{\"is_error\":false,\"result\":\"opened PR #9\"}\n\n";
        let r = TaskResult::of(Agent::Claude, Some(&exec(Stage::Run, Some(0))), stdout);
        assert_eq!(r.outcome, Some(Outcome::Succeeded));
        assert_eq!((r.exit_code, r.output.as_str()), (Some(0), "opened PR #9"));
        assert_eq!(r.usage, None, "no usage reported");
        let reported = r#"{"result":"ok","total_cost_usd":0.25,"usage":{"input_tokens":3,"output_tokens":40,"cache_read_input_tokens":9000,"cache_creation_input_tokens":500}}"#;
        let u = TaskResult::of(Agent::Claude, Some(&exec(Stage::Run, Some(0))), reported);
        assert_eq!(
            u.usage,
            Some(Usage {
                input_tokens: 3,
                output_tokens: 40,
                cache_read_tokens: 9000,
                cache_creation_tokens: 500,
                cost_usd: Some(0.25)
            })
        );
        let none = TaskResult::of(Agent::Claude, Some(&exec(Stage::Run, Some(1))), "crash\n");
        assert_eq!(
            (none.outcome, none.output.as_str()),
            (Some(Outcome::NeedsReview), "crash\n")
        );
    }

    #[test]
    fn subagent_calls_are_bounded_and_none_without_a_transcript() {
        let long = SubagentCall::new(Some(&"é".repeat(SUBAGENT_FIELD_BYTES)), Some("a\0b"));
        assert_eq!(
            long.description.as_ref().map(String::len),
            Some(SUBAGENT_FIELD_BYTES)
        );
        assert_eq!(long.subagent_type.as_deref(), Some("ab"));
        let odd = r#"{"result":"kept","subagent_calls":"x","subagent_call_count":2}"#;
        let r = TaskResult::of(Agent::Claude, Some(&exec(Stage::Run, Some(0))), odd);
        assert_eq!(
            (r.output(), r.subagent_calls.as_ref(), r.subagent_call_count),
            ("kept", None, None)
        );
        let one_shot = r#"{"is_error":false,"result":"ok"}"#;
        let r = TaskResult::of(Agent::Claude, Some(&exec(Stage::Run, Some(0))), one_shot);
        assert_eq!(
            (r.subagent_calls, r.subagent_call_count),
            (None, None),
            "not read is not zero"
        );
    }

    #[test]
    fn output_is_bounded_at_a_character_boundary() {
        let long = "é".repeat(OUTPUT_BYTES);
        let r = TaskResult::of(Agent::Pi, Some(&exec(Stage::Run, Some(2))), &long);
        assert_eq!(r.outcome, Some(Outcome::Failed));
        assert_eq!(r.output.len(), OUTPUT_BYTES);
        assert!(long.ends_with(&r.output));
        let json = serde_json::json!({ "is_error": false, "result": format!("a{long}") });
        let c = TaskResult::of(
            Agent::Claude,
            Some(&exec(Stage::Run, Some(0))),
            &json.to_string(),
        );
        assert_eq!(c.output.len(), OUTPUT_BYTES - 1, "a split 'é' is left out");
        assert!(c.output.starts_with("aé"));
        let nul = TaskResult::new(None, Some(0), &format!("a\0b{long}"));
        assert_eq!(nul.output(), r.output, "bounded");
        assert_eq!(TaskResult::new(None, None, "a\0b").output(), "ab");
    }

    #[test]
    fn a_check_lane_task_runs_its_own_argv_and_records_no_model_usage() {
        let check = crate::check_lane::GateCheck::new(
            "https://github.com/sammasak/nixos-config",
            "881f311ff728f31921f3b7247a467d7a38a70ad1",
            "nixos:qa-push-test",
            900,
            &[],
        )
        .unwrap();
        let task = check.task(
            crate::RelPath::try_from(".".to_owned()).unwrap(),
            std::collections::BTreeSet::new(),
            "k".to_owned(),
        );
        let argv = crate::agent::argv(&task).unwrap();
        assert_eq!(
            argv, check.argv,
            "the slot runs the lane's argv and nothing else"
        );
        for agent in ["claude", "codex", "pi", "pi-offload", "herdr"] {
            assert!(!argv.iter().any(|a| a.ends_with(agent)), "{argv:?}");
        }
        let priced = serde_json::json!({
            "is_error": false, "result": "x", "total_cost_usd": 0.5,
            "usage": { "input_tokens": 5, "output_tokens": 7, "cache_read_input_tokens": 1,
                       "cache_creation_input_tokens": 1 }
        })
        .to_string();
        let run = exec(Stage::Run, Some(0));
        assert!(
            TaskResult::of(Agent::Claude, Some(&run), &priced)
                .usage
                .is_some(),
            "the same output from a claude run is priced"
        );
        let r = TaskResult::of(Agent::None, Some(&run), &priced);
        assert!(
            r.usage.is_none(),
            "a model-free run records no usage, whatever it prints"
        );
        assert_eq!(r.outcome, Some(Outcome::Succeeded));
    }

    #[test]
    fn a_cancelled_run_has_no_verdict() {
        let stopped = ExecResult {
            cancelled: true,
            ..exec(Stage::Run, Some(0))
        };
        let r = TaskResult::of(Agent::None, Some(&stopped), "out");
        assert_eq!((r.outcome, r.exit_code), (None, Some(0)));
    }

    #[test]
    fn a_failed_prepare_hands_back_its_step_and_stderr() {
        let failed = ExecResult {
            failed_step: Some("exec-pool-clone".to_owned()),
            stderr_tail: "fatal: could not read Username\n".to_owned(),
            ..exec(Stage::Prepare, Some(128))
        };
        let r = TaskResult::of(Agent::Claude, Some(&failed), "");
        assert_eq!(r.outcome, None);
        assert_eq!(
            r.output(),
            "prepare failed at exec-pool-clone (exit 128):\nfatal: could not read Username\n"
        );
    }

    #[test]
    fn a_run_that_printed_nothing_hands_back_its_stderr() {
        let failed = ExecResult {
            stderr_tail: "No API key found for the selected model.\n".to_owned(),
            ..exec(Stage::Run, Some(1))
        };
        let r = TaskResult::of(Agent::Pi, Some(&failed), "\n");
        assert_eq!(r.outcome, Some(Outcome::Failed));
        assert_eq!(r.output(), "No API key found for the selected model.\n");
        let said = TaskResult::of(Agent::Pi, Some(&failed), "partial answer\n");
        assert_eq!(
            said.output(),
            "partial answer\n",
            "stdout, once there is any"
        );
    }

    #[test]
    fn a_task_that_never_ran_has_no_verdict() {
        let r = TaskResult::of(Agent::Codex, Some(&exec(Stage::Prepare, Some(128))), "");
        assert_eq!((r.outcome, r.exit_code), (None, Some(128)));
        assert_eq!(TaskResult::of(Agent::Codex, None, "x").outcome, None);
    }

    #[test]
    fn a_rate_limited_run_of_any_agent_is_never_recorded_succeeded() {
        let limited = [
            (
                Agent::Claude,
                r#"{"is_error":true,"result":"Claude AI usage limit reached|1796637600"}"#,
                "",
            ),
            (
                Agent::Claude,
                r#"{"is_error":false,"result":"Claude AI usage limit reached|1796637600"}"#,
                "",
            ),
            (Agent::Codex, "done", "ERROR: You've hit your usage limit."),
            (Agent::Pi, "Error: 429 Too Many Requests", ""),
        ];
        for (agent, stdout, stderr) in limited {
            for (exit, timed_out, container_active) in [
                (Some(0), false, true),
                (Some(143), true, true),
                (Some(0), false, false),
            ] {
                let r = ExecResult {
                    timed_out,
                    container_active,
                    stderr_tail: stderr.to_owned(),
                    ..exec(Stage::Run, exit)
                };
                let settle = crate::runner::decide("t1.a", 1, agent, Some(&r), stdout);
                let outcome = TaskResult::of(agent, Some(&r), stdout).outcome;
                let want = if timed_out || !container_active {
                    (crate::Settle::NeedsReview, Some(Outcome::NeedsReview))
                } else {
                    (crate::Settle::Failed, Some(Outcome::Failed))
                };
                assert_eq!(
                    (settle, outcome),
                    want,
                    "{agent:?} {stdout} {stderr} exit {exit:?}"
                );
            }
        }
    }

    #[test]
    fn a_success_with_unpushed_commits_records_needs_review_as_it_settles() {
        let ok = r#"{"type":"result","subtype":"success","is_error":false,"result":"done"}"#;
        let r = ExecResult {
            unpushed: true,
            ..exec(Stage::Run, Some(0))
        };
        assert_eq!(
            (
                crate::runner::decide("t1.a", 1, Agent::Claude, Some(&r), ok),
                TaskResult::of(Agent::Claude, Some(&r), ok).outcome
            ),
            (crate::Settle::NeedsReview, Some(Outcome::NeedsReview))
        );
    }

    #[test]
    fn a_one_shot_stopped_at_its_time_limit_records_needs_review_as_it_settles() {
        let ok = r#"{"type":"result","subtype":"success","is_error":false,"result":"done"}"#;
        let r = ExecResult {
            timed_out: true,
            ..exec(Stage::Run, Some(143))
        };
        assert_eq!(
            (
                crate::runner::decide("t1.a", 1, Agent::Claude, Some(&r), ok),
                TaskResult::of(Agent::Claude, Some(&r), ok).outcome
            ),
            (crate::Settle::NeedsReview, Some(Outcome::NeedsReview)),
            "exit 143 at the time limit was recorded succeeded beside a needs_review settle"
        );
    }

    #[test]
    fn a_session_turn_whose_verdict_met_a_limit_parks_turn_end_for_its_wake() {
        let codex =
            r#"{"is_error":true,"result":"You've hit your usage limit. Try again at 3:04 PM."}"#;
        let prose = r#"{"is_error":false,"result":"Done: I hit your usage limit check."}"#;
        let r = ExecResult {
            reach: Some(crate::runner::Reach::Ran),
            ..exec(Stage::Run, Some(0))
        };
        let turn = |stdout| crate::runner::decide_turn("t1.a", 1, Some(&r), stdout);
        assert_eq!(
            turn(codex),
            crate::runner::TurnSettle::Park(crate::ParkReason::TurnEnd)
        );
        assert_eq!(
            crate::limit::hit(Agent::Claude, codex, "").map(|h| h.line),
            Some("You've hit your usage limit. Try again at 3:04 PM.".to_owned())
        );
        assert_eq!(crate::limit::hit(Agent::Claude, prose, ""), None);
    }

    #[test]
    fn a_limit_is_read_from_the_agents_own_stderr_not_the_hand_backs_after_it() {
        let after = "exec-pool-exec: pushing\nTo github.com:o/r.git\n * [new branch]\nok\nls-remote\ndone\n";
        let r = ExecResult {
            stderr_tail: format!("ERROR: You've hit your usage limit.\n{after}"),
            run_stderr_tail: Some("ERROR: You've hit your usage limit.\n".to_owned()),
            ..exec(Stage::Run, Some(0))
        };
        assert_eq!(
            (
                crate::runner::decide("t1.a", 1, Agent::Codex, Some(&r), "done"),
                TaskResult::of(Agent::Codex, Some(&r), "done").outcome
            ),
            (crate::Settle::Failed, Some(Outcome::Failed)),
            "the hand-back's lines pushed the limit out of the whole run's tail"
        );
        let older = ExecResult {
            run_stderr_tail: None,
            ..r
        };
        assert_eq!(
            crate::runner::decide("t1.a", 1, Agent::Codex, Some(&older), "done"),
            crate::Settle::Succeeded,
            "a helper before the field: the whole run's tail, as before"
        );
    }
}
