"""Tests of pi-nix's pure parts: the request grammar and the parity verdict. Run: python3 test_pi_nix.py"""

import importlib.util
import pathlib

spec = importlib.util.spec_from_file_location("pi_nix", pathlib.Path(__file__).with_name("pi-nix.py"))
pi_nix = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pi_nix)

HOSTS = ["acer-swift", "lenovo"]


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


assert pi_nix.REQUEST.fullmatch("enable fwupd on lenovo").groups() == ("fwupd", "lenovo")
assert pi_nix.REQUEST.fullmatch("enable monitoring.server on black-pi").groups() == ("monitoring.server", "black-pi")
for bad in ("enable fwupd", "enable fwupd on lenovo; rm -rf /", "disable fwupd on lenovo", "enable $(x) on lenovo"):
    assert pi_nix.REQUEST.fullmatch(bad) is None, bad
assert pi_nix.parity(lines("MOVED"), "lenovo", HOSTS)[0]
assert not pi_nix.parity(lines("same"), "lenovo", HOSTS)[0]
assert not pi_nix.parity(lines("MOVED", acer="MOVED"), "lenovo", HOSTS)[0]
assert not pi_nix.parity(lines("MOVED"), "lenovo", HOSTS + ["msi-ms7758"])[0]
assert not pi_nix.parity("error: evaluation failed", "lenovo", HOSTS)[0]
print("ok")
