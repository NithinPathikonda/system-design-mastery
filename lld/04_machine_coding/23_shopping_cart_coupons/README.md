# Machine Coding: Shopping Cart & Coupon Engine
**Difficulty**: `SDE-II / SDE-III` | **Language**: `Python 3.15`

---

## 1. Functional Requirements (FR)
- Manage a product catalog with SKUs, categories, and integer minor-unit prices (no floating-point currency).
- Per-user shopping cart supporting `add_item()`, `update_quantity()`, `remove_item()`, `apply_coupon()`, `remove_coupon()`, and `quote()` returning an itemized `PriceBreakdown`.
- Composable coupon rules:
  - `FlatOffCoupon` (fixed minor-unit discount with optional minimum subtotal).
  - `PercentageCoupon` (percent off entire cart or specific category, with optional discount cap).
  - `BuyXGetYCoupon` (e.g., Buy 2 Get 1 Free on a SKU).
  - `NthItemPercentCoupon` (e.g., 50% off every 2nd item in a category).
- Enforce stacking rules (at most one non-stackable exclusive coupon per cart; deterministic priority order: item-level -> category-level -> cart-level; final total floored at `0`).
- Enforce coupon expiry timestamps, global redemption budgets (`max_total_uses`), and per-user limits (`max_uses_per_user`) atomically at `checkout()`.
- Support idempotent checkout with external payment gateway integration and reconciliation for ambiguous timeouts.

---

## 2. Non-Functional Requirements (NFR) & SDE-III Bar
- **Atomic coupon budget enforcement**: verifying expiry, global usage caps, and per-user limits and reserving redemptions must occur in one locked step at checkout so concurrent shoppers cannot exceed a limited coupon budget.
- **No user or external code under lock**: custom `CouponRule` evaluators, `PaymentGateway.charge()`, and `CheckoutListener` callbacks run strictly outside the service lock.
- **Idempotent checkout**: retrying `checkout(user_id, idempotency_key="chk-1")` returns the original `OrderReceipt` without charging twice or consuming two coupon redemptions; reusing `"chk-1"` with a modified cart raises `IdempotencyConflictError`.
- **Timeout safety without wedging the cart**: a payment gateway `TimeoutError` keeps the coupon redemption reserved and marks the `idempotency_key` as `UNKNOWN` (`PaymentOutcomeUnknownError`) until `reconcile_checkout()`, while keeping the service and user cart usable for new orders.
- **Fault-isolated listeners**: failing analytics or receipt-email hooks never fail or roll back a paid checkout.

---

## 3. Recommended Design Patterns
- **Strategy & Chain of Responsibility**: pluggable `CouponRule` implementations applied in deterministic priority order over an immutable `PricingContext`.
- **Snapshot & Version Guard**: pricing runs lock-free on an immutable cart snapshot, and checkout validates the cart version atomically before reserving coupon budgets.
- **Observer Pattern**: post-checkout listeners execute outside locks with full exception isolation.

---

## 4. Edge Cases to Cover
- Deterministic stacking order: item-level (`BuyXGetY`) -> category-level (`PercentageCoupon` / `NthItemPercent`) -> cart-level (`FlatOffCoupon`), with total never dropping below `0`.
- Applying two non-stackable coupons to one cart is rejected (`CouponStackingError`).
- Expired coupon rejected at both `apply_coupon()` and `checkout()` (even if applied before expiry and checked out after expiry).
- 25 concurrent users checking out with a coupon limited to `max_total_uses=5`: exactly 5 succeed and 20 fail with `CouponExhaustedError`.
- Retrying `checkout(user_id, idempotency_key="chk-1")` charges the payment gateway once and consumes only 1 coupon use; reusing `"chk-1"` after changing cart items raises `IdempotencyConflictError`.
- Payment timeout holds the coupon redemption in `UNKNOWN` state (blocking blind retry), leaves the service healthy for other shoppers, and `reconcile_checkout(order_id, actually_paid=False)` releases the held coupon redemption.
- A second checkout while the first is paying cannot charge for the same items.
- Custom `CouponRule` raising an error runs outside the lock and leaves the cart intact.
- Crashing checkout listener does not fail checkout.

---

## 5. Follow-Up Interview Questions
1. **Why must coupon redemption order be deterministic (item -> category -> cart)?**
   Percentage and flat discounts do not commute (`(100 - 20) * 0.9 = 72` vs `100 * 0.9 - 20 = 70`). Sorting applied coupons by explicit priority tier and code guarantees identical totals regardless of the order the user typed codes in.
2. **Why validate and decrement coupon budgets at `checkout()` instead of `apply_coupon()`?**
   Shoppers frequently apply codes and abandon carts. Decrementing at `apply_coupon()` lets abandoned carts exhaust a flash promotion; validating eligibility at `apply_coupon()` and atomically reserving at `checkout()` prevents both hoarding and over-redemption.
3. **Why keep coupon redemptions reserved when payment times out?**
   If the bank actually captured the charge, releasing the coupon on timeout would allow the user (or another shopper) to reuse a single-use coupon before reconciliation discovers the payment succeeded.
4. **How would you prevent a user from racing `add_item()` against their own `checkout()`?**
   Attach a `version` to each cart. `checkout()` prices a snapshot outside the lock, then re-acquires it, checks the version (retrying if the cart changed) and **moves the items out of the cart into the order** before charging. A second checkout therefore cannot pay for the same items, and items added during payment stay for next time. If payment is declined the items go back.

---

## 6. Practise, Then Compare
1. Start a 60 to 90 minute timer and write your own version in `my_solution.py`, using [the template](../../../templates/lld_template.py).
2. Only then open [solution.py](./solution.py) and compare. Its checks at the bottom show the edge cases to cover.

```bash
python3 lld/04_machine_coding/23_shopping_cart_coupons/solution.py
```
