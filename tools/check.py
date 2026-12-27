#!/usr/bin/env python3
"""
Repo checker. Run from anywhere:  python3 tools/check.py [--strict]

Fails on : Python files that error, broken relative links, text copied between pages.
Reports  : concept pages that still miss a required section, and problems or designs without "The idea". --strict makes these failures.
Standard library only.
"""

from __future__ import annotations
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
import subprocess
import sys
from typing import Dict, List, Tuple

ROOT = Path(__file__).resolve().parent.parent
TIMEOUT_S = 90
CODE_DIRS = ("lld", "ai_ml/lld", "hld")
CONCEPT_GLOBS = (
    "hld/01_fundamentals/*/README.md",
    "hld/02_building_blocks/*/README.md",
    "lld/01_solid_principles/*/README.md",
    "lld/02_design_patterns/*/README.md",
    "lld/03_concurrency/*/README.md",
    "lld/05_testing/*/README.md",
    "ai_ml/hld/00_fundamentals/[a-z]*.md",
)
SECTIONS = ("in one minute", "how it works", "use cases", "when not to use it",
            "trade-offs", "what goes wrong", "interview questions")
MIN_QUESTIONS = 5
CASE_STUDY_GLOBS = ("hld/03_case_studies/*/design.md", "ai_ml/hld/*/design.md")
CASE_PARTS = ("## 1.", "## 2.", "## 3.", "## 4.", "## 5.", "## 6.", "```mermaid", "### Failure modes")
MIN_DEEP_DIVES = 4
LLD_GLOBS = ("lld/04_machine_coding/*/README.md", "ai_ml/lld/*/README.md")
MIN_FOLLOW_UPS = 4
IDEA_LABELS = ("Hard part", "Picture it", "Key idea", "Why the simple way fails", "Remember")
LINK = re.compile(r"\]\(([^)#\s]+)[^)]*\)")


def rel(path: Path) -> str:
    return str(path.relative_to(ROOT))


def markdown_files() -> List[Path]:
    return [p for p in sorted(ROOT.rglob("*.md")) if ".git" not in p.parts and "node_modules" not in p.parts]


def strip_code(text: str) -> str:
    return re.sub(r"```.*?```", "", text, flags=re.S)


def check_python() -> List[str]:
    files = sorted(p for d in CODE_DIRS for p in (ROOT / d).rglob("*.py") if p.name != "my_solution.py")

    def run(path: Path) -> str:
        try:
            done = subprocess.run([sys.executable, str(path)], capture_output=True, text=True,
                                  timeout=TIMEOUT_S, cwd=ROOT)
        except subprocess.TimeoutExpired:
            return f"{rel(path)}: no result after {TIMEOUT_S}s"
        lines = done.stderr.strip().splitlines()
        return "" if done.returncode == 0 else f"{rel(path)}: {lines[-1] if lines else 'failed'}"

    with ThreadPoolExecutor(4) as pool:
        problems = [r for r in pool.map(run, files) if r]
    print(f"Python files run: {len(files)}")
    return problems


def check_links() -> List[str]:
    return [f"{rel(p)}: {link}" for p in markdown_files() for link in LINK.findall(strip_code(p.read_text()))
            if not re.match(r"[a-z]+:", link) and not (p.parent / link).exists()]


def check_copied_text() -> List[str]:
    """The same long line in two concept pages means someone pasted instead of thinking."""
    seen: Dict[str, List[str]] = defaultdict(list)
    for pattern in CONCEPT_GLOBS:
        for page in sorted(ROOT.glob(pattern)):
            for line in {l.strip() for l in strip_code(page.read_text()).splitlines()}:
                if len(line.split()) >= 9 and re.search(r"[A-Za-z]{3}", line):
                    seen[line].append(rel(page))
    return [f"{' + '.join(pages)}: \"{line[:70]}\"" for line, pages in seen.items() if len(pages) > 1]


def check_sections() -> List[str]:
    problems = []
    for pattern in CONCEPT_GLOBS:
        for page in sorted(ROOT.glob(pattern)):
            text = strip_code(page.read_text())
            headings = [h.lower() for h in re.findall(r"^#+\s+(.*)$", text, flags=re.M)]
            missing = [s for s in SECTIONS if not any(s in h for h in headings)]
            tail = re.split(r"^#+.*interview questions.*$", text, flags=re.M | re.I)[-1]
            questions = len(re.findall(r"^\s*(?:#+\s*)?(?:\*\*)?(?:Q?\d+)[.):]", tail, flags=re.M))
            if not missing and questions < MIN_QUESTIONS:
                missing = [f"{MIN_QUESTIONS} questions (found {questions})"]
            if missing:
                problems.append(f"{rel(page)}: missing {', '.join(missing)}")
    return problems


def check_case_studies() -> List[str]:
    problems = []
    for page in sorted(p for g in CASE_STUDY_GLOBS for p in ROOT.glob(g)):
        text = page.read_text()
        missing = [part for part in CASE_PARTS if part not in text]
        deep = text.split("## 5.")[-1].split("## 6.")[0].count("\n### ") - ("### Failure modes" in text)
        if deep < MIN_DEEP_DIVES:
            missing.append(f"{MIN_DEEP_DIVES} deep dives (found {deep})")
        if "Core user workflows and contracts" in text:
            missing.append("specific requirements")
        if missing:
            problems.append(f"{rel(page)}: missing {', '.join(missing)}")
    return problems


def check_follow_ups() -> List[str]:
    """Every LLD problem needs follow-up questions, each with an answer on the next line."""
    problems = []
    for page in sorted(p for g in LLD_GLOBS for p in ROOT.glob(g)):
        parts = re.split(r"^##+ .*follow-?ups?\b.*$", page.read_text(), maxsplit=1, flags=re.M | re.I)
        section = re.split(r"^## ", parts[1], maxsplit=1, flags=re.M)[0] if len(parts) == 2 else ""
        asked = len(re.findall(r"^\d+\. ", section, flags=re.M))
        answered = len(re.findall(r"^\d+\. .*\n[ \t]+\S", section, flags=re.M))
        if answered < MIN_FOLLOW_UPS or answered < asked:
            problems.append(f"{rel(page)}: {answered} of {max(asked, MIN_FOLLOW_UPS)} follow-ups answered")
    return problems


def check_ideas() -> List[str]:
    """Coding problems and designs should open with "The idea" (milestones M13 and M14)."""
    problems = []
    for pattern in LLD_GLOBS + CASE_STUDY_GLOBS:
        missing = []
        for page in sorted(ROOT.glob(pattern)):
            opening = re.search(r"^## The idea\n(.*?)^## 1\. ", page.read_text(), flags=re.S | re.M)
            if opening is None:
                missing.append(page.parent.name[:2])
            elif re.findall(r"^- \*\*(.+?)\*\*:", opening[1], flags=re.M) != list(IDEA_LABELS):
                problems.append(f"{rel(page)}: 'The idea' needs exactly these labels in order: {', '.join(IDEA_LABELS)}")
        if missing:
            problems.append(f"{pattern}: {len(missing)} without 'The idea': {' '.join(missing)}")
    return problems


def check_diagrams() -> List[str]:
    """Diagrams of coding problems may only name classes, methods and states that the code has."""
    problems = []
    for page in markdown_files():
        for block in re.findall(r"```mermaid\n(.*?)```", page.read_text(), flags=re.S):
            if block.startswith("sequenceDiagram") and ";" in block:  # Mermaid ends the message there
                problems.append(f"{rel(page)}: a sequence diagram contains ';' and will not render")
    for page in sorted(p for g in CASE_STUDY_GLOBS for p in ROOT.glob(g)):
        if "### Key flow\n```mermaid\nsequenceDiagram\n" not in page.read_text():
            problems.append(f"{rel(page)}: missing the '### Key flow' sequence diagram")
    for page in sorted(p for g in LLD_GLOBS for p in ROOT.glob(g)):
        blocks = re.findall(r"```mermaid\n(.*?)```", page.read_text(), flags=re.S)
        if sum(b.startswith("classDiagram") for b in blocks) == 0:
            problems.append(f"{rel(page)}: missing a class diagram")
        solution = page.with_name("solution.py")
        code = solution.read_text() if solution.exists() else ""
        known = set(re.findall(r"^\s*(?:class|(?:async )?def) (\w+)", code, flags=re.M))
        known |= set(re.findall(r"^(\w+) = ", code, flags=re.M))
        properties = set(re.findall(r"@property\s+def (\w+)", code)) - set(
            re.findall(r"(?<!@property)\n\s*def (\w+)", code))
        for block in blocks:
            for name in sorted(properties & set(re.findall(r"^\s*[+-](\w+)\(", block, flags=re.M))):
                problems.append(f"{rel(page)}: a diagram shows '{name}()' as a method, but it is a property")
            used = set(re.findall(r"\b([a-z_]\w*)\(", block))  # every call must be a real method
            used |= set(re.findall(r"\b[A-Z]\w*Error\b", block))
            if block.startswith("classDiagram"):
                used |= set(re.findall(r"^\s*class (\w+)", block, flags=re.M))
                for relation in re.findall(r"^\s*(\w+) .*?(?:--|\.\.)\S* (?:\"\w+\" )?(\w+)", block, flags=re.M):
                    used |= set(relation)
                for field in re.findall(r"^\s*[+-][^()\n]* (\w+)$", block, flags=re.M):
                    if not re.search(rf"\b{field}\b", code):
                        used.add(field)
            elif block.startswith("stateDiagram"):
                states = set(re.findall(r"\b[A-Z][A-Z_]{2,}\b", block))
                used |= {s for s in states if not re.search(rf"^\s+{s} = ", code, flags=re.M)}
            for name in sorted(used - known):
                problems.append(f"{rel(page)}: a diagram uses '{name}', which solution.py does not have")
    return problems


def main() -> int:
    strict = "--strict" in sys.argv[1:]
    checks: Tuple[Tuple[str, List[str], bool], ...] = (
        ("Python errors", check_python(), True),
        ("Broken links", check_links(), True),
        ("Copied text", check_copied_text(), True),
        ("Incomplete concept pages", check_sections(), strict),
        ("Incomplete case studies", check_case_studies(), True),
        ("Unanswered follow-ups", check_follow_ups(), True),
        ("Pages without the idea", check_ideas(), strict),
        ("Diagrams that do not match the code", check_diagrams(), True),
    )
    failed = False
    for name, problems, is_fatal in checks:
        print(f"{'OK  ' if not problems else 'FAIL' if is_fatal else 'TODO'} {name}: {len(problems)}")
        for problem in problems:
            print(f"     {problem}")
        failed |= is_fatal and bool(problems)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
