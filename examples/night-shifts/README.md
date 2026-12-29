# night-shifts

Hours worked by the crews of an invented bakery, from its time clock

**The trap.** The clocks went from 2:00 to 3:00 on 8 March, so the night crew worked an hour less than the clock times suggest. Adding the time zone to both times looks like the cure, but Python ignores the zone when it subtracts two times that have the same one.
