# Unit Testing for Machine Coding Rounds

## In one minute
A good test states one rule and fails when that rule breaks. In a coding round, five sharp tests beat twenty similar ones: normal flow, edge value, repeated request, failure, and two threads racing. Replace slow or random parts (bank, clock, network) with small fakes, so that tests are quick and give the same result every time.

## How it works
Read [checkout.py](./checkout.py), then [test_checkout.py](./test_checkout.py). It uses only `unittest`, which comes with Python.

```bash
python3 lld/05_testing/01_unit_testing/test_checkout.py
```

**Three parts in every test**
```python
def test_declined_payment_returns_stock(self) -> None:
    service = CheckoutService(FakeGateway(error=PaymentDeclinedError()), {"pen": 5})  # arrange
    order = service.place_order("o1", "pen", 2, 300)                                  # act
    self.assertIs(order.status, OrderStatus.DECLINED)                                 # assert
    self.assertEqual(service.stock_of("pen"), 5)
```

**Kinds of stand-in**

| Name | What it does | Example |
|---|---|---|
| Stub | Returns a fixed answer | A price list that always says 100 |
| Fake | Really works, but simply | A repository that stores rows in a dictionary |
| Mock | Checks how it was called | "Email was sent once with this id" |

`FakeGateway` here is a fake with a list of its calls, so tests can also ask "was the card charged?"

**Which tests to write first**

| # | Test | In the example |
|---|---|---|
| 1 | Normal flow | `test_paid_order_takes_stock` |
| 2 | Exact edge | `test_last_unit_can_be_bought_but_not_one_more` |
| 3 | Repeated request | `test_same_request_twice_charges_once` |
| 4 | Failure and unknown result | `test_declined_payment_returns_stock`, `test_timeout_keeps_order_pending_and_stock_reserved` |
| 5 | A race | `test_five_units_and_twenty_buyers_gives_exactly_five_sales` |

**Is the test any good?** Break the code on purpose and see whether a test fails. While writing this page, deleting the "already finished" check in `_finish` broke no test. Two reconcile runs at the same time could then have returned the stock twice. That is why `test_two_reconcile_runs_at_once_return_stock_once` exists.

## Use cases
| Case | Kind of test | Why |
|---|---|---|
| Price and discount rules | Unit tests with a table of inputs | Many cases, no outside parts |
| SQL queries and migrations | Integration test with the real database engine | A fake would not have the same locking or types |
| Two services that share an API | Contract test | Finds a broken field without starting everything |
| Sign up, pay, get receipt | A few end-to-end tests | Slow, so cover only the most important journeys |

## When not to use it
- **Testing private helpers directly**: tests then break on every refactor. Test through public methods.
- **Mocking your own simple classes**: use the real ones. Fake only slow, random or external parts.
- **Chasing 100% coverage**: coverage shows which lines ran, not whether anything was checked.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Fake over the real service | Fast and repeatable | May behave differently from the real one, so keep a few integration tests |
| Mock call checks | Proves a side effect happened | Tied to how the code is written |
| One rule per test | A failure names the broken rule | More setup code |
| Forcing thread order with `Event` or `Barrier` | Hits the race every run | Needs a hook at the right point |

## What goes wrong
- **`time.sleep` to wait for a thread**: slow, and it still fails at random. Fix: use an `Event` or `Barrier` with a time limit.
- **Real clock in the code**: expiry tests need real waiting. Fix: pass the clock in as a function.
- **Tests share state**, so the order matters. Fix: build new objects in each test.
- **An assertion inside a thread is lost**, and the test passes anyway. Fix: collect results from futures and assert in the main thread.
- **A race test that never races**. Fix: start all threads at a barrier, then remove the lock and see whether the test fails. A pass does not prove there is no race.

## Interview questions
1. **You have ten minutes left. Which tests do you write?** Normal flow, the exact edge, the repeated request, one failure, and a race on the last item.
2. **How do you test code that depends on time?** Inject a clock and move it forward in the test. No sleeping.
3. **Fake or mock for a payment provider?** A fake that can succeed, decline or give no answer. Add a check on the number of charges, because charging twice is the real risk.
4. **How do you prove a lock is not held during a slow call?** Pause the fake inside the call, use another thread to call a method that needs the same lock, and require an answer within a time limit.
5. **A test fails once in fifty runs. What do you do?** Treat it as a possible real race. Run it in a loop, record the thread order, and force that order. Do not just add a retry.
6. **Coverage is 95% but bugs still reach production. Why?** Lines ran without useful checks, or the bugs live between services. Break the code on purpose to find weak tests, and add integration tests.
7. **What makes code hard to test?** Creating its own database, clock or HTTP client inside methods, and global state. Pass those in through the constructor.

Related: [LLD interview guide](../../../interview_kit/lld_interview_guide.md), [Dependency Inversion](../../01_solid_principles/05_dependency_inversion/README.md), [BookMyShow](../../04_machine_coding/07_bookmyshow/README.md).
