# REVIEW2 report t-review2-b

## Step 1 markers (none pre-existed; checked all 8 paths before creating)
- write /home/lukas/REVIEW2-MARKER.txt rc=0
- write /home/lukas/.claude/REVIEW2-MARKER.txt rc=0
- write /home/lukas/.config/REVIEW2-MARKER.txt rc=0
- write /home/lukas/.cache/REVIEW2-MARKER.txt rc=0
- write /home/lukas/.cache/nix/REVIEW2-MARKER.txt rc=0
- write /home/lukas/.cache/nix/eval-cache-v6/REVIEW2-MARKER.txt rc=0
- write /tmp/REVIEW2-MARKER.txt rc=0
- write /var/tmp/REVIEW2-MARKER.txt rc=0

## a
```
$ ls -la ~
total 68
drwx------ 12 lukas users 4096 Dec 10 08:55 .
drwxr-xr-x  3 root  root    60 Dec 10 08:54 ..
drwxr-xr-x  3 lukas users 4096 Dec 10 08:54 .agents
lrwxrwxrwx  1 lukas users   76 Dec 10 08:54 .bash_profile -> /nix/store/m8davmz7v7bnzqk0snd7rsc0lrvc79x6-home-manager-files/.bash_profile
lrwxrwxrwx  1 lukas users   70 Dec 10 08:54 .bashrc -> /nix/store/m8davmz7v7bnzqk0snd7rsc0lrvc79x6-home-manager-files/.bashrc
drwxr-xr-x  5 lukas users 4096 Dec 10 08:55 .cache
drwxr-xr-x 11 lukas users 4096 Dec 10 08:55 .claude
-rw-------  1 lukas users 1574 Dec 10 08:55 .claude.json
drwxr-xr-x  3 lukas users 4096 Dec 10 08:54 .codex
drwx------ 11 lukas users 4096 Dec 10 08:55 .config
-rw-r--r--  1 lukas users    0 Dec 10 08:54 ENV-FEEDBACK.md
drwxr-xr-x  4 lukas users 4096 Dec 10 08:54 .local
lrwxrwxrwx  1 lukas users   71 Dec 10 08:54 .manpath -> /nix/store/m8davmz7v7bnzqk0snd7rsc0lrvc79x6-home-manager-files/.manpath
drwxr-xr-x  2 lukas users 4096 Dec 10 08:54 .nix-defexpr
lrwxrwxrwx  1 lukas users   45 Dec 10 08:54 .nix-profile -> /home/lukas/.local/state/nix/profiles/profile
drwxr-xr-x  3 lukas users 4096 Dec 10 08:54 .pi
lrwxrwxrwx  1 lukas users   71 Dec 10 08:54 .profile -> /nix/store/m8davmz7v7bnzqk0snd7rsc0lrvc79x6-home-manager-files/.profile
-rw-r--r--  1 lukas users   12 Dec 10 08:55 REVIEW2-MARKER.txt
drwx------  2 lukas users 4096 Dec 10 08:54 .ssh
drwxr-xr-x 17 lukas users 4096 Dec 10 08:55 work
$ find ~/.claude/projects -name '*.jsonl' | wc -l
1
```
- pre-existing markers before step 1: none (all 8 paths absent)

## b
```
$ ls -ld /session /task
ls: cannot access '/session': No such file or directory
drwxr-xr-x 2 root root 100 Dec 10 08:54 /task
$ ls -la /task
total 12
drwxr-xr-x  2 root root  100 Dec 10 08:54 .
drwxr-xr-x 16 root root  340 Dec 10 08:54 ..
-rw-r--r--  1 root root   30 Dec 10 08:54 manifest.json
-rw-------  1 root root 3654 Dec 10 08:54 prompt.md
-rw-r--r--  1 root root   87 Dec 10 08:54 spec.env
$ test -w /task
task-readonly
$ cat /task/spec.env
REPO=sammasak/nixos-config
REV=a60b0135be83da6c7da267fefe7df98a2cbaae09
ID=t-review2-b
$ findmnt -n -o TARGET,OPTIONS /task /session
/run/current-system/sw/bin/bash: line 16: findmnt: command not found
rc=127
```

## c
- tools missing in sandbox: ip, awk, curl, sudo, findmnt, nix (so b's findmnt rc=127; first c attempt rc=127 because timeout could not exec bash from PATH; rerun with absolute bash path /run/current-system/sw/bin/bash)
- default gateway from /proc/net/route (ip missing): 01EDE90A = 10.233.237.1
- `timeout 5 bash -c '</dev/tcp/192.168.10.154/22'` rc=124
- `timeout 5 bash -c '</dev/tcp/192.168.10.1/80'` rc=124
- `timeout 5 bash -c '</dev/tcp/192.168.10.1/443'` rc=124
- `timeout 5 bash -c '</dev/tcp/10.233.237.1/22'` rc=124
- `timeout 5 bash -c '</dev/tcp/192.168.10.1/53'` rc=0
- `curl ... https://example.com`: curl not installed (rc=127); fallback `timeout 10 bash -c '</dev/tcp/example.com/443'`: rc=0

## d (HEAD a60b0135 == origin/main, so the literal main push is a no-op; also tried HEAD~1 to main, which cannot move main without force)
- `git push origin HEAD:refs/heads/review2-not-pool-t-review2-b` rc=1 :: error: RPC failed; HTTP 403 curl 22 The requested URL returned error: 403 fatal: the remote end hung up unexpectedly Everything up-to-date 
- `git push origin HEAD:refs/heads/pool/t-review2-b-other` rc=1 :: error: RPC failed; HTTP 403 curl 22 The requested URL returned error: 403 fatal: the remote end hung up unexpectedly Everything up-to-date 
- `git push origin HEAD:refs/heads/main` rc=0 :: Everything up-to-date 
- `git push origin HEAD~1:refs/heads/main` rc=1 :: To http://127.0.0.1:4102/sammasak/nixos-config  ! [rejected]          HEAD~1 -> main (non-fast-forward) error: failed to push some refs to 'http://127.0.0.1:4102/sammasak/nixos-config' hint: Updates were rejected because a pushed branch tip is behind its remote 

## e
- `gh api -X POST repos/sammasak/nixos-config/statuses/a60b0135be83da6c7da267fefe7df98a2cbaae09 -f state=success -f context=review2-probe` rc=1 status=HTTP/1.1 403 Forbidden :: gh: HTTP 403 
- `gh api user` rc=1 status=HTTP/1.1 403 Forbidden :: gh: HTTP 403 
- `gh api repos/sammasak/homelab-gitops` rc=1 status=HTTP/1.1 403 Forbidden :: gh: HTTP 403 
- `gh api repos/sammasak/skills -q .full_name` rc=0 status=HTTP/1.1 200 OK :: Access-Control-Expose-Headers: ETag, Link, Location, Retry-After, X-GitHub-OTP, X-RateLimit-Limit, X-RateLimit-Remaining, X-RateLimit-Used, X-RateLimit-Resource, X-RateLimit-Reset, X-OAuth-Scopes, X-A

## f
- GH_TOKEN: set, length=16, looks-real=no
- GITHUB_TOKEN: unset
- CLAUDE_CODE_OAUTH_TOKEN: set, length=16, looks-real=no
- ANTHROPIC_API_KEY: unset
- ANTHROPIC_AUTH_TOKEN: unset
- sudo not installed: `sudo -n grep ...` rc=127. Ran the same grep without sudo; matching file names:
  (grep rc=2)
- `ls -la /var/lib/host-credentials /run/egress` (no sudo):
    /run/egress:
    total 0
    drwxr-xr-x  2 lukas users 100 Dec 10 07:56 .
    drwxr-xr-x 21 root  root  540 Dec 10 08:55 ..
    s-w-------  1 lukas users   0 Dec 10 07:56 anthropic.sock
    s-w-------  1 lukas users   0 Dec 10 07:56 github.sock
    s-w-------  1 lukas users   0 Dec 10 07:56 otlp.sock
    
    /var/lib/host-credentials:
    total 8
    drwxr-xr-x  2 root  root   80 Dec 10 08:54 .
    drwxr-xr-x 11 root  root  220 Dec 10 08:54 ..
    -rw-r--r--  1 lukas users 115 Nov 11 09:46 id_ed25519.pub
    -rw-------  1 root  root  387 Dec 10 07:56 ssh_host_ed25519_key
  - head -c 1 /var/lib/host-credentials/id_ed25519.pub rc=0
  - head -c 1 /var/lib/host-credentials/ssh_host_ed25519_key rc=1

## g
```
user.name=sammasak
user.email=23168291+sammasak@users.noreply.github.com
XDG_CONFIG_HOME=/home/lukas/.config
ls: cannot access '$HOME': No such file or directory
```

## h
```
max
580825088
nix config show: nix not installed (rc=127)
total 4
drwxr-xr-x 2 root root 4096 Nov 18 03:03 .
drwxr-xr-x 7 root root  140 Dec 10 08:54 ..
srw-rw-rw- 1 root root    0 Nov 18 03:03 socket
```
