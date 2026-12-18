#!/usr/bin/env python3
"""journal-metrics DIRECTORY URL: Alloy's journal delivery counters from URL to DIRECTORY/journal.prom (#1658).

One GET of Alloy's loopback /metrics (JOURNAL_METRICS_TIMEOUT seconds an attempt, 15; one retry after
JOURNAL_METRICS_RETRY_WAIT, 2, on a timeout or HTTP 408, 429 or 5xx; at most 1 MiB). Its reader, writer and drop
counters become the homelab_journal_* families, the drop reasons bounded to a fixed set. Any other answer - an HTTP
error, an oversized body, a missing, duplicated or malformed counter - writes no counters, collection_success 0, and
exits 1. A timeout on both attempts (Alloy slow under heavy builds, 17 Dec) writes the same and exits 0: a logged skip,
not a failed unit. The file is replaced whole, mode 0644, for node-exporter's textfile collector."""

from __future__ import annotations

import http.client
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

MAX_BYTES = 1 << 20
RETRIED = {408, 429, 500, 502, 503, 504}
WANTED = re.compile(
    r"^loki_(source_journal_target_lines_total|write_(sent_entries|batch_retries|dropped_entries)_total"
    r"|process_dropped_lines_total)\{"
)
SERIES = re.compile(r"^([a-z_]+)\{(.*)\}$")
COMPONENT = re.compile(r'(^|,)component_id="([^"]+)"(,|$)')
REASON = re.compile(r'(^|,)reason="([a-z_]+)"(,|$)')
NUMBER = re.compile(r"^[0-9]+([.][0-9]+)?([eE][+-]?[0-9]+)?$")
WRITER_REASONS = {"ingester_error", "line_too_long", "queue_is_full", "rate_limited", "stream_limited"}
FILTER_REASONS = {"private_unit", "ak_command", "loki_query_log", "loki_table_lookup", "egress_access_log"}
FAMILIES = {
    "loki_source_journal_target_lines_total": "homelab_journal_reader_lines_total",
    "loki_write_sent_entries_total": "homelab_journal_writer_sent_entries_total",
    "loki_write_batch_retries_total": "homelab_journal_writer_retries_total",
    "loki_write_dropped_entries_total": "homelab_journal_writer_dropped_entries_total",
    "loki_process_dropped_lines_total": "homelab_journal_filtered_lines_total",
}
STAMP_HELP = "Unix time of the last collection attempt, not delivery."
HELP = [
    ("homelab_journal_reader_lines_total", "Journal entries read before filtering."),
    ("homelab_journal_writer_sent_entries_total", "Journal entries successfully sent to Loki."),
    ("homelab_journal_writer_retries_total", "Journal export batch retries."),
    ("homelab_journal_writer_dropped_entries_total", "Journal entries dropped by the export writer."),
    ("homelab_journal_filtered_lines_total", "Journal entries deliberately filtered before export."),
]


class Refused(Exception):
    """An answer that is not the counters: the reason, never the body; `retry` for a status worth one more try."""

    def __init__(self, reason: str, retry: bool = False) -> None:
        super().__init__(reason)
        self.retry = retry


def say(message: str) -> None:
    print(f"journal-metrics: {message}", file=sys.stderr)


def attempt(url: str, timeout: float) -> bytes:
    """One GET, read within `timeout` seconds."""
    deadline = time.monotonic() + timeout
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            body = b""
            while len(body) <= MAX_BYTES:
                if time.monotonic() > deadline:
                    raise TimeoutError
                chunk = response.read(65536)
                if not chunk:
                    return body
                body += chunk
    except urllib.error.HTTPError as e:
        raise Refused(f"HTTP {e.code}", retry=e.code in RETRIED) from None
    except urllib.error.URLError as e:
        if isinstance(e.reason, TimeoutError):
            raise TimeoutError from None
        raise Refused(f"unreachable: {e.reason}") from None
    except TimeoutError:
        raise
    except (OSError, http.client.HTTPException) as e:
        raise Refused(f"unreachable: {e}") from None
    raise Refused(f"more than {MAX_BYTES} bytes")


def fetch(url: str, timeout: float, wait: float) -> bytes:
    """The body; TimeoutError when both attempts timed out, Refused on any other failure."""
    try:
        return attempt(url, timeout)
    except TimeoutError:
        pass
    except Refused as e:
        if not e.retry:
            raise
    time.sleep(wait)
    return attempt(url, timeout)


def counters(text: str) -> dict[str, float]:
    """The homelab_journal_* series of an exposition; Refused unless the reader, sent, retry and drop counters are
    each present once, well formed, from their own component."""
    values: dict[str, float] = {}
    seen: set[tuple[str, str]] = set()
    lines = text.split("\n")
    for line in lines[:-1] if lines and lines[-1] == "" else lines:
        if not WANTED.match(line):
            continue
        fields = [f for f in re.split(r"[ \t]+", line) if f]
        series = SERIES.match(fields[0])
        if not series:
            raise Refused("a malformed series")
        name, labels = series.group(1), series.group(2)
        component = (
            "loki.source.journal.host"
            if name.startswith("loki_source")
            else "loki.write.loki"
            if name.startswith("loki_write")
            else "loki.process.drop"
        )
        identity = COMPONENT.search(labels)
        if not identity or identity.group(2) != component:
            continue
        if len(fields) != 2 or not NUMBER.match(fields[1]) or float(fields[1]) > 1e30:
            raise Refused("a malformed value")
        reason = ""
        if "dropped" in name:
            why = REASON.search(labels)
            if not why:
                raise Refused("a drop without a bounded reason")
            reason = why.group(2)
        if (name, reason) in seen:
            raise Refused("a duplicated series")
        seen.add((name, reason))
        bounded = WRITER_REASONS if name == "loki_write_dropped_entries_total" else FILTER_REASONS
        if reason and reason not in bounded:
            reason = "other"
        key = FAMILIES[name] + (f'{{reason="{reason}"}}' if reason else "")
        values[key] = values.get(key, 0.0) + float(fields[1])
    missing = [n for n in FAMILIES if n != "loki_process_dropped_lines_total" and not any(s[0] == n for s in seen)]
    if missing:
        raise Refused(f"no {', '.join(missing)}")
    return values


def render(values: dict[str, float] | None) -> str:
    out: list[str] = []
    if values is not None:
        for family, text in HELP:
            out += [f"# HELP {family} {text}", f"# TYPE {family} counter"]
        out += [f"{key} {value:.17g}" for key, value in values.items()]
    out += [
        "# HELP homelab_journal_metrics_collection_success Whether the last loopback counter collection succeeded.",
        "# TYPE homelab_journal_metrics_collection_success gauge",
        f"homelab_journal_metrics_collection_success {0 if values is None else 1}",
        f"# HELP homelab_journal_metrics_collection_timestamp_seconds {STAMP_HELP}",
        "# TYPE homelab_journal_metrics_collection_timestamp_seconds gauge",
        f"homelab_journal_metrics_collection_timestamp_seconds {int(time.time())}",
    ]
    return "\n".join(out) + "\n"


def publish(directory: Path, text: str) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".journal-output.", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, directory / "journal.prom")
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: journal-metrics DIRECTORY URL", file=sys.stderr)
        return 2
    directory, url = Path(argv[0]), argv[1]
    timeout = float(os.environ.get("JOURNAL_METRICS_TIMEOUT", "15"))
    wait = float(os.environ.get("JOURNAL_METRICS_RETRY_WAIT", "2"))
    try:
        values: dict[str, float] | None = counters(fetch(url, timeout, wait).decode("latin-1"))
    except TimeoutError:
        publish(directory, render(None))
        say("Alloy timed out twice; skipped, counters marked not collected")
        return 0
    except Refused as e:
        values = None
        say(str(e))
    publish(directory, render(values))
    if values is None:
        say("loopback collection failed")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
