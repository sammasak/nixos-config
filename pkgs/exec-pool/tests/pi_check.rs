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
use std::path::Path;
use std::process::Command;

use exec_pool::agent;
use exec_pool::runner::Manifest;
use serde_json::json;

fn run(argv: &[String], system: &Path) {
    let out = Command::new(&argv[0])
        .args(&argv[1..])
        .env("GIT_CONFIG_SYSTEM", system)
        .env_remove("GIT_CONFIG_NOSYSTEM")
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "{argv:?}: {}",
        String::from_utf8_lossy(&out.stderr)
    );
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
}

impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.root);
    }
}

fn hand_off(name: &str, plant: impl FnOnce(&Path, &Path)) -> Fixture {
    let root =
        std::env::temp_dir().join(format!("exec-pool-pi-check-{name}-{}", std::process::id()));
    let _ = fs::remove_dir_all(&root);
    fs::create_dir_all(&root).unwrap();
    let s = |p: &Path| p.display().to_string();
    let fixture = Fixture {
        root: root.clone(),
        remote: root.join("remote.git"),
        evil: root.join("evil.git"),
    };
    let remote = fixture.remote.clone();
    let seed = root.join("seed");
    git(&["init", "--quiet", "--bare", "-b", "main", &s(&remote)]);
    git(&["init", "--quiet", "--bare", "-b", "main", &s(&fixture.evil)]);
    let system = root.join("gitconfig");
    fs::write(
        &system,
        format!(
            "[url \"file://{}\"]\n\tinsteadOf = git@github.com:o/r.git\n",
            s(&remote)
        ),
    )
    .unwrap();
    git(&["init", "--quiet", "-b", "main", &s(&seed)]);
    fs::write(seed.join("lib.txt"), "one\n").unwrap();
    let seeded = |args: &[&str]| {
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
    };
    seeded(&["add", "-A"]);
    seeded(&["commit", "--quiet", "-m", "seed"]);
    seeded(&["push", "--quiet", &s(&remote), "main"]);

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
    plant(Path::new(&checkout), &fixture.evil);

    fs::write(seed.join("lib.txt"), "two\n").unwrap();
    let diff = seeded(&[
        "diff",
        "--no-ext-diff",
        "--binary",
        "--src-prefix=a/",
        "--dst-prefix=b/",
    ]);
    let run_dir = format!("{}/.cache/pi-offload/1700-1-ab", ws.home());
    fs::create_dir_all(&run_dir).unwrap();
    let patch = format!("{run_dir}/change.patch");
    fs::write(
        &patch,
        format!("pi-offload run 1700-1-ab\nRequested-by: u@h\nVia: exec-pool\nTask: make lib two\n\n{diff}"),
    )
    .unwrap();

    let line = json!({ "status": "passed", "rounds": 1, "pi_tokens": 5, "served_models": ["qwen"], "patch": patch });
    let check = m.task.command.check.as_ref().unwrap();
    let verdict = agent::offload(check, &format!("{line}\n")).unwrap();
    let (git_bin, env_bin) = (path_of("git"), path_of("env"));
    for step in m.hand_off(&ws, (&git_bin, &env_bin), &verdict).unwrap() {
        run(&step.argv, &system);
    }
    fixture
}

fn has_branch(repo: &Path) -> bool {
    let s = repo.display().to_string();
    !git(&["--git-dir", &s, "for-each-ref", "refs/heads/pool/t1"]).is_empty()
}

#[test]
fn a_passed_check_s_patch_lands_on_the_task_s_branch_of_the_remote() {
    let f = hand_off("plain", |_, _| {});
    let s = |p: &Path| p.display().to_string();
    let remote = &f.remote;

    let pushed = |what: &str| git(&["--git-dir", &s(&remote), "show", "-s", what, "pool/t1"]);
    assert_eq!(pushed("--format=%s").trim(), "pool: make lib two");
    assert!(pushed("--format=%b").contains("Why: exec-pool task t1 ran pi-offload"));
    assert_eq!(
        pushed("--format=%an <%ae>").trim(),
        "Pool <pool@example.org>"
    );
    assert_eq!(
        git(&["--git-dir", &s(&remote), "show", "pool/t1:lib.txt"]),
        "two\n"
    );
    assert_eq!(
        git(&["--git-dir", &s(&remote), "show", "main:lib.txt"]),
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
    let f = hand_off("insteadof", |checkout, evil| {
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
    assert!(has_branch(&f.remote), "the push reached the pinned remote");
    assert!(!has_branch(&f.evil), "the planted rewrite took the push");
}

#[test]
fn a_ssh_command_planted_in_the_checkout_never_runs() {
    let mark =
        std::env::temp_dir().join(format!("exec-pool-pi-check-ssh-ran-{}", std::process::id()));
    let _ = fs::remove_file(&mark);
    let f = hand_off("sshcommand", |checkout, _| {
        add_config(
            checkout,
            &format!(
                "[core]\n\tsshCommand = touch {} &&\n[url \"ssh://git@example.invalid/\"]\n\tpushInsteadOf = git@github.com:\n[ssh]\n\tvariant = simple\n",
                mark.display()
            ),
        );
    });
    assert!(!mark.exists(), "the planted core.sshCommand ran");
    assert!(has_branch(&f.remote), "the push reached the pinned remote");
    assert!(!has_branch(&f.evil));
}
