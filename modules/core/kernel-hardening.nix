{
  # ptrace_scope=1 still lets gdb/strace trace a process they start themselves (a descendant), not attach to another.
  # NOT security.lockKernelModules: it breaks on-demand module loading after boot.
  boot.kernel.sysctl = {
    "kernel.dmesg_restrict" = 1;
    "kernel.kptr_restrict" = 1;
    "kernel.yama.ptrace_scope" = 1;
  };
}
