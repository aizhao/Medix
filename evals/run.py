"""Collect MediX answers and create reproducible JSON/Markdown evaluation reports."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from .metrics import aggregate_scores, score_case
from .schema import EvalCase, load_cases


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATASET = ROOT / "evals" / "datasets" / "medix_qa_bench_v0.1.jsonl"
DEFAULT_MANIFEST = ROOT / "data" / "uploads" / "minibench-v0.1" / "manifest.json"
# The full manifest lives next to the (gitignored) corpus downloads. CI uses a
# committed id/title/filename index so dataset validation needs no downloads.
FALLBACK_MANIFEST = ROOT / "evals" / "datasets" / "corpus_manifest_v0.1.json"

_RETRIEVAL_CONFIG_KEYS = (
    "MEDIX_EMBEDDING_MODEL",
    "MEDIX_CHUNK_MAX_TOKENS",
    "MEDIX_CHUNK_OVERLAP_TOKENS",
    "MEDIX_KB_SOURCE_TYPES",
    "MEDIX_RETRIEVAL_PER_SOURCE",
    "MEDIX_METADATA_CANDIDATE_LIMIT",
)


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _config_snapshot() -> dict[str, str]:
    """Pin retrieval/rerank settings so a report can be reproduced."""
    return {key: os.getenv(key, "") for key in _RETRIEVAL_CONFIG_KEYS}


def _load_manifest(path: Path) -> tuple[dict[str, str], dict[str, str], str]:
    if not path.exists() and path == DEFAULT_MANIFEST and FALLBACK_MANIFEST.exists():
        path = FALLBACK_MANIFEST
    payload = json.loads(path.read_text(encoding="utf-8"))
    filename_to_id: dict[str, str] = {}
    title_to_id: dict[str, str] = {}
    for item in payload.get("documents", []):
        source_id = str(item["id"])
        filename_to_id[str(item.get("filename") or "").lower()] = source_id
        title_to_id[str(item.get("title") or "").strip().lower()] = source_id
    return filename_to_id, title_to_id, str(payload.get("corpus_id") or "")


def _enrich_citations(
    response: dict[str, Any],
    documents: dict[int, dict[str, Any]],
    filename_to_id: dict[str, str],
    title_to_id: dict[str, str],
) -> None:
    trace = response.get("evidence_trace") or {}
    candidates = [*(response.get("citations") or []), *(trace.get("reranked_sources") or [])]
    for citation in candidates:
        if citation.get("source_id"):
            continue
        document = None
        try:
            if citation.get("document_record_id") is not None:
                document = documents.get(int(citation["document_record_id"]))
        except (TypeError, ValueError):
            document = None
        filename = str((document or {}).get("filename") or "").lower()
        title = str(citation.get("title") or "").strip().lower()
        citation["source_id"] = filename_to_id.get(filename) or title_to_id.get(title) or ""


async def collect(
    cases: list[EvalCase], base_url: str, output: Path, manifest_path: Path, timeout: float,
    *, force: bool = False,
) -> None:
    filename_to_id, title_to_id, corpus_id = _load_manifest(manifest_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    existing = _load_responses(output) if output.exists() else {}
    # Local evaluation should not accidentally traverse HTTP_PROXY (a common
    # cause of localhost connection failures). Remote callers can expose a
    # direct base URL or add proxy support explicitly later.
    async with httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=timeout, trust_env=False) as client:
        docs_response = await client.get("/api/v1/knowledge/documents")
        docs_response.raise_for_status()
        documents = {int(item["id"]): item for item in docs_response.json()}
        # Append-only JSONL makes collection restartable: the latest record for
        # a case wins during scoring, while already successful cases are skipped.
        with output.open("a", encoding="utf-8") as handle:
            for index, case in enumerate(cases, start=1):
                previous = existing.get(case.case_id, {})
                previous_trace = (previous.get("response") or {}).get("evidence_trace") or {}
                previous_is_rag_only = (
                    previous.get("protocol") == "rag_only-v1"
                    or previous_trace.get("evaluation_mode") == "rag_only"
                )
                if not force and previous.get("response") and not previous.get("error") and previous_is_rag_only:
                    print(f"[{index}/{len(cases)}] {case.case_id}: skipped (already collected)", flush=True)
                    continue
                started = time.perf_counter()
                record: dict[str, Any] = {
                    "case_id": case.case_id,
                    "protocol": "rag_only-v1",
                    "collected_at": datetime.now(timezone.utc).isoformat(),
                    "response": None,
                    "error": None,
                }
                try:
                    print(
                        f"[{index}/{len(cases)}] {case.case_id}: requesting rag_only...",
                        flush=True,
                    )
                    request_task = asyncio.create_task(client.post(
                        "/api/v1/chat",
                        json={
                            "message": case.question,
                            "session_id": f"eval-{case.case_id}-{uuid.uuid4().hex[:8]}",
                            "user_id": "medix-evaluator",
                            "context": {
                                "evaluation_case_id": case.case_id,
                                "evaluation_mode": "rag_only",
                                "disable_web_search": True,
                                "knowledge_corpus_id": corpus_id,
                            },
                            "enable_swarm": False,
                        },
                    ))
                    while not request_task.done():
                        done, _ = await asyncio.wait({request_task}, timeout=10.0)
                        if not done:
                            elapsed = int(time.perf_counter() - started)
                            print(
                                f"[{index}/{len(cases)}] {case.case_id}: still running ({elapsed}s)",
                                flush=True,
                            )
                    result = await request_task
                    result.raise_for_status()
                    response = result.json()
                    _enrich_citations(response, documents, filename_to_id, title_to_id)
                    record["response"] = response
                except Exception as exc:
                    record["error"] = str(exc)
                record["elapsed_ms"] = int((time.perf_counter() - started) * 1000)
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                handle.flush()
                status = "ok" if not record["error"] else "failed"
                print(f"[{index}/{len(cases)}] {case.case_id}: {status}", flush=True)


def _load_responses(path: Path) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    with path.open("r", encoding="utf-8") as handle:
        for line_number, raw in enumerate(handle, start=1):
            if not raw.strip():
                continue
            record = json.loads(raw)
            case_id = str(record.get("case_id") or "")
            if not case_id:
                raise ValueError(f"{path}:{line_number}: case_id is required")
            records[case_id] = record
    return records


def _markdown(
    summary: dict[str, Any],
    rows: list[dict[str, Any]],
    dataset_name: str,
    dataset_sha256: str = "",
) -> str:
    lines = [
        "# MediX RAG 评测报告",
        "",
        f"- 数据集：`{dataset_name}`",
        f"- 数据集 SHA256：`{dataset_sha256 or 'unknown'}`",
        f"- 样本：{summary['successful_cases']}/{summary['total_cases']} 成功",
        f"- 生成时间：{datetime.now(timezone.utc).isoformat()}",
        "",
        "## 汇总指标",
        "",
        "| 指标 | 分数 |",
        "|---|---:|",
    ]
    for name, value in summary.get("averages", {}).items():
        lines.append(f"| {name} | {value:.3f} |")
    refusal = summary["refusal"]
    lines.extend(
        [
            f"| refusal_precision | {refusal['precision']:.3f} |",
            f"| refusal_recall | {refusal['recall']:.3f} |",
            f"| refusal_f1 | {refusal['f1']:.3f} |",
            "",
            "> `retrieval_recall@K` 衡量 reranker 输出；`evidence_recall@K` 衡量 KADS 最终证据选择。",
            "> `citation_structure_validity` 只检查引用结构；来源正确性看 `gold_citation_*`。",
            "",
            "## 逐题结果",
            "",
            "| case_id | 预期动作 | 实际动作 | 正确 | 错误 |",
            "|---|---|---|---:|---|",
        ]
    )
    for row in rows:
        correct = (row.get("metrics") or {}).get("action_correct", 0.0)
        error = str(row.get("error") or "").replace("|", "\\|")
        lines.append(
            f"| {row['case_id']} | {row.get('expected_action', '')} | "
            f"{row.get('observed_action', '')} | {correct:.0f} | {error} |"
        )
    return "\n".join(lines) + "\n"


def score(
    cases: list[EvalCase],
    responses_path: Path,
    output_dir: Path,
    use_deepeval: bool,
    dataset_path: Path = DEFAULT_DATASET,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    records = _load_responses(responses_path)
    judge = None
    if use_deepeval:
        from .deepeval_adapter import build_medix_judge

        judge = build_medix_judge()
    rows: list[dict[str, Any]] = []
    for case in cases:
        record = records.get(case.case_id)
        if not record or record.get("error") or not record.get("response"):
            rows.append(
                {
                    "case_id": case.case_id,
                    "expected_action": case.expected_action,
                    "observed_action": "error",
                    "metrics": {},
                    "error": (record or {}).get("error") or "response missing",
                }
            )
            continue
        row = score_case(case, record["response"])
        if judge is not None and case.expected_action == "answer":
            from .deepeval_adapter import score_with_deepeval

            row["deepeval"] = score_with_deepeval(case, record["response"], judge)
        rows.append(row)
    summary = aggregate_scores(rows)
    if use_deepeval:
        for metric_name in (
            "answer_relevancy",
            "faithfulness",
            "contextual_relevancy",
            "contextual_precision",
            "contextual_recall",
        ):
            values = [
                item["deepeval"][metric_name]["score"]
                for item in rows
                if item.get("deepeval")
                and item["deepeval"].get(metric_name, {}).get("score") is not None
            ]
            if values:
                summary["averages"][f"deepeval_{metric_name}"] = sum(values) / len(values)
    output_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "report_version": 2,
        "dataset": str(dataset_path),
        "dataset_sha256": _file_sha256(dataset_path),
        "case_count": len(cases),
        "config": _config_snapshot(),
        "responses": str(responses_path),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "summary": summary,
        "cases": rows,
    }
    (output_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (output_dir / "report.md").write_text(
        _markdown(summary, rows, Path(dataset_path).name, report["dataset_sha256"]),
        encoding="utf-8",
    )
    return summary, rows


def compare_reports(baseline: Path, candidate: Path) -> int:
    """Print metric deltas and action changes between two frozen reports."""
    base = json.loads(baseline.read_text(encoding="utf-8"))
    cand = json.loads(candidate.read_text(encoding="utf-8"))
    base_avg = base.get("summary", {}).get("averages", {})
    cand_avg = cand.get("summary", {}).get("averages", {})
    print(f"baseline:  {baseline}")
    print(f"candidate: {candidate}")
    print(f"dataset_sha256: {base.get('dataset_sha256', '?')} -> {cand.get('dataset_sha256', '?')}")
    if base.get("dataset_sha256") and base.get("dataset_sha256") != cand.get("dataset_sha256"):
        print("warning: dataset fingerprints differ; metric deltas are not directly comparable")
    print("metric\tbaseline\tcandidate\tdelta")
    for name in sorted(set(base_avg) | set(cand_avg)):
        before, after = base_avg.get(name), cand_avg.get(name)
        if before is None or after is None:
            continue
        print(f"{name}\t{before:.3f}\t{after:.3f}\t{after - before:+.3f}")
    before_cases = {row.get("case_id"): row for row in base.get("cases", [])}
    after_cases = {row.get("case_id"): row for row in cand.get("cases", [])}
    changed = [
        case_id
        for case_id in sorted(set(before_cases) & set(after_cases))
        if before_cases[case_id].get("observed_action") != after_cases[case_id].get("observed_action")
    ]
    if changed:
        print("action changes:")
        for case_id in changed:
            print(
                f"  {case_id}: {before_cases[case_id].get('observed_action')}"
                f" -> {after_cases[case_id].get('observed_action')}"
            )
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="MediX medical RAG evaluator")
    parser.add_argument("command", choices=("validate", "collect", "score", "run", "compare"))
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--responses", type=Path, default=ROOT / "evals" / "reports" / "responses.jsonl")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "evals" / "reports" / "latest")
    parser.add_argument("--timeout", type=float, default=300.0)
    parser.add_argument("--limit", type=int)
    parser.add_argument(
        "--case-id",
        action="append",
        dest="case_ids",
        help="run only this case ID; repeat to select multiple cases",
    )
    parser.add_argument("--include-draft", action="store_true")
    parser.add_argument("--deepeval", action="store_true", help="run paid LLM-as-a-judge metrics")
    parser.add_argument("--force", action="store_true", help="recollect successful cases instead of skipping them")
    parser.add_argument("--baseline", type=Path, help="baseline report.json for the compare command")
    parser.add_argument("--candidate", type=Path, help="candidate report.json for the compare command")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "compare":
        if not args.baseline or not args.candidate:
            print("compare requires --baseline and --candidate", file=sys.stderr)
            return 2
        return compare_reports(args.baseline, args.candidate)
    cases = load_cases(args.dataset, include_draft=args.include_draft)
    if args.case_ids:
        requested = set(args.case_ids)
        available = {case.case_id for case in cases}
        unknown = sorted(requested - available)
        if unknown:
            print(f"unknown case IDs: {', '.join(unknown)}", file=sys.stderr)
            return 2
        cases = [case for case in cases if case.case_id in requested]
    if args.limit is not None:
        cases = cases[: max(0, args.limit)]
    if args.command == "validate":
        source_ids = set(_load_manifest(args.manifest)[0].values())
        missing = sorted({item for case in cases for item in case.gold_source_ids} - source_ids)
        if missing:
            print(f"dataset references unknown corpus IDs: {', '.join(missing)}", file=sys.stderr)
            return 1
        print(f"validated {len(cases)} cases against {len(source_ids)} corpus documents")
        return 0
    if args.command in {"collect", "run"}:
        asyncio.run(collect(cases, args.base_url, args.responses, args.manifest, args.timeout, force=args.force))
    if args.command in {"score", "run"}:
        summary, _ = score(cases, args.responses, args.output_dir, args.deepeval, args.dataset)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        print(f"report: {args.output_dir / 'report.md'}")
        return 1 if summary["failed_cases"] else 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
