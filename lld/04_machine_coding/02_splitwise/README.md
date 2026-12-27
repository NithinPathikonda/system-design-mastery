# Machine Coding: Splitwise / Expense Sharing System
**Difficulty**: `Hard` | **Language**: `Python 3.15`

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

## 4. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/02_splitwise/solution.py
```

---

## 5. Follow-Up Interview Questions
1. **Does the greedy algorithm give the fewest payments?**
   Not always. It never needs more than `n - 1` payments for `n` people, but finding the true minimum is NP-hard: it needs groups of people whose balances add up to zero.
2. **Split 100.00 between 3 people. Who pays the extra cent?**
   Work in integer cents, round each share down, and give the leftover cents out by a fixed rule (here the largest remainder, then the name). The shares then always add up to the total.
3. **How would you support editing or deleting an expense?**
   Do not edit balances directly. Keep every expense as a record, add a reversing entry, then add the corrected one. Balances can always be rebuilt from the records, and there is a history to show.
4. **How do you handle several currencies?**
   Keep a separate balance per currency and never add them together. Convert only when people settle, and store the rate that was used.
