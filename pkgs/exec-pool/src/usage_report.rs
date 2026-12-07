use std::collections::BTreeMap;

use jiff::Timestamp;
use serde_json::{Map, Value, json};

const MAX_WINDOW_NANOS: i128 = 31 * 24 * 60 * 60 * 1_000_000_000;
const METRICS: [&str; 5] = [
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_creation_tokens",
    "cost_usd",
];

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Window {
    pub since: Timestamp,
    pub until: Timestamp,
}

impl Window {
    /// Parses RFC 3339 bounds and enforces a positive window no longer than 31 days.
    ///
    /// # Errors
    ///
    /// Returns an error when either bound is invalid RFC 3339, the bounds are
    /// unordered, or the window is longer than 31 days.
    pub fn parse(since: &str, until: &str) -> Result<Self, String> {
        let since = since
            .parse::<Timestamp>()
            .map_err(|e| format!("--since must be RFC 3339: {e}"))?;
        let until = until
            .parse::<Timestamp>()
            .map_err(|e| format!("--until must be RFC 3339: {e}"))?;
        let length = until.as_nanosecond().saturating_sub(since.as_nanosecond());
        if length <= 0 {
            return Err("--until must be after --since".to_owned());
        }
        if length > MAX_WINDOW_NANOS {
            return Err("the usage-report window cannot exceed 31 days".to_owned());
        }
        Ok(Self { since, until })
    }

    #[must_use]
    pub fn since_text(&self) -> String {
        self.since.to_string()
    }

    #[must_use]
    pub fn until_text(&self) -> String {
        self.until.to_string()
    }
}

#[cfg(test)]
mod tests {
    use super::{Window, report};
    use serde_json::{Value, json};

    #[test]
    fn window_is_half_open_compatible_utc_and_bounded() {
        let w = Window::parse("2026-12-01T01:00:00+01:00", "2026-12-02T00:00:00Z").unwrap();
        assert_eq!(w.since_text(), "2026-12-01T00:00:00Z");
        assert_eq!(w.until_text(), "2026-12-02T00:00:00Z");
        assert!(Window::parse("2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z").is_err());
        assert!(Window::parse("2026-01-02T00:00:00Z", "2026-01-01T00:00:00Z").is_err());
        assert!(Window::parse("bad", "2026-01-01T00:00:00Z").is_err());
        assert!(Window::parse("2026-01-01T00:00:00Z", "2026-02-01T00:00:00.000000001Z").is_err());
    }

    #[test]
    fn report_sorts_sessions_and_keeps_missing_dimensions_distinct_from_zero() {
        let window = Window::parse("2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z").unwrap();
        let row = |task: &str, epoch: u64, input: Value| {
            let has_input = !input.is_null();
            json!({
                "task": task, "attempt": format!("{task}.a"), "repo": "owner/repo",
                "agent": "claude", "session": true, "status": "waiting", "tries": 1,
                "latest_branch": "pool/x", "latest_head": null, "requested_model": "opus",
                "lease_epoch": epoch, "parked_at": format!("2026-01-01T00:00:0{epoch}Z"),
                "input_tokens": input, "output_tokens": null, "cache_read_tokens": null,
                "cache_creation_tokens": if has_input { json!(0) } else { Value::Null },
                "cost_usd": if has_input { json!(0.0) } else { Value::Null }
            })
        };
        let output = report(
            &window,
            vec![
                row("z", 2, Value::Null),
                row("z", 1, json!(0)),
                row("a", 1, Value::Null),
            ],
            vec![],
        );
        assert_eq!(output["sessions"][0]["task"], "a");
        assert_eq!(output["sessions"][1]["turns"][0]["lease_epoch"], 1);
        assert_eq!(output["sessions"][1]["turns"][1]["lease_epoch"], 2);
        assert_eq!(output["totals"]["turns"], 3);
        assert_eq!(output["totals"]["reported_turns"], 1);
        assert_eq!(output["totals"]["missing_usage_turns"], 2);
        assert_eq!(output["totals"]["usage"]["input_tokens"]["total"], 0);
        assert_eq!(
            output["totals"]["usage"]["input_tokens"]["reported_turns"],
            1
        );
        assert_eq!(
            output["totals"]["usage"]["input_tokens"]["missing_turns"],
            2
        );
        assert_eq!(
            output["totals"]["usage"]["output_tokens"]["total"],
            Value::Null
        );
        assert_eq!(output["totals"]["usage"]["cost_usd"]["total"], 0.0);
        assert_eq!(output["totals"]["retry_events"]["value"], Value::Null);
    }

    #[test]
    fn lifecycle_failures_are_counted_without_multiplying_turn_rows() {
        let window = Window::parse("2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z").unwrap();
        let turn = json!({
            "task":"a", "attempt":"a.a", "repo":"owner/repo", "agent":"claude",
            "session":true, "status":"failed", "tries":1, "latest_branch":null,
            "latest_head":null, "requested_model":"opus", "lease_epoch":1,
            "parked_at":"2026-01-01T12:00:00Z", "input_tokens":1, "output_tokens":null,
            "cache_read_tokens":null, "cache_creation_tokens":null, "cost_usd":null
        });
        let event = json!({
            "task":"a", "attempt":"a.a", "event_id":1, "at":"2026-01-01T12:00:00Z",
            "to_status":"failed", "reason":"failed"
        });
        let mut second_event = event.clone();
        second_event["event_id"] = json!(2);
        let output = report(&window, vec![turn], vec![event, second_event]);
        assert_eq!(output["totals"]["turns"], 1);
        assert_eq!(output["totals"]["failed_events"], 2);
        assert_eq!(output["sessions"][0]["turns"].as_array().unwrap().len(), 1);
    }
}

#[derive(Debug, Clone, Default)]
struct Dimension {
    reported: u64,
    missing: u64,
    integer_total: u64,
    cost_total: f64,
}

impl Dimension {
    fn add(&mut self, value: Option<&Value>, is_cost: bool) {
        match value.and_then(|v| (!v.is_null()).then_some(v)) {
            Some(value) => {
                self.reported = self.reported.saturating_add(1);
                if is_cost {
                    self.cost_total += value.as_f64().unwrap_or_default();
                } else {
                    self.integer_total = self
                        .integer_total
                        .saturating_add(value.as_u64().unwrap_or_default());
                }
            }
            None => self.missing = self.missing.saturating_add(1),
        }
    }

    fn value(&self, is_cost: bool) -> Value {
        if self.reported == 0 {
            Value::Null
        } else if is_cost {
            json!(self.cost_total)
        } else {
            json!(self.integer_total)
        }
    }

    fn json(&self, is_cost: bool) -> Value {
        json!({
            "total": self.value(is_cost),
            "reported_turns": self.reported,
            "missing_turns": self.missing
        })
    }
}

#[derive(Debug, Clone, Default)]
struct Totals {
    turns: u64,
    reported_turns: u64,
    missing_usage_turns: u64,
    failed_events: u64,
    cancelled_events: u64,
    lease_expiry_requeues: u64,
    dimensions: BTreeMap<String, Dimension>,
}

impl Totals {
    fn add_turn(&mut self, turn: &Value) {
        self.turns = self.turns.saturating_add(1);
        let mut reported_any = false;
        for metric in METRICS {
            let value = turn.get(metric);
            let has_value = value.is_some_and(|v| !v.is_null());
            reported_any |= has_value;
            self.dimensions
                .entry(metric.to_owned())
                .or_default()
                .add(value, metric == "cost_usd");
        }
        if reported_any {
            self.reported_turns = self.reported_turns.saturating_add(1);
        } else {
            self.missing_usage_turns = self.missing_usage_turns.saturating_add(1);
        }
    }

    fn add_event(&mut self, event: &Value) {
        match event.get("to_status").and_then(Value::as_str) {
            Some("failed") => self.failed_events = self.failed_events.saturating_add(1),
            Some("cancelled") => self.cancelled_events = self.cancelled_events.saturating_add(1),
            _ => {}
        }
        if event.get("to_status").and_then(Value::as_str) == Some("queued")
            && event.get("reason").and_then(Value::as_str) == Some("lease_expired")
        {
            self.lease_expiry_requeues = self.lease_expiry_requeues.saturating_add(1);
        }
    }

    fn json(&self) -> Value {
        let dimensions = METRICS
            .into_iter()
            .map(|metric| {
                let dim = self.dimensions.get(metric).cloned().unwrap_or_default();
                (metric.to_owned(), dim.json(metric == "cost_usd"))
            })
            .collect::<Map<_, _>>();
        json!({
            "turns": self.turns,
            "reported_turns": self.reported_turns,
            "missing_usage_turns": self.missing_usage_turns,
            "failed_events": self.failed_events,
            "cancelled_events": self.cancelled_events,
            "lease_expiry_requeues": self.lease_expiry_requeues,
            "retry_events": {
                "value": null,
                "unknown_reason": "queue history does not distinguish automatic retry from ordinary session continuation"
            },
            "usage": dimensions
        })
    }
}

#[derive(Debug, Clone, Default)]
struct Session {
    metadata: Value,
    turns: Vec<Value>,
    events: Vec<Value>,
    totals: Totals,
}

#[must_use]
pub fn report(window: &Window, turn_rows: Vec<Value>, event_rows: Vec<Value>) -> Value {
    let mut sessions: BTreeMap<String, Session> = BTreeMap::new();
    for turn in turn_rows {
        let task = turn
            .get("task")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_owned();
        let session = sessions.entry(task).or_default();
        session.totals.add_turn(&turn);
        session.metadata = metadata(&turn);
        session.turns.push(turn);
    }
    for event in event_rows {
        let task = event
            .get("task")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_owned();
        let session = sessions.entry(task).or_default();
        session.totals.add_event(&event);
        session.metadata = metadata(&event);
        session.events.push(event);
    }
    let mut totals = Totals::default();
    let sessions = sessions
        .into_values()
        .map(|mut session| {
            session.turns.sort_by_key(turn_order);
            session.events.sort_by_key(event_order);
            merge_totals(&mut totals, &session.totals);
            json!({
                "task": field(&session.metadata, "task"),
                "attempt": field(&session.metadata, "attempt"),
                "repo": field(&session.metadata, "repo"),
                "agent": field(&session.metadata, "agent"),
                "session": field(&session.metadata, "session"),
                "status": field(&session.metadata, "status"),
                "tries": field(&session.metadata, "tries"),
                "latest_branch": field(&session.metadata, "latest_branch"),
                "latest_head": field(&session.metadata, "latest_head"),
                "requested_model": field(&session.metadata, "requested_model"),
                "provider": null,
                "totals": session.totals.json(),
                "turns": session.turns,
                "events": session.events
            })
        })
        .collect::<Vec<_>>();
    json!({
        "schema_version": 1,
        "window": {"since": window.since_text(), "until": window.until_text(), "semantics": "half-open"},
        "scope": "session turns parked and lifecycle events recorded in the window; latest branch/head are attempt-level metadata, not per-turn evidence",
        "totals": totals.json(),
        "sessions": sessions
    })
}

fn metadata(row: &Value) -> Value {
    json!({
        "task": field(row, "task"),
        "attempt": field(row, "attempt"),
        "repo": field(row, "repo"),
        "agent": field(row, "agent"),
        "session": field(row, "session"),
        "status": field(row, "status"),
        "tries": field(row, "tries"),
        "latest_branch": field(row, "latest_branch"),
        "latest_head": field(row, "latest_head"),
        "requested_model": field(row, "requested_model")
    })
}

fn field<'a>(row: &'a Value, key: &str) -> &'a Value {
    row.get(key).unwrap_or(&Value::Null)
}

fn turn_order(value: &Value) -> (String, String, u64) {
    (
        value
            .get("parked_at")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_owned(),
        value
            .get("task")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_owned(),
        value
            .get("lease_epoch")
            .and_then(Value::as_u64)
            .unwrap_or_default(),
    )
}

fn event_order(value: &Value) -> (String, String, u64) {
    (
        value
            .get("at")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_owned(),
        value
            .get("task")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_owned(),
        value
            .get("event_id")
            .and_then(Value::as_u64)
            .unwrap_or_default(),
    )
}

fn merge_totals(total: &mut Totals, other: &Totals) {
    total.turns = total.turns.saturating_add(other.turns);
    total.reported_turns = total.reported_turns.saturating_add(other.reported_turns);
    total.missing_usage_turns = total
        .missing_usage_turns
        .saturating_add(other.missing_usage_turns);
    total.failed_events = total.failed_events.saturating_add(other.failed_events);
    total.cancelled_events = total
        .cancelled_events
        .saturating_add(other.cancelled_events);
    total.lease_expiry_requeues = total
        .lease_expiry_requeues
        .saturating_add(other.lease_expiry_requeues);
    for metric in METRICS {
        let source = other.dimensions.get(metric).cloned().unwrap_or_default();
        let target = total.dimensions.entry(metric.to_owned()).or_default();
        target.reported = target.reported.saturating_add(source.reported);
        target.missing = target.missing.saturating_add(source.missing);
        target.integer_total = target.integer_total.saturating_add(source.integer_total);
        target.cost_total += source.cost_total;
    }
}
