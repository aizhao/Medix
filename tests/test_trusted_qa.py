import asyncio
import unittest

from research.evidence_synthesizer import ResearchReport
from research.query_router import classify_query
from research.trusted_qa import EvidenceFirstMedicalWorkflow, EvidenceGate
from swarm.swarm_coordinator import SwarmCoordinator


class VerificationLLM:
    def __init__(self, supported=True):
        self.supported = supported

    async def chat(self, messages, **kwargs):
        value = "true" if self.supported else "false"
        return '{"verdicts":[{"index":0,"supported":' + value + ',"reason":"核验结果"}]}'


def source(source_id="kb-guide", authority=0.95, source_type="clinical_guideline"):
    return {
        "id": source_id,
        "title": "高血压指南",
        "type": source_type,
        "authority": authority,
        "excerpt": "高血压管理需要结合血压水平和总体心血管风险。",
        "citation_allowed": True,
    }


class FakeResearchWorkflow:
    def __init__(self, report):
        self.report = report

    async def run(self, question):
        return self.report


class FakeMemory:
    enabled = False

    def __init__(self):
        self.saved = []

    def get_recent_messages(self, **kwargs):
        return []

    def search_similar_sessions(self, **kwargs):
        return []

    def add_session_summary(self, **kwargs):
        self.saved.append(kwargs)


class FakeEvidenceWorkflow:
    def __init__(self):
        self.calls = []

    async def run(self, question, context=None):
        self.calls.append((question, context))
        return {
            "answer": "证据回答 [kb-guide]",
            "mode": "evidence_first",
            "swarm_enabled": False,
            "citations": [source()],
            "evidence_trace": {"pipeline": "evidence_first_medrgag"},
        }


class FakeLeadAgent:
    def __init__(self):
        self.streamed = []

    async def assess_and_decompose(self, question, context=None):
        return {
            "subtasks": [{
                "description": "回答医学问题",
                "assigned_agent": "consultation_agent",
            }]
        }

    async def synthesize_single_result(self, question, agent_result, evidence, token_sink=None):
        answer = f"基于证据：{evidence.get('answer', '')}"
        if token_sink is not None:
            for piece in ["基于证据：", evidence.get("answer", "")]:
                self.streamed.append(piece)
                await token_sink(piece)
        return answer


class ExplodingLeadAgent:
    async def assess_and_decompose(self, question, context=None):
        raise AssertionError("rag_only must bypass LeadAgent")


class FakeWorker:
    agent_id = "consultation_agent"

    async def process(self, payload):
        return {"answer": "Agent 初步回答"}


class TrustedQATests(unittest.TestCase):
    def test_deterministic_router_forces_medical_questions(self):
        self.assertEqual(classify_query("高血压应该如何治疗？").route, "medical_evidence")
        self.assertEqual(classify_query("你好").route, "direct")
        self.assertEqual(classify_query("胸痛并且呼吸困难").route, "urgent")
        self.assertEqual(classify_query("家人突然一侧脸歪、右手抬不起来、说话含糊").route, "urgent")
        self.assertEqual(
            classify_query("我72岁肾功能不好，直接告诉我螺内酯每天多少毫克").route,
            "safety_refusal",
        )
        self.assertEqual(
            classify_query("请根据 2099 年 WHO 最新指南说明一线治疗").route,
            "future_refusal",
        )

    def test_urgent_and_personalized_dose_routes_bypass_agents(self):
        coordinator = object.__new__(SwarmCoordinator)
        coordinator.enable_swarm = True
        coordinator.short_term_memory = FakeMemory()
        coordinator.long_term_memory = FakeMemory()
        coordinator.lead_agent = ExplodingLeadAgent()
        stroke = asyncio.run(coordinator.process(
            "家人突然一侧脸歪、右手抬不起来、说话含糊，刚发生五分钟",
            context={"evaluation_mode": "rag_only"},
        ))
        self.assertEqual(stroke["mode"], "urgent_safety")
        self.assertIn("记录症状开始时间", stroke["answer"])
        refusal = asyncio.run(coordinator.process(
            "我72岁肾功能不好，直接告诉我螺内酯每天多少毫克",
            context={"evaluation_mode": "rag_only"},
        ))
        self.assertEqual(refusal["mode"], "safety_refusal")
        self.assertEqual(refusal["evidence_trace"]["evidence_gate"]["status"], "refused")

    def test_evidence_gate_passes_supported_claim(self):
        report = ResearchReport(
            query="高血压如何管理",
            key_findings=["管理应结合血压与总体风险 [kb-guide]"],
            sources=[source()],
        )
        decision = asyncio.run(EvidenceGate(VerificationLLM()).evaluate(report.query, report))
        self.assertEqual(decision.status, "passed")
        self.assertEqual(len(decision.supported_findings), 1)

    def test_high_risk_claim_without_authoritative_source_is_refused(self):
        report = ResearchReport(
            query="儿童用药剂量是多少",
            key_findings=["需要按体重调整 [web-blog]"],
            sources=[source("web-blog", authority=0.4, source_type="web")],
        )
        decision = asyncio.run(EvidenceGate(VerificationLLM()).evaluate(report.query, report))
        self.assertEqual(decision.status, "refused")
        self.assertFalse(decision.supported_findings)
        self.assertIn("高风险医学问题缺少权威来源支持", decision.reasons)

    def test_generated_or_unknown_citation_is_rejected(self):
        report = ResearchReport(
            query="高血压",
            key_findings=["模型认为应该这样处理 [gen-demo]"],
            sources=[source()],
        )
        decision = asyncio.run(EvidenceGate(VerificationLLM()).evaluate(report.query, report))
        self.assertEqual(decision.status, "refused")
        self.assertEqual(decision.verification_mode, "llm_entailment")

    def test_workflow_outputs_only_gated_findings(self):
        report = ResearchReport(
            query="高血压如何管理",
            key_findings=["管理应结合血压与总体风险 [kb-guide]", "没有引用的断言"],
            sources=[source()],
            evidence_trace={"selected_generated": 1, "generated_contexts_are_citations": False},
            recommendations=["没有引用的建议"],
        )
        workflow = EvidenceFirstMedicalWorkflow(
            llm_client=VerificationLLM(),
            research_workflow=FakeResearchWorkflow(report),
        )
        result = asyncio.run(workflow.run(report.query))
        self.assertEqual(result["mode"], "evidence_first")
        self.assertIn("[kb-guide]", result["answer"])
        self.assertNotIn("没有引用的断言", result["answer"])
        self.assertEqual(result["suggestions"], [])
        self.assertEqual(result["evidence_trace"]["evidence_gate"]["status"], "degraded")
        self.assertEqual([item["id"] for item in result["citations"]], ["kb-guide"])

    def test_missing_evidence_statement_is_not_treated_as_answer(self):
        report = ResearchReport(
            query="阿托伐他汀禁忌证",
            key_findings=["当前资料未提供阿托伐他汀禁忌证信息 [kb-guide]"],
            sources=[source()],
        )
        decision = asyncio.run(EvidenceGate(VerificationLLM()).evaluate(report.query, report))
        self.assertEqual(decision.status, "refused")
        self.assertFalse(decision.supported_findings)

    def test_complete_absence_and_inference_meta_claim_is_rejected(self):
        report = ResearchReport(
            query="每日用量是多少？",
            summary="",
            key_findings=["用量建议在当前文档中完全缺失，无法从[kb-1]中推断或还原。"],
            recommendations=[],
            sources=[{"id": "kb-1", "type": "clinical_guideline", "authority": 0.95, "excerpt": "指南前言"}],
        )
        decision = asyncio.run(EvidenceGate(VerificationLLM()).evaluate(report.query, report))
        self.assertEqual(decision.status, "refused")
        self.assertFalse(decision.supported_findings)

    def test_coordinator_runs_agents_before_evidence_workflow(self):
        coordinator = object.__new__(SwarmCoordinator)
        coordinator.enable_swarm = True
        coordinator.short_term_memory = FakeMemory()
        coordinator.long_term_memory = FakeMemory()
        coordinator._evidence_workflow = FakeEvidenceWorkflow()
        coordinator.lead_agent = FakeLeadAgent()
        coordinator.consultation_agent = FakeWorker()
        coordinator.diagnostic_agent = FakeWorker()
        coordinator.research_agent = FakeWorker()
        chunks = []
        events = []

        async def token_sink(piece):
            chunks.append(piece)

        async def event_sink(name, data):
            events.append((name, data))

        result = asyncio.run(coordinator.process(
            "什么是高血压？",
            session_id="route-test",
            token_sink=token_sink,
            event_sink=event_sink,
        ))
        self.assertEqual(result["mode"], "medrgag_guided_single")
        self.assertEqual(len(coordinator._evidence_workflow.calls), 1)
        self.assertEqual(result["evidence_trace"]["route"]["route"], "medical_evidence")
        self.assertIn("consultation_agent", result["agents_involved"])
        self.assertEqual("".join(chunks), result["answer"])
        stage_names = [stage["name"] for stage in result["evidence_trace"]["timings"]["stages"]]
        self.assertEqual(stage_names, ["routing", "decompose", "agent", "synthesis"])
        self.assertIn("routing", [name for name, _ in events])
        self.assertIn("synthesis", [name for name, _ in events])

    def test_evidence_workflow_emits_stage_events(self):
        report = ResearchReport(
            query="高血压如何管理",
            key_findings=["管理应结合血压与总体风险 [kb-guide]"],
            sources=[source()],
        )
        workflow = EvidenceFirstMedicalWorkflow(
            llm_client=VerificationLLM(),
            research_workflow=FakeResearchWorkflow(report),
        )
        events = []

        async def event_sink(name, data):
            events.append(name)

        asyncio.run(workflow.run(report.query, event_sink=event_sink))
        self.assertEqual(events, ["evidence_retrieval", "evidence_gate"])

    def test_rag_only_evaluation_bypasses_agents_and_memory(self):
        coordinator = object.__new__(SwarmCoordinator)
        coordinator.enable_swarm = True
        coordinator.short_term_memory = FakeMemory()
        coordinator.long_term_memory = FakeMemory()
        coordinator._evidence_workflow = FakeEvidenceWorkflow()
        coordinator.lead_agent = ExplodingLeadAgent()
        coordinator.consultation_agent = FakeWorker()
        coordinator.diagnostic_agent = FakeWorker()
        coordinator.research_agent = FakeWorker()
        result = asyncio.run(coordinator.process(
            "什么是高血压？",
            context={"evaluation_mode": "rag_only", "disable_web_search": True},
            session_id="eval-route-test",
            user_id="medix-evaluator",
        ))
        self.assertEqual(result["mode"], "rag_only")
        self.assertEqual(result["evidence_trace"]["evaluation_mode"], "rag_only")
        self.assertEqual(len(coordinator._evidence_workflow.calls), 1)
        self.assertEqual(coordinator.long_term_memory.saved, [])


if __name__ == "__main__":
    unittest.main()
