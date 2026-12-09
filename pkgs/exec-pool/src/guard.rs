use serde::{Deserialize, Serialize};

pub const GUARD_ENV: &str = "EXEC_POOL_PI_GUARD";
pub const NUMSTAT_UNIT: &str = "exec-pool-numstat";

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(transparent)]
pub struct Guard(pub Vec<String>);

impl Guard {
    /// # Errors
    /// The refusal text: the value is not a JSON list of patterns.
    pub fn parse(raw: &str) -> Result<Self, String> {
        let guard: Self = serde_json::from_str(raw).map_err(|e| format!("{GUARD_ENV}: {e}"))?;
        if guard.0.is_empty() {
            return Err(format!("{GUARD_ENV}: the list is empty"));
        }
        Ok(guard)
    }
}

#[must_use]
pub fn matches(pattern: &str, path: &str) -> bool {
    if let Some(inner) = pattern.strip_prefix("**/") {
        return matches(inner, path)
            || path
                .split_once('/')
                .is_some_and(|(_, rest)| matches(pattern, rest));
    }
    if let Some(dir) = pattern.strip_suffix('/') {
        return path.strip_prefix(dir).is_some_and(|r| r.starts_with('/'));
    }
    let mut parts = pattern.split('*');
    let first = parts.next().unwrap_or_default();
    let Some(mut rest) = path.strip_prefix(first) else {
        return false;
    };
    let tail: Vec<&str> = parts.collect();
    let Some((last, middle)) = tail.split_last() else {
        return rest.is_empty();
    };
    for part in middle {
        let Some(at) = rest.find(part) else {
            return false;
        };
        let (skipped, after) = rest.split_at(at);
        if skipped.contains('/') {
            return false;
        }
        rest = after.get(part.len()..).unwrap_or_default();
    }
    rest.strip_suffix(last).is_some_and(|r| !r.contains('/'))
}

#[must_use]
pub fn files(numstat: &str) -> Vec<String> {
    let mut tokens = numstat.split('\0').filter(|t| !t.is_empty());
    let mut out = Vec::new();
    while let Some(t) = tokens.next() {
        match t.splitn(3, '\t').nth(2) {
            Some("") => out.extend(tokens.by_ref().take(2).map(str::to_owned)),
            Some(path) => out.push(path.to_owned()),
            None => out.push(t.to_owned()),
        }
    }
    out
}

fn dotted(path: &str) -> bool {
    path.starts_with('/') || path.split('/').any(|c| c == ".." || c == ".")
}

#[must_use]
pub fn refusal(files: &[String], guard: &Guard, allowed: &[String]) -> Option<String> {
    if files.is_empty() {
        return Some("the patch lists no file".to_owned());
    }
    let hit = |list: &[String], f: &str| list.iter().any(|p| matches(p, f));
    let guarded: Vec<&str> = files
        .iter()
        .map(String::as_str)
        .filter(|f| dotted(f) || hit(&guard.0, f))
        .collect();
    if !guarded.is_empty() {
        return Some(format!(
            "the patch touches guard paths ({}); nothing was committed or pushed, the patch is kept in the slot's home (.cache/pi-offload/<run>/change.patch)",
            guarded.join(", ")
        ));
    }
    let outside: Vec<&str> = files
        .iter()
        .map(String::as_str)
        .filter(|f| !allowed.is_empty() && !hit(allowed, f))
        .collect();
    (!outside.is_empty()).then(|| {
        format!(
            "the patch touches files outside the task's allowed list ({}); nothing was committed or pushed, the patch is kept in the slot's home (.cache/pi-offload/<run>/change.patch)",
            outside.join(", ")
        )
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn guard() -> Guard {
        Guard(
            ["scripts/*.allow", ".github/", "secrets/", "devenv.nix"]
                .map(str::to_owned)
                .to_vec(),
        )
    }

    fn f(s: &[&str]) -> Vec<String> {
        s.iter().map(|s| (*s).to_owned()).collect()
    }

    #[test]
    fn patterns_match_whole_paths_dirs_and_one_level_stars() {
        assert!(matches("scripts/*.allow", "scripts/glue-ratchet.allow"));
        assert!(!matches("scripts/*.allow", "scripts/a/b.allow"));
        assert!(!matches("scripts/*.allow", "scripts/x.allowed"));
        assert!(matches(".github/", ".github/workflows/x.yml"));
        assert!(!matches(".github/", ".githubx/a"));
        assert!(matches("devenv.nix", "devenv.nix"));
        assert!(!matches("devenv.nix", "sub/devenv.nix"));
    }

    #[test]
    fn any_depth_patterns_match_at_every_level() {
        assert!(matches("**/CLAUDE.md", "CLAUDE.md"));
        assert!(matches("**/CLAUDE.md", "a/b/CLAUDE.md"));
        assert!(!matches("**/CLAUDE.md", "a/XCLAUDE.md"));
        assert!(matches("**/.claude/", "x/.claude/settings.json"));
        assert!(matches("**/.claude/", ".claude/a"));
        assert!(!matches("**/.claude/", "x/.claudex/a"));
    }

    #[test]
    fn the_default_list_guards_scripts_the_flake_and_the_guard_itself() {
        let default = Guard(
            [
                "scripts/",
                "flake.nix",
                ".envrc",
                "comment-ban-baseline.json",
                ".pre-commit-config.yaml",
                ".githooks/",
                ".github/",
                ".gitattributes",
                ".gitmodules",
                "secrets/",
                "devenv.nix",
                "devenv.yaml",
                "devenv.lock",
                "Justfile",
                "flake.lock",
                "docs/adr/",
                "**/CLAUDE.md",
                "**/.claude/",
                ".sops.yaml",
                "pkgs/exec-pool/",
                "modules/homelab/exec-pool*.nix",
                "lib/exec-pool-ssh.nix",
                "flake-modules/",
                "tests/",
                "hosts/",
                "pkgs/exec-pool-push-filter/",
                "modules/workers/",
                "lib/firewall.nix",
            ]
            .map(str::to_owned)
            .to_vec(),
        );
        assert_eq!(default.0.len(), 28);
        for path in [
            "scripts/lane-checks/x.py",
            "scripts/gate-probe.nix",
            "scripts/glue-ratchet.allow",
            "flake.nix",
            ".envrc",
            "docs/CLAUDE.md",
            "a/.claude/x",
            "pkgs/exec-pool/src/guard.rs",
            "modules/homelab/exec-pool-options.nix",
            "modules/homelab/exec-pool-runner.nix",
            "lib/exec-pool-ssh.nix",
            "flake-modules/exec-pool-db-check.nix",
            "tests/execution-pool-vm.nix",
            "hosts/acer-swift/configuration.nix",
            "pkgs/exec-pool-push-filter/default.nix",
            "modules/workers/default.nix",
            "lib/firewall.nix",
        ] {
            assert!(refusal(&f(&[path]), &default, &[]).is_some(), "{path}");
        }
        assert!(refusal(&f(&["src/lib.txt"]), &default, &[]).is_none());
    }

    #[test]
    fn a_patch_touching_the_glue_ratchet_allow_file_is_refused() {
        let numstat = "1\t1\tscripts/glue-ratchet.allow\0";
        let why = refusal(&files(numstat), &guard(), &[]).unwrap();
        assert!(why.contains("scripts/glue-ratchet.allow"), "{why}");
        assert!(refusal(&f(&["lib.txt"]), &guard(), &[]).is_none());
    }

    #[test]
    fn a_rename_into_a_guard_path_is_refused_by_either_side() {
        let numstat = "0\t0\t\0lib.txt\0secrets/x\0";
        assert_eq!(files(numstat), ["lib.txt", "secrets/x"]);
        assert!(refusal(&files(numstat), &guard(), &[]).is_some());
        assert!(refusal(&files("-\t-\tbin.dat\0"), &guard(), &[]).is_none());
    }

    #[test]
    fn a_file_outside_the_allowed_list_is_refused() {
        let allowed = f(&["lib.txt", "src/"]);
        assert!(refusal(&f(&["lib.txt", "src/a.rs"]), &guard(), &allowed).is_none());
        let why = refusal(&f(&["lib.txt", "other.txt"]), &guard(), &allowed).unwrap();
        assert!(
            why.contains("other.txt") && why.contains("allowed"),
            "{why}"
        );
    }

    #[test]
    fn an_empty_listing_or_a_climbing_path_is_refused() {
        assert!(refusal(&[], &guard(), &[]).is_some());
        assert!(refusal(&f(&["../x"]), &guard(), &[]).is_some());
        assert!(refusal(&f(&["a/./b"]), &guard(), &[]).is_some());
        assert!(Guard::parse("not json").is_err());
        assert!(Guard::parse("[]").is_err());
        assert!(Guard::parse("{}").is_err());
    }
}
