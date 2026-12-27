# Clean Code and Refactoring

## In one minute
**Clean code** is code that the next person can change without fear. **Refactoring** is improving its structure *without changing what it does*, in small steps, with tests running after each. Some LLD rounds hand you a messy function and say "improve this". They watch your **order of work**: first pin down the behaviour, then change the structure, and only then add the feature.

## How it works
[refactoring.py](./refactoring.py) has the full before and after:

```bash
python3 lld/05_testing/02_clean_code_and_refactoring/refactoring.py
```

```mermaid
flowchart LR
    A[Messy code] --> B[Write tests for what it does today]
    B --> C[One small change]
    C --> D{Tests pass?}
    D -->|no| E[Undo the change]
    E --> C
    D -->|yes| F[Commit]
    F --> G{Easy to add the feature now?}
    G -->|no| C
    G -->|yes| H[Add the feature with its own test]
```

| Before | Smell | After |
|---|---|---|
| `def price(d, t, f=False)` | Names say nothing | `lines`, `customer`, `delivery` |
| `f=True` in the call | Flag argument: what is `True`? | `Delivery.PICK_UP` |
| `t == "gold"` | Plain string: `"glod"` gives no discount, in silence | `Enum`, so a typing mistake fails |
| `5000`, `499` | Magic numbers | `FREE_DELIVERY_ABOVE_CENTS`, `DELIVERY_CENTS` |
| Four levels of `if` | Deep nesting | Early return and a small table |
| Price and delivery in one loop | Two jobs in one place | `Line.total` and `delivery_fee` |

The comparison of old and new on 252 inputs also showed a real bug: an empty order cost 4.99. **Report a bug like this, and fix it as a separate, visible change.** Someone may depend on the old behaviour.

### Words to use
- **Cohesion**: things in one class belong together. High is good. *Test*: do most methods use most of the fields?
- **Coupling**: how much one class must know about another. Low is good. *Test*: if I change this class, how many others change?
- **DRY** (don't repeat yourself): each piece of *knowledge* has one home. It is about rules, not about lines that look alike.
- **YAGNI** (you aren't gonna need it): do not build for a guess about the future.
- **KISS** (keep it simple): the simplest design that meets the need today.
- **Tell, don't ask**: `account.withdraw(5)`, not `if account.balance >= 5: account.balance -= 5`.
- **Law of Demeter**: talk to your direct partners. `order.customer.address.city.tax` ties you to four classes.

## Use cases
| Situation | Move | Why |
|---|---|---|
| A new type needs the same `if` changed in 5 places | Replace the condition with a table or a [Strategy](../../02_design_patterns/01_strategy/README.md) | The next type is one new entry |
| Four values always travel together | Make a value object | One name, one place to check them |
| A function creates its own payment client | Pass it in | You can test it with a fake |
| Before adding a feature to old code | Refactor only the part you touch | The change becomes easy and stays small |
| A class name needs "and" | Extract a class | Each part gets one reason to change |

## When not to use it
- **No tests, and none can be written quickly**: add a test at the outer edge first. Changing blindly is not refactoring.
- **Code that works and nobody touches**: ugly but stable is fine.
- **Together with a new feature in one commit**: reviewers cannot see what really changed.
- **In the last minutes of an interview**: say what you would improve. Working code counts more.
- **Joining two similar pieces too early**: if they change for different reasons, a shared function will soon be full of flags. Repeating a little is cheaper than the wrong abstraction.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Many small functions | Each is easy to read and test | Following the whole story takes more jumps |
| Remove all repetition | One place to change | Unrelated code becomes tied together |
| Table instead of `if` | New case without new code | Awkward when one case needs special logic |
| Strict types and enums | Mistakes fail early | More to write for a small script |
| Comments | Explain *why* | They go out of date if they explain *what* |

## What goes wrong
- **Behaviour changes by accident**: `>` becomes `>=`, or rounding moves from each line to the total. Fix: compare old and new at both sides of every limit, as the code does.
- **One giant refactoring branch** that nobody can review or merge. Fix: small steps that can each be released.
- **Tests that check inner details** break with every improvement. Fix: test through the public methods. See [unit testing](../01_unit_testing/README.md).
- **A pattern for its own sake**: a factory that builds one class. Fix: name the change it makes easier. If there is none, remove it.
- **A `utils` module that collects everything.** Fix: put each function beside the type it works on.

## Interview questions
1. **You get a 300-line function to improve. What is your first step?** Understand and pin down what it does with a few tests, including edge cases. Then extract one piece at a time.
2. **What makes code clean?** I can find where to change it, the change stays in one place, and a test tells me if I broke something.
3. **Cohesion or coupling: can you have one without the other?** They pull together: when related things sit in one class, classes need to know less about each other.
4. **When is repeating code right?** When two pieces look the same today but follow different rules. Wait until the common idea is clear, often at the third case.
5. **How do you convince a team to spend time on refactoring?** Tie it to work that is planned: "this feature touches three copies of the rule, so joining them first saves time". Not "the code is ugly".
6. **What is wrong with a Boolean parameter?** The call `price(order, True)` cannot be read, and the function does two jobs. Use two functions or an enum.
7. **How do you refactor code used by other teams?** Add the new version beside the old one, move callers step by step, mark the old one as deprecated, and delete it when nobody uses it.
