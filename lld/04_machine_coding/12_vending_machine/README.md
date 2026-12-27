# Machine Coding: Vending Machine System
**Difficulty**: `Medium` | **Language**: `Python 3.15`

---

## The idea
- **Hard part**: Never keep the money without giving the product *and* the right change.
- **Picture it**: A careful market seller. Before handing over anything, they look at three things: is it in stock, did you pay enough, and are there coins for your change? If one answer is no, nothing moves, and you can have your money back.
- **Key idea**: In the *State pattern*, each state allows only certain actions, so nobody can choose a product before paying. All checks come first, and only then do stock and money change.
- **Why the simple way fails**: Drop the product and count the change afterwards. A product costs 7, the customer pays with a 10, and the machine has no small coins. The product is gone, and the machine cannot return 3.
- **Remember**: "Check stock, money and change before moving anything."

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

## 4. Edge Cases to Cover
- Not enough change: the sale is refused *before* the product drops.
- Money is not lost after an error. The customer can add more, choose again or cancel.
- Cancel gives back the same coins that were put in, so it never needs change.
- Cancel with no money, an unknown code or a coin of 3 is refused.
- The last item in the whole machine is sold: it says "sold out" and takes no more coins.
- The change given matches a brute-force search for limited coins.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `Product`, coins as a map, questions | Ask: which coins, and does the machine have limited change? |
| 10–25 | `State` base class that refuses everything | Each state opens only what it allows |
| 25–40 | `select()` | Stock, money, change: check all three before moving anything |
| 40–50 | `make_change()` | Largest first works because each coin divides the next one |
| 50–60 | Restock, cancel, tests | The cash total must be right after every test |

| Operation | Cost | Why |
|---|---|---|
| Insert | O(coin types) | Four coin types here |
| Select or cancel | O(coin types + products) | Afterwards it checks if anything is left to sell |

---

## 6. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/12_vending_machine/solution.py
```

---

## 7. Follow-Up Interview Questions
1. **When does greedy change fail?**
   When coins do not divide each other. With coins 1, 3 and 4, greedy makes 6 as 4+1+1 but 3+3 is better. Here each coin divides the next, so greedy works even with limited stock. Otherwise use dynamic programming.
2. **The machine cannot give exact change. What should happen?**
   Refuse the sale before dispensing, keep the money inserted, and let the customer choose another product or cancel. Never take the money first.
3. **Why does a refund return the same coins?**
   Those exact coins are certainly in the machine, so a refund can never fail for lack of change.
4. **The motor jams after payment. How would you extend this?**
   Do not finish the sale until a sensor sees the product drop. If it does not, refund, mark that slot out of order and report it.

---

## 8. Diagrams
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
