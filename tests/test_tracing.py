import os
import unittest
from unittest import mock

from core.tracing import (
    RequestTrace,
    activate_trace,
    current_trace,
    deactivate_trace,
    record_llm_call,
    trace_stage,
)


class TracingTests(unittest.TestCase):
    def test_stage_and_usage_are_collected(self):
        trace = RequestTrace()
        token = activate_trace(trace)
        try:
            with trace_stage("retrieval", "检索证据"):
                pass
            record_llm_call("demo-model", 100, 20, 35)
        finally:
            deactivate_trace(token)

        snapshot = trace.to_dict()
        self.assertEqual(snapshot["stages"][0]["name"], "retrieval")
        self.assertEqual(snapshot["stages"][0]["label"], "检索证据")
        self.assertEqual(snapshot["usage"], {"prompt_tokens": 100, "completion_tokens": 20, "calls": 1})
        self.assertIsNone(snapshot["cost_usd"])

    def test_cost_uses_env_prices(self):
        trace = RequestTrace()
        token = activate_trace(trace)
        try:
            record_llm_call("demo-model", 1_000_000, 500_000, 10)
        finally:
            deactivate_trace(token)

        with mock.patch.dict(
            os.environ,
            {"MEDIX_LLM_PRICE_INPUT_PER_1M": "2", "MEDIX_LLM_PRICE_OUTPUT_PER_1M": "8"},
        ):
            snapshot = trace.to_dict()
        self.assertAlmostEqual(snapshot["cost_usd"], 2 + 4)

    def test_stage_outside_trace_is_noop(self):
        self.assertIsNone(current_trace())
        with trace_stage("routing", "路由"):
            pass
        record_llm_call("demo-model", 1, 1, 1)


if __name__ == "__main__":
    unittest.main()