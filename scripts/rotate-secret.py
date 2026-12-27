#!/usr/bin/env python3
"""Rotates one login-bound secret from a phone: `ssh -t lenovo`, then `just rotate-secret NAME` in ~/nixos-config.

It prints where to mint the new value and pages that link to homelab-owner as the ntfy Click, reads the value with no
echo, refuses one of the wrong shape, writes it JSON-encoded into a 0600 file in $XDG_RUNTIME_DIR, sets it with
`sops set --value-file` (or, for a file not yet in the tree, `sops encrypt` of a one-key document under the file's
creation rule) so it never reaches an argv, deletes the file and decrypt-checks the result. No value is
printed, logged or paged. The changed file is left for a commit and deploy; revoke the old value once hosts read the new
one. The Claude token is minted by `claude setup-token`, which shows it in its own session; this script never does.

Usage: rotate-secret.py NAME [--ntfy URL]"""
import argparse
import functools
import getpass
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

NTFY = "http://127.0.0.1:4112/homelab-owner"
SECRETS = Path(__file__).resolve().parent.parent / "secrets"
PSK = re.compile(r"[!#%&(-\[\]-~][ !#%&(-\[\]-~]{6,61}[!#%&(-\[\]-~]")
PSK_LINE = re.compile(r"(?m)^HOME_WIFI_PSK=.*$")


@dataclass(frozen=True)
class Rotation:
    file: str
    path: tuple[str, ...]
    url: str
    how: str
    shape: re.Pattern[str]
    compose: Callable[[str, Callable[[], str]], str] = lambda new, _old: new

    @property
    def index(self) -> str:
        return "".join(f'["{k}"]' for k in self.path)


def wifi(new: str, old: Callable[[], str]) -> str:
    env = old()
    if len(PSK_LINE.findall(env)) != 1:
        raise SystemExit("rotate-secret: wifi env has no single HOME_WIFI_PSK line; edit it with sops by hand")
    return PSK_LINE.sub(lambda _m: f"HOME_WIFI_PSK={new}", env)


ROTATIONS = {
    "claude": Rotation(
        "claude/oauth.yaml", ("claude_oauth_token",), "https://claude.ai/login",
        "sign in, run `claude setup-token` in a second ssh session, paste the sk-ant-oat01- token it shows",
        re.compile(r"sk-ant-oat01-[A-Za-z0-9_-]{20,}")),
    "cloudflare": Rotation(
        "homelab/cloudflare.yaml", ("cloudflare", "api_token"), "https://dash.cloudflare.com/profile/api-tokens",
        "roll the ACME token (Zone DNS edit), paste it", re.compile(r"[A-Za-z0-9_-]{40,}")),
    "github": Rotation(
        "homelab/github-access-token.yaml", ("nix_access_token",), "https://github.com/settings/personal-access-tokens",
        "regenerate the nix access token (read-only contents of the private flake inputs), paste it",
        re.compile(r"github_pat_[A-Za-z0-9_]{20,}|ghp_[A-Za-z0-9]{36}"),
        lambda new, _old: f"access-tokens = github.com={new}"),
    "github-assistant": Rotation(
        "github/assistant-read.yaml", ("token",), "https://github.com/settings/personal-access-tokens/new",
        "create a fine-grained token: resource owner sammasak, the repositories the assistant may read, read-only "
        "Contents, Issues and Pull requests (Metadata comes with them), nothing else, an expiry; paste it",
        re.compile(r"github_pat_[A-Za-z0-9_]{20,}")),
    "google-drive-client": Rotation(
        "homelab/assistant-google-drive.yaml", ("client_id",), "https://console.cloud.google.com/apis/credentials",
        "with the Google Drive API and the Google Picker API enabled and the OAuth consent screen in Testing with you as "
        "its only test user, create an OAuth client ID of type Web application, authorised JavaScript origin "
        "https://chat.sammasak.dev and no client secret in use; paste its client ID",
        re.compile(r"[0-9]+-[0-9a-z]+\.apps\.googleusercontent\.com")),
    "google-drive-key": Rotation(
        "homelab/assistant-google-drive.yaml", ("api_key",), "https://console.cloud.google.com/apis/credentials",
        "in the same project create an API key restricted to the HTTP referrer https://chat.sammasak.dev/* and to the "
        "Google Picker API only; paste it, then run google-drive-client too",
        re.compile(r"AIza[0-9A-Za-z_-]{35}")),
    "onedrive-client": Rotation(
        "homelab/assistant-onedrive.yaml", ("client_id",), "https://entra.microsoft.com",
        "App registrations, New registration: personal Microsoft accounts only, platform Single-page application with "
        "redirect URI https://chat.sammasak.dev, no client secret; paste its Application (client) ID",
        re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")),
    "tailscale": Rotation(
        "homelab/tailscale.yaml", ("tailscale", "authkey"), "https://login.tailscale.com/admin/settings/keys",
        "generate a reusable auth key, paste it", re.compile(r"tskey-auth-[A-Za-z0-9-]{10,}")),
    "wifi": Rotation(
        "homelab/wifi.yaml", ("env",), "http://192.168.10.1",
        "set the new PSK on the router (8 to 63 printable ASCII, no quote, backslash or $), paste it", PSK, wifi),
}


def sops(*args: str, stdin: str | None = None) -> str:
    done = subprocess.run(["sops", *args], cwd=SECRETS, input=stdin, capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f"rotate-secret: sops {args[0]} failed:\n{done.stderr.strip()}")
    return done.stdout


def page(url: str, name: str, r: Rotation) -> bool:
    request = urllib.request.Request(url, data=f"Rotate {name}: {r.how}, in your ssh session.".encode(), method="POST",
                                     headers={"Title": f"Rotate {name}", "Click": r.url, "Tags": "key"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return bool(200 <= response.status < 300)
    except OSError:
        return False


def write(r: Rotation, value: str) -> None:
    new = not (SECRETS / r.file).exists()
    document: object = value
    fd, tmp = tempfile.mkstemp(dir=os.environ.get("XDG_RUNTIME_DIR") or "/dev/shm", prefix="rotate-secret-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(functools.reduce(lambda v, k: {k: v}, reversed(r.path), document) if new else value))
        if new:
            sops("encrypt", "--filename-override", r.file, "--input-type", "json", "--output-type", "yaml",
                 "--output", r.file, tmp)
        else:
            sops("set", "--value-file", r.file, r.index, tmp)
    finally:
        os.unlink(tmp)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("name", choices=sorted(ROTATIONS))
    parser.add_argument("--ntfy", default=NTFY)
    args = parser.parse_args(argv)
    r = ROTATIONS[args.name]
    if not sys.stdin.isatty():
        print("rotate-secret: no terminal to read the value without echo; connect with `ssh -t`", file=sys.stderr)
        return 2
    print(f"{args.name}: open {r.url}\n  {r.how}")
    print("  link paged to homelab-owner" if page(args.ntfy, args.name, r) else "  page not sent; use the link above")
    new = getpass.getpass(f"new {args.name} value (hidden): ").strip()
    if not r.shape.fullmatch(new):
        print(f"rotate-secret: that is not a {args.name} value; nothing written", file=sys.stderr)
        return 1
    value = r.compose(new, lambda: sops("--decrypt", "--extract", r.index, r.file))
    write(r, value)
    if sops("--decrypt", "--extract", r.index, r.file) != value:
        print(f"rotate-secret: secrets/{r.file} does not read back the new value", file=sys.stderr)
        return 1
    print(f"secrets/{r.file} {r.index} set and read back; commit it, deploy its hosts, then revoke the old value")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
