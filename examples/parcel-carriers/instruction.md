`/app/data/orders.csv` lists the parcels that an online shop sent in the autumn of 2026: the carrier, the zone of the address, the promised date and the date of delivery. A parcel is on time if it arrived on the promised date or earlier.

The shop wants to know which carrier is the most punctual, but each one had its own mix of zones. For each carrier, report how many parcels it delivered, and the on-time rate it would have had with the mix of zones of all the parcels together and its own rate in each zone.

Write `/app/carriers.csv`, a CSV file with the header `carrier,orders,on_time_rate` and one row per carrier, in any order:

- `carrier` (text): the name of the carrier, as in the data. It must match exactly.
- `orders` (integer): how many parcels it delivered. It must match exactly.
- `on_time_rate` (number): that on-time rate, as a fraction between 0 and 1. It must be within 0.001 of the correct value.
