//! Verdicts from the pinned Codex JSONL rollout protocol.

use std::collections::{BTreeMap, BTreeSet};

use serde_json::Value;

use crate::task_result::OUTPUT_BYTES;

/// The observable state of the latest Codex turn after a transcript baseline.
#[derive(Debug, Clone, PartialEq, Eq)]
#[expect(
    clippy::struct_excessive_bools,
    reason = "independent facts projected from native records, not mutually exclusive modes"
)]
pub struct Observation {
    /// A user response item was written after the baseline.
    pub delivered: bool,
    /// The latest started turn completed and no turn, tool, exec session, or child remains active.
    pub complete: bool,
    /// The latest started turn completed or aborted, with no turn, tool, exec session, or child still active.
    pub terminal: bool,
    /// A turn, native tool call, background exec session, or child agent has not finished.
    pub active: bool,
    /// The latest completed turn's final message, when Codex recorded one.
    pub output: Option<String>,
    /// Every JSONL record after the baseline was well-formed JSON with valid known event shapes.
    pub valid: bool,
    /// The latest completed turn reported an error, or was explicitly aborted.
    pub failed: bool,
}

#[derive(Default)]
#[expect(
    clippy::struct_excessive_bools,
    reason = "independent protocol facts are accumulated before projecting the verdict"
)]
struct Tracker {
    delivered: bool,
    latest_turn: Option<String>,
    active_turns: BTreeSet<String>,
    completed: bool,
    terminal_event: bool,
    failed: bool,
    output: Option<String>,
    assistant_fallback: Option<String>,
    function_calls: BTreeSet<String>,
    pending_function_calls: BTreeMap<String, PendingFunctionCall>,
    background_sessions: BTreeSet<String>,
    agent_calls: BTreeSet<String>,
    child_threads: BTreeSet<String>,
    unknown_tool_active: bool,
    valid: bool,
}

#[derive(Default)]
struct PendingFunctionCall {
    write_stdin_session: Option<String>,
}

/// Reads the rollout lines after `from`, the JSONL count taken before the turn was prompted.
#[must_use]
pub fn observation(transcript: &str, from: usize) -> Observation {
    let mut valid_lines = 0_usize;
    let mut tracker = Tracker {
        valid: true,
        ..Tracker::default()
    };

    for line in transcript.lines() {
        let parsed = serde_json::from_str::<Value>(line);
        let Ok(entry) = parsed else {
            if valid_lines >= from {
                tracker.valid = false;
            }
            continue;
        };
        let after = valid_lines >= from;
        valid_lines = valid_lines.saturating_add(1);
        if !after {
            continue;
        }
        tracker.consume(&entry);
    }
    tracker.finish()
}

impl Tracker {
    fn consume(&mut self, entry: &Value) {
        let Some(entry_type) = entry.get("type").and_then(Value::as_str) else {
            self.valid = false;
            return;
        };
        let payload = entry.get("payload");
        let payload_type = payload.and_then(|v| v.get("type")).and_then(Value::as_str);

        if entry_type == "event_msg" && payload_type.is_none() {
            self.valid = false;
            return;
        }
        if entry_type == "response_item"
            && payload
                .and_then(|v| v.get("type"))
                .and_then(Value::as_str)
                .is_none()
        {
            self.valid = false;
            return;
        }

        if entry_type == "event_msg" {
            let Some(payload) = payload else {
                self.valid = false;
                return;
            };
            self.consume_event(payload, payload_type.unwrap_or_default());
        }

        let Some(item) = response_item(entry_type, payload) else {
            return;
        };
        self.consume_item(item);
    }

    fn consume_event(&mut self, payload: &Value, kind: &str) {
        match kind {
            "user_message" => self.delivered = true,
            "task_started" | "turn_started" => self.start(payload),
            "task_complete" | "turn_complete" => self.complete(payload),
            "error" => self.failed = true,
            "turn_aborted" => self.abort(payload),
            "collab_agent_spawn_begin" => track_call(
                payload,
                "call_id",
                &mut self.agent_calls,
                &mut self.unknown_tool_active,
                &mut self.valid,
            ),
            "collab_agent_spawn_end" => {
                finish_call(
                    payload,
                    "call_id",
                    &mut self.agent_calls,
                    &mut self.unknown_tool_active,
                    &mut self.valid,
                );
                self.spawn_end(payload);
            }
            "collab_agent_interaction_begin" => {
                track_call(
                    payload,
                    "call_id",
                    &mut self.agent_calls,
                    &mut self.unknown_tool_active,
                    &mut self.valid,
                );
                if let Some(thread_id) = str_at(payload, "receiver_thread_id") {
                    self.child_threads.insert(thread_id.to_owned());
                } else {
                    self.valid = false;
                }
            }
            "collab_agent_interaction_end" => {
                finish_call(
                    payload,
                    "call_id",
                    &mut self.agent_calls,
                    &mut self.unknown_tool_active,
                    &mut self.valid,
                );
                self.interaction_end(payload);
            }
            "collab_waiting_end" => self.waiting_end(payload),
            "sub_agent_activity" => self.sub_agent_activity(payload),
            "item_completed"
                if payload
                    .get("item")
                    .and_then(|item| item.get("type"))
                    .and_then(Value::as_str)
                    .is_none() =>
            {
                self.valid = false;
            }
            _ => {}
        }
    }

    fn start(&mut self, payload: &Value) {
        let Some(turn_id) = str_at(payload, "turn_id").filter(|id| !id.is_empty()) else {
            self.valid = false;
            return;
        };
        self.latest_turn = Some(turn_id.to_owned());
        self.active_turns.insert(turn_id.to_owned());
        self.completed = false;
        self.terminal_event = false;
        self.failed = false;
        self.output = None;
        self.assistant_fallback = None;
    }

    fn complete(&mut self, payload: &Value) {
        let Some(turn_id) = str_at(payload, "turn_id") else {
            self.valid = false;
            return;
        };
        let matched = self.active_turns.remove(turn_id);
        if self.latest_turn.as_deref() == Some(turn_id) && matched {
            self.completed = true;
            self.terminal_event = true;
            self.failed |= payload
                .get("error")
                .is_some_and(|e| !e.is_null() && e != &Value::Bool(false));
            self.output = nonempty(str_at(payload, "last_agent_message"))
                .or_else(|| self.assistant_fallback.take());
        }
    }

    fn abort(&mut self, payload: &Value) {
        let target = str_at(payload, "turn_id").or(self.latest_turn.as_deref());
        let Some(target) = target else {
            self.valid = false;
            return;
        };
        self.active_turns.remove(target);
        if self.latest_turn.as_deref() == Some(target) {
            self.completed = false;
            self.terminal_event = true;
            self.failed = true;
            self.output = None;
        }
    }

    fn consume_item(&mut self, item: &Value) {
        match item.get("type").and_then(Value::as_str) {
            Some("message") if item.get("role").and_then(Value::as_str) == Some("user") => {
                self.delivered = true;
            }
            Some("message") if item.get("role").and_then(Value::as_str) == Some("assistant") => {
                let item_turn = str_at(item, "turn_id").or_else(|| {
                    item.pointer("/internal_chat_message_metadata_passthrough/turn_id")
                        .and_then(Value::as_str)
                });
                if item_turn.is_none() || item_turn == self.latest_turn.as_deref() {
                    self.assistant_fallback = message_text(item);
                }
            }
            Some("function_call" | "custom_tool_call") => self.start_function_call(item),
            Some("function_call_output" | "custom_tool_call_output") => {
                self.finish_function_call(item);
            }
            Some("local_shell_call") => self.local_shell_call(item),
            // Native Agent tools are tracked through collaboration events. An unfamiliar response item that looks
            // like an Agent call cannot be proved complete, so fail closed while it is present.
            Some(kind) if kind.contains("agent") && kind.contains("call") => {
                self.unknown_tool_active = true;
            }
            _ => {}
        }
    }

    fn finish(self) -> Observation {
        let active = !self.active_turns.is_empty()
            || !self.function_calls.is_empty()
            || !self.background_sessions.is_empty()
            || !self.agent_calls.is_empty()
            || !self.child_threads.is_empty()
            || self.unknown_tool_active;
        let complete = self.completed
            && self.active_turns.is_empty()
            && self.function_calls.is_empty()
            && self.background_sessions.is_empty()
            && self.agent_calls.is_empty()
            && self.child_threads.is_empty()
            && !self.unknown_tool_active;
        let terminal = self.terminal_event && !active;
        Observation {
            delivered: self.delivered,
            complete,
            terminal,
            active,
            output: self.completed.then_some(self.output).flatten(),
            valid: self.valid,
            failed: self.failed,
        }
    }

    fn finish_function_call(&mut self, item: &Value) {
        let Some(call_id) = str_at(item, "call_id").filter(|id| !id.is_empty()) else {
            self.valid = false;
            self.unknown_tool_active = true;
            return;
        };
        self.function_calls.remove(call_id);
        let pending = self
            .pending_function_calls
            .remove(call_id)
            .unwrap_or_default();
        let response = item_text(item);
        let header = process_header(&response);
        if let Some(session_id) = running_session_id(header) {
            self.background_sessions.insert(session_id);
        }
        if let Some(session_id) = pending.write_stdin_session {
            if header.contains("Process exited with code ") {
                self.background_sessions.remove(&session_id);
            } else if header.contains("Process running with session ID ") {
                self.background_sessions.insert(session_id);
            }
            // A poll without a pinned process header cannot prove that the session exited.
        }
    }

    fn local_shell_call(&mut self, item: &Value) {
        match item.get("status").and_then(Value::as_str) {
            Some("in_progress" | "incomplete") => self.unknown_tool_active = true,
            Some("completed") => {}
            _ => self.valid = false,
        }
    }

    fn start_function_call(&mut self, item: &Value) {
        let call_id = str_at(item, "call_id");
        let Some(call_id) = call_id.filter(|id| !id.is_empty()) else {
            self.valid = false;
            self.unknown_tool_active = true;
            return;
        };
        if !self.function_calls.insert(call_id.to_owned()) {
            self.valid = false;
        }
        let name = str_at(item, "name").unwrap_or_default();
        let write_stdin_session = (name == "write_stdin")
            .then(|| {
                str_at(item, "arguments")
                    .and_then(|args| serde_json::from_str::<Value>(args).ok())
                    .and_then(|args| args.get("session_id").cloned())
                    .and_then(|id| match id {
                        Value::String(value) => Some(value),
                        Value::Number(value) => Some(value.to_string()),
                        _ => None,
                    })
            })
            .flatten();
        self.pending_function_calls.insert(
            call_id.to_owned(),
            PendingFunctionCall {
                write_stdin_session,
            },
        );
    }

    fn spawn_end(&mut self, payload: &Value) {
        let status = payload.get("status");
        let Some(status) = status else {
            self.valid = false;
            self.unknown_tool_active = true;
            return;
        };
        let terminal = status_is_terminal(Some(status));
        if let Some(thread_id) = str_at(payload, "new_thread_id") {
            if !terminal {
                self.child_threads.insert(thread_id.to_owned());
            }
        } else if !terminal {
            self.valid = false;
            self.unknown_tool_active = true;
        }
    }

    fn interaction_end(&mut self, payload: &Value) {
        if let Some(thread_id) = str_at(payload, "receiver_thread_id") {
            if status_is_terminal(payload.get("status")) {
                self.child_threads.remove(thread_id);
            } else {
                self.child_threads.insert(thread_id.to_owned());
            }
        } else {
            self.valid = false;
            self.unknown_tool_active = true;
        }
    }

    fn waiting_end(&mut self, payload: &Value) {
        if let Some(statuses) = payload.get("statuses").and_then(Value::as_object) {
            for (thread_id, status) in statuses {
                if status_is_terminal(Some(status)) {
                    self.child_threads.remove(thread_id);
                } else {
                    self.child_threads.insert(thread_id.to_owned());
                }
            }
        } else {
            self.valid = false;
        }
    }

    fn sub_agent_activity(&mut self, payload: &Value) {
        let Some(thread_id) = str_at(payload, "agent_thread_id") else {
            self.valid = false;
            return;
        };
        match str_at(payload, "kind") {
            Some("completed" | "interrupted") => {
                self.child_threads.remove(thread_id);
            }
            Some("started" | "interacted") => {
                self.child_threads.insert(thread_id.to_owned());
            }
            _ => self.valid = false,
        }
    }
}

/// Returns the pane verdict's JSON fields and whether any user input was delivered.
#[must_use]
pub fn verdict(transcript: Option<&str>, from: usize, ended: bool) -> (String, bool) {
    let observation = transcript.map_or_else(
        || Observation {
            delivered: false,
            complete: false,
            terminal: false,
            active: false,
            output: None,
            valid: false,
            failed: false,
        },
        |text| observation(text, from),
    );
    let success = observation.delivered
        && observation.complete
        && ended
        && !observation.active
        && observation.valid
        && !observation.failed;
    let result = observation.output.unwrap_or_else(|| {
        if !observation.valid {
            "Codex transcript is malformed".to_owned()
        } else if !observation.delivered {
            "Codex did not receive this turn's input".to_owned()
        } else if observation.failed {
            "Codex reported an error or aborted the turn".to_owned()
        } else if !ended {
            "Codex left before the turn ended".to_owned()
        } else if observation.active {
            "Codex still has an active turn or tool call".to_owned()
        } else if !observation.complete {
            "Codex turn has no matching completion event".to_owned()
        } else {
            "Codex completed without an agent message".to_owned()
        }
    });
    let result = bound(&result, OUTPUT_BYTES);
    (
        serde_json::json!({"is_error": !success, "result": result}).to_string(),
        observation.delivered,
    )
}

fn bound(text: &str, max_bytes: usize) -> String {
    if text.len() <= max_bytes {
        return text.to_owned();
    }
    let mut end = max_bytes;
    while !text.is_char_boundary(end) {
        end = end.saturating_sub(1);
    }
    text.get(..end).unwrap_or_default().to_owned()
}

fn str_at<'a>(value: &'a Value, key: &str) -> Option<&'a str> {
    value.get(key).and_then(Value::as_str)
}

fn nonempty(value: Option<&str>) -> Option<String> {
    value.filter(|s| !s.is_empty()).map(str::to_owned)
}

fn response_item<'a>(entry_type: &str, payload: Option<&'a Value>) -> Option<&'a Value> {
    match entry_type {
        "response_item" => payload,
        "event_msg" => payload?.get("item"),
        _ => None,
    }
}

fn message_text(item: &Value) -> Option<String> {
    let content = item.get("content")?.as_array()?;
    let text = content
        .iter()
        .filter(|part| {
            matches!(
                part.get("type").and_then(Value::as_str),
                Some("text" | "output_text")
            )
        })
        .filter_map(|part| part.get("text").and_then(Value::as_str))
        .collect::<Vec<_>>();
    (!text.is_empty()).then(|| text.join("\n"))
}

fn item_text(item: &Value) -> String {
    let Some(output) = item.get("output") else {
        return String::new();
    };
    match output {
        Value::String(text) => text.clone(),
        Value::Array(parts) => parts
            .iter()
            .filter_map(|part| part.get("text").and_then(Value::as_str))
            .collect::<Vec<_>>()
            .join("\n"),
        _ => String::new(),
    }
}

fn running_session_id(text: &str) -> Option<String> {
    let suffix = text.split_once("Process running with session ID ")?.1;
    let id = suffix.split_whitespace().next()?;
    id.parse::<i32>().ok().map(|_| id.to_owned())
}

fn process_header(text: &str) -> &str {
    text.split_once("\nOutput:")
        .map_or("", |(header, _)| header)
}

fn status_is_terminal(status: Option<&Value>) -> bool {
    let Some(status) = status else {
        return false;
    };
    let name = status.as_str().or_else(|| {
        status
            .as_object()
            .and_then(|fields| fields.keys().next().map(String::as_str))
    });
    matches!(
        name,
        Some("completed" | "interrupted" | "errored" | "shutdown" | "not_found")
    )
}

fn track_call(
    item: &Value,
    key: &str,
    calls: &mut BTreeSet<String>,
    unknown: &mut bool,
    valid: &mut bool,
) {
    let Some(call_id) = str_at(item, key).filter(|id| !id.is_empty()) else {
        *valid = false;
        *unknown = true;
        return;
    };
    if !calls.insert(call_id.to_owned()) {
        *valid = false;
    }
}

fn finish_call(
    item: &Value,
    key: &str,
    calls: &mut BTreeSet<String>,
    unknown: &mut bool,
    valid: &mut bool,
) {
    let Some(call_id) = str_at(item, key).filter(|id| !id.is_empty()) else {
        *valid = false;
        *unknown = true;
        return;
    };
    calls.remove(call_id);
}
