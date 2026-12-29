"""Invent orders.csv, the parcels of an online shop. No real person or company is in it.

Cedar is the most punctual carrier in every zone, and Alder the least. But Alder gets most
of the easy city routes, and Cedar most of the slow ones in the countryside.
"""

import csv
import random
from datetime import date, timedelta

ORDERS = {
    "Alder": {"city": 448, "suburbs": 128, "countryside": 64},
    "Birch": {"city": 168, "suburbs": 147, "countryside": 105},
    "Cedar": {"city": 57, "suburbs": 95, "countryside": 228},
}
ON_TIME = {
    "Alder": {"city": 0.93, "suburbs": 0.85, "countryside": 0.64},
    "Birch": {"city": 0.95, "suburbs": 0.89, "countryside": 0.71},
    "Cedar": {"city": 0.97, "suburbs": 0.92, "countryside": 0.78},
}

draw = random.Random(4).random  # the only method with the same numbers in every Python

rows = []
for carrier, zones in ORDERS.items():
    for zone, orders in zones.items():
        for _ in range(orders):
            promised = date(2026, 9, 1) + timedelta(days=int(91 * draw()))
            late = draw() > ON_TIME[carrier][zone]
            days = 1 + int(4 * draw()) if late else -int(3 * draw())
            rows.append([promised, draw(), carrier, zone, promised + timedelta(days=days)])

with open("orders.csv", "w", newline="") as handle:
    writer = csv.writer(handle, lineterminator="\n")
    writer.writerow(["order", "carrier", "zone", "promised", "delivered"])
    for number, (promised, _, carrier, zone, delivered) in enumerate(sorted(rows), start=1001):
        writer.writerow([number, carrier, zone, promised, delivered])
