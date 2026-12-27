"""Five less common patterns in one small map editor.

Flyweight: map markers share one icon. Prototype: copy a prepared marker.
Bridge: any report works with any output format. Visitor: new operations over fixed shapes.
Memento: save and restore a drawing without exposing its insides.
"""

from __future__ import annotations

import copy
import threading
from abc import ABC, abstractmethod
from dataclasses import FrozenInstanceError, dataclass, field
from typing import Protocol, TypeVar

# --- 1. Flyweight: share the heavy, unchanging part --------------------------


@dataclass(frozen=True)
class Icon:
    name: str
    pixels: bytes


class IconFactory:
    """One Icon object per name, however many markers use it."""

    def __init__(self) -> None:
        self._icons: dict[str, Icon] = {}
        self._lock = threading.Lock()

    def get(self, name: str) -> Icon:
        with self._lock:
            icon = self._icons.get(name)
            if icon is None:
                icon = self._icons[name] = Icon(name, name.encode() * 1_000)
            return icon


# --- 2. Prototype: make a new object by copying a prepared one ---------------


@dataclass
class Marker:
    x: int
    y: int
    icon: Icon
    tags: list[str] = field(default_factory=list)

    def clone(self, x: int, y: int) -> Marker:
        """Own tags list, same shared icon. A plain copy.copy() would share the tags too."""
        return Marker(x, y, self.icon, list(self.tags))


# --- 3. Bridge: two things that vary independently ---------------------------


class Renderer(Protocol):
    def title(self, text: str) -> str: ...
    def row(self, name: str, value: float) -> str: ...


class TextRenderer:
    def title(self, text: str) -> str:
        return f"== {text} =="

    def row(self, name: str, value: float) -> str:
        return f"{name}: {value:g}"


class CsvRenderer:
    def title(self, text: str) -> str:
        return f"# {text}"

    def row(self, name: str, value: float) -> str:
        return f"{name},{value:g}"


class Report(ABC):
    def __init__(self, renderer: Renderer) -> None:
        self._renderer = renderer

    @abstractmethod
    def build(self) -> str: ...


class AreaReport(Report):
    def __init__(self, renderer: Renderer, shapes: list[Shape]) -> None:
        super().__init__(renderer)
        self._shapes = shapes

    def build(self) -> str:
        area = AreaVisitor()
        lines = [self._renderer.title("Areas")]
        lines += [self._renderer.row(type(s).__name__, s.accept(area)) for s in self._shapes]
        return "\n".join(lines)


class CountReport(Report):
    def __init__(self, renderer: Renderer, shapes: list[Shape]) -> None:
        super().__init__(renderer)
        self._shapes = shapes

    def build(self) -> str:
        return "\n".join([self._renderer.title("Count"), self._renderer.row("shapes", len(self._shapes))])


# --- 4. Visitor: add operations without changing the shapes ------------------

R = TypeVar("R", covariant=True)


class ShapeVisitor(Protocol[R]):
    def visit_rectangle(self, shape: Rectangle) -> R: ...
    def visit_triangle(self, shape: Triangle) -> R: ...


class Shape(ABC):
    @abstractmethod
    def accept(self, visitor: ShapeVisitor[R]) -> R: ...


@dataclass(frozen=True)
class Rectangle(Shape):
    width: float
    height: float

    def accept(self, visitor: ShapeVisitor[R]) -> R:
        return visitor.visit_rectangle(self)


@dataclass(frozen=True)
class Triangle(Shape):
    base: float
    height: float

    def accept(self, visitor: ShapeVisitor[R]) -> R:
        return visitor.visit_triangle(self)


class AreaVisitor:
    def visit_rectangle(self, shape: Rectangle) -> float:
        return shape.width * shape.height

    def visit_triangle(self, shape: Triangle) -> float:
        return shape.base * shape.height / 2


class DescribeVisitor:
    """A second operation: no shape class had to change."""

    def visit_rectangle(self, shape: Rectangle) -> str:
        return f"rectangle {shape.width:g} x {shape.height:g}"

    def visit_triangle(self, shape: Triangle) -> str:
        return f"triangle with base {shape.base:g}"


# --- 5. Memento: save and restore state without exposing it ------------------


class DrawingMemento:
    """Only Drawing looks inside. Everyone else just keeps it."""

    __slots__ = ("_owner", "_markers")

    def __init__(self, owner: Drawing, markers: tuple[Marker, ...]) -> None:
        self._owner = owner
        self._markers = markers


class Drawing:
    def __init__(self) -> None:
        self._markers: list[Marker] = []

    def add(self, marker: Marker) -> None:
        self._markers.append(marker)

    def tag_all(self, tag: str) -> None:
        for marker in self._markers:
            marker.tags.append(tag)

    def tags(self) -> list[tuple[str, ...]]:
        return [tuple(m.tags) for m in self._markers]

    def save(self) -> DrawingMemento:
        return DrawingMemento(self, tuple(m.clone(m.x, m.y) for m in self._markers))

    def restore(self, memento: DrawingMemento) -> None:
        if memento._owner is not self:
            raise ValueError("this save belongs to another drawing")
        # Copy again: later edits must not change the save, so it can be restored twice.
        self._markers = [m.clone(m.x, m.y) for m in memento._markers]


if __name__ == "__main__":
    # Flyweight: many threads, one shared icon, and nobody can change it
    icons = IconFactory()
    found: list[Icon] = []
    threads = [threading.Thread(target=lambda: found.append(icons.get("cafe"))) for _ in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(found) == 20 and len({id(i) for i in found}) == 1
    assert icons.get("cafe") is not icons.get("park")
    try:
        found[0].name = "bar"  # type: ignore[misc]
        raise AssertionError("a shared icon must not change")
    except FrozenInstanceError:
        pass

    # Prototype: the copy has its own tags but the same icon
    cafe = Marker(0, 0, icons.get("cafe"), ["food"])
    second = cafe.clone(5, 5)
    second.tags.append("open late")
    assert cafe.tags == ["food"] and second.icon is cafe.icon
    careless = copy.copy(cafe)
    careless.tags.append("oops")
    assert cafe.tags == ["food", "oops"], "copy.copy shares the inner list"
    cafe.tags.remove("oops")

    # Bridge: 2 reports x 2 formats = 4 combinations from 4 classes
    shapes: list[Shape] = [Rectangle(2, 3), Triangle(4, 5)]
    assert AreaReport(TextRenderer(), shapes).build() == "== Areas ==\nRectangle: 6\nTriangle: 10"
    assert AreaReport(CsvRenderer(), shapes).build() == "# Areas\nRectangle,6\nTriangle,10"
    assert CountReport(TextRenderer(), shapes).build() == "== Count ==\nshapes: 2"
    assert CountReport(CsvRenderer(), shapes).build() == "# Count\nshapes,2"

    # Visitor: a new operation over the same shapes
    assert [s.accept(DescribeVisitor()) for s in shapes] == ["rectangle 2 x 3", "triangle with base 4"]

    # Memento: later edits change neither the save nor a restored drawing's save
    drawing = Drawing()
    drawing.add(cafe)
    saved = drawing.save()
    drawing.tag_all("closed")
    drawing.add(second)
    assert drawing.tags() == [("food", "closed"), ("food", "open late")]
    drawing.restore(saved)
    assert drawing.tags() == [("food",)]
    drawing.tag_all("new")
    drawing.restore(saved)
    assert drawing.tags() == [("food",)]
    try:
        Drawing().restore(saved)
        raise AssertionError("a save must not fit another drawing")
    except ValueError:
        pass

    print("Five more patterns verified!")
