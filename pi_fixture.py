"""Slugify a string per the Pi-lane naming convention."""

import re


def slugify(text: str) -> str:
    """Lowercase *text*, collapse every run of non-ASCII-alphanumeric
    characters into a single hyphen, strip leading/trailing hyphens,
    and return the empty string when no ASCII letters or digits remain.

    Examples
    --------
    >>> slugify("Hello, World!")
    'hello-world'
    >>> slugify("  Pi lane -- asus_b460m ")
    'pi-lane-asus-b460m'
    >>> slugify("---")
    ''
    """
    lowered = text.lower()
    slug = re.sub(r"[^a-z0-9]+", "-", lowered)
    return slug.strip("-")
