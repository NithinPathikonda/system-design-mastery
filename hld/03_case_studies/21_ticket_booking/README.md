# System Design: Event Ticket Booking (Ticketmaster)
**Difficulty**: `SDE-III Bar Raiser`

## Prompt
> "Design an event ticket booking platform that sells out a 50,000-seat stadium concert with 500,000 concurrent fans hitting the on-sale at the same second, with zero double-bookings and bounded seat holds."

## Try it first (45 min)
1. How do you protect the database and checkout service when 500,000 fans arrive at T=0 for a 50,000-seat venue?
2. How do you atomically hold 4 contiguous seats for 8 minutes without deadlocks or double-booking, and what happens when a hold expires?
3. A buyer clicks "Pay" with 2 seconds left on their hold and the payment gateway times out. Should you release the seats immediately?
4. How do you serve a live interactive seat map to thousands of concurrent buyers without overloading the primary booking database?

Then compare with [design.md](./design.md).
