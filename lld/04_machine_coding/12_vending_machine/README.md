# Machine Coding: Vending Machine System
**Difficulty**: `Medium` | **Language**: `Python 3.15`

---

## 1. Functional Requirements (FR)
- Select product by item code.
- Insert coins/cash (1, 5, 10, 20).
- Dispense item and return optimal change.
- Cancel transaction and refund inserted money.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- State Pattern (IdleState, HasMoneyState, DispenseState, SoldOutState).
- Greedy change dispensing algorithm.

---

## 3. Recommended Design Patterns
- State: every state allows only its own actions
- Greedy change, which is correct for these coins only
- One re-entrant lock around each customer action

---

## 4. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/12_vending_machine/solution.py
```

---

## 5. Follow-Up Interview Questions
1. **When does greedy change fail?**
   When coins do not divide each other. With coins 1, 3 and 4, greedy makes 6 as 4+1+1 but 3+3 is better. Here each coin divides the next, so greedy works even with limited stock. Otherwise use dynamic programming.
2. **The machine cannot give exact change. What should happen?**
   Refuse the sale before dispensing, keep the money inserted, and let the customer choose another product or cancel. Never take the money first.
3. **Why does a refund return the same coins?**
   Those exact coins are certainly in the machine, so a refund can never fail for lack of change.
4. **The motor jams after payment. How would you extend this?**
   Do not finish the sale until a sensor sees the product drop. If it does not, refund, mark that slot out of order and report it.

---

## 6. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class VendingMachine {
        +insert(coin) int
        +select(code) Purchase
        +cancel() Coins
        +restock(product, quantity)
    }
    class State {
        +insert(machine, coin) State
        +select(machine, code) Purchase
        +cancel(machine) Coins
    }
    class IdleState {
        +insert(machine, coin) State
    }
    class HasMoneyState {
        +insert(machine, coin) State
        +select(machine, code) Purchase
        +cancel(machine) Coins
    }
    class DispensingState
    class SoldOutState
    class Product {
        +str code
        +int price
    }
    class Purchase {
        +Product product
        +Coins change
    }
    VendingMachine --> State : current
    State <|-- IdleState
    State <|-- HasMoneyState
    State <|-- DispensingState
    State <|-- SoldOutState
    VendingMachine "1" o-- "many" Product
    VendingMachine ..> Purchase : returns
```

### States of the machine
```mermaid
stateDiagram-v2
    state "Sold out" as SoldOut
    state "Has money" as HasMoney
    [*] --> SoldOut
    SoldOut --> Idle: restock()
    Idle --> HasMoney: insert()
    HasMoney --> HasMoney: insert(), or select() refused
    HasMoney --> Idle: cancel(), same coins back
    HasMoney --> Dispensing: select() with stock, money and change
    Dispensing --> Idle: product given, stock left
    Dispensing --> SoldOut: product given, nothing left
```

**Say while drawing:** The base state refuses everything and each state opens only what it allows. A refused selection keeps the money in, so the customer can choose again.
