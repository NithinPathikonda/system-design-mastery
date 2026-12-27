# Machine Coding: Splitwise / Expense Sharing System
**Difficulty**: `Hard` | **Language**: `Python 3.15`

---

## The idea
- **Hard part**: Many small debts between friends, and every cent must add up.
- **Picture it**: A notebook on a trip, with one page for each pair of friends. A page shows only one number: who owes whom, and how much. If Ann owes Bob 30 and Bob owes Ann 10, the page says "Ann owes Bob 20".
- **Key idea**: Count in whole cents, and give leftover cents to somebody by a fixed rule. To suggest fewer payments, look only at each person's total, and let the one who owes most pay the one who is owed most.
- **Why the simple way fails**: Divide 100.00 by three and round: 33.33 for each makes 99.99, and one cent has vanished. The right split is 33.34, 33.33 and 33.33.
- **Remember**: "Shares must add up exactly to the total, and simplifying only suggests payments. It never changes a balance."

---

## 1. Functional Requirements (FR)
- Users can add expenses and split with other group members.
- Support EQUAL, EXACT, and PERCENTAGE split types.
- View balances (who owes whom how much).

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- Validation: Percentage split must equal 100%, exact amounts must equal total.
- Debt simplification with a greedy algorithm: at most `n - 1` payments for `n` people.

---

## 3. Recommended Design Patterns
- Strategy: `EqualSplit`, `ExactSplit` and `PercentSplit` turn a total into shares
- Heaps: the greedy simplification always matches the largest debtor and creditor
- Client-supplied IDs make retries of expenses and settlements safe

---

## 4. Edge Cases to Cover
- 100.00 split by three gives 33.34, 33.33 and 33.33, and the sum is exact for any total.
- Percentages that make 99, a negative share or `NaN` are refused.
- A custom split rule returns wrong shares: the book checks the sum itself and refuses it.
- An unknown user in the middle of an expense changes no balance at all.
- Repeating an expense id is refused, but a *failed* expense does not use up its id.
- Paying back more than is owed is refused.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `Payment`, errors, money as integers | Ask: one group or many? Is simplifying debts required? |
| 10–25 | `EqualSplit`, `ExactSplit`, `PercentSplit` | Shares must always add up to the total |
| 25–40 | `add_expense()` and a balance per pair | Check everything, then change |
| 40–50 | `simplify()` with two heaps | Largest debtor pays largest creditor |
| 50–60 | `settle()`, retries, questions | The client sends the id, so a retry is safe |

| Operation | Cost | Why |
|---|---|---|
| Add an expense | O(p log p) | For `p` people: the leftover cents need a sort |
| Simplify | O(d log d) | It sorts the `d` debts. The heaps then give at most `n − 1` payments |

---

## 6. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/02_splitwise/solution.py
```

---

## 7. Follow-Up Interview Questions
1. **Does the greedy algorithm give the fewest payments?**
   Not always. It never needs more than `n - 1` payments for `n` people, but finding the true minimum is NP-hard: it needs groups of people whose balances add up to zero.
2. **Split 100.00 between 3 people. Who pays the extra cent?**
   Work in integer cents, round each share down, and give the leftover cents out by a fixed rule (here the largest remainder, then the name). The shares then always add up to the total.
3. **How would you support editing or deleting an expense?**
   Do not edit balances directly. Keep every expense as a record, add a reversing entry, then add the corrected one. Balances can always be rebuilt from the records, and there is a history to show.
4. **How do you handle several currencies?**
   Keep a separate balance per currency and never add them together. Convert only when people settle, and store the rate that was used.

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class ExpenseBook {
        +add_user(user)
        +add_expense(expense_id, paid_by, total, split)
        +settle(settlement_id, payer, receiver, amount)
        +debts() list
        +simplify() list
    }
    class SplitStrategy {
        <<interface>>
        +shares(total) Mapping
    }
    class EqualSplit {
        +shares(total) Mapping
    }
    class ExactSplit {
        +shares(total) Mapping
    }
    class PercentSplit {
        +shares(total) Mapping
    }
    class Payment {
        +str payer
        +str receiver
        +int amount
    }
    SplitStrategy <|.. EqualSplit
    SplitStrategy <|.. ExactSplit
    SplitStrategy <|.. PercentSplit
    ExpenseBook ..> SplitStrategy : uses
    ExpenseBook ..> Payment : returns
```

### Adding an expense
```mermaid
sequenceDiagram
    participant C as Client
    participant B as ExpenseBook
    participant S as SplitStrategy
    C->>B: add_expense(e1, ann, 3000, split)
    B->>S: shares(3000)
    S-->>B: who owes how much
    Note over B: shares must add up to the total
    Note over B: lock
    alt unknown user or repeated ID
        B--xC: error, nothing changed
    else all checks pass
        Note over B: save the ID, update each pair
        B-->>C: done
    end
    Note over B: unlock
```

**Say while drawing:** Every check comes before the first change, so an error can never leave half an expense behind.
