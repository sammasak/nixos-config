# Git authentication from lenovo

Git over SSH on lenovo authenticates with the key file `~/.ssh/id_ed25519` (no passphrase), which OpenSSH tries
by name without any agent. The agent behind `SSH_AUTH_SOCK` is gpg-agent (`programs.gnupg.agent.enableSSHSupport` in
`modules/core/system.nix`); it holds no identities (`~/.gnupg/sshcontrol` is empty), so `ssh-add -l` answering "The
agent has no identities" is the normal state, and a rebuild restarting the agent changes nothing for git. Not worth
changing: `AddKeysToAgent yes` would import the key, but gpg-agent then asks through pinentry, which hangs a headless
session.

When GitHub's SSH endpoint misbehaves but HTTPS works, push with gh's token without touching the remote or the key;
the capital S in `Sammasak` dodges the `url."git@github.com:sammasak/"` rewrite in
`modules/programs/cli/git/default.nix`, and the pre-push hooks run as usual:

```sh
git -c credential.helper='!gh auth git-credential' push https://github.com/Sammasak/<repo>.git HEAD:refs/heads/<branch>
```

