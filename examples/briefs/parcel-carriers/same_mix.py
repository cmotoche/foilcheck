"""Weigh the rate in each zone by the share of all the orders that went there."""

import csv
from collections import Counter

with open("/app/data/orders.csv", newline="") as handle:
    rows = list(csv.DictReader(handle))
mix = Counter(row["zone"] for row in rows)

with open("/app/carriers.csv", "w", newline="") as handle:
    writer = csv.writer(handle)
    writer.writerow(["carrier", "orders", "on_time_rate"])
    for carrier in sorted({row["carrier"] for row in rows}):
        own = [row for row in rows if row["carrier"] == carrier]
        rate = 0
        for zone, orders in mix.items():
            on_time = [row["delivered"] <= row["promised"] for row in own if row["zone"] == zone]
            rate += orders / len(rows) * sum(on_time) / len(on_time)
        writer.writerow([carrier, len(own), f"{rate:.6f}"])
