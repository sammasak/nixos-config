"""Tests of pi-nix's pure parts: the request grammar, the scope verdict and the parity verdict. Run: python3 test_pi_nix.py"""

import importlib.util
import pathlib

spec = importlib.util.spec_from_file_location("pi_nix", pathlib.Path(__file__).with_name("pi-nix.py"))
pi_nix = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pi_nix)

HOSTS = ["acer-swift", "lenovo"]
HOST = "hosts/lenovo-21CB001PMX/configuration.nix"
MODULE = "modules/homelab/ntfy.nix"
counts = {"pass": 0}


def check(cond: bool, name: str) -> None:
    assert cond, name
    counts["pass"] += 1


def lines(lenovo: str, acer: str = "same") -> str:
    return "\n".join(
        [
            f"{acer}   acer-swift  /nix/store/a.drv",
            f"{lenovo}   lenovo  /nix/store/b.drv",
            f"{acer}   node acer-swift  x",
            f"{lenovo}   node lenovo  y",
            "same   deploy-settings  {}",
        ]
    )


def scope(diff: list[str], module: str | None = MODULE) -> bool:
    return pi_nix.scope("\n".join(diff), "lenovo-21CB001PMX", module)[0]


check(pi_nix.REQUEST.fullmatch("enable fwupd on lenovo").groups() == ("fwupd", "lenovo"), "plain request")
check(pi_nix.REQUEST.fullmatch("enable a.b on black-pi").groups() == ("a.b", "black-pi"), "dotted service")
for bad in ("enable fwupd", "enable fwupd on lenovo; rm -rf /", "disable fwupd on lenovo", "enable $(x) on lenovo"):
    check(pi_nix.REQUEST.fullmatch(bad) is None, bad)

check(scope([f"M\t{HOST}"]), "host file modified")
check(scope([f"M\t{HOST}", f"M\t{MODULE}"]), "host file and the option's module")
check(not scope([]), "empty diff")
check(not scope(["A\thosts/lenovo-21CB001PMX/extra.nix"]), "added file")
check(not scope([f"M\t{HOST}", "A\thosts/lenovo-21CB001PMX/extra.nix"]), "modified plus added")
check(not scope([f"D\t{HOST}"]), "deleted file")
check(not scope([f"R100\t{HOST}\thosts/lenovo-21CB001PMX/c.nix"]), "renamed file")
check(not scope([f"M\t{HOST}", f"M\t{MODULE}", "M\tmodules/homelab/acme.nix"]), "two modules files")
check(not scope([f"M\t{HOST}", "M\tmodules/homelab/acme.nix"]), "another module than the option's")
check(not scope([f"M\t{HOST}", f"M\t{MODULE}"], module=None), "a module when the option is upstream")
check(not scope(["M\thosts/lenovo-21CB001PMX/ssh_known_hosts"]), "non-.nix host file")
check(not scope([f"M\t{HOST}", "M\tmodules/homelab/ntfy.toml"], module="modules/homelab/ntfy.toml"), "non-.nix module")
check(not scope(["M\thosts/acer-swift/configuration.nix"]), "another host's file")
check(not scope(["M\tflake.nix"]), "outside hosts and modules")

check(pi_nix.parity(lines("MOVED"), "lenovo", HOSTS)[0], "only the host moved")
check(not pi_nix.parity(lines("same"), "lenovo", HOSTS)[0], "nothing moved")
check(not pi_nix.parity(lines("MOVED", acer="MOVED"), "lenovo", HOSTS)[0], "another host moved")
check(not pi_nix.parity(lines("MOVED"), "lenovo", HOSTS + ["msi-ms7758"])[0], "a host missing")
check(not pi_nix.parity("error: evaluation failed", "lenovo", HOSTS)[0], "parity failed")
print(f"ok: {counts['pass']} cases")
