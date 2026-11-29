"""Write docs/test-results/ from a test run: a summary page, two badges, and the JUnit XML.

    make test-report          # runs both suites with coverage, then this script

Reads (the paths `make test-report` writes):
    backend/test-results/backend-junit.xml     pytest --junitxml
    backend/test-results/coverage.json         pytest --cov --cov-report=json
    frontend/test-results/frontend-junit.xml   vitest --reporter=junit
    frontend/coverage/coverage-summary.json    vitest --coverage (json-summary)

The committed XML is cleaned of the machine name and the home folder path.
"""

import json
import platform
import re
import subprocess
import sys
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from defusedxml import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "test-results"
BACKEND_JUNIT = ROOT / "backend" / "test-results" / "backend-junit.xml"
BACKEND_COV = ROOT / "backend" / "test-results" / "coverage.json"
FRONTEND_JUNIT = ROOT / "frontend" / "test-results" / "frontend-junit.xml"
FRONTEND_COV = ROOT / "frontend" / "coverage" / "coverage-summary.json"


@dataclass
class Suite:
    tests: int = 0
    failed: int = 0
    skipped: int = 0
    seconds: float = 0.0
    areas: Counter[str] = field(default_factory=Counter)
    skip_reasons: Counter[str] = field(default_factory=Counter)

    @property
    def passed(self) -> int:
        return self.tests - self.failed - self.skipped


def read_junit(path: Path, area_of: Callable[[str], str]) -> Suite:
    suite = Suite()
    for case in ET.parse(path).getroot().iter("testcase"):
        suite.tests += 1
        suite.seconds += float(case.get("time") or 0)
        suite.areas[area_of(case.get("classname") or "")] += 1
        if case.find("failure") is not None or case.find("error") is not None:
            suite.failed += 1
        elif (skip := case.find("skipped")) is not None:
            suite.skipped += 1
            reason = (skip.get("message") or "").split(":", 1)[-1].strip()
            suite.skip_reasons[clean(reason)[:120]] += 1
    return suite


def backend_area(classname: str) -> str:
    """tests.unit.test_rules → unit"""
    parts = classname.split(".")
    return parts[1] if len(parts) > 2 and parts[0] == "tests" else "other"


def frontend_area(classname: str) -> str:
    """src/components/review/x.test.tsx → components/review"""
    path = classname.replace("\\", "/").removeprefix("src/")
    return "/".join(path.split("/")[:-1][:2]) or "."


def clean(text: str) -> str:
    """Drop the home folder path (it has the user name in it)."""
    home = str(Path.home())
    for variant in {home, home.replace("\\", "/"), home.replace("\\", "\\\\")}:
        text = text.replace(variant, "~")
    return text


def copy_junit(src: Path, dest: Path) -> None:
    text = clean(src.read_text(encoding="utf-8"))
    text = re.sub(r'\s+hostname="[^"]*"', "", text)  # the machine name
    dest.write_text(text, encoding="utf-8")


def backend_coverage() -> tuple[float, list[tuple[str, int, float]]]:
    data = json.loads(BACKEND_COV.read_text(encoding="utf-8"))
    groups: dict[str, list[int]] = defaultdict(lambda: [0, 0])  # statements, covered
    for name, info in data["files"].items():
        parts = Path(name).as_posix().split("/")
        depth = 3 if parts[1:2] == ["pipeline"] and len(parts) > 3 else 2
        key = "/".join(parts[:depth])
        if key.endswith(".py"):
            key = "app (top level)"
        summary = info["summary"]
        groups[key][0] += summary["num_statements"]
        groups[key][1] += summary["covered_lines"]
    rows = [
        (key, stmts, 100.0 * covered / stmts if stmts else 100.0)
        for key, (stmts, covered) in sorted(groups.items())
        if stmts  # packages of nothing but __init__.py
    ]
    return float(data["totals"]["percent_covered"]), rows


def frontend_coverage() -> dict[str, float]:
    total = json.loads(FRONTEND_COV.read_text(encoding="utf-8"))["total"]
    return {k: float(total[k]["pct"]) for k in ("lines", "statements", "branches", "functions")}


def version(command: list[str]) -> str:
    try:
        # Fixed commands (`node`/`tesseract --version`), never user input.
        out = subprocess.run(  # noqa: S603
            command, capture_output=True, text=True, timeout=20, check=False
        )
    except OSError:
        return "not found"
    lines = (out.stdout or out.stderr).strip().splitlines()
    return lines[0] if lines else "unknown"


def badge(label: str, value: str, color: str) -> str:
    """A flat badge (shields.io style), sized for its text."""
    lw, vw = 6 * len(label) + 12, 6 * len(value) + 12
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{lw + vw}" height="20" role="img" '
        f'aria-label="{label}: {value}"><title>{label}: {value}</title>'
        f'<rect width="{lw}" height="20" fill="#555"/>'
        f'<rect x="{lw}" width="{vw}" height="20" fill="{color}"/>'
        '<g fill="#fff" text-anchor="middle" font-family="Verdana,DejaVu Sans,sans-serif" '
        'font-size="11">'
        f'<text x="{lw / 2}" y="14">{label}</text><text x="{lw + vw / 2}" y="14">{value}</text>'
        "</g></svg>\n"
    )


def coverage_color(pct: float) -> str:
    for floor, color in ((85, "#4c1"), (75, "#97ca00"), (60, "#dfb317")):
        if pct >= floor:
            return color
    return "#e05d44"


def pct(value: float) -> str:
    return f"{value:.1f}%"


def main() -> None:
    for path in (BACKEND_JUNIT, BACKEND_COV, FRONTEND_JUNIT, FRONTEND_COV):
        if not path.exists():
            sys.exit(f"missing {path.relative_to(ROOT)}: run `make test-report`")
    OUT.mkdir(parents=True, exist_ok=True)
    backend = read_junit(BACKEND_JUNIT, backend_area)
    frontend = read_junit(FRONTEND_JUNIT, frontend_area)
    be_total, be_rows = backend_coverage()
    fe = frontend_coverage()
    copy_junit(BACKEND_JUNIT, OUT / "backend-junit.xml")
    copy_junit(FRONTEND_JUNIT, OUT / "frontend-junit.xml")

    tests = backend.tests + frontend.tests
    failed = backend.failed + frontend.failed
    tests_value = f"{tests - failed} passed" + (f", {failed} failed" if failed else "")
    (OUT / "tests-badge.svg").write_text(
        badge("tests", tests_value, "#e05d44" if failed else "#4c1"), encoding="utf-8"
    )
    (OUT / "coverage-badge.svg").write_text(
        badge("coverage", f"{be_total:.0f}%", coverage_color(be_total)), encoding="utf-8"
    )

    tesseract = version(["tesseract", "--version"])
    if tesseract == "not found":
        sys.path.insert(0, str(ROOT / "backend"))
        from app.core.config import Settings  # the .env's TESSERACT_CMD (Windows: not on PATH)

        tesseract = version([Settings().tesseract_cmd, "--version"])

    lines = [
        "# Test results",
        "",
        "![tests](tests-badge.svg) ![coverage](coverage-badge.svg)",
        "",
        f"Generated by `make test-report` on {datetime.now(UTC):%Y-%m-%d %H:%M} UTC. "
        "Real calls to the Claude API are not part of this run: those tests are marked "
        "`live_llm` and run only on purpose (`pytest --live-llm`). Every other test ran, "
        "slow ones included.",
        "",
        "## Environment",
        "",
        "| | |",
        "| --- | --- |",
        f"| OS | {platform.system()} {platform.release()} ({platform.machine()}) |",
        f"| Python | {platform.python_version()} |",
        f"| Node.js | {version(['node', '--version'])} |",
        f"| Tesseract | {tesseract} |",
        "| PostgreSQL | 16 with pgvector (Docker image `pgvector/pgvector:pg16`) |",
        "",
        "## Summary",
        "",
        "| Suite | Tests | Passed | Failed | Skipped | Time (sum of tests) |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name, s in (("Backend (pytest)", backend), ("Frontend (vitest)", frontend)):
        lines.append(
            f"| {name} | {s.tests} | {s.passed} | {s.failed} | {s.skipped} | {s.seconds:.0f} s |"
        )
    lines += ["", "### Backend tests by area", "", "| Area | Tests |", "| --- | ---: |"]
    lines += [f"| `tests/{area}` | {n} |" for area, n in sorted(backend.areas.items())]
    lines += ["", "### Frontend tests by area", "", "| Area | Tests |", "| --- | ---: |"]
    lines += [f"| `src/{area}` | {n} |" for area, n in sorted(frontend.areas.items())]
    skips = backend.skip_reasons + frontend.skip_reasons
    if skips:
        lines += ["", "### Skipped, and why", ""]
        lines += [f"- {n} x {reason or '(no reason given)'}" for reason, n in skips.most_common()]

    lines += [
        "",
        "## Coverage",
        "",
        f"**Backend: {pct(be_total)}** of statements and branches in `app/` "
        "(migrations excluded; they run in `tests/integration/test_migrations.py`).",
        "",
        "| Package | Statements | Covered |",
        "| --- | ---: | ---: |",
    ]
    lines += [f"| `{key}` | {stmts} | {pct(cov)} |" for key, stmts, cov in be_rows]
    lines += [
        "",
        "**Frontend:** `src/`, without the generated API types and the vendored shadcn/ui "
        "components.",
        "",
        "| Lines | Statements | Branches | Functions |",
        "| ---: | ---: | ---: | ---: |",
        f"| {pct(fe['lines'])} | {pct(fe['statements'])} | {pct(fe['branches'])} "
        f"| {pct(fe['functions'])} |",
        "",
        "## Files",
        "",
        "- [backend-junit.xml](backend-junit.xml), [frontend-junit.xml](frontend-junit.xml): "
        "every test case with its time (JUnit XML).",
        "- CI runs the same suites on every push (`.github/workflows/ci.yml`) and keeps the "
        "backend JUnit XML as a run artifact.",
        "",
    ]
    (OUT / "README.md").write_text("\n".join(lines), encoding="utf-8")
    print(
        f"wrote {OUT.relative_to(ROOT)}: {tests} tests, {failed} failed, backend coverage "
        f"{pct(be_total)}, frontend lines {pct(fe['lines'])}"
    )


if __name__ == "__main__":
    main()
