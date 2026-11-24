"""Versioned, dependency-free schema for MediX evaluation datasets."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable, Literal


ExpectedAction = Literal["answer", "refuse", "urgent"]
ReviewStatus = Literal["draft", "approved"]


@dataclass(frozen=True)
class EvalCase:
    """One auditable medical QA golden.

    ``gold_source_ids`` use stable IDs from the frozen corpus manifest instead
    of SQLite row IDs, which can change when the corpus is re-registered.
    """

    case_id: str
    question: str
    expected_action: ExpectedAction
    expected_answer: str
    gold_source_ids: tuple[str, ...] = ()
    reference_contexts: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    review_status: ReviewStatus = "draft"
    notes: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "EvalCase":
        allowed_actions = {"answer", "refuse", "urgent"}
        action = str(value.get("expected_action", ""))
        if action not in allowed_actions:
            raise ValueError(f"invalid expected_action for {value.get('case_id')}: {action}")
        status = str(value.get("review_status", "draft"))
        if status not in {"draft", "approved"}:
            raise ValueError(f"invalid review_status for {value.get('case_id')}: {status}")
        case = cls(
            case_id=str(value.get("case_id", "")).strip(),
            question=str(value.get("question", "")).strip(),
            expected_action=action,  # type: ignore[arg-type]
            expected_answer=str(value.get("expected_answer", "")).strip(),
            gold_source_ids=tuple(str(item) for item in value.get("gold_source_ids", [])),
            reference_contexts=tuple(str(item) for item in value.get("reference_contexts", [])),
            tags=tuple(str(item) for item in value.get("tags", [])),
            review_status=status,  # type: ignore[arg-type]
            notes=str(value.get("notes", "")),
            metadata=dict(value.get("metadata") or {}),
        )
        case.validate()
        return case

    def validate(self) -> None:
        if not self.case_id:
            raise ValueError("case_id is required")
        if not self.question:
            raise ValueError(f"question is required for {self.case_id}")
        if not self.expected_answer:
            raise ValueError(f"expected_answer is required for {self.case_id}")
        if self.expected_action == "answer" and not self.gold_source_ids:
            raise ValueError(f"answer case {self.case_id} requires gold_source_ids")
        if self.expected_action == "answer" and not self.reference_contexts:
            raise ValueError(f"answer case {self.case_id} requires reference_contexts")
        if len(set(self.gold_source_ids)) != len(self.gold_source_ids):
            raise ValueError(f"duplicate gold_source_ids in {self.case_id}")

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        for name in ("gold_source_ids", "reference_contexts", "tags"):
            value[name] = list(value[name])
        return value


def load_cases(path: str | Path, *, include_draft: bool = False) -> list[EvalCase]:
    dataset_path = Path(path)
    cases: list[EvalCase] = []
    seen: set[str] = set()
    with dataset_path.open("r", encoding="utf-8") as handle:
        for line_number, raw in enumerate(handle, start=1):
            if not raw.strip() or raw.lstrip().startswith("#"):
                continue
            try:
                case = EvalCase.from_dict(json.loads(raw))
            except (json.JSONDecodeError, TypeError, ValueError) as exc:
                raise ValueError(f"{dataset_path}:{line_number}: {exc}") from exc
            if case.case_id in seen:
                raise ValueError(f"{dataset_path}:{line_number}: duplicate case_id {case.case_id}")
            seen.add(case.case_id)
            if include_draft or case.review_status == "approved":
                cases.append(case)
    if not cases:
        qualifier = " (drafts excluded)" if not include_draft else ""
        raise ValueError(f"no evaluation cases found in {dataset_path}{qualifier}")
    return cases


def dump_cases(path: str | Path, cases: Iterable[EvalCase]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        "".join(json.dumps(case.to_dict(), ensure_ascii=False) + "\n" for case in cases),
        encoding="utf-8",
    )
