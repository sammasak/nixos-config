"""worker-assign writes a task.json into a slot only while no other task there is live.

test-worker-assign.py PROGRAM: each case plants a slot home and a config, pipes a task.json into PROGRAM SLOT, and
checks the exit code, the message and what is on disk. As an ordinary user the home is the test's own, so PROGRAM
skips the privilege drop; run as root it runs only the root cases, and under `unshare --map-root-user` (one mapped
uid) it skips the two that chown the home to uid 4242.
"""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PROGRAM = sys.argv[1]
failures = 0


def check(ok: bool, what: str) -> None:
    global failures
    print(f"{'PASS' if ok else 'FAIL'}: {what}")
    failures += not ok


def task(tid: str, **over: object) -> dict[str, object]:
    t: dict[str, object] = {"schema": 1, "id": tid, "repo": "sammasak/nixos-config", "issue": 1688,
                            "branch": f"pool/{tid}", "base": "0" * 40, "pr": None, "check": "nix build .#x",
                            "harness": "claude", "session": "0b6e0a52-1f0e-4a8e-9a43-3f2a0d0c5c11",
                            "host": "acer-swift", "slot": "dev1", "state": "working", "paused_reason": None}
    t.update(over)
    return t


class Slot:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.work = root / "state" / "dev1" / "home" / "work"
        self.work.mkdir(parents=True)
        self.config = root / "worker-assign.json"
        self.config.write_text(json.dumps({"stateDir": str(root / "state"), "slots": ["dev1", "dev2"],
                                           "lockDir": str(root / "locks")}))

    def plant(self, tid: str, body: str) -> None:
        (self.work / tid).mkdir()
        (self.work / tid / "task.json").write_text(body)

    def run(self, body: str, slot: str = "dev1", wait: float = 0) -> tuple[int, str]:
        p = subprocess.run([PROGRAM, slot, "--wait", str(wait), "--config", str(self.config)], input=body,
                           capture_output=True, text=True, timeout=60)
        return p.returncode, p.stdout + p.stderr

    def listed(self, slot: str = "dev1") -> tuple[int, list[object], str]:
        r, w = os.pipe()
        try:
            p = subprocess.run([PROGRAM, slot, "--list", "--config", str(self.config)], stdin=r, capture_output=True,
                               text=True, timeout=20)
        finally:
            os.close(r)
            os.close(w)
        try:
            rows = [json.loads(line) for line in p.stdout.splitlines()]
        except ValueError:
            rows = []
        return p.returncode, rows, p.stdout + p.stderr

    def tree(self) -> list[tuple[str, float]]:
        return sorted((str(p), p.lstat().st_mtime) for p in self.root.rglob("*"))

    def start(self, body: str, wait: float) -> subprocess.Popen[str]:
        p = subprocess.Popen([PROGRAM, "dev1", "--wait", str(wait), "--config", str(self.config)],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        assert p.stdin is not None
        p.stdin.write(body)
        p.stdin.close()
        return p


def case(name: str):
    def wrap(fn):
        with tempfile.TemporaryDirectory() as t:
            fn(name, Slot(Path(t)))
        return fn
    return wrap


def root_cases() -> None:
    def home_of(s: Slot, uid: int) -> bool:
        try:
            for d in (s.work.parent, s.work):
                os.chown(d, uid, uid)
        except OSError as e:
            print(f"SKIP: chown to uid {uid}: {e.strerror}: this user namespace maps only root (the VM check runs it)")
            return False
        return True

    @case("as root it writes as the slot home's owner, never as root")
    def _(name, s):
        if not home_of(s, 4242):
            return
        rc, out = s.run(json.dumps(task("t1")))
        st = [(p.stat().st_uid, p.stat().st_gid) for p in (s.work / "t1", s.work / "t1" / "task.json")]
        check(rc == 0 and st == [(4242, 4242), (4242, 4242)], f"{name} ({rc}, {out!r}, {st})")

    @case("as root a work/<id> symlink into a root-only dir writes nothing there")
    def _(name, s):
        if not home_of(s, 4242):
            return
        vault = s.root / "vault"
        vault.mkdir(mode=0o700)
        (s.work / "t1").symlink_to(vault)
        rc, out = s.run(json.dumps(task("t1")))
        check(rc == 1 and list(vault.iterdir()) == [], f"{name} ({rc}, {out!r})")

    @case("as root --list reads the slot as the home's owner")
    def _(name, s):
        if not home_of(s, 4242):
            return
        s.plant("t1", json.dumps(task("t1")))
        rc, rows, out = s.listed()
        check(rc == 0 and [r["id"] for r in rows] == ["t1"], f"{name} ({rc}, {out!r})")

    @case("as root --list of a slot home owned by root is refused")
    def _(name, s):
        rc, rows, out = s.listed()
        check(rc == 1 and "is root's" in out and rows == [], f"{name} ({rc}, {out!r})")

    @case("as root a slot home owned by root is refused")
    def _(name, s):
        rc, out = s.run(json.dumps(task("t1")))
        check(rc == 1 and "is root's" in out and list(s.work.iterdir()) == [], f"{name} ({rc}, {out!r})")


if os.geteuid() == 0:
    root_cases()
    sys.exit(1 if failures else 0)


@case("an empty slot takes the task: work/<id>/task.json written byte for byte, mode 0644")
def _(name, s):
    body = json.dumps(task("t1"))
    rc, out = s.run(body)
    f = s.work / "t1" / "task.json"
    check(rc == 0 and f.read_text() == body and f.stat().st_mode & 0o777 == 0o644
          and [p.name for p in (s.work / "t1").iterdir()] == ["task.json"], f"{name} ({rc}, {out!r})")


for label, body, slot in [
    ("not JSON", "{", "dev1"),
    ("a slot not declared here", json.dumps(task("t1", slot="dev9")), "dev9"),
    ("a slot field naming another slot", json.dumps(task("t1", slot="dev2")), "dev1"),
    ("a branch that is not pool/<id>", json.dumps(task("t1", branch="pool/t2")), "dev1"),
    ("an id outside [a-z0-9-]", json.dumps(task("../t1", branch="pool/../t1")), "dev1"),
    ("an extra field", json.dumps({**task("t1"), "note": "x"}), "dev1"),
    ("a missing field", json.dumps({k: v for k, v in task("t1").items() if k != "check"}), "dev1"),
    ("paused without a reason", json.dumps(task("t1", state="paused")), "dev1"),
    ("a reason without paused", json.dumps(task("t1", paused_reason="deploy")), "dev1"),
    ("an unknown paused_reason", json.dumps(task("t1", state="paused", paused_reason="nap")), "dev1"),
    ("an unknown state", json.dumps(task("t1", state="queued")), "dev1"),
    ("an issue that is a boolean", json.dumps(task("t1", issue=True)), "dev1"),
    ("schema 2", json.dumps(task("t1", schema=2)), "dev1"),
    ("schema true", json.dumps(task("t1", schema=True)), "dev1"),
    ("a repo that is not <owner>/<name>", json.dumps(task("t1", repo="nixos-config")), "dev1"),
    ("a base that is not a 40-hex sha", json.dumps(task("t1", base="main")), "dev1"),
    ("a pr of 0", json.dumps(task("t1", pr=0)), "dev1"),
    ("an empty check", json.dumps(task("t1", check="")), "dev1"),
    ("a host outside [a-z0-9-]", json.dumps(task("t1", host="Acer")), "dev1"),
    ("a claude task without a session", json.dumps(task("t1", session=None)), "dev1"),
    ("a claude session that is not a UUID", json.dumps(task("t1", session="s")), "dev1"),
    ("an empty pi session", json.dumps(task("t1", harness="pi", session="")), "dev1"),
    ("a done task without a pr", json.dumps(task("t1", state="done")), "dev1"),
    ("a task.json over 64 KiB", json.dumps(task("t1", check="x" * 70000)), "dev1"),
]:
    @case(f"{label} is refused and nothing is written")
    def _(name, s, body=body, slot=slot):
        rc, out = s.run(body, slot=slot)
        check(rc == 1 and list(s.work.iterdir()) == [] and "worker-assign:" in out, f"{name} ({rc}, {out!r})")


@case("a competing assignment waits, then exits 75 naming the live task, and writes nothing")
def _(name, s):
    s.plant("t1", json.dumps(task("t1")))
    t0 = time.monotonic()
    rc, out = s.run(json.dumps(task("t2")), wait=1.5)
    took = time.monotonic() - t0
    check(rc == 75 and "t1 (working)" in out and "waits up to 1.5s" in out and not (s.work / "t2").exists()
          and took >= 1.4, f"{name} ({rc}, {out!r}, {took:.1f}s)")


@case("a paused or moving task holds the slot too")
def _(name, s):
    s.plant("t1", json.dumps(task("t1", state="paused", paused_reason="usage_limit")))
    s.plant("t3", json.dumps(task("t3", state="moving")))
    rc, out = s.run(json.dumps(task("t2")))
    check(rc == 75 and "t1 (paused)" in out and "t3 (moving)" in out, f"{name} ({rc}, {out!r})")


@case("an unreadable task.json of another task holds the slot")
def _(name, s):
    s.plant("t1", "not json")
    rc, out = s.run(json.dumps(task("t2")))
    check(rc == 75 and "t1 (unreadable)" in out and not (s.work / "t2").exists(), f"{name} ({rc}, {out!r})")


@case("a done task and a dir with no task.json do not hold the slot")
def _(name, s):
    s.plant("t1", json.dumps(task("t1", state="done", pr=1700)))
    (s.work / "old").mkdir()
    rc, out = s.run(json.dumps(task("t2")))
    check(rc == 0 and (s.work / "t2" / "task.json").exists(), f"{name} ({rc}, {out!r})")


@case("the live task's own state change is an update, not a competitor")
def _(name, s):
    s.plant("t1", json.dumps(task("t1")))
    body = json.dumps(task("t1", state="paused", paused_reason="power_window"))
    rc, out = s.run(body)
    check(rc == 0 and (s.work / "t1" / "task.json").read_text() == body, f"{name} ({rc}, {out!r})")


@case("the live task's own update goes through even beside a guest-planted unreadable task.json")
def _(name, s):
    s.plant("t1", json.dumps(task("t1")))
    s.plant("junk", "nope")
    body = json.dumps(task("t1", state="done", pr=1700))
    rc, out = s.run(body)
    check(rc == 0 and (s.work / "t1" / "task.json").read_text() == body, f"{name} ({rc}, {out!r})")


@case("a done task coming back is a new assignment, and waits while another task is live")
def _(name, s):
    s.plant("t1", json.dumps(task("t1", state="done", pr=1700)))
    s.plant("t2", json.dumps(task("t2")))
    rc, out = s.run(json.dumps(task("t1")))
    check(rc == 75 and "t2 (working)" in out and "done" in (s.work / "t1" / "task.json").read_text(),
          f"{name} ({rc}, {out!r})")


@case("a write marking a task done goes through while another task is live: it adds no live task")
def _(name, s):
    s.plant("t1", json.dumps(task("t1", state="done", pr=5)))
    s.plant("t2", json.dumps(task("t2")))
    body = json.dumps(task("t1", state="done", pr=6))
    rc, out = s.run(body)
    check(rc == 0 and (s.work / "t1" / "task.json").read_text() == body, f"{name} ({rc}, {out!r})")


@case("a task whose own task.json is unreadable is not live, so it waits while another task is")
def _(name, s):
    (s.work / "t1").mkdir()
    os.mkfifo(s.work / "t1" / "task.json")
    s.plant("t2", json.dumps(task("t2")))
    rc, out = s.run(json.dumps(task("t1")))
    check(rc == 75 and "t2 (working)" in out, f"{name} ({rc}, {out!r})")


@case("another task's task.json nested past Python's recursion limit reads as unreadable")
def _(name, s):
    s.plant("t1", "[" * 60000)
    rc, out = s.run(json.dumps(task("t2")))
    check(rc == 75 and "t1 (unreadable)" in out, f"{name} ({rc}, {out!r})")


@case("a waiting assignment goes through once the live task's own update marks it done (no lock held while waiting)")
def _(name, s):
    s.plant("t1", json.dumps(task("t1")))
    waiter = s.start(json.dumps(task("t2")), wait=20)
    time.sleep(1.5)
    early = waiter.poll()
    rc1, out1 = s.run(json.dumps(task("t1", state="done", pr=1700)), wait=0)
    out2, _ = waiter.communicate(timeout=30)
    check(early is None and rc1 == 0 and waiter.returncode == 0 and (s.work / "t2" / "task.json").exists()
          and "t1 (working)" in out2, f"{name} ({early}, {rc1}, {out1!r}, {waiter.returncode}, {out2!r})")


@case("two tasks racing for an empty slot: exactly one is written")
def _(name, s):
    racers = [s.start(json.dumps(task(f"r{i}")), wait=0) for i in range(6)]
    codes = sorted(p.wait(timeout=30) for p in racers)
    written = sorted(p.name for p in s.work.iterdir())
    check(codes == [0, 75, 75, 75, 75, 75] and len(written) == 1, f"{name} ({codes}, {written})")


@case("a pi task with no session yet is taken")
def _(name, s):
    rc, out = s.run(json.dumps(task("t1", harness="pi", session=None)))
    check(rc == 0, f"{name} ({rc}, {out!r})")


@case("a --wait outside 0..86400 is a usage error")
def _(name, s):
    rc, out = s.run(json.dumps(task("t1")), wait=-1)
    check(rc == 2 and list(s.work.iterdir()) == [], f"{name} ({rc}, {out!r})")


for label, plant in [
    ("a FIFO", lambda d: os.mkfifo(d / "task.json")),
    ("a symlink to /dev/zero", lambda d: (d / "task.json").symlink_to("/dev/zero")),
    ("a task.json over 64 KiB", lambda d: (d / "task.json").write_text(json.dumps(task("t1", check="x" * 70000)))),
    ("a state outside the contract", lambda d: (d / "task.json").write_text(json.dumps(task("t1", state="idle")))),
]:
    @case(f"another task's task.json that is {label} holds the slot, read without blocking or following it")
    def _(name, s, plant=plant):
        (s.work / "t1").mkdir()
        plant(s.work / "t1")
        rc, out = s.run(json.dumps(task("t2")))
        check(rc == 75 and "t1 (unreadable)" in out and not (s.work / "t2").exists(), f"{name} ({rc}, {out!r})")


@case("another task dir that is a symlink holds the slot")
def _(name, s):
    real = s.root / "real"
    real.mkdir()
    (real / "task.json").write_text(json.dumps(task("t1", state="done", pr=1)))
    (s.work / "t1").symlink_to(real)
    rc, out = s.run(json.dumps(task("t2")))
    check(rc == 75 and "t1 (unreadable)" in out, f"{name} ({rc}, {out!r})")


@case("a work/<id> that is a symlink is refused, and nothing lands where it points")
def _(name, s):
    elsewhere = s.root / "elsewhere"
    elsewhere.mkdir()
    (s.work / "t1").symlink_to(elsewhere)
    rc, out = s.run(json.dumps(task("t1")))
    check(rc == 1 and list(elsewhere.iterdir()) == [] and "not written" in out, f"{name} ({rc}, {out!r})")


@case("a work that is a symlink is refused, and nothing lands where it points")
def _(name, s):
    elsewhere = s.root / "elsewhere"
    elsewhere.mkdir()
    s.work.rmdir()
    s.work.symlink_to(elsewhere)
    rc, out = s.run(json.dumps(task("t1")))
    check(rc == 1 and list(elsewhere.iterdir()) == [] and "not a directory of the slot's" in out,
          f"{name} ({rc}, {out!r})")


@case("an assignment waits on the slot's lock while another holds it, and goes through once it is released")
def _(name, s):
    (s.root / "locks").mkdir(mode=0o700)
    held = os.open(s.root / "locks" / "dev1.lock", os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(held, fcntl.LOCK_EX)
    p = s.start(json.dumps(task("t1")), wait=20)
    time.sleep(1.5)
    blocked = p.poll() is None and not (s.work / "t1").exists()
    fcntl.flock(held, fcntl.LOCK_UN)
    out, _ = p.communicate(timeout=30)
    check(blocked and p.returncode == 0 and (s.work / "t1" / "task.json").exists(), f"{name} ({blocked}, {out!r})")


@case("a lock held past --wait exits 75 naming the lock, and writes nothing")
def _(name, s):
    (s.root / "locks").mkdir(mode=0o700)
    held = os.open(s.root / "locks" / "dev1.lock", os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(held, fcntl.LOCK_EX)
    p = s.start(json.dumps(task("t1")), wait=1)
    try:
        out, _ = p.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        p.kill()
        out, _ = p.communicate()
    check(p.returncode == 75 and "dev1.lock" in out and not (s.work / "t1").exists(),
          f"{name} ({p.returncode}, {out!r})")


for label, broken in [
    ("missing", lambda s: s.config.unlink()),
    ("not JSON", lambda s: s.config.write_text("{")),
    ("without a lockDir", lambda s: s.config.write_text(json.dumps({"stateDir": str(s.root / "state"),
                                                                    "slots": ["dev1"]}))),
    ("naming a lock dir that cannot be made", lambda s: (
        (s.root / "file").write_text(""),
        s.config.write_text(json.dumps({"stateDir": str(s.root / "state"), "slots": ["dev1"],
                                        "lockDir": str(s.root / "file" / "locks")})))),
]:
    @case(f"a config {label} is a worker-assign error with exit 1, not a traceback")
    def _(name, s, broken=broken):
        broken(s)
        rc, out = s.run(json.dumps(task("t1")))
        check(rc == 1 and out.startswith("worker-assign: ") and "Traceback" not in out
              and list(s.work.iterdir()) == [], f"{name} ({rc}, {out!r})")


@case("--list prints each task in work/, sorted, with its fields when it is a valid task of the slot")
def _(name, s):
    s.plant("t2", json.dumps(task("t2", state="done", pr=1700)))
    s.plant("t1", json.dumps(task("t1", harness="pi", session=None, state="paused", paused_reason="usage_limit")))
    rc, rows, out = s.listed()
    want = [{"id": "t1", "state": "paused", "repo": "sammasak/nixos-config", "issue": 1688, "branch": "pool/t1",
             "harness": "pi", "session": None},
            {"id": "t2", "state": "done", "repo": "sammasak/nixos-config", "issue": 1688, "branch": "pool/t2",
             "harness": "claude", "session": "0b6e0a52-1f0e-4a8e-9a43-3f2a0d0c5c11"}]
    check(rc == 0 and rows == want, f"{name} ({rc}, {out!r})")


@case("--list shows an invalid, unparsable, oversize, FIFO or symlinked task.json and a symlinked task dir as unreadable")
def _(name, s):
    s.plant("a-json", "not json")
    s.plant("b-slot", json.dumps(task("b-slot", slot="dev2")))
    s.plant("c-state", json.dumps(task("c-state", state="idle")))
    s.plant("d-big", json.dumps(task("d-big", check="x" * 70000)))
    s.plant("e-id", json.dumps(task("other")))
    (s.work / "f-fifo").mkdir()
    os.mkfifo(s.work / "f-fifo" / "task.json")
    (s.work / "g-link").mkdir()
    (s.work / "g-link" / "task.json").symlink_to(s.root / "worker-assign.json")
    real = s.root / "real"
    real.mkdir()
    (real / "task.json").write_text(json.dumps(task("h-dir")))
    (s.work / "h-dir").symlink_to(real)
    rc, rows, out = s.listed()
    want = [{"id": n, "state": "unreadable"} for n in
            ["a-json", "b-slot", "c-state", "d-big", "e-id", "f-fifo", "g-link", "h-dir"]]
    check(rc == 0 and rows == want, f"{name} ({rc}, {out!r})")


@case("--list skips a task dir with no task.json, a plain file in work/, and a slot with no work/ yet")
def _(name, s):
    (s.work / "old").mkdir()
    (s.work / "note").write_text("x")
    rc, rows, out = s.listed()
    s.work.rename(s.work.parent / "elsewhere")
    rc2, rows2, out2 = s.listed()
    check(rc == 0 and rows == [] and rc2 == 0 and rows2 == [] and not s.work.exists(),
          f"{name} ({rc}, {out!r}, {rc2}, {out2!r})")


@case("--list writes nothing, reads no stdin and answers while another process holds the slot's lock")
def _(name, s):
    s.plant("t1", json.dumps(task("t1")))
    (s.root / "locks").mkdir(mode=0o700)
    held = os.open(s.root / "locks" / "dev1.lock", os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(held, fcntl.LOCK_EX)
    before = s.tree()
    t0 = time.monotonic()
    rc, rows, out = s.listed()
    took = time.monotonic() - t0
    os.close(held)
    check(rc == 0 and [r["id"] for r in rows] == ["t1"] and s.tree() == before and took < 5,
          f"{name} ({rc}, {out!r}, {took:.1f}s)")


@case("--list of a slot not declared here is a worker-assign error with exit 1")
def _(name, s):
    rc, rows, out = s.listed(slot="dev9")
    check(rc == 1 and out.startswith("worker-assign: ") and rows == [], f"{name} ({rc}, {out!r})")


print("SKIP: the root cases (uid drop, root-only symlink, root's home) need root: run this test under "
      "`unshare --map-root-user` or as root")
sys.exit(1 if failures else 0)
