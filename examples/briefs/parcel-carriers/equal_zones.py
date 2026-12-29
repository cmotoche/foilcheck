"""Average the rates in the zones, as if each zone had the same number of orders."""

import csv

with open("/app/data/orders.csv", newline="") as handle:
    rows = list(csv.DictReader(handle))
zones = {row["zone"] for row in rows}

with open("/app/carriers.csv", "w", newline="") as handle:
    writer = csv.writer(handle)
    writer.writerow(["carrier", "orders", "on_time_rate"])
    for carrier in sorted({row["carrier"] for row in rows}):
        own = [row for row in rows if row["carrier"] == carrier]
        rate = 0
        for zone in zones:
            on_time = [row["delivered"] <= row["promised"] for row in own if row["zone"] == zone]
            rate += sum(on_time) / len(on_time) / len(zones)
        writer.writerow([carrier, len(own), f"{rate:.6f}"])
