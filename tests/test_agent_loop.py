import asyncio
import json
import unittest

from config import AGENT_LOOP_CONFIG
from core.agent_loop import AgentLoop
from core.llm_client import LLMResponse, ToolCall


def _tool_call(idx, name=None):
    return ToolCall(id=f"call-{idx}", name=name or f"skill_{idx}", arguments={"q": idx})


class _FakeLLMClient:
    def __init__(self, scripted):
        self.scripted = list(scripted)
        self.messages_seen = []

    async def chat_with_tools(self, messages, tools=None, tool_choice="auto",
                              temperature=None, max_tokens=None, **kwargs):
        self.messages_seen.append([dict(m) for m in messages])
        if not self.scripted:
            raise AssertionError("scripted responses exhausted")
        return self.scripted.pop(0)

    def create_tool_message(self, tool_call_id, tool_name, result):
        return {
            "role": "tool",
            "tool_call_id": tool_call_id,
            "name": tool_name,
            "content": json.dumps(result, ensure_ascii=False),
        }


class _FakeAgent:
    config = {"temperature": 0.0}

    def __init__(self, scripted, executed, agent_id="test_agent"):
        self.agent_id = agent_id
        self.llm_client = _FakeLLMClient(scripted)
        self.executed = executed

    def get_system_prompt(self):
        return "sys"

    def get_tools_for_llm(self):
        return []

    def format_user_input(self, input_data):
        return input_data.get("question", str(input_data))

    async def execute_tool(self, tool_name, arguments):
        self.executed.append((tool_name, arguments))
        return {"ok": True}


def _final(text):
    return LLMResponse(content=text, tool_calls=[], finish_reason="stop")


class BudgetTests(unittest.TestCase):
    def _run(self, loop, agent, question="q"):
        return asyncio.run(loop.run(agent, {"question": question}))

    def test_single_batch_cannot_exceed_budget(self):
        executed = []
        agent = _FakeAgent([
            LLMResponse(content=None, tool_calls=[_tool_call(1), _tool_call(2), _tool_call(3)],
                        finish_reason="tool_calls"),
            _final("最终答案"),
        ], executed)
        loop = AgentLoop(max_iterations=5, max_tool_calls=2)

        result = self._run(loop, agent)

        self.assertEqual(result["answer"], "最终答案")
        self.assertEqual([name for name, _ in executed], ["skill_1", "skill_2"])
        # 被跳过的第三个调用必须收到 tool 消息，保持消息格式合法
        second_call_messages = agent.llm_client.messages_seen[1]
        tool_contents = [m["content"] for m in second_call_messages if m["role"] == "tool"]
        self.assertEqual(len(tool_contents), 3)
        self.assertTrue(any("未执行" in c for c in tool_contents))

    def test_budget_checked_across_batches(self):
        executed = []
        agent = _FakeAgent([
            LLMResponse(content=None, tool_calls=[_tool_call(1)], finish_reason="tool_calls"),
            LLMResponse(content=None, tool_calls=[_tool_call(2), _tool_call(3)],
                        finish_reason="tool_calls"),
            _final("答案"),
        ], executed)
        loop = AgentLoop(max_iterations=5, max_tool_calls=2)

        result = self._run(loop, agent)

        self.assertEqual(result["answer"], "答案")
        self.assertEqual([name for name, _ in executed], ["skill_1", "skill_2"])

    def test_concurrent_runs_do_not_share_counter(self):
        loop = AgentLoop(max_iterations=5, max_tool_calls=2)

        def make_agent(executed):
            return _FakeAgent([
                LLMResponse(content=None,
                            tool_calls=[_tool_call(1), _tool_call(2), _tool_call(3)],
                            finish_reason="tool_calls"),
                _final("done"),
            ], executed)

        executed_a, executed_b = [], []
        agent_a, agent_b = make_agent(executed_a), make_agent(executed_b)

        async def both():
            return await asyncio.gather(
                loop.run(agent_a, {"question": "a"}),
                loop.run(agent_b, {"question": "b"}),
            )

        results = asyncio.run(both())
        self.assertEqual([r["answer"] for r in results], ["done", "done"])
        self.assertEqual(len(executed_a), 2)
        self.assertEqual(len(executed_b), 2)

    def test_constructor_budget_precedence(self):
        self.assertEqual(AgentLoop().max_tool_calls, AGENT_LOOP_CONFIG["max_tool_calls"])
        self.assertEqual(AgentLoop(max_tool_calls=7).max_tool_calls, 7)


class ConstraintTests(unittest.TestCase):
    def _run(self, loop, agent):
        return asyncio.run(loop.run(agent, {"question": "q"}))

    def test_validator_reports_block_severity(self):
        from constraints import ConstraintValidator
        validator = ConstraintValidator()
        result = validator.validate_tool_call("consultation_agent", "disease_code")
        self.assertFalse(result["valid"])
        self.assertEqual(result["severity"], "block")
        self.assertTrue(validator.validate_tool_call("consultation_agent", "search_knowledge")["valid"])

    def test_blocked_tool_is_not_executed(self):
        executed = []
        agent = _FakeAgent([
            LLMResponse(content=None, tool_calls=[_tool_call(1, name="disease_code")],
                        finish_reason="tool_calls"),
            _final("已改用允许的工具回答"),
        ], executed, agent_id="consultation_agent")
        loop = AgentLoop(max_iterations=5, max_tool_calls=2)

        result = self._run(loop, agent)

        self.assertTrue(result["answer"].startswith("已改用允许的工具回答"))
        self.assertEqual(executed, [])
        blocked = [r for r in result["tool_results"] if r.get("blocked")]
        self.assertEqual(len(blocked), 1)
        self.assertIn("disease_code", blocked[0]["reason"])

    def test_warn_mode_still_executes(self):
        executed = []
        agent = _FakeAgent([
            LLMResponse(content=None, tool_calls=[_tool_call(1, name="disease_code")],
                        finish_reason="tool_calls"),
            _final("warn 模式下执行了"),
        ], executed, agent_id="consultation_agent")
        loop = AgentLoop(max_iterations=5, max_tool_calls=2, constraint_mode="warn")

        result = self._run(loop, agent)

        self.assertEqual([name for name, _ in executed], ["disease_code"])
        self.assertTrue(result["answer"].startswith("warn 模式下执行了"))


if __name__ == "__main__":
    unittest.main()
