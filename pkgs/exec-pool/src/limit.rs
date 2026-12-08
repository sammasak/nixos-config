//! A provider limit an agent's run met: Claude's and Codex's usage limits, llm-gateway's 429 for Pi.
//!
//! [`hit`] reads it from what the run printed, [`Hit::until`] when it resets; what a limit does to a run is
//! [`crate::agent::outcome`]'s and the runner's (docs/records/execution-pool-contract.md).

use jiff::ZonedDateTime;
use jiff::civil::{Date, Weekday};
use jiff::tz::TimeZone;
use serde::Deserialize;

use crate::Agent;
use crate::wake::Wake;

/// The longest line a hit keeps, and the longest Claude result text read as one.
pub const LINE_BYTES: usize = 300;
/// When a usage limit that names no reset readable here is tried again.
pub const UNKNOWN_RESET_SECS: i64 = 30 * 60;
/// When a gateway 429 with no retry-after is tried again.
pub const GATEWAY_RETRY_SECS: i64 = 5 * 60;
/// The soonest a reset is taken to be from now.
pub const MIN_SECS: i64 = 60;
/// The latest a reset is taken to be from now: a weekly limit is the longest.
pub const MAX_SECS: i64 = 8 * 24 * 3600;
const TAIL_LINES: usize = 5;

/// The limit a run of `agent` met, by the line that said so.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Hit {
    pub agent: Agent,
    /// At most [`LINE_BYTES`], one line, no NUL.
    pub line: String,
}

#[derive(Deserialize)]
struct ClaudeResult {
    #[serde(default)]
    is_error: bool,
    #[serde(default)]
    api_error: Option<bool>,
    #[serde(default)]
    result: String,
}

/// The limit a run of `agent` met, from its `stdout` and `stderr`; `None` for a run that met none.
///
/// Claude's is its result line's text when Claude Code wrote it for an error: print mode's `is_error`, or a pane
/// verdict's `api_error` (whose `is_error` only says the turn did not end), so the model's own text is never one;
/// print mode's `Claude AI usage limit reached|<unix seconds>` is one whatever its `is_error`, its time kept only
/// when `is_error` is set. Codex's and Pi's are lines their CLI formats as errors, among the last five non-empty
/// lines of stderr: Codex's `ERROR: …usage limit…` or `■ …hit your usage limit…`, Pi's `Error: 429 …` or `429 …`,
/// and for Pi an `Error: 429 …` among the last five of stdout too, which holds the model's answer, so its
/// `retry-after` is not read. A pi-offload run's stderr counts as any Pi run's: a limit fails it whatever its verdict.
#[must_use]
pub fn hit(agent: Agent, stdout: &str, stderr: &str) -> Option<Hit> {
    let line = match agent {
        Agent::None => None,
        Agent::Claude => claude(stdout),
        Agent::Codex => tail(stderr).find(|l| codex(l)).map(str::to_owned),
        Agent::Pi => tail(stderr)
            .find(|l| gateway(l, true))
            .map(str::to_owned)
            .or_else(|| tail(stdout).find(|l| gateway(l, false)).map(unnamed_reset)),
    }?;
    Some(Hit {
        agent,
        line: bounded(&line),
    })
}

impl Hit {
    /// When the limit resets, in unix seconds: the time the line names, else [`UNKNOWN_RESET_SECS`] from `now`
    /// ([`GATEWAY_RETRY_SECS`] for Pi), kept between [`MIN_SECS`] and [`MAX_SECS`] from `now`.
    #[must_use]
    pub fn until(&self, now: &ZonedDateTime) -> i64 {
        let at = now.timestamp().as_second();
        let named = match self.agent {
            Agent::Claude => claude_reset(&self.line, now),
            Agent::Codex => codex_reset(&self.line, now),
            Agent::Pi => retry_after(&self.line).map(|s| at.saturating_add(s)),
            Agent::None => None,
        };
        let fallback = if self.agent == Agent::Pi {
            GATEWAY_RETRY_SECS
        } else {
            UNKNOWN_RESET_SECS
        };
        named
            .unwrap_or_else(|| at.saturating_add(fallback))
            .clamp(at.saturating_add(MIN_SECS), at.saturating_add(MAX_SECS))
    }

    /// The wake that parks a session turn that met the limit until `until` ([`Self::until`]), telling it why.
    ///
    /// # Errors
    /// What [`Wake::new`] rejects of a time before 1970.
    pub fn wake(&self, until: i64) -> Result<Wake, crate::Error> {
        let due_at = jiff::Timestamp::from_second(until)
            .map_err(|e| crate::Error::Wake(e.to_string()))?
            .strftime("%Y-%m-%dT%H:%M:%SZ")
            .to_string();
        Wake::new(
            &due_at,
            Some(format!(
                "Your last turn met the {} provider limit, which has reset now ({due_at}). Check the state of your \
                 last action, then continue where you left off.",
                serde_json::to_value(self.agent)
                    .ok()
                    .and_then(|v| v.as_str().map(str::to_owned))
                    .unwrap_or_default()
            )),
        )
    }
}

fn tail(s: &str) -> impl Iterator<Item = &str> {
    s.lines()
        .rev()
        .map(str::trim)
        .filter(|l| !l.is_empty())
        .take(TAIL_LINES)
}

fn bounded(line: &str) -> String {
    let line = line.replace(['\0', '\n', '\r'], " ");
    let cut = (0..=LINE_BYTES.min(line.len()))
        .rev()
        .find(|&i| line.is_char_boundary(i))
        .unwrap_or(0);
    line.get(..cut).unwrap_or_default().trim().to_owned()
}

fn claude(stdout: &str) -> Option<String> {
    let last = stdout.lines().rev().find(|l| !l.trim().is_empty())?;
    let r: ClaudeResult = serde_json::from_str(last).ok()?;
    let text = r.result.trim();
    let exact = r.api_error.is_none()
        && text
            .strip_prefix("Claude AI usage limit reached|")
            .is_some_and(|e| !e.is_empty() && e.bytes().all(|b| b.is_ascii_digit()));
    if exact && !r.is_error {
        return Some("Claude AI usage limit reached".to_owned());
    }
    if exact {
        return Some(text.to_owned());
    }
    if !r.api_error.unwrap_or(r.is_error) || text.len() > LINE_BYTES {
        return None;
    }
    let l = text.to_ascii_lowercase();
    let limit = l.starts_with("claude ai usage limit reached")
        || l.starts_with("api error: 429")
        || l.contains("hit your usage limit")
        || ((l.contains("limit reached")
            || l.contains("hit your limit")
            || l.contains("usage limit"))
            && l.contains("reset"));
    limit.then(|| text.to_owned())
}

fn cli_line(line: &str) -> String {
    let l = line.trim_start().to_ascii_lowercase();
    match l.strip_prefix('[').and_then(|r| r.split_once(']')) {
        Some((_, rest)) => rest.trim_start().to_owned(),
        None => l,
    }
}

fn codex(line: &str) -> bool {
    let l = cli_line(line);
    (l.starts_with("error:") && l.contains("usage limit"))
        || (l.starts_with('■') && l.contains("hit your usage limit"))
}

fn gateway(line: &str, bare: bool) -> bool {
    let l = cli_line(line);
    let status = match l.strip_prefix("error:").or_else(|| l.strip_prefix("error")) {
        Some(s) => s.trim_start(),
        None if bare => &l,
        None => return false,
    };
    status
        .strip_prefix("429")
        .is_some_and(|r| !r.starts_with(|c: char| c.is_ascii_digit()))
}

fn unnamed_reset(line: &str) -> String {
    let cut = line
        .to_ascii_lowercase()
        .find("retry")
        .unwrap_or(line.len());
    line.get(..cut).unwrap_or(line).trim_end().to_owned()
}

fn after<'a>(s: &'a str, needle: &str) -> Option<&'a str> {
    s.find(needle)
        .and_then(|i| s.get(i.checked_add(needle.len())?..))
}

fn claude_reset(line: &str, now: &ZonedDateTime) -> Option<i64> {
    if let Some((_, epoch)) = line.rsplit_once('|')
        && let Ok(s) = epoch.trim().parse::<i64>()
    {
        return Some(s);
    }
    let l = line.to_ascii_lowercase();
    let rest = after(&l, "resets ")?;
    let (spec, zone) = match rest.split_once('(') {
        Some((spec, _)) => {
            let at = l
                .len()
                .checked_sub(rest.len())?
                .checked_add(spec.len())?
                .checked_add(1)?;
            let name = line.get(at..)?.split(')').next()?.trim();
            let zone = match name {
                "UTC" | "GMT" => TimeZone::UTC,
                _ => TimeZone::get(name).ok()?,
            };
            (spec, Some(zone))
        }
        None => (rest, None),
    };
    when(spec, zone.as_ref().unwrap_or_else(|| now.time_zone()), now)
}

fn codex_reset(line: &str, now: &ZonedDateTime) -> Option<i64> {
    let l = line.to_ascii_lowercase();
    if let Some(at) = after(&l, "try again at ") {
        return when(at, now.time_zone(), now);
    }
    let rest = after(&l, "try again in ")?;
    let words: Vec<&str> = rest
        .split(|c: char| c.is_whitespace() || c == ',' || c == '.')
        .filter(|w| !w.is_empty())
        .collect();
    let mut secs: i64 = 0;
    let mut any = false;
    for pair in words.windows(2) {
        let [n, unit] = pair else { continue };
        let Ok(n) = n.parse::<i64>() else { continue };
        let per = match unit.get(..3) {
            Some("day") => 86_400,
            Some("hou") => 3_600,
            Some("min") => 60,
            Some("sec") => 1,
            _ => continue,
        };
        secs = secs.saturating_add(n.saturating_mul(per));
        any = true;
    }
    any.then(|| now.timestamp().as_second().saturating_add(secs))
}

fn retry_after(line: &str) -> Option<i64> {
    let l = line.to_ascii_lowercase();
    let rest = after(&l, "retry-after").or_else(|| after(&l, "retry after"))?;
    let digits: String = rest
        .trim_start_matches([':', '=', ' ', '"'])
        .chars()
        .take_while(char::is_ascii_digit)
        .collect();
    digits.parse().ok()
}

const MONTHS: [&str; 12] = [
    "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec",
];

fn weekday(word: &str) -> Option<Weekday> {
    Some(match word.get(..3)? {
        "mon" => Weekday::Monday,
        "tue" => Weekday::Tuesday,
        "wed" => Weekday::Wednesday,
        "thu" => Weekday::Thursday,
        "fri" => Weekday::Friday,
        "sat" => Weekday::Saturday,
        "sun" => Weekday::Sunday,
        _ => return None,
    })
}

fn clock(word: &str, next: Option<&str>) -> Option<(i8, i8, bool)> {
    let (digits, suffix, took_next) = match word.find(['a', 'p']) {
        Some(i) => (word.get(..i)?, word.get(i..)?, false),
        None => match next.map(|n| n.trim_end_matches('.')) {
            Some(n @ ("am" | "pm" | "a.m" | "p.m")) => (word, n, true),
            _ => (word, "", false),
        },
    };
    if suffix.is_empty() && !digits.contains(':') {
        return None;
    }
    let (h, m) = digits.split_once(':').unwrap_or((digits, "0"));
    let (mut h, m) = (h.parse::<i8>().ok()?, m.parse::<i8>().ok()?);
    match suffix.trim_end_matches('.').replace('.', "").as_str() {
        "" if (0..24).contains(&h) => {}
        "am" if (1..=12).contains(&h) => h = h.rem_euclid(12),
        "pm" if (1..=12).contains(&h) => h = h.rem_euclid(12).checked_add(12)?,
        _ => return None,
    }
    (0..60).contains(&m).then_some((h, m, took_next))
}

fn when(spec: &str, tz: &TimeZone, now: &ZonedDateTime) -> Option<i64> {
    let words: Vec<&str> = spec
        .split(|c: char| c.is_whitespace() || c == ',')
        .filter(|w| !w.is_empty())
        .collect();
    let (mut day_of_week, mut month, mut day, mut year, mut time) = (None, None, None, None, None);
    let mut skip = false;
    for (i, w) in words.iter().enumerate() {
        if std::mem::take(&mut skip) {
            continue;
        }
        let w = w.trim_end_matches('.');
        if let Some((h, m, took)) = clock(w, words.get(i.saturating_add(1)).copied()) {
            time = Some((h, m));
            skip = took;
        } else if let Some(n) = MONTHS.iter().position(|m| w.get(..3) == Some(*m)) {
            month = i8::try_from(n.saturating_add(1)).ok();
        } else if let Some(d) = weekday(w) {
            day_of_week = Some(d);
        } else if let Ok(n) = w
            .trim_end_matches(|c: char| c.is_ascii_alphabetic())
            .parse::<i16>()
        {
            match n {
                1..=31 if month.is_some() && day.is_none() => day = i8::try_from(n).ok(),
                1970..=9999 => year = Some(n),
                _ => {}
            }
        }
    }
    let (h, m) = time?;
    let local = now.with_time_zone(tz.clone());
    let at = |d: Date| -> Option<i64> {
        Some(
            d.at(h, m, 0, 0)
                .to_zoned_datetime(tz.clone())
                .ok()?
                .timestamp()
                .as_second(),
        )
    };
    let after = now.timestamp().as_second();
    if let (Some(mo), Some(d)) = (month, day) {
        let y = year.unwrap_or_else(|| local.date().year());
        let t = at(Date::new(y, mo, d).ok()?)?;
        return if t > after || year.is_some() {
            Some(t)
        } else {
            at(Date::new(y.checked_add(1)?, mo, d).ok()?)
        };
    }
    let mut date = local.date();
    if let Some(wd) = day_of_week {
        for _ in 0..date.weekday().until(wd) {
            date = date.tomorrow().ok()?;
        }
    }
    let mut t = at(date)?;
    let step = if day_of_week.is_some() { 7 } else { 1 };
    while t <= after {
        for _ in 0..step {
            date = date.tomorrow().ok()?;
        }
        t = at(date)?;
    }
    Some(t)
}
