# 0026: Session disk usage as counts, no ids

**Context.** ExecPoolSessionsLarge needs the disk use of parked, docked and stored session trees and of .trash.

**Decision.** A timer writes bytes and counts every 15 minutes, with no ids, as root holding only CAP_DAC_READ_SEARCH:
it reads past the guests' modes and writes only its own textfile.

**Consequence.** The metric names no session, so it can be scraped without leaking task names.
