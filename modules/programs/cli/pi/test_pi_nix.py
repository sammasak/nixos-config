"""Tests of pi-nix's pure parts: host detection, VERIFY parsing and judging, scope, secrets, parity.
Run: python3 test_pi_nix.py"""

import importlib.util
import pathlib

spec = importlib.util.spec_from_file_location("pi_nix", pathlib.Path(__file__).with_name("pi-nix.py"))
pi_nix = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pi_nix)

HOSTS = ["acer-swift", "asus-b460m", "black-pi", "lenovo", "msi-ms7758", "naked-pi"]
DIR = "lenovo-21CB001PMX"
counts = {"pass": 0}


def check(cond: bool, name: str) -> None:
    assert cond, name
    counts["pass"] += 1


def raises(fn, name: str) -> None:
    try:
        fn()
    except (pi_nix.Refused, ValueError):
        counts["pass"] += 1
        return
    raise AssertionError(name)


def scope(lines: list[str]) -> bool:
    return pi_nix.scope("\n".join(lines), DIR)[0]


def parity_lines(lenovo: str, acer: str = "same") -> str:
    return "\n".join(
        [
            f"{acer}   acer-swift  a",
            f"{lenovo}   lenovo  b",
            f"{acer}   node acer-swift  x",
            f"{lenovo}   node lenovo  y",
        ]
    )


check(pi_nix.host_in("install ripgrep on acer", HOSTS) == "acer-swift", "short host name")
check(pi_nix.host_in("make tailscale an exit node on lenovo", HOSTS) == "lenovo", "flake attribute")
check(pi_nix.host_in("enable adguard on black-pi please", HOSTS) == "black-pi", "dashed host")
raises(lambda: pi_nix.host_in("install ripgrep everywhere", HOSTS), "no host")
raises(lambda: pi_nix.host_in("copy acer's config to msi", HOSTS), "two hosts")

v = pi_nix.parse_verify('Set it. VERIFY: option services.tailscale.useRoutingFeatures = "both"; package ripgrep')
check([str(c) for c in v] == ['option services.tailscale.useRoutingFeatures = "both"', "package ripgrep"], "parse two")
v = pi_nix.parse_verify('VERIFY: option systemd.services."wol-eno1".enable = true; option homelab.x.enable absent.')
check(v[0].path == ["systemd", "services", "wol-eno1", "enable"] and v[1].kind == "absent", "quoted segment, absent")
check(pi_nix.parse_verify("I could not find such a service.") == [], "no VERIFY")
raises(lambda: pi_nix.parse_verify("VERIFY: services.x.enable is on"), "unreadable clause")
raises(lambda: pi_nix.parse_verify("VERIFY: option a.b = yes"), "value not JSON")
raises(lambda: pi_nix.parse_verify("VERIFY: option a.b = 1; package $(rm -rf /)"), "shell in a package")

opt = pi_nix.Clause("option", ["a", "enable"], True)
gone = pi_nix.Clause("absent", ["b", "enable"])
check(not pi_nix.judge([], [], [], True)[0], "no clause")
check(not pi_nix.judge([opt], [False], [False], True)[0], "does not hold")
check(pi_nix.judge([opt], [False], [True], True)[0], "new and holds")
check(not pi_nix.judge([opt], [True], [True], True)[0], "already held while the host moved")
check(pi_nix.judge([opt], [True], [True], False)[0], "refactor: holds, host unchanged")
check(pi_nix.judge([gone, opt], [True, False], [True, True], True)[0], "absent may already hold")
check(
    not pi_nix.judge([opt, pi_nix.Clause("package", ["rg"])], [True, False], [True, True], True)[0],
    "one new clause beside one that already held",
)
check(not pi_nix.judge([gone], [True], [True], True)[0], "only an absent that already held")
check(pi_nix.judge([gone], [False], [True], True)[0], "absent cleanup that is new")

check(scope([f"M\thosts/{DIR}/configuration.nix"]), "host file")
check(scope([f"M\thosts/{DIR}/configuration.nix", "A\tmodules/homelab/new.nix"]), "host plus a new module")
check(scope(["D\tmodules/homelab/old.nix", "M\tmodules/homelab/a.nix", "M\tmodules/core/b.nix"]), "modules only")
check(scope([f"R100\thosts/{DIR}/a.nix\thosts/{DIR}/b.nix"]), "rename inside")
check(not scope([]), "empty diff")
check(not scope(["M\thosts/acer-swift/configuration.nix"]), "another host")
check(not scope(["M\tsecrets/homelab/x.yaml"]), "secrets")
check(not scope(["M\tdocs/nix-modules.md"]), "the guide")
check(not scope(["M\tscripts/lint_ratchet.py"]), "the gate's scripts")
check(not scope(["M\t.githooks/pre-push"]), "hooks")
check(not scope(["M\tflake.nix"]), "flake")
check(not scope(["M\tdevenv.nix"]), "devenv")
check(not scope(["R100\tmodules/a.nix\tscripts/a.nix"]), "rename out of scope")
check(not scope(["T\tmodules/a.nix"]), "type change")

check(pi_nix.secrets('+  key = "-----BEGIN OPENSSH PRIVATE KEY-----";') != [], "private key")
check(pi_nix.secrets('+ token = "ghp_' + "a" * 36 + '";') != [], "github token")
check(pi_nix.secrets("+ AGE-SECRET-KEY-1" + "Q" * 50) != [], "age key")
check(pi_nix.secrets('-  key = "-----BEGIN OPENSSH PRIVATE KEY-----";') == [], "removed line")
check(pi_nix.secrets("+  services.fwupd.enable = true;") == [], "plain line")

hosts = ["acer-swift", "lenovo"]
check(pi_nix.parity(parity_lines("MOVED"), "lenovo", hosts)[:3:2] == (True, True), "only the host moved")
check(pi_nix.parity(parity_lines("same"), "lenovo", hosts)[:3:2] == (True, False), "nothing moved")
check(not pi_nix.parity(parity_lines("MOVED", acer="MOVED"), "lenovo", hosts)[0], "another host moved")
check(not pi_nix.parity(parity_lines("same"), "lenovo", hosts + ["msi-ms7758"])[0], "a host missing")
check(not pi_nix.parity("error: evaluation failed", "lenovo", hosts)[0], "parity failed")
print(f"ok: {counts['pass']} cases")
