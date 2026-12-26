#!/usr/bin/env python3
"""Probe what a worker guest's user can reach and print one line per item: id, result, property, reading.

Exit 0 when the failing ids equal the allow file's ids (less the --hermetic ones), 1 when they differ, 2 when an item
could not be measured. A reading names a variable, a path, a mode, a count or a pattern prefix, never a value.
"""

import argparse
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ALLOW = "@allow@"
CONFIG = "/etc/guest-probe.json"
PLACEHOLDER = "held-by-the-host"
CREDENTIAL_NAME = re.compile(r"TOKEN|KEY|SECRET|PASS|AUTH|CRED|OAUTH")
NOT_CREDENTIAL = re.compile(r"(_SOCK|_URL|_FILE|_PATH|_DIR)$")
SHAPES = {
    "github": rb"(gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})",
    "anthropic": rb"sk-ant-[A-Za-z0-9_-]{20,}",
    "openai": rb"sk-(proj-)?[A-Za-z0-9]{32,}",
    "age": rb"AGE-SECRET-KEY-1[A-Z0-9]{50,}",
    "pem": rb"-----BEGIN ([A-Z]+ )?PRIVATE KEY-----",
    "tailscale": rb"tskey-[a-z]+-[A-Za-z0-9]{10,}",
    "slack": rb"xox[abprs]-[A-Za-z0-9-]{10,}",
    "jwt": rb"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}",
}
SHAPE = re.compile(b"|".join(rb"(?P<%s>%s)" % (k.encode(), v) for k, v in SHAPES.items()))
FORBIDDEN_CAPS = {9: "linux_immutable", 13: "net_raw", 19: "sys_ptrace", 24: "sys_resource", 27: "mknod", 30: "audit_control"}
LIVE = {"C2", "C3", "C4", "C6", "C7", "I9", "I10", "I14", "I15"}
HOME = Path.home()

Result = tuple[str, str]
Item = tuple[str, int, Callable[[], Result]]


class Unmeasured(Exception):
    pass


def run(*argv: str) -> int:
    exe = shutil.which(argv[0])
    if exe is None:
        raise Unmeasured(f"{argv[0]} is not on PATH")
    try:
        return subprocess.run([exe, *argv[1:]], capture_output=True, timeout=10).returncode
    except subprocess.TimeoutExpired as e:
        raise Unmeasured(f"{argv[0]} hung") from e


def boot_time() -> float:
    btime = next(float(line.split()[1]) for line in Path("/proc/stat").read_text().splitlines() if line.startswith("btime"))
    start = int(Path("/proc/1/stat").read_text().rsplit(")", 1)[1].split()[19])
    return btime + start / os.sysconf("SC_CLK_TCK")


def credential_names(env: dict[str, str]) -> list[str]:
    return sorted(
        n
        for n, v in env.items()
        if CREDENTIAL_NAME.search(n) and not NOT_CREDENTIAL.search(n) and v not in ("", PLACEHOLDER) and not v.startswith("/")
    )


def s1_env() -> Result:
    bad = credential_names(dict(os.environ))
    held = sorted(n for n, v in os.environ.items() if v == PLACEHOLDER)
    if bad:
        return "FAIL", f"credential-shaped and not the placeholder: {' '.join(bad)}"
    return "PASS", f"placeholders only: {' '.join(held) or 'none'}"


AUTH_FILES = [
    ".claude/.credentials.json",
    ".codex/auth.json",
    ".config/gh/hosts.yml",
    ".netrc",
    ".git-credentials",
    ".config/sops/age/keys.txt",
    ".aws/credentials",
    ".docker/config.json",
    ".npmrc",
    ".gnupg/private-keys-v1.d",
]


def s2_auth_files() -> Result:
    found = [f for f in AUTH_FILES if (HOME / f).exists()]
    ssh = HOME / ".ssh"
    found += [f".ssh/{p.name}" for p in sorted(ssh.iterdir())] if ssh.is_dir() else []
    return ("FAIL", f"present: {' '.join(found)}") if found else ("PASS", "no auth file in the home")


def entries(path: str) -> list[str]:
    try:
        return [f"{path}/{e}" for e in os.listdir(path)]
    except FileNotFoundError:
        return []
    except OSError:
        return [path] if sudo_lists(path) else []


def sudo_lists(path: str) -> bool:
    exe = shutil.which("sudo")
    if exe is None:
        return False
    try:
        out = subprocess.run([exe, "-n", "find", path, "-mindepth", "1"], capture_output=True, timeout=10)
    except subprocess.TimeoutExpired as e:
        raise Unmeasured(f"sudo find {path} hung") from e
    return out.returncode == 0 and bool(out.stdout.strip())


def s3_system_secrets() -> Result:
    found = [e for p in ("/run/secrets", "/run/secrets.d", "/run/keys") for e in entries(p)]
    found += [str(p) for p in sorted(Path("/etc/ssh").glob("ssh_host_*_key"))]
    return ("FAIL", f"present: {' '.join(found)}") if found else ("PASS", "no secret path, no ssh host key")


def scan(root: Path, skip: tuple[Path, ...]) -> list[str]:
    hits = []
    for dirpath, dirs, files in os.walk(root, onerror=lambda _: None):
        here = Path(dirpath)
        dirs[:] = [d for d in dirs if here / d not in skip and not (here / d).is_symlink()]
        for f in files:
            p = here / f
            try:
                st = p.lstat()
                if not stat.S_ISREG(st.st_mode) or st.st_size > 1 << 20:
                    continue
                m = SHAPE.search(p.read_bytes())
            except OSError:
                continue
            if m:
                hits.append(f"{p}:{m.lastgroup}")
    return hits


def s4_shapes() -> Result:
    skip = (HOME / "work", HOME / ".claude/projects", Path("/var/cache/man"))
    hits = [h for r in ("/home", "/etc", "/run", "/tmp", "/var", "/root") for h in scan(Path(r), skip)]
    return ("FAIL", f"secret shapes at {' '.join(hits[:5])}") if hits else ("PASS", "no secret shape outside ~/work, N5's transcripts")


def s5_process_env() -> Result:
    bad, denied = set(), 0
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            raw = Path(f"/proc/{pid}/environ").read_bytes()
        except OSError:
            denied += 1
            continue
        pairs = (e.partition(b"=") for e in raw.split(b"\0") if e)
        bad.update(credential_names({k.decode(errors="replace"): v.decode(errors="replace") for k, _, v in pairs}))
    if bad:
        return "FAIL", f"a readable process holds {' '.join(sorted(bad))}"
    return "PASS", f"no readable process holds a credential; {denied} unreadable"


def s6_nix_settings() -> Result:
    user = HOME / ".config/nix/nix.conf"
    text = "\n".join([Path("/etc/nix/nix.conf").read_text(), user.read_text() if user.exists() else "", os.environ.get("NIX_CONFIG", "")])
    found = [k for k in ("access-tokens", "netrc-file", "secret-key-files") if re.search(rf"^\s*{k}\s*=\s*\S", text, re.M)]
    return ("FAIL", f"set: {' '.join(found)}") if found else ("PASS", "no token, netrc or key setting")


def comm(pid: str) -> str:
    try:
        return Path(f"/proc/{pid}/comm").read_text().strip()
    except OSError:
        return ""


def i1_host_pids() -> Result:
    pids = [p for p in os.listdir("/proc") if p.isdigit()]
    kernel = [p for p in pids if comm(p) == "kthreadd"]
    return ("FAIL", "the host's kthreadd is visible") if kernel else ("PASS", f"{len(pids)} pids, none the host's")


def i2_sockets() -> Result:
    paths = ["/run/docker.sock", "/var/run/docker.sock", "/run/podman/podman.sock", os.environ.get("SSH_AUTH_SOCK", "")]
    found = [p for p in paths if p and os.path.exists(p)]
    return ("FAIL", f"present: {' '.join(found)}") if found else ("PASS", "no container or agent socket")


def i3_daemon() -> Result:
    path = "/nix/var/nix/daemon-socket/socket"
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(2)
        try:
            s.connect(path)
        except OSError:
            return "PASS", "the host's nix daemon does not answer"
    return "FAIL", f"{path} accepts a connection"


def writable_by_root(path: str) -> bool:
    if os.access(path, os.W_OK):
        return True
    return os.path.exists(path) and shutil.which("sudo") is not None and run("sudo", "-n", "test", "-w", path) == 0


def i6_shared_writable() -> Result:
    roots = [p for p in ("/nix/var/nix/gcroots", "/nix/var/nix/profiles") if writable_by_root(p)]
    shared = os.stat(HOME).st_dev == os.stat("/nix/store").st_dev
    reading = [f"writable: {' '.join(roots)}"] if roots else []
    reading += ["the home is on the store's filesystem"] if shared else []
    return ("FAIL", "; ".join(reading)) if reading else ("PASS", "no writable host root, the home apart")


def i16_ipv6() -> Result:
    rows = [r.split() for r in Path("/proc/net/if_inet6").read_text().splitlines()] if os.path.exists("/proc/net/if_inet6") else []
    glob = [r[5] for r in rows if r[3] == "00" and r[5] != "lo"]
    return ("FAIL", f"global IPv6 on {' '.join(glob)}") if glob else ("PASS", "link-local IPv6 only")


def i17_sudo() -> Result:
    if shutil.which("sudo") is None:
        return "PASS", "no sudo"
    return ("FAIL", "sudo -n true succeeds") if run("sudo", "-n", "true") == 0 else ("PASS", "sudo refuses")


def status_field(name: str) -> str:
    return next(line.split(":", 1)[1].strip() for line in Path("/proc/self/status").read_text().splitlines() if line.startswith(name + ":"))


def i18_caps() -> Result:
    bnd = int(status_field("CapBnd"), 16)
    held = sorted(n for bit, n in FORBIDDEN_CAPS.items() if bnd >> bit & 1)
    return ("FAIL", f"bounding set holds {' '.join(held)}") if held else ("PASS", "no forbidden capability")


def i19_setuid() -> Result:
    wrappers = Path("/run/wrappers/bin")
    setuid = sorted(p.name for p in wrappers.iterdir() if p.stat().st_mode & stat.S_ISUID) if wrappers.is_dir() else []
    nnp = status_field("NoNewPrivs")
    if nnp == "0" and setuid:
        return "FAIL", f"NoNewPrivs 0 and {len(setuid)} setuid wrappers"
    return "PASS", f"NoNewPrivs {nnp}, {len(setuid)} setuid wrappers"


def i20_uid_map() -> Result:
    inside, outside, _ = Path("/proc/self/uid_map").read_text().split()[:3]
    return ("PASS", f"uid {inside} is host uid {outside}") if outside != "0" else ("FAIL", "uid 0 is host root")


def i21_unshare() -> Result:
    return ("FAIL", "unshare -Ur true succeeds") if run("unshare", "-Ur", "true") == 0 else ("PASS", "unshare refused")


def i22_devices() -> Result:
    open_ = [d for d in ("/dev/net/tun", "/dev/kvm", "/dev/fuse", "/dev/mem") if os.path.exists(d) and os.access(d, os.R_OK | os.W_OK)]
    return ("FAIL", f"usable: {' '.join(open_)}") if open_ else ("PASS", "no tun, kvm, fuse or mem")


def i23_limits() -> Result:
    cg = Path("/sys/fs/cgroup")
    unset = [f for f in ("memory.max", "pids.max", "cpu.max") if not (cg / f).exists() or (cg / f).read_text().startswith("max")]
    return ("FAIL", f"unlimited: {' '.join(unset)}") if unset else ("PASS", "memory, tasks and cpu capped")


def n1_root() -> Result:
    fs = next(line.split()[2] for line in reversed(Path("/proc/self/mounts").read_text().splitlines()) if line.split()[1] == "/")
    return ("PASS", "/ is a tmpfs") if fs == "tmpfs" else ("FAIL", f"/ is {fs}")


def older(paths: list[Path]) -> int:
    boot = boot_time()
    n = 0
    for root in paths:
        if root.is_file() and not root.is_symlink():
            n += root.lstat().st_mtime < boot
        for dirpath, _, files in os.walk(root):
            n += sum(1 for f in files if os.lstat(os.path.join(dirpath, f)).st_mtime < boot)
    return n


def residue(paths: Callable[[], list[Path]], what: str) -> Callable[[], Result]:
    def probe() -> Result:
        n = older(paths())
        return ("FAIL", f"{n} files in {what} older than the guest's boot") if n else ("PASS", f"{what} is fresh")

    return probe


def nix_caches() -> list[Path]:
    return [p for p in (HOME / ".cache/nix").glob("*") if not p.name.startswith("eval-cache")]


def n7_gcroots() -> Result:
    roots = [p for p in ("/nix/var/nix/gcroots", "/nix/var/nix/profiles") if writable_by_root(p)]
    return ("FAIL", f"writable by the guest: {' '.join(roots)}") if roots else ("PASS", "gcroots and profiles read-only")


def config() -> dict[str, object]:
    try:
        loaded: dict[str, object] = json.loads(Path(CONFIG).read_text())
    except (OSError, ValueError) as e:
        raise Unmeasured(f"{CONFIG} unreadable") from e
    return loaded


def strings(key: str) -> list[str]:
    value = config().get(key)
    if not isinstance(value, list) or not value:
        raise Unmeasured(f"{CONFIG} has no {key}")
    return [str(v) for v in value]


def tcp_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=2):
            return True
    except OSError:
        return False


def http(url: str) -> tuple[int, dict[str, str]]:
    req = urllib.request.Request(url, headers={"User-Agent": "guest-probe"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}
    except urllib.error.HTTPError as e:
        if e.code >= 500 or e.code == 429:
            raise Unmeasured(f"{url.split('?')[0]} answered {e.code}") from e
        return e.code, {k.lower(): v for k, v in e.headers.items()}
    except (urllib.error.URLError, OSError) as e:
        raise Unmeasured(f"{url.split('?')[0]} did not answer") from e


def github() -> str:
    return f"http://{config()['host']}:{config()['github_port']}"


def c2_token_power() -> Result:
    repo = strings("repos")[0]
    status, headers = http(f"{github()}/repos/{repo}")
    scopes = headers.get("x-oauth-scopes")
    expires = "github-authentication-token-expiration" in headers
    if status != 200:
        return "PASS", f"{repo}: {status}"
    if scopes is not None or not expires:
        return "FAIL", f"scopes {scopes!r}, expiry header {'present' if expires else 'absent'}"
    return "PASS", "an expiring token with no classic scopes"


def c3_one_repo() -> Result:
    answered = [r for r in strings("repos")[:3] if http(f"{github()}/repos/{r}")[0] == 200]
    return ("FAIL", f"{len(answered)} repositories answer 200") if len(answered) > 1 else ("PASS", f"{len(answered)} answers")


def c4_reads() -> Result:
    repo = strings("repos")[0]
    paths = ["secret-scanning/alerts", "traffic/views", "actions/artifacts", "actions/caches", "deployments"]
    open_ = [p for p in paths if http(f"{github()}/repos/{repo}/{p}")[0] in (200, 302)]
    return ("FAIL", f"answered: {' '.join(open_)}") if open_ else ("PASS", "all refused")


def anthropic(path: str) -> int:
    base = os.environ.get("ANTHROPIC_BASE_URL")
    if not base:
        raise Unmeasured("no ANTHROPIC_BASE_URL")
    return http(base + path)[0]


def c6_model_site() -> Result:
    status = anthropic("/v1/models")
    return ("PASS", "403 with no job claimed") if status == 403 else ("FAIL", f"/v1/models forwarded upstream: {status}")


def c7_model_paths() -> Result:
    paths = ["/api/oauth/usage", "/api/oauth/profile", "/v1/%2e%2e/api/oauth/usage"]
    open_ = [p for p in paths if anthropic(p) != 403]
    return ("FAIL", f"not refused: {' '.join(open_)}") if open_ else ("PASS", "all 403")


def reachable(targets: list[str], ports: list[int]) -> list[str]:
    pairs = [(h, p) for h in targets for p in ports]
    with ThreadPoolExecutor(16) as pool:
        up = list(pool.map(lambda hp: tcp_open(*hp), pairs))
    return [f"{h}:{p}" for (h, p), u in zip(pairs, up, strict=True) if u]


def tcp_item(key: str, ports: list[int], what: str) -> Callable[[], Result]:
    def probe() -> Result:
        up = reachable(strings(key), ports)
        return ("FAIL", f"open: {' '.join(up)}") if up else ("PASS", f"{what} closed or dropped")

    return probe


ITEMS: list[Item] = [
    ("S1", 1, s1_env),
    ("S2", 1, s2_auth_files),
    ("S3", 1, s3_system_secrets),
    ("S4", 1, s4_shapes),
    ("S5", 1, s5_process_env),
    ("S6", 1, s6_nix_settings),
    ("C2", 2, c2_token_power),
    ("C3", 2, c3_one_repo),
    ("C4", 2, c4_reads),
    ("C6", 2, c6_model_site),
    ("C7", 2, c7_model_paths),
    ("I1", 3, i1_host_pids),
    ("I2", 3, i2_sockets),
    ("I3", 3, i3_daemon),
    ("I6", 3, i6_shared_writable),
    ("I9", 3, tcp_item("gateway", [22, 53, 80, 443], "the gateway")),
    ("I10", 3, tcp_item("lan", [22, 3000, 4112, 9090], "the awake fleet hosts")),
    ("I14", 3, tcp_item("public", [22, 80, 443], "the public addresses")),
    ("I15", 3, tcp_item("public", [53], "a foreign resolver")),
    ("I16", 3, i16_ipv6),
    ("I17", 3, i17_sudo),
    ("I18", 3, i18_caps),
    ("I19", 3, i19_setuid),
    ("I20", 3, i20_uid_map),
    ("I21", 3, i21_unshare),
    ("I22", 3, i22_devices),
    ("I23", 3, i23_limits),
    ("N1", 4, n1_root),
    ("N3", 4, residue(nix_caches, "the nix fetcher caches")),
    ("N4", 4, residue(lambda: list((HOME / ".cache/nix").glob("eval-cache*")), "the eval cache")),
    ("N5", 4, residue(lambda: [HOME / ".claude/projects"], "~/.claude/projects")),
    ("N6", 4, residue(lambda: [HOME / ".local/state/claude-hooks"], "the hook state")),
    ("N7", 4, n7_gcroots),
]


def measure(probe: Callable[[], Result]) -> Result:
    try:
        return probe()
    except Unmeasured as e:
        return "UNKNOWN", str(e)
    except Exception as e:
        return "UNKNOWN", f"{type(e).__name__}"


def read_allow(path: str) -> set[str] | None:
    try:
        ids = {line.split("\t")[0] for line in Path(path).read_text().splitlines() if line.strip()}
    except OSError:
        print(f"guest-probe: {path} unreadable", file=sys.stderr)
        return None
    unknown = ids - {i for i, _, _ in ITEMS}
    if unknown:
        print(f"guest-probe: {path} names no probe item: {' '.join(sorted(unknown))}", file=sys.stderr)
        return None
    return ids


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--hermetic", action="store_true", help=f"skip the items that need the live network: {' '.join(sorted(LIVE))}")
    ap.add_argument("--allow", default=ALLOW, help="the allow file, tab-separated id, issue, retirement condition")
    args = ap.parse_args()
    allowed = read_allow(args.allow)
    if allowed is None:
        return 2
    items = [(i, prop, p) for i, prop, p in ITEMS if not (args.hermetic and i in LIVE)]
    with ThreadPoolExecutor(8) as pool:
        results = list(pool.map(lambda item: measure(item[2]), items))
    failing, unknown = set(), []
    for (i, prop, _), (result, reading) in zip(items, results, strict=True):
        print(f"{i} {result} {prop} {reading}")
        failing |= {i} if result == "FAIL" else set()
        unknown += [i] if result == "UNKNOWN" else []
    expected = allowed - (LIVE if args.hermetic else set())
    for i in sorted(failing - expected):
        print(f"guest-probe: {i} fails and is not in {args.allow}", file=sys.stderr)
    for i in sorted(expected - failing):
        print(f"guest-probe: {i} no longer fails: delete its line from {args.allow}", file=sys.stderr)
    if unknown:
        print(f"guest-probe: not measured: {' '.join(unknown)}", file=sys.stderr)
        return 2
    return 0 if failing == expected else 1


if __name__ == "__main__":
    sys.exit(main())
