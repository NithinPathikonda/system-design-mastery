#!/usr/bin/env python3
"""
Repo checker. Run from anywhere:  python3 tools/check.py [--strict]

Fails on : Python files that error, broken relative links, text copied between pages.
Reports  : concept pages that still miss a required section. --strict makes this a failure.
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
CODE_DIRS = ("lld", "ai_ml/lld")
CONCEPT_GLOBS = (
    "hld/01_fundamentals/*/README.md",
    "hld/02_building_blocks/*/README.md",
    "lld/01_solid_principles/*/README.md",
    "lld/02_design_patterns/*/README.md",
    "lld/03_concurrency/*/README.md",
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


def main() -> int:
    strict = "--strict" in sys.argv[1:]
    checks: Tuple[Tuple[str, List[str], bool], ...] = (
        ("Python errors", check_python(), True),
        ("Broken links", check_links(), True),
        ("Copied text", check_copied_text(), True),
        ("Incomplete concept pages", check_sections(), strict),
        ("Incomplete case studies", check_case_studies(), True),
        ("Unanswered follow-ups", check_follow_ups(), True),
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
