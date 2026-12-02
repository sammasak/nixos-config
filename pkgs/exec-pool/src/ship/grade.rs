//! The independent reviewer: what a review-only pool task is told, and the verdict the shipper reads from its reply.
//!
//! The criteria and their anchors are docs/review-rubric.md, which the reviewer reads in its checkout.

use std::fmt::Write as _;

/// The most bytes the prompt lets a reply take, below the [`crate::task_result::OUTPUT_BYTES`] the queue keeps;
/// [`parse`] does not check it, a cut reply fails on its missing [`END_MARKER`].
pub const REPLY_BYTES: usize = 12 * 1024;
/// A reply's last line: without it the reply was cut.
pub const END_MARKER: &str = "-- pool reviewer";
/// The lowest grade that passes.
pub const PASS_GRADE: u8 = 9;
/// The lowest score of each criterion that passes.
pub const PASS_CRITERION: u8 = 8;
/// The five criteria, in the order the reply lists them.
pub const CRITERIA: [&str; 5] = [
    "correctness",
    "readability",
    "simplicity",
    "reusability",
    "maintainability",
];

const GRADE: &str = "Grade:";
const SHA_HEX: usize = 40;

/// One review round of one pull request.
#[derive(Debug, Clone, Copy)]
pub struct ReviewRequest<'a> {
    /// `owner/name`.
    pub repo: &'a str,
    /// The pull request's number.
    pub pr: u32,
    /// The full sha the reviewer's checkout is at and its grade must name.
    pub head: &'a str,
    /// The branch the pull request merges into.
    pub base: &'a str,
    /// The diff touches documentation only: an accuracy review.
    pub docs_only: bool,
    /// 1 for the first review of the pull request.
    pub round: u32,
    /// The previous round's findings, quoted from round 2 on; with none the prompt asks for no such check.
    pub previous_findings: Option<&'a str>,
}

/// Each criterion's score, 0 to 10.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Criteria {
    pub correctness: u8,
    pub readability: u8,
    pub simplicity: u8,
    pub reusability: u8,
    pub maintainability: u8,
}

impl Criteria {
    const fn scores(self) -> [u8; 5] {
        [
            self.correctness,
            self.readability,
            self.simplicity,
            self.reusability,
            self.maintainability,
        ]
    }
}

/// What the shipper does with a review.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Verdict {
    /// At least [`PASS_GRADE`], every criterion at least [`PASS_CRITERION`], on the head asked for.
    Pass { grade: u8, criteria: Criteria },
    /// A well-formed review below the bar: `blocking` holds the lines under `BLOCKING:`, trimmed, and `text` the reply
    /// from its Grade line to [`END_MARKER`], unchanged, for posting and sending back.
    Fail {
        grade: u8,
        criteria: Criteria,
        blocking: String,
        text: String,
    },
    /// No review the shipper can act on, and why.
    Invalid(String),
}

/// The reviewer's prompt for `r`.
#[must_use]
pub fn review_prompt(r: &ReviewRequest) -> String {
    let ReviewRequest {
        repo,
        pr,
        head,
        base,
        round,
        ..
    } = *r;
    let names = CRITERIA.join(", ");
    let mut p = format!(
        "You review pull request #{pr} of {repo} at head {head}, round {round}. You did not write this diff.\n\
         Your checkout is the pull request head. Run `git fetch origin {base}` and review \
         `git diff origin/{base}...HEAD`: the diff only, not the whole units it touches; read around a hunk only to \
         judge it.\n\
         Read docs/review-rubric.md first: it defines the five criteria ({names}) and the anchors that cap them.\n"
    );
    p.push_str(if r.docs_only {
        "The diff changes documentation only: review its accuracy. Check each fact it states (paths, names, \
         commands, numbers) against the tree at HEAD, check that it agrees with itself and with the documents it \
         touches, and report every em dash. Grade it on the same five criteria.\n"
    } else {
        "Grade the diff on the five criteria; run what you need to judge it, and say what you ran.\n"
    });
    p.push_str(
        "Push nothing, post nothing, open no pull request, commit nothing.\n\
         Give every finding in this round: a later round must not raise one this round could have. Mark each \
         BLOCKING or NON-BLOCKING, with its file:line and the rubric anchor it applies.\n",
    );
    if let Some(previous) = r.previous_findings.filter(|_| round >= 2) {
        p.push_str(
            "Check the previous round's findings first, quoted below, and say for each whether this head fixes or \
             answers it:\n",
        );
        for line in previous.lines() {
            let _ = writeln!(p, "> {line}");
        }
    }
    let _ = write!(
        p,
        "Reply in exactly this format, at most {} KiB, each N an integer from 0 to 10, `- none` under an empty \
         list, nothing after the last line:\n\n\
         Grade: N/10 (head {head})\n",
        REPLY_BYTES / 1024
    );
    for name in CRITERIA {
        let _ = writeln!(p, "{name}: N");
    }
    let _ = write!(p, "BLOCKING:\n- ...\nNON-BLOCKING:\n- ...\n{END_MARKER}\n");
    p
}

/// The verdict of reviewer `output` for `head`; any text before its first Grade line is dropped.
#[must_use]
pub fn parse(output: &str, head: &str) -> Verdict {
    verdict(output, head).unwrap_or_else(Verdict::Invalid)
}

#[derive(Clone, Copy)]
enum Section {
    Scores,
    Blocking,
    NonBlocking,
}

fn verdict(output: &str, head: &str) -> Result<Verdict, String> {
    let mut lines = output.split_inclusive('\n').skip_while(|l| !is_grade(l));
    let first = lines.next().ok_or("no Grade line")?;
    let grade = grade_line(first, head)?;
    let mut text = first.to_owned();
    let mut scores = [None; 5];
    let mut blocking = String::new();
    let mut section = Section::Scores;
    let mut ended = false;
    for line in lines {
        if is_grade(line) {
            return Err("two Grade lines".to_owned());
        }
        if ended {
            continue;
        }
        let bare = line.trim();
        if bare == END_MARKER {
            text.push_str(line.trim_end_matches(['\r', '\n']));
            ended = true;
            continue;
        }
        text.push_str(line);
        match (bare, section) {
            ("BLOCKING:", Section::Scores) => section = Section::Blocking,
            ("NON-BLOCKING:", Section::Blocking) => section = Section::NonBlocking,
            (_, Section::Scores) => criterion(bare, &mut scores)?,
            (_, Section::Blocking) => blocking.push_str(line),
            (_, Section::NonBlocking) => {}
        }
    }
    if !ended {
        return Err(format!("no `{END_MARKER}` line: the reply was cut"));
    }
    if !matches!(section, Section::NonBlocking) {
        return Err("no `BLOCKING:` line followed by a `NON-BLOCKING:` line".to_owned());
    }
    let criteria = criteria(scores)?;
    Ok(
        if grade >= PASS_GRADE && criteria.scores().iter().all(|&n| n >= PASS_CRITERION) {
            Verdict::Pass { grade, criteria }
        } else {
            Verdict::Fail {
                grade,
                criteria,
                blocking: blocking.trim().to_owned(),
                text,
            }
        },
    )
}

fn is_grade(line: &str) -> bool {
    line.trim_start().starts_with(GRADE)
}

fn grade_line(line: &str, head: &str) -> Result<u8, String> {
    let shape = || "the Grade line is not `Grade: N/10 (head <40 hex>)`".to_owned();
    let rest = line.trim().strip_prefix(GRADE).ok_or_else(shape)?;
    let (n, sha) = rest
        .trim_start()
        .split_once("/10 (head ")
        .ok_or_else(shape)?;
    let sha = sha.strip_suffix(')').ok_or_else(shape)?;
    let grade = score(n).map_err(|e| format!("grade: {e}"))?;
    if sha.len() != SHA_HEX || !sha.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(format!(
            "the Grade line's head {sha:?} is not {SHA_HEX} hex digits"
        ));
    }
    if !sha.eq_ignore_ascii_case(head) {
        return Err(format!("the Grade line's head {sha} is not {head}"));
    }
    Ok(grade)
}

fn criterion(line: &str, scores: &mut [Option<u8>; 5]) -> Result<(), String> {
    let Some((name, value)) = line.split_once(':') else {
        return Ok(());
    };
    let name = name.trim();
    let Some(slot) = CRITERIA
        .iter()
        .position(|c| c.eq_ignore_ascii_case(name))
        .and_then(|i| scores.get_mut(i))
    else {
        return Ok(());
    };
    if slot.is_some() {
        return Err(format!("{name} twice"));
    }
    *slot = Some(score(value.trim()).map_err(|e| format!("{name}: {e}"))?);
    Ok(())
}

fn score(n: &str) -> Result<u8, String> {
    n.parse::<u8>()
        .ok()
        .filter(|&v| v <= 10 && n.bytes().all(|b| b.is_ascii_digit()))
        .ok_or_else(|| format!("{n:?} is not an integer from 0 to 10"))
}

fn criteria(scores: [Option<u8>; 5]) -> Result<Criteria, String> {
    let [
        Some(correctness),
        Some(readability),
        Some(simplicity),
        Some(reusability),
        Some(maintainability),
    ] = scores
    else {
        let missing = CRITERIA
            .iter()
            .zip(scores)
            .find_map(|(name, s)| s.is_none().then_some(*name))
            .unwrap_or_default();
        return Err(format!("no {missing} line"));
    };
    Ok(Criteria {
        correctness,
        readability,
        simplicity,
        reusability,
        maintainability,
    })
}
