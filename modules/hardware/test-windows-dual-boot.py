"""The dual-boot tower's GRUB (modules/hardware/windows-dual-boot.nix), checked on each host that enables it (the gate
expects msi-ms7758 and asus-b460m, and no other): GRUB on, systemd-boot off, the loader on the /boot ESP with its
directory on root, and the Windows entry chainloading bootmgfw.efi, keeping four generations. Its assertion refuses an
efiSysMountPoint that is not a vfat filesystem in fileSystems (seeded: /boot as ext4, the loader pointed at an /efi that
is not mounted). The facts come from the module as a JSON file."""

import json
import sys
from typing import Any

OWNER = "modules/hardware/test-windows-dual-boot.py"
failed = 0


def check(ok: bool, what: str) -> None:
    global failed
    print(("PASS: " if ok else f"FAIL ({OWNER}): ") + what)
    failed += not ok


def main(path: str) -> int:
    with open(path) as f:
        P: dict[str, Any] = json.load(f)
    g, F = P["grub"], P["failing"]
    entry = g["extraEntries"]
    check(g["enable"] and not g["systemdBoot"]
          and [(b["path"], b["efiSysMountPoint"]) for b in g["mirroredBoots"]] == [("/boot-nix", "/boot")],
          "GRUB, not systemd-boot, its loader on the /boot ESP and its directory on /boot-nix")
    check('menuentry "Windows Boot Manager"' in entry
          and "search --no-floppy --file --set=root /EFI/Microsoft/Boot/bootmgfw.efi" in entry
          and "chainloader /EFI/Microsoft/Boot/bootmgfw.efi" in entry,
          "the Windows entry chainloads bootmgfw.efi")
    check(g["configurationLimit"] == 4, f"four GRUB generations ({g['configurationLimit']})")
    mine = [m for m in F["host"] if "windows-dual-boot" in m]
    check(mine == [], f"the host fails no dual-boot assertion ({mine})")
    check(any("efiSysMountPoint /boot is not a vfat filesystem" in m for m in F["notVfat"]),
          f"seeded: /boot as ext4 fails ({F['notVfat']})")
    check(any("efiSysMountPoint /efi is not a vfat filesystem" in m for m in F["noMount"]),
          f"seeded: the loader on an unmounted /efi fails ({F['noMount']})")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
