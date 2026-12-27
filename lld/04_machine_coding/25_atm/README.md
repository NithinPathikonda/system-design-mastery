# Machine Coding: ATM Machine (State Machine & Cash Dispenser)
**Difficulty**: `SDE-II / SDE-III` | **Language**: `Python 3.15`

---

## The idea
- **Hard part**: keeping physical cash cassettes and remote bank balances in sync when a network debit can time out or the cash dispenser can jam mid-payout.
- **Picture it**: a bank cashier counting notes from fixed cash trays. They verify they can assemble the exact bills before debiting your account, keep the window busy during the transaction, and file a reversal if the tray jams.
- **Key idea**: guard sessions with a strict *ATM state machine* (`PROCESSING` during I/O), plan notes with *backtracking exact-change search* before calling the bank outside the lock, and track unknown debits or failed reversals explicitly.
- **Why the simple way fails**: greedy denomination picking tries to withdraw 600 from one 500 note and three 200 notes, takes 500, and fails on the leftover 100 even though `3 × 200 = 600` is right there.
- **Remember**: "Use backtracking for exact change, reserve notes before debiting outside the lock, and record jams or timeouts instead of wedging the ATM."

---

## 1. Functional Requirements (FR)
- Full ATM session lifecycle via explicit states: `IDLE` -> `CARD_INSERTED` -> `AUTHENTICATED` -> `PROCESSING` -> `AUTHENTICATED` / `IDLE` (plus `OUT_OF_SERVICE` on physical hardware jam).
- Card insertion, PIN verification against a remote `BankBackend` with configurable max PIN retries (card ejected after 3 consecutive failures), and automatic session inactivity expiry.
- Operations for authenticated customers: `check_balance()`, `withdraw(amount, idempotency_key=...)`, `deposit_cash(notes, idempotency_key=...)`, and `eject_card()`.
- Cash cassette inventory tracking and exact-change note dispensing that handles non-greedy denomination combinations (e.g., dispensing `600` as `3 x 200` when cassettes hold `{500: 1, 200: 3}`).
- Idempotent withdrawals and deposits, safe handling of bank network timeouts, automatic debit reversal if the physical dispenser jams, and fault-isolated receipt printing / audit notifications.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- **Atomic session & cassette reservation**: checking authentication, transitioning to `PROCESSING`, and reserving exact bills from the cash cassettes must occur in one locked step so concurrent requests cannot double-allocate notes or overlap transactions on one terminal.
- **No external I/O or hardware calls under lock**: `BankBackend`, `HardwareDispenser`, and `ReceiptPrinter` all execute strictly outside the ATM lock.
- **Safe bank timeout without wedging the ATM**: if `BankBackend.debit()` times out, no cash is dispensed, the reserved bills are returned to the cassette, the `idempotency_key` stays locked in `UNKNOWN` state (`BankOutcomeUnknownError`) to block blind double-debits, and the ATM returns cleanly from `PROCESSING` to `AUTHENTICATED` so later operations and customers are not wedged.
- **Dispenser jam compensation**: if the bank debits successfully and physical dispensing fails, the ATM invokes `BankBackend.reverse_debit()` outside the lock and moves the terminal to `OUT_OF_SERVICE` until technician reset.
- **Fault-isolated receipt printer & listeners**: running out of receipt paper or failing metrics callbacks never fails or reverses a completed cash withdrawal.

---

## 3. Recommended Design Patterns
- **State Machine**: explicit `ATMState` guards prevent out-of-order actions (e.g., withdrawing before PIN entry or inserting a second card mid-session).
- **Strategy / Exact-Change Planner**: `plan_exact_change()` prefers larger denominations first while backtracking cleanly when greedy fails (e.g., `600` from `{500: 1, 200: 3}`).
- **Saga / Compensating Action**: debits are reversed when downstream physical dispensing fails.
- **Observer Pattern**: the receipt printer hook executes lock-free after commit with exception isolation.

---

## 4. Edge Cases to Cover
- Non-greedy exact change: cassettes `{500: 1, 200: 3}`, withdraw `600` succeeds with `{200: 3}` (where naive greedy Chain of Responsibility fails).
- Retrying `withdraw(600, idempotency_key="w-1")` returns the original `WithdrawalReceipt` without debiting the bank or dispensing cash a second time; reusing `"w-1"` with a different amount raises `IdempotencyConflictError`.
- `BankBackend.debit()` raising `TimeoutError`: raises `BankOutcomeUnknownError`, dispenses 0 notes, keeps cassette cash intact, blocks blind retry on `"w-1"`, and restores ATM state to `AUTHENTICATED` so the customer (or next customer) can continue cleanly.
- Session inactivity timeout automatically ejects the card back to `IDLE` so the terminal is ready for the next customer.
- 3 wrong PINs block the card, even if it is ejected and re-inserted between tries (a real bank enforces this centrally).
- A timed-out debit is listed in `unknown_debits()`; `reconcile_debit()` reverses it if the bank did charge, since no cash left the machine.
- Hardware dispenser jam triggers `BankBackend.reverse_debit()` and moves ATM to `OUT_OF_SERVICE` until `reset_after_maintenance()`.
- A timed-out deposit is settled with `retry_credit()`; the caller's retry then returns the same receipt instead of crediting twice.
- A failed reversal stays in `pending_reversals()` until `retry_reversal()` succeeds.
- Receipt printer raising `RuntimeError("paper jam")` does NOT fail the withdrawal or reverse the debit.
- Concurrent withdrawal attempts on the same authenticated session: atomic `PROCESSING` transition prevents overlapping transactions.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `ATMState`, `Card`, `BankBackend`, `HardwareDispenser` protocols | Ask: how should the ATM react if the bank times out or cash jams mid-payout? |
| 10–25 | `plan_exact_change()` with sorted denominations and memoized backtracking | Greedy fails on cases like 600 from `{500: 1, 200: 3}` |
| 25–40 | `insert_card()`, `authenticate()`, session expiry, and `withdraw()` saga | Reserve notes under lock, enter `PROCESSING`, call bank and dispenser outside lock |
| 40–50 | `reconcile_debit()`, `retry_reversal()`, `deposit_cash()`, `retry_credit()` | Never wedge the ATM in `PROCESSING` after a bank timeout |
| 50–60 | Fault-isolated `ReceiptPrinter`, idempotency, and jam/timeout tests | Verify cassette counts stay exact across declines, jams, and timeouts |

| Operation | Cost | Why |
|---|---|---|
| `insert_card()`, `authenticate()`, `check_balance()`, `eject_card()` | O(1) | Dict and state checks plus external bank I/O outside lock |
| `withdraw()` | O(D log D) typical, pseudo-polynomial worst case | `plan_exact_change()` sorts `D` denominations and backtracks with `memo_fail` under lock, then calls bank, dispenser, and printer outside lock |
| `deposit_cash()` | O(D_in log D_in) | Sorts deposited denominations for the idempotency fingerprint, plus external bank credit and printer |
| `retry_reversal()` | O(pending_reversals + idempotency_keys) | Scans `_pending_reversals` and `_idem` to clear the reversed key |
| Memory | O(D + idempotency_keys + pending_reversals + blocked_cards) | Idempotency, blocked-card, and refund records stay in memory |

---

## 6. Follow-Up Interview Questions
1. **Why does a naive Chain of Responsibility (`2000 -> 500 -> 200 -> 100`) fail on real ATMs?**
   Greedy denomination selection fails whenever a larger bill leaves an unmakeable remainder—for example, requesting `600` from `{500: 1, 200: 3}` takes `500` and fails on the leftover `100`, even though `3 x 200` is exact. Backtracking over the small set of denominations finds an exact answer if one exists. It tries larger notes first, which does **not** guarantee the fewest notes (from `400, 300, 100`, `600` comes out as `400+100+100`, not `300+300`); use dynamic programming if you must minimise the count.
2. **Why must the ATM reserve bills *before* calling `BankBackend.debit()`, yet return them on a bank timeout?**
   Reserving bills first ensures you never debit a customer's account for an amount the ATM cannot physically dispense. If `debit()` times out, no physical bills left the dispenser, so returning the logical reservation to the cassette keeps physical and logical cash counts aligned while locking the `idempotency_key` as `UNKNOWN` prevents double-debits during reconciliation.
3. **What if `HardwareDispenser.dispense()` jams *and* `BankBackend.reverse_debit()` also times out?**
   You must NEVER silently swallow the failed reversal or tell the user the funds were restored. Record a pending reversal entry (the code raises `DispenserHardwareError` and lists it in `pending_reversals()` for reconciliation) and put the ATM in `OUT_OF_SERVICE`.
4. **Why should `ReceiptPrinter` failure never fail `withdraw()`?**
   Once the bank debit succeeded and physical cash was handed to the customer, the financial transaction is irreversible. Failing the operation over missing paper would misreport a completed withdrawal (and worse, could trigger a bogus reversal).

---

## 7. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/25_atm/solution.py
```

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class ATMMachine {
        +insert_card(card)
        +authenticate(pin)
        +check_balance() int
        +withdraw(amount, idempotency_key) WithdrawalReceipt
        +deposit_cash(notes, idempotency_key) DepositReceipt
        +eject_card() Card
        +reconcile_debit(tx_id, bank_tx_id)
        +retry_reversal(tx_id) bool
        +reset_after_maintenance(refill_cassettes)
    }
    class BankBackend {
        <<interface>>
        +verify_pin(card_number, pin) bool
        +get_balance(card_number) int
        +debit(tx_id, card_number, amount) BankResponse
        +credit(tx_id, card_number, amount) BankResponse
        +reverse_debit(bank_tx_id, amount) bool
    }
    class HardwareDispenser {
        <<interface>>
        +dispense(notes)
    }
    class Card {
        +str card_number
    }
    class _IdemRecord {
        +tuple fingerprint
        +str status
    }
    class WithdrawalReceipt {
        +str tx_id
        +int amount
        +Mapping notes_dispensed
    }
    class BankResponse {
        +bool ok
        +str bank_tx_id
    }
    ATMMachine --> BankBackend
    ATMMachine --> HardwareDispenser
    ATMMachine --> Card : current
    ATMMachine "1" *-- "many" _IdemRecord : by key
    ATMMachine ..> WithdrawalReceipt : returns
    BankBackend ..> BankResponse
```

### States of the machine
```mermaid
stateDiagram-v2
    [*] --> IDLE
    IDLE --> CARD_INSERTED: insert_card()
    CARD_INSERTED --> PROCESSING: authenticate()
    PROCESSING --> AUTHENTICATED: correct pin, or a transaction ends
    PROCESSING --> CARD_INSERTED: wrong pin, or no answer to the pin check
    PROCESSING --> IDLE: too many wrong pins
    AUTHENTICATED --> PROCESSING: withdraw(), deposit_cash() or check_balance()
    CARD_INSERTED --> IDLE: eject_card() or session timeout
    AUTHENTICATED --> IDLE: eject_card() or session timeout
    PROCESSING --> OUT_OF_SERVICE: the dispenser jams
    OUT_OF_SERVICE --> IDLE: reset_after_maintenance()
```

### Withdrawing cash
```mermaid
sequenceDiagram
    actor U as Customer
    participant A as ATMMachine
    participant B as BankBackend
    participant D as HardwareDispenser
    U->>A: withdraw(amount, key)
    Note over A: lock, plan the notes, reserve them, PROCESSING, unlock
    A->>B: debit(tx_id, card, amount)
    alt declined or no answer
        B--xA: refused or timeout
        Note over A: put the notes back. No answer: reconcile_debit() later
        A--xU: error, no cash given
    else debited
        B-->>A: ok
        A->>D: dispense(notes)
        alt cash given
            D-->>A: ok
            A-->>U: WithdrawalReceipt
        else jam
            D--xA: error
            A->>B: reverse_debit(bank_tx_id, amount)
            Note over A: OUT_OF_SERVICE. If the reversal fails, it is kept to retry
            A--xU: DispenserHardwareError
        end
    end
```

**Say while drawing:** PROCESSING blocks every other action while the machine waits for the bank without holding the lock.
