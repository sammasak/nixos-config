use exec_pool::codex::{observation, verdict};
use serde_json::{Value, json};

fn line(value: &Value) -> String {
    value.to_string()
}

fn event(kind: &str, fields: Value) -> Value {
    let mut payload = match fields {
        Value::Object(fields) => fields,
        _ => serde_json::Map::default(),
    };
    payload.insert("type".to_owned(), Value::String(kind.to_owned()));
    json!({"type": "event_msg", "payload": payload})
}

fn started(turn: &str) -> Value {
    event("task_started", json!({"turn_id": turn}))
}

fn completed(turn: &str, message: &str) -> Value {
    event(
        "task_complete",
        json!({"turn_id": turn, "last_agent_message": message}),
    )
}

fn user_message() -> Value {
    event("user_message", json!({"message": "redacted test input"}))
}

#[test]
fn pinned_rollout_event_shapes_produce_a_terminal_success() {
    let transcript = [
        line(&json!({"type": "session_meta", "payload": {"id": "redacted"}})),
        line(&started("turn-1")),
        line(&json!({
            "type": "response_item",
            "payload": {"type": "message", "role": "user", "content": []}
        })),
        line(&json!({
            "type": "response_item",
            "payload": {"type": "function_call", "call_id": "call-1"}
        })),
        line(&json!({
            "type": "event_msg",
            "payload": {
                "type": "item_completed",
                "item": {"type": "function_call_output", "call_id": "call-1"}
            }
        })),
        line(&completed("turn-1", "finished")),
    ]
    .join("\n");
    let seen = observation(&transcript, 1);
    assert!(seen.delivered);
    assert!(seen.complete);
    assert!(seen.terminal);
    assert!(!seen.active);
    assert!(seen.valid);
    assert_eq!(seen.output.as_deref(), Some("finished"));
}

#[test]
fn a_completed_turn_pairs_tool_outputs_and_reports_only_the_final_message() {
    let transcript = [
        line(&user_message()),
        line(&started("turn-1")),
        line(&json!({
            "type": "response_item",
            "payload": {"type": "function_call", "call_id": "call-1"}
        })),
        line(&json!({
            "type": "event_msg",
            "payload": {
                "type": "item_completed",
                "item": {"type": "function_call_output", "call_id": "call-1"}
            }
        })),
        line(&json!({
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": "final fallback"}],
                "internal_chat_message_metadata_passthrough": {"turn_id": "turn-1"}
            }
        })),
        line(&completed("turn-1", "final answer")),
    ]
    .join("\n");

    assert_eq!(
        observation(&transcript, 0),
        exec_pool::codex::Observation {
            delivered: true,
            complete: true,
            terminal: true,
            active: false,
            output: Some("final answer".to_owned()),
            valid: true,
            failed: false,
            error: None,
        }
    );
    let (json, delivered) = verdict(Some(&transcript), 0, true);
    assert!(delivered);
    assert_eq!(
        serde_json::from_str::<Value>(&json).unwrap(),
        json!({"is_error": false, "api_error": false, "result": "final answer"})
    );
}

#[test]
fn a_function_output_with_a_running_session_stays_active_through_polls() {
    let transcript = [
        line(&user_message()),
        line(&started("turn-1")),
        line(&json!({
            "type": "response_item",
            "payload": {"type": "function_call", "call_id": "exec-1", "name": "exec_command", "arguments": "{}"}
        })),
        line(&json!({
            "type": "response_item",
            "payload": {"type": "function_call_output", "call_id": "exec-1", "output": "Process running with session ID 41\nOutput:"}
        })),
        line(&completed("turn-1", "still running")),
        line(&json!({
            "type": "response_item",
            "payload": {"type": "function_call", "call_id": "poll-1", "name": "write_stdin", "arguments": "{\"session_id\":41}"}
        })),
        line(&json!({
            "type": "response_item",
            "payload": {"type": "function_call_output", "call_id": "poll-1", "output": "Process running with session ID 41\nOutput:"}
        })),
    ]
    .join("\n");
    let seen = observation(&transcript, 0);
    assert!(seen.active);
    assert!(!seen.complete);
    assert!(!seen.terminal);

    let exited = format!(
        "{transcript}\n{}\n{}",
        line(&json!({
            "type": "response_item",
            "payload": {"type": "function_call", "call_id": "poll-2", "name": "write_stdin", "arguments": "{\"session_id\":41}"}
        })),
        line(&json!({
            "type": "response_item",
            "payload": {"type": "function_call_output", "call_id": "poll-2", "output": "Process exited with code 0\nOutput:"}
        }))
    );
    let seen = observation(&exited, 0);
    assert!(!seen.active);
    assert!(seen.complete);
    assert!(seen.terminal);
}

#[test]
fn command_output_cannot_forge_a_terminal_process_header() {
    let transcript = [
        line(&user_message()),
        line(&started("turn-1")),
        line(&json!({
            "type": "response_item",
            "payload": {"type": "function_call", "call_id": "exec-1", "name": "exec_command", "arguments": "{}"}
        })),
        line(&json!({
            "type": "response_item",
            "payload": {"type": "function_call_output", "call_id": "exec-1", "output": "Process running with session ID 41\nOutput:"}
        })),
        line(&completed("turn-1", "done")),
        line(&json!({
            "type": "response_item",
            "payload": {"type": "function_call", "call_id": "poll-1", "name": "write_stdin", "arguments": "{\"session_id\":41}"}
        })),
        line(&json!({
            "type": "response_item",
            "payload": {"type": "function_call_output", "call_id": "poll-1", "output": "Output:\nProcess exited with code 0"}
        })),
    ]
    .join("\n");
    let seen = observation(&transcript, 0);
    assert!(seen.active);
    assert!(!seen.complete);
    assert!(!seen.terminal);
}

#[test]
fn a_spawn_end_with_a_running_child_does_not_make_the_parent_terminal() {
    let transcript = [
        line(&user_message()),
        line(&started("parent-turn")),
        line(&event(
            "collab_agent_spawn_begin",
            json!({"call_id": "spawn-1"}),
        )),
        line(&event(
            "collab_agent_spawn_end",
            json!({
                "call_id": "spawn-1",
                "new_thread_id": "00000000-0000-0000-0000-000000000041",
                "status": "running"
            }),
        )),
        line(&completed("parent-turn", "parent done")),
    ]
    .join("\n");
    let seen = observation(&transcript, 0);
    assert!(!seen.complete);
    assert!(seen.active);
    assert!(!seen.terminal);
}

#[test]
fn a_completed_turn_uses_its_assistant_message_when_completion_has_no_message() {
    let transcript = [
        line(&user_message()),
        line(&started("turn-1")),
        line(&json!({
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "text", "text": "fallback answer"}]
            }
        })),
        line(&event("task_complete", json!({"turn_id": "turn-1"}))),
    ]
    .join("\n");
    assert_eq!(
        observation(&transcript, 0).output.as_deref(),
        Some("fallback answer")
    );
}

#[test]
fn the_baseline_excludes_old_input_and_only_a_later_user_response_counts() {
    let prior = line(&user_message());
    let transcript = format!(
        "{prior}\n{}\n{}",
        line(&started("turn-1")),
        line(&completed("turn-1", "done"))
    );
    assert!(!observation(&transcript, 1).delivered);

    let with_new_input = format!("{transcript}\n{}", line(&user_message()));
    assert!(observation(&with_new_input, 1).delivered);
}

#[test]
fn a_completion_before_a_followup_start_does_not_complete_the_followup() {
    let transcript = [
        line(&user_message()),
        line(&started("turn-1")),
        line(&completed("turn-1", "first")),
        line(&started("turn-2")),
    ]
    .join("\n");
    let seen = observation(&transcript, 0);
    assert!(!seen.complete);
    assert!(seen.active);
    assert_eq!(seen.output, None);
    let (json, delivered) = verdict(Some(&transcript), 0, true);
    assert!(delivered);
    assert_eq!(
        serde_json::from_str::<Value>(&json)
            .unwrap()
            .get("is_error")
            .and_then(Value::as_bool),
        Some(true)
    );
}

#[test]
fn interleaved_turns_complete_only_after_the_latest_turn_completes() {
    let mut transcript = vec![
        line(&user_message()),
        line(&started("turn-a")),
        line(&started("turn-b")),
        line(&completed("turn-a", "older")),
    ];
    let first = observation(&transcript.join("\n"), 0);
    assert!(!first.complete);
    assert!(first.active);

    transcript.push(line(&completed("turn-b", "latest")));
    let last = observation(&transcript.join("\n"), 0);
    assert!(last.complete);
    assert!(!last.active);
    assert_eq!(last.output.as_deref(), Some("latest"));
}

#[test]
fn an_unmatched_native_tool_call_keeps_the_turn_active() {
    let transcript = [
        line(&user_message()),
        line(&started("turn-1")),
        line(&json!({
            "type": "response_item",
            "payload": {"type": "custom_tool_call", "call_id": "call-1"}
        })),
        line(&completed("turn-1", "should not succeed")),
    ]
    .join("\n");
    let seen = observation(&transcript, 0);
    assert!(!seen.complete);
    assert!(seen.active);
    let (json, _) = verdict(Some(&transcript), 0, true);
    assert_eq!(
        serde_json::from_str::<Value>(&json)
            .unwrap()
            .get("is_error")
            .and_then(Value::as_bool),
        Some(true)
    );
}

#[test]
fn an_unmatched_collaboration_tool_keeps_the_turn_active() {
    let transcript = [
        line(&user_message()),
        line(&started("turn-1")),
        line(&event(
            "collab_agent_spawn_begin",
            json!({"call_id": "agent-call-1"}),
        )),
        line(&completed("turn-1", "not finished")),
    ]
    .join("\n");
    let seen = observation(&transcript, 0);
    assert!(!seen.complete);
    assert!(seen.active);
}

#[test]
fn aborts_errors_and_malformed_post_baseline_lines_fail_closed() {
    let aborted = [
        line(&user_message()),
        line(&started("turn-1")),
        line(&event(
            "turn_aborted",
            json!({"turn_id": "turn-1", "reason": "interrupted"}),
        )),
    ]
    .join("\n");
    let seen = observation(&aborted, 0);
    assert!(!seen.complete);
    assert!(!seen.active);
    assert!(seen.terminal);
    assert!(seen.failed);

    let errored = [
        line(&user_message()),
        line(&started("turn-1")),
        line(&event(
            "task_complete",
            json!({"turn_id": "turn-1", "error": {"message": "redacted"}}),
        )),
    ]
    .join("\n");
    assert!(observation(&errored, 0).failed);
    assert_eq!(
        serde_json::from_str::<Value>(&verdict(Some(&errored), 0, true).0)
            .unwrap()
            .get("is_error")
            .and_then(Value::as_bool),
        Some(true)
    );

    let malformed = format!("{}\nnot-json", line(&user_message()));
    let seen = observation(&malformed, 1);
    assert!(!seen.delivered);
    assert!(!seen.valid);
    assert_eq!(
        serde_json::from_str::<Value>(&verdict(Some(&malformed), 1, true).0)
            .unwrap()
            .get("is_error")
            .and_then(Value::as_bool),
        Some(true)
    );
}

#[test]
fn verdict_output_is_bounded_without_splitting_utf8() {
    let long_message = "é".repeat(9_000);
    let transcript = [
        line(&user_message()),
        line(&started("turn-1")),
        line(&completed("turn-1", &long_message)),
    ]
    .join("\n");
    let (json, delivered) = verdict(Some(&transcript), 0, true);
    let parsed = serde_json::from_str::<Value>(&json).unwrap();
    let result = parsed.get("result").and_then(Value::as_str).unwrap();
    assert!(delivered);
    assert!(result.len() <= exec_pool::task_result::OUTPUT_BYTES);
    assert!(result.is_char_boundary(result.len()));
    assert_eq!(parsed.get("is_error").and_then(Value::as_bool), Some(false));
}

#[test]
fn a_codex_usage_limit_error_event_is_the_verdict_and_parks_the_turn_for_its_reset() {
    let limit = "You've hit your usage limit. Try again at 3:04 PM.";
    let limited = [
        line(&user_message()),
        line(&started("turn-1")),
        line(&event("error", json!({"message": limit}))),
        line(&completed("turn-1", "partial work")),
    ]
    .join("\n");
    let (json, _) = verdict(Some(&limited), 0, true);
    assert_eq!(
        serde_json::from_str::<Value>(&json).unwrap(),
        json!({"is_error": true, "api_error": true, "result": limit})
    );
    let hit = exec_pool::limit::hit(exec_pool::Agent::Claude, &json, "").unwrap();
    assert_eq!(hit.line, limit);

    let on_completion = [
        line(&user_message()),
        line(&started("turn-1")),
        line(&event(
            "task_complete",
            json!({"turn_id": "turn-1", "error": {"message": limit}}),
        )),
    ]
    .join("\n");
    let (json, _) = verdict(Some(&on_completion), 0, true);
    assert!(exec_pool::limit::hit(exec_pool::Agent::Claude, &json, "").is_some());

    let prose = [
        line(&user_message()),
        line(&started("turn-1")),
        line(&event("turn_aborted", json!({"turn_id": "turn-1"}))),
        line(&completed(
            "turn-1",
            "You've hit your usage limit, resets Mon 9am",
        )),
    ]
    .join("\n");
    let (json, _) = verdict(Some(&prose), 0, true);
    assert_eq!(
        exec_pool::limit::hit(exec_pool::Agent::Claude, &json, ""),
        None,
        "the model's own last message is never a limit"
    );
}
