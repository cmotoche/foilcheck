`/app/data/shifts.csv` comes from the time clock of a bakery in Chicago and covers four weeks of 2026, one row per shift. `clock_in` and `clock_out` are the date and the time that the clock on the wall showed. When `clock_out` is empty, somebody forgot to clock out.

Leave out the shifts without a `clock_out`. For all the others together, report how many there are and how many hours people worked in them.

Write `/app/totals.json`, a JSON object with these keys:

- `shifts` (integer): how many shifts have a `clock_out`. It must match exactly.
- `hours` (number): the hours worked in those shifts. It must be within 0.01 of the correct value.
