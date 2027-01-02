"""The Prometheus textfile pieces every exporter shares: a label value's escape and the atomic 0644 write."""

import os
import tempfile


def label(value: str) -> str:
    """value as a Prometheus label value: backslash, double quote and newline escaped."""
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def write(path: str, text: str, mode: int = 0o644) -> None:
    """text to path as UTF-8 with mode (0644 unless given), through a temporary file beside it renamed over it; on
    failure it raises and leaves no temporary file."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)), prefix=f".{os.path.basename(path)}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise
