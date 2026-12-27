"""
Interface Segregation Principle (ISP) - SDE-III Refactored

Clients should not be forced to depend upon interfaces they do not use.
Small role-focused Protocols (Printer, Scanner, FaxSender) can be composed
when a client genuinely needs multiple capabilities, while single-purpose
clients and test fakes implement only what they actually use.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol


class DeviceError(Exception):
    """Base error for document device operations."""


class InvalidDocumentError(DeviceError):
    """Raised when a document name or fax number is empty."""


@dataclass(frozen=True)
class Document:
    title: str
    content: str

    def __post_init__(self) -> None:
        if not self.title.strip():
            raise InvalidDocumentError("document title must be non-empty")


class Printer(Protocol):
    def print_doc(self, doc: Document) -> str: ...


class Scanner(Protocol):
    def scan_doc(self, title: str) -> Document: ...


class FaxSender(Protocol):
    def fax_doc(self, doc: Document, number: str) -> str: ...


class PrintAndScan(Printer, Scanner, Protocol):
    """Composed role interface for workflows that truly need both capabilities."""


class EconomyPrinter:
    """Implements only Printer — no fake scan_doc() or fax_doc() stubs."""

    def __init__(self) -> None:
        self.printed: list[str] = []

    def print_doc(self, doc: Document) -> str:
        self.printed.append(doc.title)
        return f"economy:printed:{doc.title}"


class AllInOneOfficeHub:
    """Implements Printer, Scanner, and FaxSender."""

    def __init__(self) -> None:
        self.printed: list[str] = []
        self.faxes: list[tuple[str, str]] = []

    def print_doc(self, doc: Document) -> str:
        self.printed.append(doc.title)
        return f"hub:printed:{doc.title}"

    def scan_doc(self, title: str) -> Document:
        if not title.strip():
            raise InvalidDocumentError("scan title must be non-empty")
        return Document(title=title, content=f"digital_scan({title})")

    def fax_doc(self, doc: Document, number: str) -> str:
        if not number.strip():
            raise InvalidDocumentError("fax number must be non-empty")
        self.faxes.append((doc.title, number))
        return f"faxed:{doc.title}->{number}"


# --- Focused clients depend ONLY on the exact Protocol they call --------------

def print_batch(printer: Printer, docs: Sequence[Document]) -> tuple[str, ...]:
    return tuple(printer.print_doc(doc) for doc in docs)


def archive_scans(scanner: Scanner, titles: Sequence[str]) -> tuple[Document, ...]:
    return tuple(scanner.scan_doc(title) for title in titles)


def copy_document(device: PrintAndScan, title: str) -> str:
    """Needs both scan and print, so it accepts the composed PrintAndScan Protocol."""
    scanned = device.scan_doc(title)
    return device.print_doc(scanned)


def send_contract_fax(faxer: FaxSender, doc: Document, number: str) -> str:
    return faxer.fax_doc(doc, number)


if __name__ == "__main__":
    economy = EconomyPrinter()
    hub = AllInOneOfficeHub()

    # 1. Both devices satisfy Printer; EconomyPrinter does not expose scan or fax
    inv = Document("Invoice1.pdf", "amount=100")
    contract = Document("Contract.pdf", "terms")
    assert print_batch(economy, (inv,)) == ("economy:printed:Invoice1.pdf",)
    assert print_batch(hub, (contract,)) == ("hub:printed:Contract.pdf",)
    assert not hasattr(economy, "scan_doc") and not hasattr(economy, "fax_doc")

    # 2. Scanner, FaxSender, and composed PrintAndScan workflows work cleanly
    scans = archive_scans(hub, ("Receipt1", "Receipt2"))
    assert len(scans) == 2 and scans[0].content == "digital_scan(Receipt1)"
    assert copy_document(hub, "IDCard") == "hub:printed:IDCard"
    assert send_contract_fax(hub, contract, "+1-555-0100") == "faxed:Contract.pdf->+1-555-0100"

    # 3. Edge case: unit-test fake for print_batch needs ONLY 1 method (zero unused stubs)
    class TinyStubPrinter:
        def __init__(self, *, fail_on: str = "") -> None:
            self._fail_on = fail_on

        def print_doc(self, doc: Document) -> str:
            if doc.title == self._fail_on:
                raise RuntimeError("paper jam")
            return f"stub:{doc.title}"

    assert print_batch(TinyStubPrinter(), (inv,)) == ("stub:Invoice1.pdf",)
    try:
        print_batch(TinyStubPrinter(fail_on="Contract.pdf"), (inv, contract))
        raise AssertionError("printer failure must propagate")
    except RuntimeError:
        pass

    # 4. Edge case: empty batch returns empty tuple; blank titles/numbers fail fast
    assert print_batch(economy, ()) == ()
    for bad in (
        lambda: Document("   ", "body"),
        lambda: hub.scan_doc(""),
        lambda: send_contract_fax(hub, contract, "   "),
    ):
        try:
            bad()
            raise AssertionError("blank title/number must raise InvalidDocumentError")
        except InvalidDocumentError:
            pass

    print("Interface Segregation Principle verified!")
