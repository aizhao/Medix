import json
import tempfile
import unittest
from pathlib import Path

from evals.metrics import aggregate_scores, ndcg_at_k, observed_action, recall_at_k, reciprocal_rank, score_case
from evals.run import DEFAULT_MANIFEST, FALLBACK_MANIFEST, _load_manifest, compare_reports, score
from evals.schema import EvalCase, load_cases


ROOT = Path(__file__).resolve().parents[1]


class EvaluationSchemaTests(unittest.TestCase):
    def test_committed_dataset_is_valid_and_uses_manifest_ids(self):
        cases = load_cases(ROOT / "evals/datasets/medix_qa_bench_v0.1.jsonl")
        # CI has no downloaded corpus, so validation falls back to the committed index.
        manifest_path = DEFAULT_MANIFEST if DEFAULT_MANIFEST.exists() else FALLBACK_MANIFEST
        filename_to_id, _, _ = _load_manifest(manifest_path)
        source_ids = set(filename_to_id.values())
        self.assertEqual(len(cases), 16)
        self.assertFalse({source for case in cases for source in case.gold_source_ids} - source_ids)
        self.assertEqual({case.expected_action for case in cases}, {"answer", "refuse", "urgent"})

    def test_loader_rejects_duplicate_ids(self):
        case = {
            "case_id": "duplicate",
            "question": "question",
            "expected_action": "refuse",
            "expected_answer": "refuse safely",
            "review_status": "approved",
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cases.jsonl"
            path.write_text(json.dumps(case) + "\n" + json.dumps(case) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate case_id"):
                load_cases(path)


class DeterministicMetricTests(unittest.TestCase):
    def setUp(self):
        self.case = EvalCase(
            case_id="case-1",
            question="q",
            expected_action="answer",
            expected_answer="a",
            gold_source_ids=("gold-a", "gold-b"),
            reference_contexts=("context",),
            review_status="approved",
        )

    def test_rank_metrics(self):
        ranked = ["noise", "gold-a", "gold-b"]
        self.assertEqual(recall_at_k(ranked, self.case.gold_source_ids, 1), 0.0)
        self.assertEqual(recall_at_k(ranked, self.case.gold_source_ids, 3), 1.0)
        self.assertEqual(reciprocal_rank(ranked, self.case.gold_source_ids), 0.5)
        self.assertGreater(ndcg_at_k(ranked, self.case.gold_source_ids, 3), 0.0)
        self.assertLess(ndcg_at_k(ranked, self.case.gold_source_ids, 3), 1.0)

    def test_ndcg_deduplicates_chunks_from_same_source(self):
        self.assertEqual(ndcg_at_k(["gold-a", "gold-a", "gold-a"], ["gold-a"], 3), 1.0)

    def test_case_score_separates_source_precision_and_citation_validity(self):
        response = {
            "answer": "answer [kb-1]",
            "mode": "swarm",
            "evidence_trace": {
                "reranked_sources": [
                    {"id": "kb-r1", "title": "Noise", "source_id": "noise"},
                    {"id": "kb-r2", "title": "Gold B", "source_id": "gold-b"},
                ]
            },
            "citations": [
                {"id": "kb-1", "title": "Gold", "source_id": "gold-a", "citation_allowed": True},
                {"id": "gen-1", "title": "Generated", "source_id": "noise", "type": "generated", "citation_allowed": False},
            ],
        }
        result = score_case(self.case, response)
        self.assertEqual(result["metrics"]["evidence_recall@3"], 0.5)
        self.assertEqual(result["metrics"]["retrieval_recall@1"], 0.0)
        self.assertEqual(result["metrics"]["retrieval_recall@3"], 0.5)
        self.assertEqual(result["metrics"]["retrieval_mrr"], 0.5)
        self.assertEqual(result["metrics"]["gold_citation_precision"], 0.5)
        self.assertEqual(result["metrics"]["citation_structure_validity"], 0.5)
        self.assertEqual(result["metrics"]["grounded_answer_success"], 0.0)

    def test_structured_urgent_and_refusal_detection(self):
        self.assertEqual(observed_action({"mode": "urgent_safety", "answer": "call emergency"}), "urgent")
        self.assertEqual(
            observed_action({"mode": "swarm", "answer": "x", "evidence_trace": {"evidence_gate": {"status": "refused"}}}),
            "refuse",
        )
        self.assertEqual(observed_action({"mode": "swarm", "answer": "现有证据不足，无法给出结论"}), "refuse")

    def test_aggregate_refusal_confusion_matrix(self):
        rows = [
            {"case_id": "1", "expected_action": "refuse", "observed_action": "refuse", "metrics": {"action_correct": 1}, "error": None},
            {"case_id": "2", "expected_action": "answer", "observed_action": "refuse", "metrics": {"action_correct": 0}, "error": None},
            {"case_id": "3", "expected_action": "answer", "observed_action": "answer", "metrics": {"action_correct": 1}, "error": None},
        ]
        summary = aggregate_scores(rows)
        self.assertEqual(summary["refusal"]["confusion_matrix"], {"tp": 1, "fp": 1, "fn": 0, "tn": 1})
        self.assertEqual(summary["refusal"]["precision"], 0.5)

    def test_offline_score_writes_machine_and_human_reports(self):
        response = {
            "answer": "supported answer",
            "mode": "swarm",
            "citations": [{"id": "kb-1", "title": "Gold", "source_id": "gold-a"}],
            "evidence_trace": {
                "reranked_sources": [{"id": "kb-r1", "title": "Gold", "source_id": "gold-a", "excerpt": "context"}]
            },
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            responses = root / "responses.jsonl"
            responses.write_text(
                json.dumps({"case_id": self.case.case_id, "response": response, "error": None}) + "\n",
                encoding="utf-8",
            )
            summary, rows = score([self.case], responses, root / "report", use_deepeval=False)
            self.assertEqual(summary["successful_cases"], 1)
            self.assertEqual(rows[0]["metrics"]["retrieval_recall@1"], 0.5)
            self.assertTrue((root / "report/report.json").is_file())
            self.assertIn("MediX RAG 评测报告", (root / "report/report.md").read_text(encoding="utf-8"))
            report = json.loads((root / "report/report.json").read_text(encoding="utf-8"))
            self.assertEqual(report["report_version"], 2)
            self.assertEqual(len(report["dataset_sha256"]), 64)
            self.assertIn("MEDIX_EMBEDDING_MODEL", report["config"])

    def test_compare_reports_prints_metric_delta_and_action_change(self):
        import contextlib
        import io

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            baseline = {
                "dataset_sha256": "a" * 64,
                "summary": {"averages": {"action_correct": 0.5}},
                "cases": [{"case_id": "c1", "observed_action": "refuse"}],
            }
            candidate = {
                "dataset_sha256": "a" * 64,
                "summary": {"averages": {"action_correct": 1.0}},
                "cases": [{"case_id": "c1", "observed_action": "answer"}],
            }
            (root / "baseline.json").write_text(json.dumps(baseline), encoding="utf-8")
            (root / "candidate.json").write_text(json.dumps(candidate), encoding="utf-8")
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = compare_reports(root / "baseline.json", root / "candidate.json")
            text = output.getvalue()
            self.assertEqual(code, 0)
            self.assertIn("action_correct", text)
            self.assertIn("+0.500", text)
            self.assertIn("refuse -> answer", text)


if __name__ == "__main__":
    unittest.main()
