//! A pi task's passed check handed back as the helper runs it in a slot: pi-offload's patch, its provenance preamble
//! before the diff, applied, committed on the task's branch and pushed to a local bare remote. `git` and `env` must be
//! on PATH.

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

fn run(argv: &[String]) {
    let out = Command::new(&argv[0]).args(&argv[1..]).output().unwrap();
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

#[test]
fn a_passed_check_s_patch_lands_on_the_task_s_branch_of_the_remote() {
    let root = std::env::temp_dir().join(format!("exec-pool-pi-check-{}", std::process::id()));
    let _ = fs::remove_dir_all(&root);
    fs::create_dir_all(&root).unwrap();
    let s = |p: &Path| p.display().to_string();
    let remote = root.join("remote.git");
    let seed = root.join("seed");
    git(&["init", "--quiet", "--bare", "-b", "main", &s(&remote)]);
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
        "source": { "repo": s(&remote), "rev": "main" },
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
        run(&step.argv);
    }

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
    fs::remove_dir_all(&root).unwrap();
}
