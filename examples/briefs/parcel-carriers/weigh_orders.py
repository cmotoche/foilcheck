"""Weigh each order, so that every carrier ends up with the same mix of zones."""

import csv
from collections import Counter

with open("/app/data/orders.csv", newline="") as handle:
    rows = list(csv.DictReader(handle))
mix = Counter(row["zone"] for row in rows)
routes = Counter((row["carrier"], row["zone"]) for row in rows)

total, on_time = Counter(), Counter()
for row in rows:
    weight = mix[row["zone"]] / routes[row["carrier"], row["zone"]]
    total[row["carrier"]] += weight
    on_time[row["carrier"]] += weight * (row["delivered"] <= row["promised"])

orders = Counter(row["carrier"] for row in rows)
with open("/app/carriers.csv", "w", newline="") as handle:
    handle.write("carrier,orders,on_time_rate\n")
    for carrier in total:
        handle.write(f"{carrier},{orders[carrier]},{on_time[carrier] / total[carrier]:.4f}\n")
