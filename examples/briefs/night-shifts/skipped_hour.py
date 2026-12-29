"""Subtract the clock times, and take off the hour that the clocks skipped."""

import csv
import json
from datetime import datetime

CHANGE = datetime(2026, 3, 8, 2)  # at 2:00 the clocks in Chicago jumped to 3:00

shifts, minutes = 0, 0
with open("/app/data/shifts.csv", newline="") as handle:
    for row in csv.DictReader(handle):
        if row["clock_out"]:
            start, end = map(datetime.fromisoformat, (row["clock_in"], row["clock_out"]))
            shifts += 1
            minutes += (end - start).total_seconds() / 60
            if start < CHANGE < end:
                minutes -= 60

with open("/app/totals.json", "w") as handle:
    json.dump({"shifts": shifts, "hours": round(minutes / 60, 2)}, handle)
