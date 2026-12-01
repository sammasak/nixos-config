# 0022: Kernel kills and full disks alert from a timer

**Context.** A kernel OOM kill or a full disk has no unit to fail, so onFailure alerts never see them.

**Decision.** A timer reads the kill counter and df and alerts; its state follows a sent alert, so a failed send is
retried.

**Consequence.** A kill alert is up to 2 minutes late, a disk one at most hourly.
