# Five More Patterns: Flyweight, Prototype, Bridge, Visitor, Memento

## In one minute
These five appear less often, but interviewers like to ask "which pattern fits?" about them.

| Pattern | One sentence |
|---|---|
| **Flyweight** | Many objects share one copy of their heavy, unchanging part |
| **Prototype** | Make a new object by copying a prepared one |
| **Bridge** | Two things that both vary are kept in two separate class families |
| **Visitor** | Add new operations to a fixed set of classes without editing them |
| **Memento** | Save an object's state and restore it later, without showing its insides |

## How it works
[pattern.py](./pattern.py) uses all five in one small map editor.

```mermaid
classDiagram
    class IconFactory {
        +get(name) Icon
    }
    class Marker {
        +clone(x, y) Marker
    }
    class Drawing {
        +save() DrawingMemento
        +restore(memento)
    }
    class Report {
        <<abstract>>
        +build() str
    }
    class Renderer {
        <<Protocol>>
        +title(text) str
        +row(name, value) str
    }
    class Shape {
        <<abstract>>
        +accept(visitor)
    }
    class ShapeVisitor {
        <<Protocol>>
        +visit_rectangle(shape)
        +visit_triangle(shape)
    }
    IconFactory --> Icon : one per name
    Marker --> Icon : shared
    Drawing o-- Marker
    Drawing ..> DrawingMemento : creates and reads
    Report <|-- AreaReport
    Report <|-- CountReport
    Report --> Renderer : bridge
    Renderer <|.. TextRenderer
    Renderer <|.. CsvRenderer
    Shape <|-- Rectangle
    Shape <|-- Triangle
    Shape ..> ShapeVisitor : accept
    ShapeVisitor <|.. AreaVisitor
    ShapeVisitor <|.. DescribeVisitor
```

- **Flyweight** splits state in two. The *shared* part (icon pixels) never changes and lives once. The *own* part (x, y) stays in each marker. *Example*: 100,000 markers with a 4 KB icon need 400 MB if each has its own, but only 4 KB for one shared icon.
- **Prototype** needs one decision per field: copy it or share it? `clone()` copies the tag list and shares the icon.
- **Bridge** turns multiplication into addition. With 5 reports and 4 formats, one class per pair needs 5 × 4 = 20 classes. Bridge needs 5 + 4 = 9.
- **Visitor** uses two calls. `shape.accept(visitor)` picks the shape, then `visitor.visit_rectangle(shape)` picks the operation.
- **Memento** has three roles. The drawing creates and reads the save, and a caretaker, such as an undo list, only keeps it.

```bash
python3 lld/02_design_patterns/17_five_more_patterns/pattern.py
```

## Use cases
| Case | Pattern | Why |
|---|---|---|
| Chess pieces, map pins, characters in an editor | Flyweight | Huge counts, few different kinds |
| Game enemies or documents made from templates | Prototype | Setting one up from zero is slow or complicated |
| Alerts (urgent, normal) sent by email, SMS or push | Bridge | Alert types and channels grow separately |
| Compilers and linters walking a syntax tree | Visitor | Node types are stable, but new checks appear often |
| Undo in a form, or a save point in a game | Memento | Whole state restored, with private fields still private |

## When not to use it
- **Flyweight** for a few hundred objects: measure memory first. The gain is too small.
- **Prototype** when a normal constructor or a small factory function is clear enough.
- **Bridge** when only one side varies: plain [Strategy](../01_strategy/README.md) is enough.
- **Visitor** when new *classes* appear often: every visitor must change each time. Put the method on the classes instead.
- **Memento** when the state is very large and changes are small: store the changes, as [Command](../10_command/README.md) does.

## Trade-offs
| Pattern | Gain | Cost |
|---|---|---|
| Flyweight | Much less memory | Shared parts must never change, plus a lookup |
| Prototype | Cheap, ready-made objects | Easy to share something by mistake |
| Bridge | Add either side alone | More classes and one more step to follow |
| Visitor | New operation = one new class | New element type = change every visitor |
| Memento | Simple, exact restore | Every save uses memory |

## What goes wrong
- **Changing a shared flyweight changes it for everyone.** Fix: make it immutable, as `Icon` is with `frozen=True`.
- **The flyweight store never shrinks.** With keys from users it grows forever. Fix: a limited set of keys, or a `weakref.WeakValueDictionary`.
- **A shallow copy shares inner lists.** `copy.copy(marker)` leaves both markers with one tag list. Fix: decide field by field, and test by changing the copy.
- **`copy.deepcopy` copies too much**, or fails on locks and open connections. Fix: write your own `clone()`.
- **A saved state changes later**, because it holds the live objects. Fix: copy when saving *and* when restoring. The code tests both.
- **One visitor collects results and is used twice**, so totals mix. Fix: return values, or use a new visitor each time.

## Interview questions
1. **Flyweight or Singleton?** Singleton means one object of a class. Flyweight means one object per *distinct value*, usually many in total, and they never change.
2. **Bridge or Strategy?** The code looks alike. Strategy swaps one algorithm. Bridge separates two families that both grow, and is planned as the structure of the design.
3. **Bridge or Adapter?** [Adapter](../08_adapter_facade/README.md) makes an existing, wrong-shaped interface fit. Bridge is designed at the start so that both sides can change.
4. **Memento or Command for undo?** Memento saves the whole state: simple, but uses more memory. Command saves how to reverse each step: small, but every command needs a correct undo. Many editors combine them.
5. **Why does Visitor need `accept()`?** A normal method call picks code by one object's type. We need two: the shape's and the operation's. `accept` supplies the first, and the visitor call the second. This is called double dispatch.
6. **What would you use in Python instead of Visitor?** Often `functools.singledispatch` or `match` on the class. Visitor is still useful when a type checker should warn that a new shape is not handled.
7. **Where does Python itself share objects like this?** CPython keeps one copy of small integers and of some strings. That is an implementation detail, so compare values with `==`, not `is`.
