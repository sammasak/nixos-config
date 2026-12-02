//! The pool-evidence block a session writes in its pull request body, and the message that sends a body lacking it
//! back to the session before any reviewer is spent.

use std::fmt;

const FENCE: &str = "```pool-evidence";
const SEND_BACK_MAX: usize = 1500;
const ITEM_MAX: usize = 200;
const HEADER: &str = "Pool: before review your PR body needs:\n";
const FOOTER: &str =
    "Run them in the foreground on your head, update the pool-evidence block, push, end your turn.";

/// What the shipper knows of the pull request whose body it checks.
#[derive(Debug, Clone, Copy)]
pub struct Ctx<'a> {
    pub head: &'a str,
    pub changed_paths: &'a [String],
    pub changed_lines: u32,
    pub max_lines: Option<u32>,
    pub hosts: &'a [&'a str],
    pub parity_required: bool,
    pub issue: Option<u32>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Check {
    pub command: String,
    pub rc: i32,
    pub seconds: u64,
}

/// A body that passed: the hosts its parity line moves and the checks it ran.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Evidence {
    pub movers: Vec<String>,
    pub checks: Vec<Check>,
}

/// One thing the body still needs; its [`fmt::Display`] is one line.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Missing {
    NoBlock,
    ManyBlocks(usize),
    Repeated(&'static str),
    Unparsed(String),
    Head {
        want: String,
        got: Option<String>,
    },
    NoCheck,
    CheckFailed {
        command: String,
        rc: i32,
    },
    ParityMissing,
    ParityNa,
    UnknownHost(String),
    Closes {
        want: Option<u32>,
        got: Option<String>,
    },
    TooLarge {
        lines: u32,
        max: u32,
    },
}

struct Closes(Option<u32>);

impl fmt::Display for Closes {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self.0 {
            Some(n) => write!(f, "`closes: #{n}`"),
            None => f.write_str("`closes: none`"),
        }
    }
}

impl fmt::Display for Missing {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::NoBlock => write!(f, "one closed {FENCE} block"),
            Self::ManyBlocks(n) => write!(f, "one {FENCE} block, not {n}"),
            Self::Repeated(key) => write!(f, "one `{key}:` line, no more"),
            Self::Unparsed(line) => write!(f, "a line that parses, not `{line}`"),
            Self::Head { want, got: None } => write!(f, "a `head: {want}` line"),
            Self::Head {
                want,
                got: Some(got),
            } => write!(f, "head {want}, the PR head, not {got}"),
            Self::NoCheck => f.write_str("a `check: <command> rc=<int> seconds=<int>` line"),
            Self::CheckFailed { command, rc } => {
                write!(f, "`{command}` passing (rc=0), not rc={rc}")
            }
            Self::ParityMissing => {
                f.write_str("a `parity: same | moved <host>...` line: this change is not docs-only")
            }
            Self::ParityNa => {
                f.write_str("parity same or moved, not n/a: this change is not docs-only")
            }
            Self::UnknownHost(host) => write!(f, "moved hosts the flake has, not `{host}`"),
            Self::Closes { want, got: None } => write!(f, "a {} line", Closes(*want)),
            Self::Closes {
                want,
                got: Some(got),
            } => write!(f, "{}, not `closes: {got}`", Closes(*want)),
            Self::TooLarge { lines, max } => write!(
                f,
                "{lines} changed lines is over {max}: split by directory into PRs of about 400 changed lines"
            ),
        }
    }
}

/// Whether there are changed paths and every one is documentation: under `docs/` or a `.md` file.
#[must_use]
pub fn docs_only(paths: &[String]) -> bool {
    !paths.is_empty()
        && paths.iter().all(|p| {
            p.starts_with("docs/")
                || std::path::Path::new(p)
                    .extension()
                    .is_some_and(|e| e.eq_ignore_ascii_case("md"))
        })
}

/// The evidence `body`'s one pool-evidence block gives for `ctx`, or everything it still needs.
///
/// Parity is required when `ctx.parity_required` and not every changed path is documentation ([`docs_only`]).
///
/// # Errors
/// Every [`Missing`] item: each unparsed or repeated line in the block's order, then the head, checks, parity and
/// closes items, the size limit last. A `pool-evidence` fence quoted inside another fence counts as a block too.
pub fn check(body: &str, ctx: &Ctx) -> Result<Evidence, Vec<Missing>> {
    let mut missing = Vec::new();
    let evidence = match blocks(body).as_slice() {
        [] => {
            missing.push(Missing::NoBlock);
            None
        }
        [block] => Some(read(block, ctx, &mut missing)),
        many => {
            missing.push(Missing::ManyBlocks(many.len()));
            None
        }
    };
    if let Some(max) = ctx.max_lines
        && ctx.changed_lines > max
    {
        missing.push(Missing::TooLarge {
            lines: ctx.changed_lines,
            max,
        });
    }
    match evidence {
        Some(evidence) if missing.is_empty() => Ok(evidence),
        _ => Err(missing),
    }
}

/// The message that sends `missing` back to its session: at most 1500 bytes, each item on its own line.
#[must_use]
pub fn send_back(missing: &[Missing]) -> String {
    let budget = SEND_BACK_MAX
        .saturating_sub(HEADER.len())
        .saturating_sub(FOOTER.len());
    let mut items = String::new();
    for (shown, item) in missing.iter().enumerate() {
        let unshown = missing.len().saturating_sub(shown);
        let line = format!("- {}\n", truncate(&item.to_string()));
        let reserve = if unshown > 1 { more(unshown).len() } else { 0 };
        if items
            .len()
            .saturating_add(line.len())
            .saturating_add(reserve)
            > budget
        {
            items.push_str(&more(unshown));
            break;
        }
        items.push_str(&line);
    }
    format!("{HEADER}{items}{FOOTER}")
}

fn more(n: usize) -> String {
    format!("- and {n} more\n")
}

fn truncate(text: &str) -> String {
    let text: String = text
        .chars()
        .map(|c| if c.is_control() { '\u{fffd}' } else { c })
        .collect();
    if text.len() <= ITEM_MAX {
        return text;
    }
    let mut out = String::new();
    for c in text.chars() {
        if out
            .len()
            .saturating_add(c.len_utf8())
            .saturating_add('…'.len_utf8())
            > ITEM_MAX
        {
            break;
        }
        out.push(c);
    }
    out.push('…');
    out
}

fn blocks(body: &str) -> Vec<Vec<&str>> {
    let mut found = Vec::new();
    let mut open: Option<Vec<&str>> = None;
    for line in body.lines().map(|l| l.trim_end_matches('\r').trim()) {
        match open.as_mut() {
            None if line == FENCE => open = Some(Vec::new()),
            None => {}
            Some(block) if line == "```" => {
                found.push(std::mem::take(block));
                open = None;
            }
            Some(block) => block.push(line),
        }
    }
    found
}

fn read(block: &[&str], ctx: &Ctx, missing: &mut Vec<Missing>) -> Evidence {
    let mut head = None;
    let mut parity = None;
    let mut closes = None;
    let mut checks = Vec::new();
    for &line in block.iter().filter(|l| !l.is_empty()) {
        let Some((key, value)) = line.split_once(':') else {
            missing.push(Missing::Unparsed(line.to_owned()));
            continue;
        };
        let value = value.trim();
        let slot = match key.trim() {
            "check" => {
                match parse_check(value) {
                    Some(c) => checks.push(c),
                    None => missing.push(Missing::Unparsed(line.to_owned())),
                }
                continue;
            }
            "head" => (&mut head, "head"),
            "parity" => (&mut parity, "parity"),
            "closes" => (&mut closes, "closes"),
            _ => {
                missing.push(Missing::Unparsed(line.to_owned()));
                continue;
            }
        };
        if slot.0.replace(value).is_some() {
            missing.push(Missing::Repeated(slot.1));
        }
    }
    if head != Some(ctx.head) {
        missing.push(Missing::Head {
            want: ctx.head.to_owned(),
            got: head.map(str::to_owned),
        });
    }
    if checks.is_empty() {
        missing.push(Missing::NoCheck);
    }
    missing.extend(
        checks
            .iter()
            .filter(|c| c.rc != 0)
            .map(|c| Missing::CheckFailed {
                command: c.command.clone(),
                rc: c.rc,
            }),
    );
    let movers = read_parity(parity, ctx, missing);
    read_closes(closes, ctx.issue, missing);
    Evidence { movers, checks }
}

fn parse_check(value: &str) -> Option<Check> {
    let (rest, seconds) = value.rsplit_once(char::is_whitespace)?;
    let (command, rc) = rest.trim_end().rsplit_once(char::is_whitespace)?;
    let command = command.trim_end();
    if command.is_empty() {
        return None;
    }
    Some(Check {
        command: command.to_owned(),
        rc: number(rc.strip_prefix("rc=")?)?,
        seconds: number(seconds.strip_prefix("seconds=")?)?,
    })
}

fn number<T: std::str::FromStr>(text: &str) -> Option<T> {
    let digits = text.strip_prefix('-').unwrap_or(text);
    if digits.is_empty() || !digits.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    text.parse().ok()
}

fn read_parity(parity: Option<&str>, ctx: &Ctx, missing: &mut Vec<Missing>) -> Vec<String> {
    let required = ctx.parity_required && !docs_only(ctx.changed_paths);
    let Some(parity) = parity else {
        if required {
            missing.push(Missing::ParityMissing);
        }
        return Vec::new();
    };
    let mut words = parity.split_whitespace();
    match words.next() {
        Some("same") if words.next().is_none() => Vec::new(),
        Some("n/a") if words.next().is_none() => {
            if required {
                missing.push(Missing::ParityNa);
            }
            Vec::new()
        }
        Some("moved") => {
            let movers: Vec<String> = words.map(str::to_owned).collect();
            if movers.is_empty() {
                missing.push(Missing::Unparsed(format!("parity: {parity}")));
            }
            missing.extend(
                movers
                    .iter()
                    .filter(|h| !ctx.hosts.contains(&h.as_str()))
                    .map(|h| Missing::UnknownHost(h.clone())),
            );
            movers
        }
        _ => {
            missing.push(Missing::Unparsed(format!("parity: {parity}")));
            Vec::new()
        }
    }
}

fn read_closes(closes: Option<&str>, want: Option<u32>, missing: &mut Vec<Missing>) {
    let got = closes.map(|value| match value {
        "none" => Some(None),
        _ => value
            .strip_prefix('#')
            .filter(|n| !n.starts_with('-'))
            .and_then(number::<u32>)
            .filter(|&n| n > 0)
            .map(Some),
    });
    if got != Some(Some(want)) {
        missing.push(Missing::Closes {
            want,
            got: closes.map(str::to_owned),
        });
    }
}
