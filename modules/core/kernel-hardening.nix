{
  # ptrace_scope=1: an unprivileged gdb/strace traces only its own descendants (or a process that names it via PR_SET_PTRACER).
  # NOT security.lockKernelModules: it breaks on-demand module loading after boot.
  boot.kernel.sysctl = {
    "kernel.dmesg_restrict" = 1;
    "kernel.yama.ptrace_scope" = 1;
  };
}
