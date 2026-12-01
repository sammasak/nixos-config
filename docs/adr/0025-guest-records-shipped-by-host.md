# 0025: The host ships guests' platform records

**Context.** Guests cannot reach Loki (blockedNetworks), and a push of their own could carry any labels.

**Decision.** platform-record in a guest writes to a spool (sessionVariables, so user units get it too) that a host
unit ships. The shipper is a dynamic user with CAP_DAC_READ_SEARCH alone, reads every home, writes only its state
directory and its textfile, and reaches only Loki. The usage unit runs in the same sandbox, pushing usage instead of
the spools, as cgroup files and the containers' confs are world-readable. A guest's stream is host=<prefix>-<name>,
and an assertion keeps that from naming a fleet host, as `just deferred-checks` trusts a fleet host's stream. Its
textfile directory exists before the first run, as node-exporter counts a missing one as a scrape error.

**Consequence.** Every record from a guest is shipped by its host under the guest's own name, never a fleet host's.
