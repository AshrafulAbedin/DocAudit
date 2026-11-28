# ruff: noqa: E402, E501  (backend goes on sys.path first; report rows read best on one line)
"""Run the evaluation: every file of eval/data through the real pipeline, scored against
the ground truth. Writes eval/reports/EVALUATION.md and results.json.

    cd backend
    uv run python ../eval/generate_dataset.py          # once (deterministic)
    uv run python ../eval/run_eval.py --llm rules      # free: a rules baseline instead of the LLM
    uv run python ../eval/run_eval.py --llm claude --yes   # real Claude calls (costs money)

The pipeline runs in-process on a throwaway database (`<dbname>_eval`, recreated each run)
and a temporary storage folder: ingestion, OCR (real Tesseract), segmentation, extraction,
evidence check, normalizing, validation and duplicate detection are the production code.
Only the LLM is chosen: `claude` (production client) or `rules` (a regex extractor that knows
this dataset's labels and reads the same page text; it never sees the ground truth). Semantic
indexing is switched off (search is not part of this evaluation).

Metrics (PLAN.md §7): field accuracy, null handling (hallucination and miss rates), line-item
precision/recall/F1, document success and failure codes, timings (per document, per page by
text layer vs OCR), validation precision/recall on injected errors, LLM tokens and cost.
"""

import argparse
import io
import json
import platform
import re
import shutil
import statistics
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, ClassVar

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

import psycopg
from alembic import command
from alembic.config import Config
from psycopg import sql
from rapidfuzz import fuzz
from sqlalchemy import create_engine, make_url, select
from sqlalchemy.orm import Session, selectinload, sessionmaker

from app.core.config import Settings
from app.db.enums import DocumentStatus
from app.db.models import Document, Invoice, Page, ProcessingEvent
from app.pipeline.extract.llm_client import (
    ClaudeClient,
    LLMClient,
    LLMRequest,
    LLMResult,
    LLMUsage,
)
from app.pipeline.extract.normalize import normalize_supplier
from app.pipeline.ocr.tesseract import TesseractEngine
from app.services import invoices as invoice_stage
from app.services import processing
from app.services.documents import _validate_and_store
from app.services.storage import LocalStorage

EVAL_DIR = Path(__file__).resolve().parent
DATA = EVAL_DIR / "data"
REPORTS = EVAL_DIR / "reports"
FIELDS = (
    "invoice_number",
    "invoice_date",
    "supplier_name",
    "customer_name",
    "subtotal",
    "tax",
    "discount",
    "shipping",
    "total",
    "currency",
)
MONEY = {"subtotal", "tax", "discount", "shipping", "total"}
INJECTED_RULES = ("TOTAL_MISMATCH", "LINE_AMOUNT_MISMATCH", "DUPLICATE_INVOICE")


# --- the rules baseline (stands in for the LLM; no ground truth) ---------------------------


class RulesBaseline(LLMClient):
    """Answers the pipeline's LLM requests with regexes for this dataset's labels. A floor
    to compare the LLM with, and a free way to run the whole pipeline end to end."""

    LABELS: ClassVar[dict[str, str]] = {
        "invoice_number": r"(?:Invoice No|Invoice #|Bill No):\s*(.+)",
        "invoice_date": r"(?:Date|Invoice Date|Issued):\s*(.+)",
        "customer_name": r"(?:Bill To|Customer):\s*(.+)",
        "subtotal": r"Subtotal:\s*(.+)",
        "tax": r"VAT [\d.]+%:\s*(.+)",
        "discount": r"Discount:\s*(.+)",
        "shipping": r"Shipping:\s*(.+)",
        "total": r"(?:Total Due|Grand Total):\s*(.+)",
    }
    # "<description> <qty> <unit price> <amount>" (text layers collapse the column spacing)
    ITEM_ROW = re.compile(r"^(.*?[A-Za-z)].*?)\s+(\d+)\s+(-?[\d.,]*\d)\s+(-?[\d.,]*\d)$")

    def complete_json(self, request: LLMRequest) -> LLMResult:
        if request.purpose.startswith("classify_page"):
            data: dict[str, Any] = {"starts_new_invoice": True, "confidence": 0.5}
        elif request.purpose.startswith("map_columns"):
            data = {"columns": []}
        else:
            data = self._extract(request.user)
        return LLMResult(data, "rules-baseline", LLMUsage(), "end_turn")

    def _extract(self, user: str) -> dict[str, Any]:
        pages = re.findall(r'<page number="(\d+)">\n(.*?)\n</page>', user, re.S)
        found: dict[str, Any] = {}
        items: list[dict[str, Any]] = []
        supplier_line: tuple[int, str] | None = None
        for number, text in pages:
            lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
            for i, line in enumerate(lines):
                for name, pattern in self.LABELS.items():
                    if name not in found and (m := re.search(pattern, line)):
                        found[name] = (int(number), line, m[1].strip())
                if row := self.ITEM_ROW.match(line):
                    items.append(self._item(int(number), line, list(row.groups())))
                if (
                    supplier_line is None
                    and i < 3
                    and line.upper() not in {"INVOICE", "TAX INVOICE", "CREDIT NOTE"}
                ):
                    supplier_line = (int(number), line)
        reply: dict[str, Any] = {name: _null() for name in FIELDS}
        for name, (page, line, value) in found.items():
            if name in MONEY:
                value = re.sub(r"^(?:US\$|[A-Z]{3}|\$|£|Tk)\s*|\s*(?:[A-Z]{3})$", "", value)
            reply[name] = _field(value, page, line)
        if "total" in found:
            page, line, value = found["total"]
            cur = re.search(r"(US\$|£|Tk|\$)|\b([A-Z]{3})\b", value)
            if cur:
                reply["currency"] = _field(cur[1] or cur[2], page, line)
        if supplier_line:
            page, line = supplier_line
            name = line.removesuffix(" - Bill")
            reply["supplier_name"] = _field(name, page, line)
        reply["line_items"] = items
        reply["warnings"] = []
        return reply

    @staticmethod
    def _item(page: int, line: str, parts: list[str]) -> dict[str, Any]:
        description, quantity, unit_price, amount = parts
        return {
            "description": description,
            "quantity": quantity,
            "unit_price": unit_price,
            "amount": amount,
            "confidence": 0.8,
            "evidence": {"page": page, "quote": line},
        }


def _null() -> dict[str, Any]:
    return {"value": None, "confidence": 0.0, "evidence": None}


def _field(value: str, page: int, quote: str) -> dict[str, Any]:
    return {"value": value, "confidence": 0.85, "evidence": {"page": page, "quote": quote}}


class CountingLLM(LLMClient):
    """Wraps the real client to count calls (usage is in the events too)."""

    def __init__(self, inner: LLMClient) -> None:
        self.inner = inner
        self.calls = 0

    def complete_json(self, request: LLMRequest) -> LLMResult:
        self.calls += 1
        return self.inner.complete_json(request)


# --- database ------------------------------------------------------------------------------


def eval_database() -> str:
    url = make_url(Settings(_env_file=None).sync_database_url)
    url = url.set(database=f"{url.database}_eval")
    admin = url.set(drivername="postgresql", database="postgres").render_as_string(
        hide_password=False
    )
    with psycopg.connect(admin, autocommit=True, connect_timeout=5) as conn:
        name = sql.Identifier(url.database or "")
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(name))
    rendered = url.render_as_string(hide_password=False)
    config = Config(str(BACKEND / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", rendered.replace("%", "%%"))
    config.attributes["configure_logger"] = False
    command.upgrade(config, "head")
    return rendered


# --- scoring ---------------------------------------------------------------------------------


def _decimal(value: Any) -> Decimal | None:
    try:
        return None if value is None else Decimal(str(value))
    except InvalidOperation:
        return None


def same(name: str, predicted: Any, truth: Any) -> bool:
    if predicted is None or truth is None:
        return predicted is None and truth is None
    if name in MONEY:
        p, t = _decimal(predicted), _decimal(truth)
        if p is None or t is None:
            return False
        if name == "discount":  # printed with or without a minus: the magnitude counts
            p, t = abs(p), abs(t)
        return abs(p - t) <= Decimal("0.01")
    if name == "invoice_date":
        return str(predicted) == str(truth)
    if name == "supplier_name":
        return normalize_supplier(str(predicted)) == normalize_supplier(str(truth))
    return " ".join(str(predicted).split()).casefold() == " ".join(str(truth).split()).casefold()


@dataclass
class FieldScore:
    correct: int = 0
    correct_null: int = 0
    wrong: int = 0
    missed: int = 0  # truth has a value, extraction gave null
    hallucinated: int = 0  # truth is null, extraction gave a value

    @property
    def total(self) -> int:
        return self.correct + self.correct_null + self.wrong + self.missed + self.hallucinated

    @property
    def accuracy(self) -> float | None:
        return (self.correct + self.correct_null) / self.total if self.total else None


@dataclass
class Counts:
    tp: int = 0
    fp: int = 0
    fn: int = 0

    def prf(self) -> dict[str, float | None]:
        p = self.tp / (self.tp + self.fp) if self.tp + self.fp else None
        r = self.tp / (self.tp + self.fn) if self.tp + self.fn else None
        f = 2 * p * r / (p + r) if p and r else None
        return {
            "precision": p,
            "recall": r,
            "f1": f,
            **{k: getattr(self, k) for k in ("tp", "fp", "fn")},
        }


@dataclass
class Run:
    fields: dict[str, FieldScore] = field(default_factory=lambda: {f: FieldScore() for f in FIELDS})
    lines: Counts = field(default_factory=Counts)
    rules: dict[str, Counts] = field(default_factory=lambda: {r: Counts() for r in INJECTED_RULES})
    invoices_expected: int = 0
    invoices_found: int = 0
    invoices_matched: int = 0
    documents: list[dict[str, Any]] = field(default_factory=list)
    doc_seconds: list[float] = field(default_factory=list)
    page_seconds: dict[str, list[float]] = field(
        default_factory=lambda: {"text_layer": [], "ocr": [], "spreadsheet": []}
    )


def score_lines(run: Run, predicted: list[Any], truth: list[dict[str, str]]) -> None:
    remaining = list(predicted)
    for t in truth:
        match = next(
            (
                p
                for p in remaining
                if same("total", p.amount, t["amount"])
                and fuzz.token_sort_ratio(p.description or "", t["description"]) >= 80
            ),
            None,
        )
        if match is not None:
            run.lines.tp += 1
            remaining.remove(match)
        else:
            run.lines.fn += 1
    run.lines.fp += len(remaining)


def score_document(run: Run, session: Session, document: Document, entry: dict[str, Any]) -> None:
    invoices = list(
        session.scalars(
            select(Invoice)
            .where(Invoice.document_id == document.id)
            .options(selectinload(Invoice.line_items), selectinload(Invoice.issues))
            .order_by(Invoice.seq)
        )
    )
    truths = entry["invoices"]
    run.invoices_expected += len(truths)
    run.invoices_found += len(invoices)
    unmatched = list(invoices)
    for index, truth in enumerate(truths):
        key = re.sub(r"[^A-Za-z0-9]", "", truth["invoice_number"]).upper()
        invoice = next((i for i in unmatched if i.invoice_number_norm == key), None)
        if invoice is None and index < len(invoices) and invoices[index] in unmatched:
            invoice = invoices[index]
        if invoice is None:
            for name in FIELDS:
                score = run.fields[name]
                if truth[name] is None:
                    score.correct_null += 1  # nothing invented: there is nothing at all
                else:
                    score.missed += 1
            run.lines.fn += len(truth["line_items"])
            for rule in truth["expected_rules"]:
                run.rules[rule].fn += 1
            continue
        unmatched.remove(invoice)
        run.invoices_matched += 1
        for name in FIELDS:
            predicted = getattr(invoice, name)
            predicted = predicted.isoformat() if hasattr(predicted, "isoformat") else predicted
            score = run.fields[name]
            if truth[name] is None:
                if predicted is None:
                    score.correct_null += 1
                else:
                    score.hallucinated += 1
            elif predicted is None:
                score.missed += 1
            elif same(name, predicted, truth[name]):
                score.correct += 1
            else:
                score.wrong += 1
        if not entry.get("register"):
            score_lines(run, invoice.line_items, truth["line_items"])
        raised = {i.rule_code for i in invoice.issues}
        expected = set(truth["expected_rules"])
        for rule in INJECTED_RULES:
            if rule in expected and rule in raised:
                run.rules[rule].tp += 1
            elif rule in expected:
                run.rules[rule].fn += 1
            elif rule in raised:
                run.rules[rule].fp += 1
    run.lines.fp += sum(len(i.line_items) for i in unmatched)


# --- running -------------------------------------------------------------------------------


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=100, method="inclusive")[int(q) - 1]


def run_eval(llm_name: str) -> dict[str, Any]:
    manifest = json.loads((DATA / "manifest.json").read_text(encoding="utf-8"))
    settings = Settings()
    url = eval_database()
    engine = create_engine(url)
    factory = sessionmaker(engine, expire_on_commit=False)
    workdir = Path(tempfile.mkdtemp(prefix="docaudit-eval-"))
    storage = LocalStorage(workdir / "storage")
    ocr = TesseractEngine(cmd=settings.tesseract_cmd, languages="eng", timeout_s=120)
    llm: LLMClient = (
        RulesBaseline()
        if llm_name == "rules"
        else CountingLLM(ClaudeClient.from_settings(settings))
    )
    processing.default_embedder = lambda: None  # type: ignore[assignment]  # search not evaluated
    run = Run()
    started = time.perf_counter()

    for entry in manifest["files"]:
        path = DATA / entry["file"]
        stored = _validate_and_store(
            storage, io.BytesIO(path.read_bytes()), path.name, 200 * 1024 * 1024
        )
        if not hasattr(stored, "stored"):  # rejected at upload, as the API would
            code = str(stored.code)  # type: ignore[union-attr]
            run.documents.append(
                {
                    "file": entry["file"],
                    "kind": entry["kind"],
                    "expected": entry["expected_status"],
                    "got": code,
                }
            )
            continue
        doc_id = uuid.uuid4()
        with factory() as session:
            session.add(
                Document(
                    id=doc_id,
                    original_filename=path.name,
                    storage_key=stored.stored.key,  # type: ignore[union-attr]
                    sha256=stored.stored.sha256,  # type: ignore[union-attr]
                    mime_type=stored.detected.mime_type,  # type: ignore[union-attr]
                    file_type=stored.detected.file_type,  # type: ignore[union-attr]
                    size_bytes=stored.stored.size_bytes,  # type: ignore[union-attr]
                )
            )
            session.commit()
        t0 = time.perf_counter()
        processing.process_document(doc_id, factory, storage=storage, ocr=ocr, llm=llm)
        seconds = time.perf_counter() - t0
        with factory() as session:
            document = session.get(Document, doc_id)
            if document is None:
                raise RuntimeError(f"document {doc_id} vanished during the run")
            got = (
                "processed"
                if document.status in {DocumentStatus.COMPLETED, DocumentStatus.NEEDS_REVIEW}
                else str(document.error_code)
            )
            methods = [
                m for (m,) in session.execute(select(Page.method).where(Page.document_id == doc_id))
            ]
            run.documents.append(
                {
                    "file": entry["file"],
                    "kind": entry["kind"],
                    "expected": entry["expected_status"],
                    "got": got,
                    "seconds": round(seconds, 3),
                    "pages": len(methods),
                }
            )
            if got == "processed":
                run.doc_seconds.append(seconds)
                if methods and len(set(methods)) == 1:
                    run.page_seconds[methods[0].value].append(seconds / len(methods))
                score_document(run, session, document, entry)
        print(f"  {entry['file']:<45} {got:<16} {seconds:6.2f}s", flush=True)

    with factory() as session:
        metas = [
            e.meta
            for e in session.scalars(
                select(ProcessingEvent).where(ProcessingEvent.message == "extraction finished")
            )
        ]
    usage = LLMUsage(
        sum(m.get("input_tokens", 0) for m in metas),
        sum(m.get("output_tokens", 0) for m in metas),
        sum(m.get("cache_read_input_tokens", 0) for m in metas),
        sum(m.get("cache_creation_input_tokens", 0) for m in metas),
    )
    cost = invoice_stage.estimated_cost(settings.llm_model if llm_name == "claude" else None, usage)
    engine.dispose()
    shutil.rmtree(workdir, ignore_errors=True)  # the stored copies of the files: not needed now
    return summarize(
        run, manifest, llm_name, settings, usage, cost, time.perf_counter() - started, ocr
    )


def summarize(
    run: Run,
    manifest: dict[str, Any],
    llm_name: str,
    settings: Settings,
    usage: LLMUsage,
    cost: Decimal | None,
    elapsed: float,
    ocr: TesseractEngine,
) -> dict[str, Any]:
    correct_docs = [d for d in run.documents if d["got"] == d["expected"]]
    failures: dict[str, int] = {}
    for d in run.documents:
        if d["got"] != "processed":
            failures[d["got"]] = failures.get(d["got"], 0) + 1
    null_slots = sum(s.correct_null + s.hallucinated for s in run.fields.values())
    value_slots = sum(s.correct + s.wrong + s.missed for s in run.fields.values())
    pages = sum(d.get("pages", 0) for d in run.documents)
    try:
        tesseract = ocr.version()
    except Exception:
        tesseract = "unavailable"
    return {
        "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "extractor": "claude: " + settings.llm_model + f" (effort {settings.llm_effort})"
        if llm_name == "claude"
        else "rules baseline (no LLM)",
        "environment": {
            "os": platform.platform(),
            "cpu": platform.processor() or platform.machine(),
            "cpus": __import__("os").cpu_count(),
            "python": platform.python_version(),
            "tesseract": str(tesseract),
        },
        "dataset": {
            "seed": manifest["seed"],
            "files": len(manifest["files"]),
            "invoices": run.invoices_expected,
        },
        "documents": {
            "expected_outcome_rate": len(correct_docs) / len(run.documents),
            "processed": sum(d["got"] == "processed" for d in run.documents),
            "failed_by_code": failures,
            "wrong_outcome": [d for d in run.documents if d["got"] != d["expected"]],
        },
        "invoices": {
            "expected": run.invoices_expected,
            "found": run.invoices_found,
            "matched": run.invoices_matched,
        },
        "fields": {name: {"accuracy": s.accuracy, **s.__dict__} for name, s in run.fields.items()},
        "overall_field_accuracy": (
            sum(s.correct + s.correct_null for s in run.fields.values())
            / sum(s.total for s in run.fields.values())
        ),
        "hallucination_rate": sum(s.hallucinated for s in run.fields.values()) / null_slots
        if null_slots
        else None,
        "miss_rate": sum(s.missed for s in run.fields.values()) / value_slots
        if value_slots
        else None,
        "line_items": run.lines.prf(),
        "validation": {rule: counts.prf() for rule, counts in run.rules.items()},
        "timing_s": {
            "document_p50": percentile(run.doc_seconds, 50),
            "document_p95": percentile(run.doc_seconds, 95),
            "per_page_text_p50": percentile(run.page_seconds["text_layer"], 50),
            "per_page_ocr_p50": percentile(run.page_seconds["ocr"], 50),
            "per_page_ocr_p95": percentile(run.page_seconds["ocr"], 95),
            "pages_per_minute": pages / elapsed * 60 if elapsed else None,
            "total": elapsed,
        },
        "llm": {
            **usage.as_meta(),
            "estimated_cost_usd": str(cost) if cost is not None else None,
            "cost_per_invoice_usd": str((cost / run.invoices_found).quantize(Decimal("0.0001")))
            if cost and run.invoices_found
            else None,
        },
    }


# --- report ----------------------------------------------------------------------------------


def pct(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.1f}%"


def secs(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f} s"


def markdown(r: dict[str, Any]) -> str:
    env = r["environment"]
    lines = [
        "# DocAudit evaluation",
        "",
        f"- **Run:** {r['run_at']}",
        f"- **Extractor:** {r['extractor']}",
        f"- **Machine:** {env['os']}, {env['cpus']} CPUs ({env['cpu']}), Python {env['python']}, Tesseract {env['tesseract']}",
        f"- **Dataset:** {r['dataset']['files']} files, {r['dataset']['invoices']} invoices (seed {r['dataset']['seed']}, `eval/generate_dataset.py`)",
        "",
        "Measured by `eval/run_eval.py` on the production pipeline. Numbers are from this run only.",
        "",
        "## Headline",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Field accuracy (all fields, nulls included) | {pct(r['overall_field_accuracy'])} |",
        f"| Hallucination rate (value returned where the document has none) | {pct(r['hallucination_rate'])} |",
        f"| Miss rate (null where the document has a value) | {pct(r['miss_rate'])} |",
        f"| Line items: precision / recall / F1 | {pct(r['line_items']['precision'])} / {pct(r['line_items']['recall'])} / {pct(r['line_items']['f1'])} |",
        f"| Documents with the expected outcome | {pct(r['documents']['expected_outcome_rate'])} |",
        f"| Invoices found / expected | {r['invoices']['found']} / {r['invoices']['expected']} (matched {r['invoices']['matched']}) |",
        f"| Document time p50 / p95 | {secs(r['timing_s']['document_p50'])} / {secs(r['timing_s']['document_p95'])} |",
        f"| LLM tokens (in / out) | {r['llm']['input_tokens']:,} / {r['llm']['output_tokens']:,} |",
        f"| Estimated LLM cost (total / per invoice) | {r['llm']['estimated_cost_usd'] or '—'} / {r['llm']['cost_per_invoice_usd'] or '—'} USD |",
        "",
        "## Fields",
        "",
        "| Field | Accuracy | Correct | Correct null | Wrong | Missed | Hallucinated |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, s in r["fields"].items():
        lines.append(
            f"| {name} | {pct(s['accuracy'])} | {s['correct']} | {s['correct_null']} | {s['wrong']} | {s['missed']} | {s['hallucinated']} |"
        )
    lines += [
        "",
        "## Validation on injected errors",
        "",
        "| Rule | Precision | Recall | TP | FP | FN |",
        "|---|---|---|---|---|---|",
    ]
    for rule, v in r["validation"].items():
        lines.append(
            f"| {rule} | {pct(v['precision'])} | {pct(v['recall'])} | {v['tp']} | {v['fp']} | {v['fn']} |"
        )
    t = r["timing_s"]
    lines += [
        "",
        "## Documents and timing",
        "",
        f"- Processed: {r['documents']['processed']}; failed by code: {r['documents']['failed_by_code'] or 'none'}",
        f"- Per page, text layer p50: {secs(t['per_page_text_p50'])}; OCR p50 / p95: {secs(t['per_page_ocr_p50'])} / {secs(t['per_page_ocr_p95'])}",
        f"- Throughput: {t['pages_per_minute']:.1f} pages/min over {secs(t['total'])} (one process, sequential)",
    ]
    if r["documents"]["wrong_outcome"]:
        lines += ["", "Files with an unexpected outcome:", ""]
        lines += [
            f"- `{d['file']}`: expected {d['expected']}, got {d['got']}"
            for d in r["documents"]["wrong_outcome"]
        ]
    lines += [
        "",
        "## How to read this",
        "",
        "- Accuracy compares the final typed values (after the evidence check and normalizing) "
        "with the ground truth: money within 0.01, dates exact, names after normalizing.",
        "- A value the evidence check removed counts as *missed*, never as correct.",
        "- The rules baseline is a floor: it knows this dataset's labels and nothing else.",
        "- Synthetic data: real invoices are messier. Treat these as regression numbers.",
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--llm", choices=["rules", "claude"], default="rules")
    parser.add_argument("--yes", action="store_true", help="confirm real (billed) LLM calls")
    args = parser.parse_args()
    if not (DATA / "manifest.json").exists():
        sys.exit("No dataset: run eval/generate_dataset.py first")
    if args.llm == "claude" and not args.yes:
        sys.exit(
            "--llm claude calls the real API (about 100 extraction calls; costs money). Add --yes."
        )
    print(f"Evaluating with {args.llm} ...")
    result = run_eval(args.llm)
    REPORTS.mkdir(exist_ok=True)
    suffix = "" if args.llm == "claude" else "_rules_baseline"
    (REPORTS / f"results{suffix}.json").write_text(
        json.dumps(result, indent=1, default=str), encoding="utf-8"
    )
    (REPORTS / f"EVALUATION{suffix}.md").write_text(markdown(result), encoding="utf-8")
    print(
        f"\nField accuracy {pct(result['overall_field_accuracy'])}, hallucination {pct(result['hallucination_rate'])}"
        f" -> {REPORTS / f'EVALUATION{suffix}.md'}"
    )


if __name__ == "__main__":
    main()
