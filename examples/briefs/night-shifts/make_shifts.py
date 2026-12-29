"""Invent shifts.csv, the time clock of a bakery. No real person or company is in it.

The bakery works around the clock with three crews. People clock in a little early and
out a little late, now and then somebody is ill, and sometimes they forget to clock out.
"""

import csv
import random
from datetime import datetime, timedelta

FIRST_DAY = datetime(2026, 2, 23)  # a Monday
CREWS = {"morning": 6, "afternoon": 14, "night": 22}  # the hour when each one starts

draw = random.Random(1).random  # the only method with the same numbers in every Python

with open("shifts.csv", "w", newline="") as handle:
    writer = csv.writer(handle, lineterminator="\n")
    writer.writerow(["employee", "clock_in", "clock_out"])
    for day in range(28):
        for person in range(66):
            crew = list(CREWS)[person % 3]
            if (day + person // 3) % 7 >= 5 or draw() < 0.04:
                continue  # two days off a week, or ill
            start = FIRST_DAY + timedelta(days=day, hours=CREWS[crew])
            clock_in = start - timedelta(minutes=int(12 * draw()))
            clock_out = start + timedelta(hours=8, minutes=int(15 * draw()))
            forgot = draw() < 0.015
            writer.writerow(
                [
                    f"E{person + 1:02}",
                    f"{clock_in:%Y-%m-%d %H:%M}",
                    "" if forgot else f"{clock_out:%Y-%m-%d %H:%M}",
                ]
            )
