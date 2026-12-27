# OOP Foundations in Python

## In one minute
Object-oriented design is about **where a rule lives**. Put data and the rules that protect it in one class, let other code depend on a small interface, and build big things by combining small ones. Interviewers rarely want definitions. They want to see that you can point at a class and say *why* it exists and what it refuses to do.

**Picture it**: a bank counter. You never walk into the vault. You ask the clerk, and the clerk refuses if your account is too low. The vault is the data, the clerk is the methods, and the counter window is the interface: a new clerk can take over and you notice nothing.

**Where the picture stops**: In Python the vault has no real lock. A name like `_balance` only says "please do not touch", and other code can still change it.

## How it works
Read [drills.py](./drills.py) beside this page. Every idea below is in it, and every claim is checked when you run it:

```bash
python3 lld/00_oop_foundations/drills.py
```

```mermaid
classDiagram
    class Money {
        <<value object>>
        +int cents
        +str currency
    }
    class BankAccount {
        <<entity>>
        +deposit(amount)
        +withdraw(amount)
    }
    class TransferService {
        +transfer(source, target, amount)
    }
    class Notifier {
        <<Protocol>>
        +send(recipient, message)
    }
    BankAccount *-- Money : balance
    TransferService ..> BankAccount : uses
    TransferService --> Notifier : given in __init__
    Notifier <|.. InMemoryNotifier
```

### The four ideas
| Idea | What it really means | In the drills |
|---|---|---|
| **Encapsulation** | Only the object itself can change its state, so its rules always hold | The balance changes only through `deposit` and `withdraw` |
| **Abstraction** | Callers know *what* it does, not *how* | `TransferService` knows `send()`, not email or SMS |
| **Inheritance** | A child reuses and must keep every promise of the parent | `BulletExporter` fills in one step of `Exporter` |
| **Polymorphism** | One call, different behaviour per class | Any `Notifier` works, with no `if type == ...` |

A class with a getter and a setter for every field is **not** encapsulated. Anyone can still break the rules, only with more typing. Offer actions (`withdraw`), not setters (`set_balance`).

### Value object or entity?
| | Value object (`Money`) | Entity (`BankAccount`) |
|---|---|---|
| Equal when | All fields are equal | The id is equal |
| Changes? | Never. Make a new one | Yes, through its methods |
| In Python | `@dataclass(frozen=True)` | Normal class, `__eq__` and `__hash__` by id |

### `Protocol` or `ABC`?
- **`Protocol`**: any class with the right methods fits. Use it for things you *receive*, such as gateways and notifiers. A type checker checks it.
- **`ABC`**: children must inherit, and Python refuses to create one with a missing method. Use it when parent and children *share code*.

### Composition over inheritance
Inheritance ties a child to how the parent works inside. The drills show a real case: `LowerKeysByInheritance` overrides `dict.__setitem__`, but `dict.update()` never calls it, so wrong keys get in. `LowerKeys` *has* a dict instead, so every write passes through its own code.

Ask two questions before inheriting: is the child **always** usable where the parent is, and do I control the parent? If either answer is no, use composition.

### Python details interviewers ask about
| Detail | What to know |
|---|---|
| `_name` | A convention: "internal, please do not touch" |
| `__name` | Renamed to `_Class__name` to avoid clashes in child classes. It is not security |
| `@property` | Reads like a field but runs code. Keep it cheap and without side effects |
| `@classmethod` | Receives the class. Good for other ways to create it, such as `date.fromisoformat("2026-12-28")` |
| `@staticmethod` | A helper that needs neither the object nor the class |
| `__eq__` without `__hash__` | Python sets `__hash__` to `None`, so the object cannot be a dict key |
| Method order (MRO) | `super()` calls the **next class in the order**, which may not be the direct parent |
| Class attribute | Shared by all objects. `items = []` in the class body is one list for everyone |

### How classes relate
| Relation | Meaning | Example |
|---|---|---|
| Association | Knows the other | A service and its notifier |
| Aggregation | Has it, but it can live alone | A team and its players |
| Composition | Owns it, and they end together | An order and its lines |
| Dependency | Uses it for one call | A method parameter |

## Use cases
| Situation | Use | Why |
|---|---|---|
| Money, dates, coordinates, seat numbers | Value object | Safe to share and to use as dict keys |
| Order, booking, player, account | Entity | Same thing over time, even as details change |
| Payment, pricing, notification rules | Interface plus injection | Easy to swap, and easy to fake in tests |
| Several exporters with the same steps | Small `ABC` | The shared steps are written once |
| Fixed set of states | `Enum` | A typing mistake fails at once, unlike with plain strings |

## When not to use it
- **A class with only `__init__` and one method**: a function is simpler.
- **A class only to group functions**: a Python module already does that.
- **An interface with one implementation and no test fake**: add it when the second one appears. A payment gateway is an exception, as you will want a fake.
- **Inheritance just to reuse a few lines**: call a shared function or hold an object.

## Trade-offs
| Choice | Gain | Cost |
|---|---|---|
| Frozen value objects | No surprise changes, safe between threads | Every change makes a new object |
| Rules inside the entity | Impossible to skip them | Rules across several entities need a service |
| Composition | Parts change and are tested alone | Some methods only pass the call on |
| Inheritance | Little code for shared steps | Parent changes can break children |
| Many small interfaces | Few reasons to change | More names to learn |

## What goes wrong
- **Half-finished change.** Taking money first and finding out later that the target cannot accept it loses the money. Fix: check everything, then change. The drill tests this.
- **Returning the inner list.** `return self._items` lets callers change it behind your back. Fix: return a copy or a `tuple`.
- **An object disappears from a set.** Its hash used a field that later changed. Fix: hash only fields that never change.
- **All objects share one list**, because it was created in the class body or as a default argument. Fix: create it in `__init__`.
- **A side effect hides success.** The transfer worked, but a failed email raised an error, so the caller tries again and pays twice. Fix: handle errors of side work separately.
- **A "manager" class does everything.** Fix: name each class after one job. If the name needs "and", split it.

## Interview questions
1. **Encapsulation or abstraction: what is the difference?** Encapsulation protects the inside, so rules cannot be broken. Abstraction simplifies the outside, so callers need to know less.
2. **Why prefer composition?** You can change one part at run time, test it alone, and are not tied to the inner workings of a parent. Inheritance is still right for a true "is a" with shared steps.
3. **When do you use an `ABC` and when a `Protocol`?** `ABC` for a family that shares code and must be complete. `Protocol` for what a class needs from outside, including classes I cannot edit.
4. **Two objects are equal but have different hashes. What breaks?** Sets and dicts. Equal objects must have equal hashes, or a lookup misses an object that is there.
5. **How do you make a class immutable?** `@dataclass(frozen=True)`, with fields that are immutable too. A frozen class with a list inside can still change through that list.
6. **What is the diamond problem, and what does Python do?** Two parents share a grandparent, so which method runs? Python builds one fixed order (the MRO), and with `super()` everywhere each class runs once.
7. **Where do you put a rule that involves two accounts?** Not in one of them. In a service such as `TransferService`, while each account still protects its own balance.
8. **How would you make `transfer` safe with many threads?** Lock both accounts, always in the same order (by id), so two opposite transfers cannot block each other. See [locks and deadlocks](../03_concurrency/01_locks_and_deadlocks/README.md).

## Before you move on
Close the page and check that you can:
- [ ] Write `Money` and `BankAccount` from memory, with their errors
- [ ] Say for any class if it is a value, an entity or a service
- [ ] Explain why `LowerKeysByInheritance` fails
- [ ] Give one case where inheritance *is* the right choice
- [ ] Say what happens to the money if any single line of `transfer` fails

Next: [SOLID principles](../01_solid_principles/README.md).
