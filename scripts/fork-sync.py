#!/usr/bin/env python3
import argparse
import json
import subprocess
import sys
import urllib.parse


class SyncError(Exception):
    pass


class GitHub:
    def __init__(self, gh: str, timeout: float) -> None:
        self.gh = gh
        self.timeout = timeout

    def api(self, path: str, *fields: str, method: str = "GET") -> object:
        args = [self.gh, "api", "-X", method, path]
        for f in fields:
            args += ["-f", f]
        try:
            done = subprocess.run(args, capture_output=True, text=True, timeout=self.timeout, check=False)
        except subprocess.TimeoutExpired:
            raise SyncError(f"gh api {path} timed out after {self.timeout:g} s") from None
        except OSError as e:
            raise SyncError(f"gh could not run: {e.strerror}") from None
        if done.returncode != 0:
            raise SyncError(f"gh api {method} {path} exited {done.returncode}")
        try:
            return json.loads(done.stdout)
        except ValueError:
            raise SyncError(f"gh api {path} printed no JSON") from None


def text(data: object, key: str) -> str:
    value = data.get(key) if isinstance(data, dict) else None
    if not isinstance(value, str) or not value:
        raise SyncError(f"no {key} in the answer")
    return value


def q(ref: str) -> str:
    return urllib.parse.quote(ref, safe="")


def sync(github: GitHub, owner: str, name: str, parent: str, branch: str) -> str:
    tag = text(github.api(f"repos/{parent}/releases/latest"), "tag_name")
    sha = text(github.api(f"repos/{parent}/commits/{q(tag)}"), "sha")
    status = text(github.api(f"repos/{owner}/{name}/compare/{q(branch)}...{sha}?per_page=1"), "status")
    if status in ("identical", "behind"):
        return f"{name}: {branch} holds {parent} {tag}"
    head = f"sync/{tag}"
    pulls = github.api(f"repos/{owner}/{name}/pulls?state=open&head={owner}:{q(head)}")
    if isinstance(pulls, list) and pulls:
        return f"{name}: sync of {tag} already open: {text(pulls[0], 'html_url')}"
    if not github.api(f"repos/{owner}/{name}/git/matching-refs/heads/{q(head)}"):
        github.api(f"repos/{owner}/{name}/git/refs", f"ref=refs/heads/{head}", f"sha={sha}", method="POST")
    pull = github.api(
        f"repos/{owner}/{name}/pulls",
        f"base={branch}",
        f"head={head}",
        f"title=sync: merge {parent} {tag} into {branch}",
        f"body=Scheduled sync (nixos-config scripts/fork-sync.py): merge upstream release {tag} into {branch}. "
        "Merge with a merge commit, never a rebase; a conflict names the patch in PATCHES.md that broke. "
        "nixos-config then moves its pin after one consumer build.",
        method="POST",
    )
    return f"{name}: opened {text(pull, 'html_url')} for {tag}"


def main() -> int:
    parser = argparse.ArgumentParser(prog="fork-sync")
    parser.add_argument("--forks", required=True)
    parser.add_argument("--owner", required=True)
    parser.add_argument("--gh", default="gh")
    parser.add_argument("--timeout", type=float, default=20)
    args = parser.parse_args()
    with open(args.forks) as f:
        forks = json.load(f)
    if not isinstance(forks, dict):
        print("fork-sync: --forks is not an object", file=sys.stderr)
        return 2
    github = GitHub(args.gh, args.timeout)
    failed = 0
    for name, fork in sorted(forks.items()):
        try:
            print(sync(github, args.owner, name, fork["parent"], fork["patchBranch"]))
        except SyncError as e:
            failed += 1
            print(f"{name}: {e}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
