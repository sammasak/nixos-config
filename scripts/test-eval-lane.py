"""pkgs/heavy-lock/eval_lane.py on a lane of its own in a temp dir: N holders are admitted at once, the N+1th waits
until one leaves, a killed holder's place is freed, a host without the lane file has none, and a run is wrapped in a
scope with the lane's MemoryMax and no swap."""

import os
import pathlib
import signal
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "pkgs/heavy-lock"))
import eval_lane

failures = 0
HOLD = ("import pathlib, sys, time; sys.path.insert(0, sys.argv[1]); import eval_lane as e; "
        "lane = e.config(pathlib.Path(sys.argv[2])); w = []\n"
        "with e.place(lane, w, say=False) as i:\n"
        "    print(i, flush=True); time.sleep(float(sys.argv[3]))")


def check(ok: bool, what: str) -> None:
    global failures
    print(f"{'ok' if ok else 'FAIL'}: {what}", flush=True)
    failures += not ok


def holder(lib: str, d: pathlib.Path, seconds: float) -> subprocess.Popen[str]:
    return subprocess.Popen([sys.executable, "-c", HOLD, lib, str(d), str(seconds)], stdout=subprocess.PIPE, text=True)


def main() -> int:
    lib = str(pathlib.Path(eval_lane.__file__).parent)
    eval_lane.POLL = 0.1
    with tempfile.TemporaryDirectory() as tmp:
        d = pathlib.Path(tmp)
        check(eval_lane.config(d) is None, "without the lane file a host has no lane, and callers keep the heavy lock")
        (d / "eval-lane").write_text("2 5G\n")
        for i in range(2):
            (d / f"eval-lane-{i}.lock").touch()
        lane = eval_lane.config(d)
        check(lane == eval_lane.Lane(2, "5G", d), f"the lane file reads as 2 places of 5G ({lane})")
        assert lane is not None

        first, second = holder(lib, d, 30), holder(lib, d, 30)
        assert first.stdout and second.stdout
        freed = int(first.stdout.readline())
        places = sorted([freed, int(second.stdout.readline())])
        check(places == [0, 1], f"two holders are admitted at once, one place each ({places})")

        third = holder(lib, d, 0)
        time.sleep(1)
        check(third.poll() is None, "a third waits while both places are held")

        os.kill(first.pid, signal.SIGKILL)
        first.wait()
        try:
            third.wait(timeout=10)
        except subprocess.TimeoutExpired:
            third.kill()
        check(third.returncode == 0, "a SIGKILLed holder's place is freed, and the waiting third takes it")

        waits: list[float] = []
        start = time.monotonic()
        with eval_lane.place(lane, waits) as i:
            check(i == freed and time.monotonic() - start < 5 and len(waits) == 1,
                  f"the freed place is taken at once, its wait recorded ({i}, {waits})")
        second.kill()
        second.wait()

        os.environ["XDG_RUNTIME_DIR"] = str(d)
        check(eval_lane.scoped(["nix", "eval"], lane) == ["choom", "-n", "1000", "--", "nix", "eval"],
              "without a user systemd manager the evaluation runs uncapped, first in line for the OOM killer")
        (d / "systemd").mkdir()
        (d / "systemd" / "private").touch()
        argv = eval_lane.scoped(["nix", "eval"], lane)
        check(argv[:5] == ["env", f"XDG_RUNTIME_DIR={d}", "systemd-run", "--user", "--scope"]
              and {"--slice=eval-lane.slice", "MemoryMax=5G", "MemorySwapMax=0"} <= set(argv)
              and argv[-7:] == ["--", "choom", "-n", "1000", "--", "nix", "eval"],
              f"with one it runs in a scope of MemoryMax=5G, no swap, under eval-lane.slice, at oom_score_adj 1000 "
              f"({argv})")
        del os.environ["XDG_RUNTIME_DIR"]
        argv = eval_lane.scoped(["nix", "eval"], lane)
        check(f"XDG_RUNTIME_DIR=/run/user/{os.getuid()}" in argv,
              f"without XDG_RUNTIME_DIR (a slot's agent) the manager is found by uid ({argv[:2]})")
        msg = eval_lane.killed(-9, lane) or ""
        check("MemoryMax=5G" in msg and eval_lane.killed(1, lane) is None,
              f"a SIGKILLed evaluation is named as over the MemoryMax, a failed one is not ({msg})")

        (d / "eval-lane").write_text("two 5G\n")
        check(eval_lane.config(d) is None, "a malformed lane file is no lane")
    print(f"{failures} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
