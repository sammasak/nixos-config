import asyncio
import importlib.metadata as metadata
import json
import re
import sys
from pathlib import Path

from open_webui.utils.calendar import parse_ics
from open_webui.utils.tool_sandbox import _run

package, frontend = (Path(p) for p in sys.argv[1:3])

versions = {
    name: metadata.version(name)
    for name in ("open-webui", "icalendar", "pydantic-monty", "pydantic-monty-client", "pydantic-monty-runtime")
}
print(json.dumps(versions))
assert versions["open-webui"] == "0.14.3", versions
assert versions["pydantic-monty"].split(".")[0] == "1", versions
assert tuple(int(p) for p in versions["icalendar"].split(".")[:2]) >= (7, 3), versions

index = frontend / "share/open-webui/index.html"
assert index.is_file() and index.stat().st_size > 0, index
wrapper = (package / "bin/open-webui").read_text()
assert f"{frontend}/share/open-webui" in wrapper, "the wrapper does not set FRONTEND_BUILD_DIR to the frontend"
monty = [d for d in re.findall(r"/nix/store/[^:'\"\s]+/bin", wrapper) if (Path(d) / "monty").is_file()]
assert monty, "no directory on the wrapper's PATH holds the monty worker binary"
print(json.dumps({"index": str(index), "monty": monty[0]}))

ics = b"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//nixos-config//open-webui-package//EN
BEGIN:VEVENT
UID:standup@open-webui-package
DTSTAMP:20270101T000000Z
DTSTART;TZID=Europe/Stockholm:20270104T090000
DTEND;TZID=Europe/Stockholm:20270104T093000
RRULE:FREQ=WEEKLY;COUNT=4
EXDATE;TZID=Europe/Stockholm:20270111T090000
SUMMARY:Standup
END:VEVENT
END:VCALENDAR
"""
event = parse_ics(ics, "Europe/Stockholm")["events"]["standup@open-webui-package"]
print(json.dumps({"title": event["title"], "rrule": event["rrule"], "data": event["data"]}))
assert event["title"] == "Standup", event
assert event["rrule"] == "RRULE:FREQ=WEEKLY;COUNT=4\nEXDATE:20270111T090000", event["rrule"]
assert event["data"] == {"tzid": "Europe/Stockholm"}, event

result = asyncio.run(_run("open-webui-package", "sum(range(n)) * k", {"n": 10, "k": 2}, {}))
print(json.dumps({"monty_result": result}))
assert result == 90, result
