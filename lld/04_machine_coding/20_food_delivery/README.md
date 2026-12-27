# Machine Coding: Food Delivery Platform (Swiggy / DoorDash)
**Difficulty**: `SDE-III Bar Raiser` | **Language**: `Python 3.15`

---

## The idea
- **Hard part**: coordinating stock, external payments, and courier assignment when a payment can time out and two orders want the same courier.
- **Picture it**: a bakery order ticket stamped at each stage—ordered, baking, out with cyclist, delivered. Once the cyclist rides off you cannot cancel, and one cyclist never carries two tickets at once.
- **Key idea**: reserve stock under a lock, call the *payment gateway* and *courier selector* outside the lock, mark timeouts as `PAYMENT_UNKNOWN` for later reconciliation, and re-verify courier state atomically before claiming.
- **Why the simple way fails**: treating a 5-second payment timeout as a failure restocks 2 burgers and lets the customer retry—double-charging 20 dollars when the first payment actually succeeded on the gateway.
- **Remember**: "Keep external payment and courier selection outside the lock, never treat a timeout as a decline, and re-check state before committing."

---

## 1. Functional Requirements (FR)
- Manage restaurants with locations, menus, integer minor-unit prices, and limited per-item stock.
- Place orders atomically: reserve restaurant inventory, charge payment through a gateway, and move the order through a strict lifecycle (`PAYMENT_PENDING` -> `CONFIRMED` -> `PREPARING` -> `READY_FOR_PICKUP` -> `PICKED_UP` -> `DELIVERED`).
- Handle ambiguous payment timeouts without double charging or premature restocking (`PAYMENT_UNKNOWN` + explicit `reconcile_payment()`).
- Assign an available courier using a pluggable `CourierSelectionStrategy` (e.g., nearest available courier), preventing double assignment under concurrency.
- Support pre-pickup cancellation with refund handling (marking `REFUND_PENDING` if the refund gateway times out instead of pretending the refund succeeded).
- Emit order status events to observers (customer notifications, metrics) without failing primary order actions.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- **Atomic stock & courier claims**: checking stock availability and reserving quantities, or checking courier `AVAILABLE` status and assigning `current_order_id`, must each execute inside one locked step.
- **No external or user code under lock**: `PaymentGateway`, `CourierSelectionStrategy`, and `OrderListener` callbacks run strictly outside the service lock.
- **Idempotent order placement**: retrying `place_order(..., idempotency_key=...)` returns the existing `Order` without charging or deducting stock twice; reusing the key with different items raises `IdempotencyConflictError`.
- **Safe timeout semantics**: a `TimeoutError` from `PaymentGateway.charge()` transitions the order to `PAYMENT_UNKNOWN` while keeping inventory reserved and the idempotency key locked until `reconcile_payment()` settles it.
- **Fault-isolated notifications**: observer exceptions never fail or roll back order placement or state transitions.

---

## 3. Recommended Design Patterns
- **State Machine**: explicit `OrderState` transitions (`PAYMENT_PENDING`, `PAYMENT_UNKNOWN`, `CONFIRMED`, `PREPARING`, `READY_FOR_PICKUP`, `PICKED_UP`, `DELIVERED`, `CANCELLING`, `CANCELLED`, `REFUND_PENDING`, `FAILED`).
- **Strategy Pattern**: `CourierSelectionStrategy` (`NearestCourierStrategy`) selects among available couriers outside the lock, with atomic re-validation on commit.
- **Observer Pattern**: status listeners notified lock-free after state commits.

---

## 4. Edge Cases to Cover
- Payment gateway throws `TimeoutError`: raises `PaymentOutcomeUnknownError`, order moves to `PAYMENT_UNKNOWN`, stock stays reserved, retrying the same `idempotency_key` refuses to charge again, and other orders for remaining stock continue succeeding.
- `reconcile_payment(order_id, actually_paid=False)` releases reserved stock; `actually_paid=True` transitions `PAYMENT_UNKNOWN` -> `CONFIRMED`.
- Definitive payment decline (`ok=False`) immediately releases stock and transitions to `FAILED`.
- Retrying `place_order` with the same `idempotency_key` returns the original order and invokes `PaymentGateway.charge()` only once.
- Cancel after `PICKED_UP` is rejected; cancel during `CONFIRMED` restocks items and refunds; refund timeout marks `REFUND_PENDING` rather than silently succeeding, and `retry_refund()` finishes it later.
- 30 concurrent orders competing for 10 units of a popular dish: at most 10 succeed, stock never goes negative.
- 20 concurrent `assign_courier()` calls competing for 1 available courier: exactly 1 order gets the courier.
- Broken metrics/notification listener raises `RuntimeError` without failing order placement or delivery.

---

## 5. Build Order and Costs
A plan for 60 minutes. Get the first three rows running before you add more.

| Minutes | Build | Say or ask |
|---|---|---|
| 0–10 | `MenuItemSpec`, `Order`, `OrderState`, integer minor-unit prices | Ask: what happens if payment times out or a customer cancels after cooking starts? |
| 10–25 | `place_order()` reserving stock under lock, charging outside lock | Never hold the lock across a network call |
| 25–35 | `PAYMENT_UNKNOWN` state and `reconcile_payment()` | A timeout is unknown, not a decline |
| 35–50 | `assign_courier()` with lock-free strategy and atomic re-check | Prevents two orders claiming the same courier |
| 50–60 | Lifecycle transitions, `cancel_order()`, `retry_refund()`, concurrency tests | Test racing couriers, payment timeouts, and crashing listeners |

| Operation | Cost | Why |
|---|---|---|
| Place an order | O(items log items + listeners) | Sorts `item_quantities` for the idempotency fingerprint, reserves stock, calls payment outside lock, and notifies listeners |
| Assign a courier | O(couriers + listeners) per attempt | Scans available couriers, runs `CourierSelectionStrategy` outside lock, and re-verifies under lock |
| Lifecycle transition or cancel | O(1 + listeners) | `cancel_order()` also adds `O(items)` when restocking an unstarted order, plus the external refund call |
| Memory | O(restaurants + menu_items + couriers + orders + idempotency_keys) | Orders and idempotency keys stay in memory |

---

## 6. Follow-Up Interview Questions
1. **Why must a payment timeout NOT automatically restock inventory and let the caller retry?**
   Because a network timeout leaves the payment outcome unknown—the bank may have captured the funds. Blindly releasing stock and retrying risks double-charging the customer and overselling inventory. Holding the reservation in `PAYMENT_UNKNOWN` until reconciliation (webhook or gateway query by `order_id`) preserves both invariants.
2. **Why does `assign_courier()` run `CourierSelectionStrategy` outside the lock and re-verify under the lock?**
   A real dispatch strategy may call an ETA/routing service taking tens of milliseconds. Running it outside the lock avoids stalling all other orders, while re-checking `courier.status is AVAILABLE` under the lock ensures two orders never claim the same courier.
3. **Why should prices always be integers in minor units (cents/paise)?**
   Binary IEEE-754 floating-point cannot represent many base-10 decimals exactly (`0.1 + 0.2 != 0.3`), causing rounding drift across multi-item totals, taxes, and refunds.
4. **How would you handle a courier who accepts and later drops an order before pickup?**
   Add an atomic `unassign_courier(order_id, courier_id)` transition guarded by `order.state in {CONFIRMED, PREPARING, READY_FOR_PICKUP}` and `order.courier_id == courier_id` + `courier.current_order_id == order_id`, freeing the courier and returning the order to the dispatch queue.

---

## 7. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/20_food_delivery/solution.py
```

---

## 8. Diagrams
Draw these yourself first, then compare. [How to draw them](../../../interview_kit/drawing_guide.md).

### Classes
```mermaid
classDiagram
    class FoodDeliveryService {
        +place_order(customer_id, restaurant_id, item_quantities, delivery_location, idempotency_key) Order
        +reconcile_payment(order_id, actually_paid, tx_id) Order
        +assign_courier(order_id) Order
        +mark_preparing(order_id) Order
        +mark_ready(order_id) Order
        +mark_picked_up(order_id, courier_id) Order
        +mark_delivered(order_id, courier_id) Order
        +cancel_order(order_id) Order
        +retry_refund(order_id) Order
    }
    class PaymentGateway {
        <<interface>>
        +charge(order_id, customer_id, amount_minor) PaymentResult
        +refund(tx_id, amount_minor) bool
    }
    class CourierSelectionStrategy {
        <<interface>>
        +select(restaurant_location, candidates) CourierSnapshot
    }
    class NearestCourierStrategy {
        +select(restaurant_location, candidates) CourierSnapshot
    }
    class _RestaurantState {
        +str name
        +dict menu
    }
    class _MenuItemState {
        +int price_minor
        +int stock
    }
    class _CourierState {
        +CourierStatus status
        +Location location
    }
    class _OrderState {
        +OrderState state
        +int total_minor
    }
    class OrderItem {
        +str item_id
        +int quantity
    }
    FoodDeliveryService --> PaymentGateway
    FoodDeliveryService --> CourierSelectionStrategy
    CourierSelectionStrategy <|.. NearestCourierStrategy
    FoodDeliveryService "1" *-- "many" _RestaurantState
    _RestaurantState "1" *-- "many" _MenuItemState
    FoodDeliveryService "1" *-- "many" _CourierState
    FoodDeliveryService "1" *-- "many" _OrderState
    _OrderState "1" *-- "many" OrderItem
```

### States of an order
```mermaid
stateDiagram-v2
    [*] --> PAYMENT_PENDING: place_order()
    PAYMENT_PENDING --> CONFIRMED: paid
    PAYMENT_PENDING --> FAILED: declined, stock returned
    PAYMENT_PENDING --> PAYMENT_UNKNOWN: no clear answer
    PAYMENT_UNKNOWN --> CONFIRMED: found paid
    PAYMENT_UNKNOWN --> FAILED: found unpaid
    CONFIRMED --> PREPARING: mark_preparing()
    PREPARING --> READY_FOR_PICKUP: mark_ready()
    READY_FOR_PICKUP --> PICKED_UP: mark_picked_up()
    PICKED_UP --> DELIVERED: mark_delivered()
    CONFIRMED --> CANCELLING: cancel_order()
    PREPARING --> CANCELLING: cancel_order()
    READY_FOR_PICKUP --> CANCELLING: cancel_order()
    CANCELLING --> CANCELLED: refunded
    CANCELLING --> REFUND_PENDING: refund not confirmed
    REFUND_PENDING --> CANCELLING: retry_refund()
```

**Say while drawing:** `reconcile_payment` settles an unknown payment. After pickup an order cannot be cancelled. Stock returns only if cooking has not started.
