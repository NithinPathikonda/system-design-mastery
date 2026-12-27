# SOLID Principles in Python (SDE-III Master Guide)

SOLID is five habits that make code easier to change. In a coding round, use them to explain your choices, but do not add a class only to satisfy a rule: each principle page shows when it is too much.

---

### The 5 Principles at a Glance

| Principle | Meaning | Typical Python Idiom / Pattern | SDE-III Anti-Pattern to Avoid |
| :--- | :--- | :--- | :--- |
| **S** - Single Responsibility | A class should have only one reason to change. | Separate domain logic from persistence and notification. | A `User` class that saves itself to DB, sends welcome emails, and validates passwords. |
| **O** - Open / Closed | Open for extension, closed for modification. | Use Strategy Pattern, ABC (`from abc import ABC, abstractmethod`), or Polymorphism. | Massive `if/elif/else` or `match/case` blocks checking object types. |
| **L** - Liskov Substitution | Subtypes must be substitutable for their base types. | Keep the parent's promises: accept at least what it accepts, return only what it promises, and do not raise `NotImplementedError`. | `Square` inheriting from `Rectangle` and breaking `set_width()`. |
| **I** - Interface Segregation | Clients should not be forced to depend on interfaces they do not use. | Lean, focused ABCs or `typing.Protocol`. | A giant `Machine` interface requiring `print()`, `fax()`, and `scan()` when simple printers only print. |
| **D** - Dependency Inversion | High-level modules should depend on abstractions, not details. | Inject dependencies (e.g. `PaymentGateway` ABC injected into `CheckoutService`). | Instantiating concrete `StripeGateway()` directly inside `CheckoutService.__init__`. |

---

### Folder Exercises
- `01_single_responsibility/`
- `02_open_closed/`
- `03_liskov_substitution/`
- `04_interface_segregation/`
- `05_dependency_inversion/`
