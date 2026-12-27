# Machine Coding: Library Management System
**Difficulty**: `SDE-III` | **Language**: `Python 3.15` (standard library only)

---

## 1. Functional Requirements (FR)
- Manage a book catalog (`Book` by ISBN) separate from physical inventory (`BookCopy` by unique barcode).
- Search books by title, author, or subject (case-insensitive substring match).
- Register members with per-member borrow limits (`max_books`) and unpaid fine limits (`max_unpaid_fine_minor`).
- Checkout, renew (when not overdue, within renewal cap, and with no waitlist), and return copies with overdue fine calculation.
- Maintain a FIFO reservation waitlist per ISBN: returning a copy automatically reserves it for the next waiting member with a pickup TTL, and missed pickups expire lazily to promote the next member.
- Mark copies lost, and close a membership (`deactivate_member`) once no book is on loan.
- Pay unpaid fines via an optional `FinePaymentGateway` with idempotency keys and timeout reconciliation.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- **Atomic copy claiming**: concurrent checkouts for the last copy of an ISBN grant it to strictly one member.
- **No locks across caller/external code**: `FineStrategy`, `FinePaymentGateway`, and `LibraryListener`s all run strictly outside `self._lock`.
- **Safe reservation handoff**: another member can never steal a `RESERVED` copy while the hold is still active; expired holds promote the next waiting member automatically.
- **Unknown fine payment safety**: a gateway timeout during `pay_fine()` blocks that part of the fine (`paying_minor`) until `reconcile_fine_payment()` confirms whether money moved. A second payment, even with a new key, cannot charge it again.

---

## 3. Recommended Design Patterns
- **Catalog vs. Copy Separation**: `Book` holds shared bibliographic metadata; `_CopyRecord` tracks per-copy lifecycle state (`AVAILABLE`, `LOANED`, `RESERVED`, `LOST`).
- **Strategy**: pluggable `FineStrategy` (`DailyFineStrategy`) for overdue fee policies.
- **Observer**: `LibraryEvent` notifications (`CHECKED_OUT`, `RETURNED`, `RESERVATION_READY`, `FINE_PAID`) dispatched outside locks with error isolation.
- **FIFO Queue + Lazy Expiry**: `deque` waitlist paired with timestamp expiry checks on every read/checkout/reserve.

---

## 4. Edge Cases to Cover
1. Two members racing for the single physical copy of an ISBN -> exactly one succeeds.
2. Returning a book with a non-empty waitlist immediately moves the copy to `RESERVED` for the head of the queue; another member attempting checkout is rejected.
3. When the reserved member misses `reservation_hold_s`, lazy expiry promotes the next waiting member without a background thread.
4. Renewal is denied if the loan is overdue, hit `max_renewals`, or anyone is waiting in the waitlist.
5. Overdue fines exceeding `max_unpaid_fine_minor` block new checkouts until paid; fine payment timeout is resolved via `reconcile_fine_payment()`.
6. Invalid inputs (`bool`, `NaN`, duplicate ISBN/barcode/reservation, paying more than owed) raise domain errors without mutating state.
7. A refused request can still expire an old hold and promote the next member, so that member's notification must be sent anyway.
8. A copy marked lost while held: its member goes back to the front of the waitlist. If the hold had already expired, nobody may be told that the lost copy is ready.

---

## 5. Follow-Up Interview Questions
1. **Why separate `Book` (ISBN) from physical `BookCopy` (barcode)?**
   A library often owns ten copies of the same title, each with its own shelf location, loan history, damage/loss status, and active borrower. Keeping metadata on `Book` avoids duplicating title/author across copies while letting each `BookCopy` transition independently between `AVAILABLE`, `LOANED`, `RESERVED`, and `LOST`.
2. **Why does `return_book()` compute the fine outside `self._lock`, and how does it handle a concurrent duplicate return?**
   `FineStrategy` is caller-supplied code that might be slow or raise an exception, so running it outside the lock keeps the library responsive and leaves state untouched if the strategy fails. Upon re-acquiring `self._lock`, `return_book()` re-verifies `copy_rec.status is CopyStatus.LOANED and copy_rec.current_loan_id == loan_id` so a concurrent return becomes a safe idempotent no-op instead of double-charging fines or double-popping the waitlist.
3. **What happens if a member in the waitlist is deactivated before a copy is returned?**
   `deactivate_member()` removes them from every waitlist and gives any held copy to the next member. As a second safety net, `_assign_to_waitlist_if_any_locked()` skips inactive members, so a hold is never wasted on someone who cannot check out the book.
4. **How would you scale catalog search across 5 million books in production?**
   Keep authoritative copy/loan/waitlist state in a relational database (indexed by `barcode` and `isbn` with row locks on `book_copies`), and stream catalog mutations via CDC/outbox into an inverted search index (OpenSearch/Elasticsearch) supporting tokenized prefix/fuzzy queries on title, author, and subject.

---

## 6. Practise, Then Compare
Try implementing the service yourself first, then compare with [solution.py](./solution.py).

```bash
python3 lld/04_machine_coding/27_library_management/solution.py
```

---

## 7. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class LibraryService {
        +add_book(book)
        +add_copy(isbn, barcode) BookCopySnapshot
        +register_member(member_id, name, max_books) MemberSnapshot
        +search(title, author, subject) list
        +checkout(member_id, isbn, barcode, idempotency_key) Loan
        +return_book(barcode) Loan
        +renew(loan_id) Loan
        +mark_lost(barcode) BookCopySnapshot
        +reserve_book(member_id, isbn) int
        +cancel_reservation(member_id, isbn) bool
        +deactivate_member(member_id) MemberSnapshot
        +pay_fine(member_id, amount_minor, idempotency_key) MemberSnapshot
        +reconcile_fine_payment(payment_id, actually_paid) MemberSnapshot
    }
    class Book {
        +str isbn
        +str title
        +str author
        +str subject
    }
    class _CopyRecord {
        +str barcode
        +str isbn
        +CopyStatus status
        +str reserved_for
        +float hold_expires_at
        +snapshot() BookCopySnapshot
    }
    class _MemberRecord {
        +str member_id
        +int max_books
        +int unpaid_fine_minor
        +int paying_minor
        +bool active
        +snapshot() MemberSnapshot
    }
    class _LoanRecord {
        +str loan_id
        +str barcode
        +float due_at
        +int fine_minor
        +int renewals
        +snapshot() Loan
    }
    class FineStrategy {
        <<interface>>
        +calculate_minor(due_at, returned_at) int
    }
    class DailyFineStrategy {
        +calculate_minor(due_at, returned_at) int
    }
    class FinePaymentGateway {
        <<interface>>
        +charge(payment_id, member_id, amount_minor) PaymentResult
    }
    LibraryService "1" *-- "many" Book
    LibraryService "1" *-- "many" _CopyRecord
    LibraryService "1" *-- "many" _MemberRecord
    LibraryService "1" *-- "many" _LoanRecord
    LibraryService --> FineStrategy
    FineStrategy <|.. DailyFineStrategy
    LibraryService --> FinePaymentGateway
```

### States of a book copy
```mermaid
stateDiagram-v2
    [*] --> AVAILABLE: add_copy() with empty waitlist
    [*] --> RESERVED: add_copy() with waiting member
    AVAILABLE --> LOANED: checkout()
    AVAILABLE --> RESERVED: reserve_book()
    RESERVED --> LOANED: checkout() by holder
    RESERVED --> AVAILABLE: hold given up or expired, empty waitlist
    RESERVED --> RESERVED: hold given up or expired, next member
    LOANED --> AVAILABLE: return_book() with empty waitlist
    LOANED --> RESERVED: return_book() with waiting member
    AVAILABLE --> LOST: mark_lost()
    RESERVED --> LOST: mark_lost()
    LOANED --> LOST: mark_lost()
```

**Say while drawing:** Separating `Book` from `_CopyRecord` lets each physical copy track its own state and hold timer. Returning a loaned copy hands it directly to the head of the ISBN's FIFO waitlist as `RESERVED`, and expired pickup holds promote the next waiting member lazily.
