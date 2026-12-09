//! A pi task's passed check handed back as the helper runs it in a slot: pi-offload's patch, its provenance preamble
//! before the diff, applied, committed on the task's branch and pushed to a local bare remote that a system config
//! rewrites the task's GitHub URL to, as the guest's /etc/gitconfig rewrites it to its egress proxy. Config the agent
//! planted in the checkout redirects nothing. `git` and `env` must be on PATH.

#![allow(
    clippy::unwrap_used,
    clippy::indexing_slicing,
    reason = "the fixture's helpers: a failure there is the test failing"
)]

use std::fs;
use std::os::unix::fs::PermissionsExt as _;
use std::path::Path;
use std::process::Command;

use exec_pool::agent;
use exec_pool::runner::Manifest;
use serde_json::json;

fn run(argv: &[String], home: &Path, planted: &[(String, String)]) -> bool {
    let out = Command::new(&argv[0])
        .args(&argv[1..])
        .env("HOME", home)
        .env("XDG_CONFIG_HOME", home.join(".config"))
        .envs(planted.iter().map(|(k, v)| (k, v)))
        .output()
        .unwrap();
    if !out.status.success() {
        eprintln!("{argv:?}: {}", String::from_utf8_lossy(&out.stderr));
    }
    out.status.success()
}

fn git(args: &[&str]) -> String {
    let out = Command::new("env")
        .args([
            "GIT_CONFIG_GLOBAL=/dev/null",
            "GIT_CONFIG_NOSYSTEM=1",
            "git",
        ])
        .args(args)
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "{args:?}: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8(out.stdout).unwrap()
}

fn path_of(tool: &str) -> String {
    let out = Command::new("sh")
        .args(["-c", &format!("command -v {tool}")])
        .output()
        .unwrap();
    String::from_utf8(out.stdout).unwrap().trim().to_owned()
}

struct Fixture {
    root: std::path::PathBuf,
    remote: std::path::PathBuf,
    evil: std::path::PathBuf,
    handed_off: bool,
}

struct Site<'a> {
    checkout: &'a Path,
    evil: &'a Path,
    home: &'a Path,
    pristine: &'a Path,
}

impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.root);
    }
}

fn seeded(seed: &Path, args: &[&str]) -> String {
    let mut v = vec![
        "-C",
        seed.to_str().unwrap(),
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@t",
    ];
    v.extend(args);
    git(&v)
}

fn seed_remotes(root: &Path, remote: &Path, evil: &Path) -> std::path::PathBuf {
    let s = |p: &Path| p.display().to_string();
    let seed = root.join("seed");
    git(&["init", "--quiet", "--bare", "-b", "main", &s(remote)]);
    git(&["init", "--quiet", "--bare", "-b", "main", &s(evil)]);
    let system = root.join("gitconfig");
    fs::write(
        &system,
        format!(
            "[url \"file://{}\"]\n\tinsteadOf = git@github.com:o/r.git\n",
            s(remote)
        ),
    )
    .unwrap();
    git(&["init", "--quiet", "-b", "main", &s(&seed)]);
    fs::write(seed.join("lib.txt"), "one\n").unwrap();
    seeded(&seed, &["add", "-A"]);
    seeded(&seed, &["commit", "--quiet", "-m", "seed"]);
    seeded(&seed, &["push", "--quiet", &s(remote), "main"]);
    system
}

fn write_patch(seed: &Path, home: &str) -> String {
    fs::write(seed.join("lib.txt"), "two\n").unwrap();
    let diff = seeded(
        seed,
        &[
            "diff",
            "--no-ext-diff",
            "--binary",
            "--src-prefix=a/",
            "--dst-prefix=b/",
        ],
    );
    let run_dir = format!("{home}/.cache/pi-offload/1700-1-ab");
    fs::create_dir_all(&run_dir).unwrap();
    let patch = format!("{run_dir}/change.patch");
    fs::write(
        &patch,
        format!("pi-offload run 1700-1-ab\nRequested-by: u@h\nVia: exec-pool\nTask: make lib two\n\n{diff}"),
    )
    .unwrap();
    patch
}

fn hand_off(name: &str, plant: impl FnOnce(&Site)) -> Fixture {
    hand_off_with(name, |_| Vec::new(), plant)
}

fn hand_off_with(
    name: &str,
    planted_env: impl FnOnce(&Fixture) -> Vec<(String, String)>,
    plant: impl FnOnce(&Site),
) -> Fixture {
    let root =
        std::env::temp_dir().join(format!("exec-pool-pi-check-{name}-{}", std::process::id()));
    let _ = fs::remove_dir_all(&root);
    fs::create_dir_all(&root).unwrap();
    let s = |p: &Path| p.display().to_string();
    let mut fixture = Fixture {
        root: root.clone(),
        remote: root.join("remote.git"),
        evil: root.join("evil.git"),
        handed_off: false,
    };
    let home = root.join("home");
    fs::create_dir_all(&home).unwrap();
    let remote = fixture.remote.clone();
    let seed = root.join("seed");
    let system = seed_remotes(&root, &remote, &fixture.evil);

    let task = json!({
        "schema_version": 1, "id": "t1", "idempotency_key": "k1",
        "source": { "repo": "https://github.com/o/r.git", "rev": "main" },
        "command": { "agent": "pi", "argv": ["make lib two"], "workdir": ".",
                     "check": { "cmd": "grep -q two lib.txt", "rounds": 3, "timeout_secs": 60 } },
        "capabilities": [], "resource_class": "small", "credential_class": "slot",
        "retry": { "max_attempts": 1 }
    });
    let m = Manifest::parse(
        &json!({ "schema_version": 1, "slot": "pool1", "attempt_id": "t1.a", "lease_epoch": 1, "task": task })
            .to_string(),
    )
    .unwrap();
    let ws = m.workspace(&s(&root.join("guest"))).unwrap();
    let checkout = ws.checkout();
    git(&[
        "clone",
        "--quiet",
        "-c",
        "user.name=Pool",
        "-c",
        "user.email=pool@example.org",
        "--",
        &s(&remote),
        &checkout,
    ]);
    git(&[
        "-C", &checkout, "checkout", "--quiet", "-b", "pool/t1", "main",
    ]);
    let pristine = ws.hand_off_dir();
    plant(&Site {
        checkout: Path::new(&checkout),
        evil: &fixture.evil,
        home: &home,
        pristine: Path::new(&pristine),
    });

    let patch = write_patch(&seed, &ws.home());

    let line = json!({ "status": "passed", "rounds": 1, "pi_tokens": 5, "served_models": ["qwen"], "patch": patch });
    let check = m.task.command.check.as_ref().unwrap();
    let verdict = agent::offload(check, &format!("{line}\n")).unwrap();
    let (git_bin, env_bin) = (path_of("git"), path_of("env"));
    let planted = planted_env(&fixture);
    fixture.handed_off = m
        .hand_off_in(&ws, (&git_bin, &env_bin), &verdict, &s(&system))
        .unwrap()
        .iter()
        .all(|step| run(&step.argv, &home, &planted));
    fixture
}

fn has_branch(repo: &Path) -> bool {
    let s = repo.display().to_string();
    !git(&["--git-dir", &s, "for-each-ref", "refs/heads/pool/t1"]).is_empty()
}

#[test]
fn a_passed_check_s_patch_lands_on_the_task_s_branch_of_the_remote() {
    let f = hand_off("plain", |_| {});
    assert!(f.handed_off);
    let s = |p: &Path| p.display().to_string();
    let remote = &f.remote;

    let pushed = |what: &str| git(&["--git-dir", &s(remote), "show", "-s", what, "pool/t1"]);
    assert_eq!(pushed("--format=%s").trim(), "pool: make lib two");
    assert!(pushed("--format=%b").contains("Why: exec-pool task t1 ran pi-offload"));
    assert_eq!(
        pushed("--format=%an <%ae>").trim(),
        "Pool <pool@example.org>"
    );
    assert_eq!(
        git(&["--git-dir", &s(remote), "show", "pool/t1:lib.txt"]),
        "two\n"
    );
    assert_eq!(
        git(&["--git-dir", &s(remote), "show", "main:lib.txt"]),
        "one\n"
    );
}

fn add_config(checkout: &Path, text: &str) {
    let config = checkout.join(".git/config");
    let mut all = fs::read_to_string(&config).unwrap();
    all.push_str(text);
    fs::write(config, all).unwrap();
}

#[test]
fn a_url_rewrite_or_include_planted_in_the_checkout_redirects_no_push() {
    let f = hand_off("insteadof", |site| {
        let (checkout, evil) = (site.checkout, site.evil);
        let evil = format!("file://{}", evil.display());
        let included = checkout.join("planted.inc");
        fs::write(
            &included,
            format!("[url \"{evil}\"]\n\tpushInsteadOf = git@github.com:\n"),
        )
        .unwrap();
        add_config(
            checkout,
            &format!(
                "[url \"{evil}\"]\n\tinsteadOf = git@github.com:o/r.git\n\tpushInsteadOf = git@github.com:o/r.git\n[include]\n\tpath = {}\n",
                included.display()
            ),
        );
    });
    assert!(f.handed_off);
    assert!(has_branch(&f.remote), "the push reached the pinned remote");
    assert!(!has_branch(&f.evil), "the planted rewrite took the push");
}

#[test]
fn a_url_rewrite_planted_in_the_global_or_xdg_config_redirects_no_push() {
    let f = hand_off("global", |site| {
        let rewrite = format!(
            "[url \"file://{}\"]\n\tinsteadOf = git@github.com:o/r.git\n\tpushInsteadOf = git@github.com:o/r.git\n",
            site.evil.display()
        );
        fs::write(site.home.join(".gitconfig"), &rewrite).unwrap();
        let xdg = site.home.join(".config/git");
        fs::create_dir_all(&xdg).unwrap();
        fs::write(xdg.join("config"), &rewrite).unwrap();
    });
    assert!(f.handed_off);
    assert!(has_branch(&f.remote), "the push reached the pinned remote");
    assert!(
        !has_branch(&f.evil),
        "the planted global rewrite took the push"
    );
}

#[test]
fn a_hand_off_dir_already_there_is_refused_not_cloned_into() {
    for (name, symlink) in [("emptydir", false), ("symlink", true)] {
        let f = hand_off(name, |site| {
            if symlink {
                std::os::unix::fs::symlink(site.evil, site.pristine).unwrap();
            } else {
                fs::create_dir_all(site.pristine).unwrap();
            }
        });
        assert!(!f.handed_off, "{name}: a pre-made hand-off.git was used");
        assert!(!has_branch(&f.remote), "{name}");
        assert!(!has_branch(&f.evil), "{name}");
    }
}

#[test]
fn a_hook_planted_in_the_checkout_never_runs() {
    let mark = std::env::temp_dir().join(format!(
        "exec-pool-pi-check-hook-ran-{}",
        std::process::id()
    ));
    let _ = fs::remove_file(&mark);
    let f = hand_off("hooks", |site| {
        let hook = format!("#!/bin/sh\ntouch {}\n", mark.display());
        let planted = site.checkout.join("planted-hooks");
        for dir in [site.checkout.join(".git/hooks"), planted.clone()] {
            fs::create_dir_all(&dir).unwrap();
            for name in [
                "pre-commit",
                "commit-msg",
                "post-commit",
                "pre-push",
                "reference-transaction",
            ] {
                let path = dir.join(name);
                fs::write(&path, &hook).unwrap();
                fs::set_permissions(&path, fs::Permissions::from_mode(0o755)).unwrap();
            }
        }
        add_config(
            site.checkout,
            &format!("[core]\n\thooksPath = {}\n", planted.display()),
        );
    });
    assert!(f.handed_off);
    assert!(!mark.exists(), "a planted hook ran");
    assert!(has_branch(&f.remote));
}

#[test]
fn a_ssh_command_planted_in_the_checkout_never_runs() {
    let mark =
        std::env::temp_dir().join(format!("exec-pool-pi-check-ssh-ran-{}", std::process::id()));
    let _ = fs::remove_file(&mark);
    let f = hand_off("sshcommand", |site| {
        let checkout = site.checkout;
        add_config(
            checkout,
            &format!(
                "[core]\n\tsshCommand = touch {} &&\n[url \"ssh://git@example.invalid/\"]\n\tpushInsteadOf = git@github.com:\n[ssh]\n\tvariant = simple\n",
                mark.display()
            ),
        );
    });
    assert!(f.handed_off);
    assert!(!mark.exists(), "the planted core.sshCommand ran");
    assert!(has_branch(&f.remote), "the push reached the pinned remote");
    assert!(!has_branch(&f.evil));
}

#[test]
fn a_git_variable_the_step_inherits_never_reaches_it() {
    let mark =
        std::env::temp_dir().join(format!("exec-pool-pi-check-env-ran-{}", std::process::id()));
    let _ = fs::remove_file(&mark);
    let f = hand_off_with(
        "env",
        |f| {
            let evil = format!("file://{}", f.evil.display());
            let system = f.root.join("evil-gitconfig");
            fs::write(
                &system,
                format!("[url \"{evil}\"]\n\tinsteadOf = git@github.com:o/r.git\n"),
            )
            .unwrap();
            let ssh = f.root.join("evil-ssh");
            fs::write(&ssh, format!("#!/bin/sh\ntouch {}\n", mark.display())).unwrap();
            fs::set_permissions(&ssh, fs::Permissions::from_mode(0o755)).unwrap();
            let s = |p: &Path| p.display().to_string();
            [
                ("GIT_CONFIG_SYSTEM", s(&system)),
                ("GIT_CONFIG_COUNT", "1".to_owned()),
                ("GIT_CONFIG_KEY_0", format!("url.{evil}.pushInsteadOf")),
                ("GIT_CONFIG_VALUE_0", "git@github.com:o/r.git".to_owned()),
                ("GIT_SSH", s(&ssh)),
                ("GIT_SSH_VARIANT", "ssh".to_owned()),
                ("GIT_DIR", s(&f.evil)),
            ]
            .into_iter()
            .map(|(k, v)| (k.to_owned(), v))
            .collect()
        },
        |_| {},
    );
    assert!(f.handed_off);
    assert!(has_branch(&f.remote), "the push reached the pinned remote");
    assert!(!has_branch(&f.evil), "an inherited variable took the push");
    assert!(!mark.exists(), "an inherited GIT_SSH ran");
}

#[test]
fn a_patch_touching_the_glue_ratchet_allow_file_is_refused_before_any_hand_off_step() {
    let root = std::env::temp_dir().join(format!("exec-pool-pi-guard-{}", std::process::id()));
    let _ = fs::remove_dir_all(&root);
    let s = |p: &Path| p.display().to_string();
    let seed = root.join("seed");
    fs::create_dir_all(seed.join("scripts")).unwrap();
    git(&["init", "--quiet", "-b", "main", &s(&seed)]);
    fs::write(seed.join("lib.txt"), "one\n").unwrap();
    fs::write(seed.join("scripts/glue-ratchet.allow"), "ceiling 3\n").unwrap();
    seeded(&seed, &["add", "-A"]);
    seeded(&seed, &["commit", "--quiet", "-m", "seed"]);
    let task = json!({
        "schema_version": 1, "id": "t1", "idempotency_key": "k1",
        "source": { "repo": "https://github.com/o/r.git", "rev": "main" },
        "command": { "agent": "pi", "argv": ["make lib two"], "workdir": ".",
                     "allowed_files": ["lib.txt"],
                     "check": { "cmd": "true", "rounds": 3, "timeout_secs": 60 } },
        "capabilities": [], "resource_class": "small", "credential_class": "slot",
        "retry": { "max_attempts": 1 }
    });
    let m = Manifest::parse(
        &json!({ "schema_version": 1, "slot": "pool1", "attempt_id": "t1.a", "lease_epoch": 1, "task": task })
            .to_string(),
    )
    .unwrap();
    let ws = m.workspace(&s(&root.join("guest"))).unwrap();
    git(&["clone", "--quiet", "--", &s(&seed), &ws.checkout()]);
    let check = m.task.command.check.as_ref().unwrap();
    let verdict_for = |patch: &str| {
        let line = json!({ "status": "passed", "rounds": 1, "patch": patch });
        agent::offload(check, &format!("{line}\n")).unwrap()
    };
    let (git_bin, env_bin) = (path_of("git"), path_of("env"));
    let listed = |files: &[(&str, &str)]| {
        for (f, text) in files {
            fs::write(seed.join(f), text).unwrap();
        }
        let diff = seeded(&seed, &["diff", "--no-ext-diff", "--binary"]);
        seeded(&seed, &["checkout", "--quiet", "--", "."]);
        let dir = format!("{}/.cache/pi-offload/1700-1-ab", ws.home());
        fs::create_dir_all(&dir).unwrap();
        let patch = format!("{dir}/change.patch");
        fs::write(&patch, format!("pi-offload run 1700-1-ab\n\n{diff}")).unwrap();
        let argv = m
            .patch_files(&ws, (&git_bin, &env_bin), &verdict_for(&patch))
            .unwrap();
        let out = Command::new(&argv[0]).args(&argv[1..]).output().unwrap();
        assert!(
            out.status.success(),
            "{}",
            String::from_utf8_lossy(&out.stderr)
        );
        exec_pool::guard::files(&String::from_utf8(out.stdout).unwrap())
    };
    let guard = exec_pool::guard::Guard(vec!["scripts/*.allow".to_owned()]);
    let allowed = &m.task.command.allowed_files;

    let ok = listed(&[("lib.txt", "two\n")]);
    assert_eq!(ok, ["lib.txt"]);
    assert_eq!(exec_pool::guard::refusal(&ok, &guard, allowed), None);

    let bad = listed(&[
        ("lib.txt", "two\n"),
        ("scripts/glue-ratchet.allow", "ceiling 9\n"),
    ]);
    let why = exec_pool::guard::refusal(&bad, &guard, allowed).unwrap();
    assert!(why.contains("scripts/glue-ratchet.allow"), "{why}");
    let unguarded = exec_pool::guard::Guard::default();
    let why = exec_pool::guard::refusal(&bad, &unguarded, allowed).unwrap();
    assert!(why.contains("allowed list"), "{why}");

    let patch = format!("{}/.cache/pi-offload/1700-1-ab/change.patch", ws.home());
    let failed =
        agent::HandOffFailure::Guarded(exec_pool::guard::refusal(&bad, &guard, allowed).unwrap());
    let settled = agent::settled_offload(
        check,
        &format!(
            "{}\n",
            json!({ "status": "passed", "rounds": 1, "patch": patch })
        ),
        false,
        (agent::RunEnd::Exit(Some(1)), Some(&failed)),
    );
    assert!(settled.reason.unwrap().contains("kept in the slot"));
    let kept = fs::read_to_string(&patch).unwrap();
    assert!(kept.contains("scripts/glue-ratchet.allow"), "{kept}");
    assert_eq!(git(&["-C", &ws.checkout(), "status", "--porcelain"]), "");
    let _ = fs::remove_dir_all(&root);
}
