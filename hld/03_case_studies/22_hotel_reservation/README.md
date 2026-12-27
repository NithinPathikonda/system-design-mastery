# System Design: Hotel Reservation System (Booking.com)
**Difficulty**: `SDE-III`

## Prompt
> "Design a global hotel reservation system supporting 500,000 hotels, 100 million daily availability searches, and 500,000 daily multi-night bookings with zero unintended overbooking and support for controlled overbooking."

## Try it first (45 min)
1. Why should inventory be tracked by `(hotel_id, room_type_id, date)` counts rather than assigning physical room numbers (e.g., Room 304) at booking time?
2. How do you reserve a 4-night stay atomically without double-booking or deadlocking against another guest booking overlapping dates?
3. How do you handle a 200:1 read-to-write ratio where guests filter by city, dates, and price without hammering the transactional booking database?
4. How do you model dynamic nightly rates, intentional 10% overbooking, and date-change modifications safely?

Then compare with [design.md](./design.md).
