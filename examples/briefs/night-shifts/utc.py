"""Turn every clock time into UTC, where no hour is skipped, and subtract."""

import csv
import json
from datetime import UTC, datetime
from zoneinfo import ZoneInfo


def moment(text):
    return datetime.fromisoformat(text).replace(tzinfo=ZoneInfo("America/Chicago")).astimezone(UTC)


shifts, seconds = 0, 0
with open("/app/data/shifts.csv", newline="") as handle:
    for row in csv.DictReader(handle):
        if row["clock_out"]:
            shifts += 1
            seconds += (moment(row["clock_out"]) - moment(row["clock_in"])).total_seconds()

with open("/app/totals.json", "w") as handle:
    json.dump({"shifts": shifts, "hours": round(seconds / 3600, 4)}, handle, indent=2)
    handle.write("\n")
