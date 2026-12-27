# Machine Coding: Digital Wallet & Double-Entry Ledger
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15`

---

## The idea
- **Hard part**: moving money between accounts under concurrency without deadlocks, double charges, or lost funds when an external bank call times out.
- **Picture it**: a double-entry accounting book. Every transfer writes one debit line and one matching credit line under a receipt number, so the book always sums to zero and a duplicate form never pays twice.
- **Key idea**: acquire per-account locks in *sorted account-ID order* to avoid deadlocks, write balanced *double-entry ledger* rows, and hold payout funds while calling the bank outside all locks until reconciliation confirms timeouts.
- **Why the simple way fails**: locking source then destination lets `A -> B` and `B -> A` deadlock on 2 threads, and refunding a timed-out 50-dollar bank payout lets the user spend money the bank already sent.
- **Remember**: "Lock accounts in sorted ID order, record balanced double-entry rows in integer minor units, and hold funds on bank timeouts until reconciled."

---

## 1. Functional Requirements (FR)
- Create multi-currency user wallets storing balances strictly in integer minor units (cents/paise).
- Support `deposit()` (top-up from bank), atomic peer-to-peer `transfer()` between same-currency wallets, and `withdraw_to_bank()` with hold-then-settle semantics.
- Maintain an append-only double-entry ledger where every committed transaction produces balanced debit and credit entries summing to `0` per currency.
- Support statement queries (`statement(account_id)`) and balance conservation verification (`verify_ledger_invariant(currency)`).
- Enforce idempotency keys on deposits, transfers, and withdrawals so retried requests never double-transfer or double-charge.
- Emit transaction notifications to observers (webhooks, receipts, metrics) without letting observer errors fail or roll back financial commits.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- **Deadlock-free concurrency**: peer-to-peer transfers acquire per-account locks in canonical sorted `account_id` order (`min(src, dst)` then `max(src, dst)`), and the ledger lock is strictly a leaf lock, making circular wait impossible even under heavy opposing `A -> B` and `B -> A` traffic.
- **No external or user code under lock**: `BankGateway` calls and `WalletListener` notifications run strictly outside all locks.
- **Safe timeout handling on bank payouts**: when `BankGateway.payout()` times out, funds stay reserved in `held_minor` (cannot be double-spent) and the idempotency key stays locked in `UNKNOWN` state until `reconcile_withdrawal()` confirms whether the bank paid out.
- **Atomic check-and-debit**: verifying sufficient available balance and deducting/holding funds always occur in a single locked step.
- **Zero floating-point arithmetic**: every balance, hold, and ledger amount is an integer in minor units.

---

## 3. Recommended Design Patterns
- **Double-Entry Bookkeeping (Ledger Pattern)**: immutable, balanced debit/credit entries paired with system clearing accounts (`SYSTEM_BANK:<currency>`).
- **Ordered Lock Acquisition**: canonical lock ordering eliminates deadlocks between concurrent opposing transfers.
- **Hold-and-Settle State Machine**: `IN_PROGRESS` -> `COMPLETED` / `UNKNOWN` -> reconciled for external bank rails.
- **Observer Pattern**: lock-free, fault-isolated listeners notified after commit.

---

## 4. Edge Cases to Cover
- Concurrent opposing transfers (`A -> B` and `B -> A` across 40 threads): zero deadlocks, total balance across `A + B` is strictly conserved, and every ledger entry sums to `0`.
- Retrying `transfer(..., idempotency_key="tx-1")` returns the original `TransactionReceipt` without moving money twice; reusing `"tx-1"` with a different amount or recipient raises `IdempotencyConflictError`.
- Self-transfer (`src == dst`), negative/zero/bool amounts, and cross-currency transfers are rejected cleanly.
- Bank payout timeout raises `BankOutcomeUnknownError`, keeps `amount_minor` held in `held_minor` (preventing double-spend of those funds), blocks blind retry on the same `idempotency_key`, and still allows spending the remaining available balance.
- `reconcile_withdrawal(tx_id, actually_paid=False)` releases `held_minor` back to available; `actually_paid=True` settles the hold and posts the balanced ledger entries.
- A timed-out deposit is settled with `reconcile_deposit(tx_id, actually_pulled)`, so money taken from the bank is never lost.
- Listener throwing `RuntimeError` during `transfer()` or `deposit()` is isolated and does not fail the transaction.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `_Account` (`available_minor`, `held_minor`, `lock`), `LedgerEntry`, exceptions | Ask: how should we handle bank timeouts and concurrent A→B / B→A transfers? |
| 10–25 | `create_account()`, `deposit()`, `transfer()` with sorted per-account locks | Lock accounts in sorted ID order so opposite transfers can never deadlock |
| 25–40 | `_append_double_entry()`, `statement()`, `verify_ledger_invariant()` | Every transaction writes a balanced debit and credit summing to zero |
| 40–50 | `withdraw_to_bank()` (hold-then-settle), `reconcile_withdrawal()`, `reconcile_deposit()` | Keep funds in `held_minor` across external bank calls and timeouts |
| 50–60 | Idempotency keys, fault-isolated listeners, deadlock and timeout tests | Run 20 opposite transfers concurrently and assert ledger sums to zero |

| Operation | Cost | Why |
|---|---|---|
| `create_account()`, `get_account()` | O(1) | Direct dictionary lookup and per-account lock |
| `deposit()`, `transfer()`, `withdraw_to_bank()`, `reconcile_*()` | O(1 + listeners) | Lock-ordered balance update, 2 ledger appends, external bank call outside locks, and copying/notifying listeners |
| `statement()` or `verify_ledger_invariant()` | O(E) | Linear scan over all `E` ledger entries under `_ledger_lock` |
| Memory | O(accounts + E + idempotency_keys + listeners) | Append-only `_ledger` and `_idem` grow with every transaction |

---

## 6. Follow-Up Interview Questions
1. **Why use double-entry ledger rows instead of just updating a `balance` column?**
   A single mutable `balance` column cannot prove *why* a balance changed or detect silent corruption. An append-only double-entry ledger provides a complete audit trail where the sum of all entries in a currency must always equal zero, making discrepancies immediately detectable during reconciliation.
2. **Why move withdrawal funds into `held_minor` before calling the bank gateway outside the lock?**
   Holding the account lock during a 5-second bank API call blocks all transfers into/out of that account. Moving funds to `held_minor` under the lock takes microseconds, prevents double-spending the in-flight amount, and frees the lock while the bank call runs.
3. **How do you prevent deadlocks when `A` transfers to `B` at the exact same moment `B` transfers to `A`?**
   Always lock the two accounts in a total order (`sorted([src_id, dst_id])`). Both threads acquire `A.lock` first and `B.lock` second, breaking the circular-wait condition required for deadlock.
4. **How would you handle hot merchant accounts (e.g., 10,000 payments/second into one account) in a real database?**
   Single-row locking on the merchant account becomes a contention bottleneck. Shard the merchant account into `N` sub-accounts (e.g. `merchant_0..merchant_15`) for incoming credits, or buffer credits into an append-only ledger/outbox and periodically sweep/aggregate into the master balance.

---

## 7. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/22_digital_wallet/solution.py
```

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class DigitalWalletService {
        +create_account(account_id, currency) AccountSnapshot
        +deposit(account_id, amount_minor, idempotency_key) TransactionReceipt
        +transfer(from_account_id, to_account_id, amount_minor, idempotency_key) TransactionReceipt
        +withdraw_to_bank(account_id, amount_minor, bank_ref, idempotency_key) TransactionReceipt
        +reconcile_deposit(tx_id, actually_pulled) TransactionReceipt
        +reconcile_withdrawal(tx_id, actually_paid) TransactionReceipt
        +statement(account_id) list
    }
    class BankGateway {
        <<interface>>
        +pull_funds(tx_id, account_id, amount_minor, currency) BankResult
        +payout(tx_id, account_id, amount_minor, currency, bank_ref) BankResult
    }
    class _Account {
        +int available_minor
        +int held_minor
        +Lock lock
    }
    class LedgerEntry {
        +str tx_id
        +str account_id
        +int delta_minor
    }
    class _IdemRecord {
        +tuple fingerprint
        +IdemStatus status
    }
    class _PendingWithdrawal {
        +str tx_id
        +int amount_minor
    }
    class TransactionReceipt {
        +str tx_id
        +TxKind kind
        +int amount_minor
    }
    DigitalWalletService --> BankGateway
    DigitalWalletService "1" *-- "many" _Account : one lock each
    DigitalWalletService "1" *-- "many" LedgerEntry : append only
    DigitalWalletService "1" *-- "many" _IdemRecord : by key
    DigitalWalletService "1" *-- "many" _PendingWithdrawal
    DigitalWalletService ..> TransactionReceipt : returns
```

### Withdrawing to a bank
```mermaid
sequenceDiagram
    actor U as User
    participant W as DigitalWalletService
    participant B as BankGateway
    U->>W: withdraw_to_bank(account, amount, bank_ref, key)
    Note over W: claim the key
    Note over W: lock account, move money from available to held, unlock
    W->>B: payout(tx_id, amount)
    alt paid
        B-->>W: ok
        Note over W: lock account, remove the held money, write two ledger entries, unlock
        W-->>U: TransactionReceipt
    else declined
        B-->>W: refused
        Note over W: lock account, held back to available, unlock, free the key
        W--xU: BankDeclinedError
    else no answer
        B--xW: timeout
        Note over W: the money stays held, the key is UNKNOWN
        W--xU: BankOutcomeUnknownError
        Note over W: later, reconcile_withdrawal(tx_id, paid or not)
    end
```

**Say while drawing:** Held money cannot be spent twice while the bank decides. Every completed movement writes two ledger entries that add up to zero.
