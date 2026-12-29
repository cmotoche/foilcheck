"""Divide the orders on time by all the orders of the carrier, whatever its routes were."""

import csv

with open("/app/data/orders.csv", newline="") as handle:
    rows = list(csv.DictReader(handle))

with open("/app/carriers.csv", "w", newline="") as handle:
    writer = csv.writer(handle)
    writer.writerow(["carrier", "orders", "on_time_rate"])
    for carrier in sorted({row["carrier"] for row in rows}):
        own = [row for row in rows if row["carrier"] == carrier]
        on_time = [row["delivered"] <= row["promised"] for row in own]
        writer.writerow([carrier, len(own), f"{sum(on_time) / len(own):.6f}"])
