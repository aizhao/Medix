"""
证据综合器

整合多个来源的信息，生成结构化的研究报告
"""
from typing import List, Dict, Any, Optional
from dataclasses import dataclass, field
from datetime import datetime
from loguru import logger

from core import LLMClient
from knowledge.web_search import SearchResult
from knowledge.medrgag import EvidenceDocument


@dataclass
class ResearchReport:
    """研究报告数据结构"""
    query: str  # 原始查询
    key_findings: List[str] = field(default_factory=list)  # 关键发现
    evidence_level: str = "C"  # 证据等级（A/B/C）
    sources: List[Dict[str, Any]] = field(default_factory=list)  # 信息来源
    confidence: float = 0.0  # 置信度 (0-1)
    conflicts: List[str] = field(default_factory=list)  # 信息冲突
    summary: str = ""  # 综合总结
    recommendations: List[str] = field(default_factory=list)  # 建议
    evidence_trace: Dict[str, Any] = field(default_factory=dict)
    unresolved_knowledge: List[str] = field(default_factory=list)
    created_at: datetime = field(default_factory=datetime.now)


class EvidenceSynthesizer:
    """
    证据综合器

    功能：
    - 整合多个来源的信息
    - 识别信息冲突和一致性
    - 生成结构化的研究报告
    """

    def __init__(self, llm_client: Optional[LLMClient] = None):
        """
        初始化综合器

        Args:
            llm_client: LLM 客户端
        """
        self.llm_client = llm_client or LLMClient()

    async def synthesize(
        self,
        query: str,
        web_results: List[SearchResult] = None,
        kb_results: List[Dict[str, Any]] = None
    ) -> ResearchReport:
        """
        综合多来源信息

        Args:
            query: 研究问题
            web_results: 网络搜索结果
            kb_results: 知识库检索结果

        Returns:
            研究报告
        """
        logger.info(f"Synthesizing evidence for: {query}")

        if web_results is None:
            web_results = []
        if kb_results is None:
            kb_results = []

        # 构建综合提示
        prompt = self._build_synthesis_prompt(query, web_results, kb_results)

        try:
            # 调用 LLM 进行综合
            response = await self.llm_client.chat([
                {"role": "user", "content": prompt}
            ])

            # 解析响应生成报告
            report = self._parse_response(query, response, web_results, kb_results)

            logger.info(f"Research report generated: {len(report.key_findings)} findings")
            return report

        except Exception as e:
            logger.error(f"Evidence synthesis error: {e}")
            # 返回空报告
            return ResearchReport(
                query=query,
                summary=f"综合失败：{str(e)}"
            )

    async def synthesize_evidence(
        self,
        query: str,
        evidence: List[EvidenceDocument],
        evidence_trace: Optional[Dict[str, Any]] = None,
        unresolved_knowledge: Optional[List[str]] = None,
    ) -> ResearchReport:
        """Synthesize the paper-style selected evidence with provenance rules.

        This is intentionally separate from ``synthesize`` so existing callers
        remain compatible while the Safe-MedRGAG workflow can require citation
        IDs and keep generated contexts distinguishable from external sources.
        """
        evidence = evidence or []
        unresolved_knowledge = unresolved_knowledge or []
        prompt = self._build_evidence_prompt(query, evidence, unresolved_knowledge)
        try:
            response = await self.llm_client.chat([
                {"role": "user", "content": prompt}
            ], temperature=0.2)
            report = self._parse_response(query, response, [], [])
        except Exception as exc:
            logger.error(f"Evidence synthesis error: {exc}")
            report = ResearchReport(query=query, summary=f"综合失败：{exc}")

        # Generated background can influence reasoning but must never be exposed
        # as a source that the UI or the user could cite.
        report.sources = [doc.public_source() for doc in evidence if doc.is_external_citation]
        report.evidence_trace = evidence_trace or {}
        report.unresolved_knowledge = unresolved_knowledge
        report.confidence = self._evidence_confidence(evidence, unresolved_knowledge)
        # Generated contexts can support reasoning but never become citations.
        if any(doc.is_generated for doc in evidence):
            report.evidence_trace["generated_contexts_are_citations"] = False
            report.evidence_trace["generated_context_ids"] = [
                doc.id for doc in evidence if doc.is_generated
            ]
        return report

    def _build_evidence_prompt(
        self,
        query: str,
        evidence: List[EvidenceDocument],
        unresolved: List[str],
    ) -> str:
        blocks = []
        has_external = any(doc.is_external_citation for doc in evidence)
        for doc in evidence:
            kind = "GENERATED_BACKGROUND" if doc.is_generated else "RETRIEVED_SOURCE"
            blocks.append(
                f"[{doc.id}] ({kind}; citation_allowed={doc.is_external_citation}) "
                f"{doc.title}\n{doc.text[:1800]}"
            )
        unresolved_text = "；".join(unresolved) or "无"
        generation_policy = (
            "优先依据检索来源作答；没有可用外部来源时，可结合可靠的模型知识提供一般性信息，"
            "必须明确说明尚需权威资料核验，不得编造文献、指南、链接或引用 ID。"
            if not has_external else
            "请基于检索来源作答；证据不足时可以补充可靠的模型知识，但必须区分来源事实与模型推断，"
            "不得编造文献、指南、链接或引用 ID。"
        )
        return f"""你是医学证据综合专家。{generation_policy}
检索来源可以支持事实；GENERATED_BACKGROUND 只能帮助组织推理，不能被写成外部文献或指南，也不能作为引用。
每条关键发现尽量在句末使用真实检索文档 ID，如 [kb-...]；不要引用 generated 文档 ID。
证据不足、来源冲突或缺失知识必须明确说明，不要补造剂量、阈值、年份或来源。

【用户问题】
{query}

【候选上下文】
{chr(10).join(blocks) or '无可用证据'}

【已识别但未解决的知识缺口】
{unresolved_text}

请按以下格式输出：
【关键发现】
- 3-5 条，每条包含可用的真实检索文档 ID
【证据等级】
- A/B/C，并说明依据
【信息冲突】
- 冲突或“无明显冲突”
【综合总结】
- 客观、保守，说明适用范围
【建议】
- 必要时说明就医或进一步核实
"""

    @staticmethod
    def _evidence_confidence(
        evidence: List[EvidenceDocument], unresolved: List[str]
    ) -> float:
        external = [doc for doc in evidence if doc.is_external_citation]
        if not external:
            return 0.15 if evidence else 0.0
        authority = sum(doc.authority for doc in external) / len(external)
        relevance = sum(
            doc.rerank_score if doc.rerank_score is not None else doc.retrieval_score
            for doc in external
        ) / len(external)
        coverage = min(1.0, len(external) / 3.0)
        value = 0.15 + 0.30 * authority + 0.25 * relevance + 0.20 * coverage
        value -= min(0.20, 0.05 * len(unresolved))
        return max(0.0, min(0.95, value))

    def _build_synthesis_prompt(
        self,
        query: str,
        web_results: List[SearchResult],
        kb_results: List[Dict[str, Any]]
    ) -> str:
        """构建综合提示"""
        prompt = f"""你是医学证据综合专家。请整合以下来源的信息，回答用户问题。

【用户问题】
{query}

"""

        # 添加网络搜索结果
        if web_results:
            prompt += "【网络搜索结果】\n"
            for i, result in enumerate(web_results[:5], 1):
                prompt += f"{i}. {result.title}\n"
                prompt += f"   来源: {result.url}\n"
                prompt += f"   摘要: {result.snippet}\n\n"

        # 添加知识库检索结果（Milvus 返回的字典）
        if kb_results:
            prompt += "【知识库检索结果】\n"
            for i, doc in enumerate(kb_results[:5], 1):
                metadata = doc.get('metadata', {})
                prompt += f"{i}. {metadata.get('title', '医学知识')}\n"
                prompt += f"   内容: {doc.get('content', '')[:300]}...\n"
                prompt += f"   相似度: {doc.get('score', 0):.2f}\n\n"

        prompt += """
请生成综合研究报告，包含以下部分：

【关键发现】
- 列出 3-5 条最重要的发现
- 每条发现应简洁明确

【证据等级】
- A级：高质量随机对照试验或系统评价
- B级：队列研究或病例对照研究
- C级：专家共识或观察性研究
- 基于提供的信息来源，判断证据等级

【信息来源】
- 列出主要参考来源（网站或文档标题）

【置信度】
- 0.0-1.0 之间的数值
- 基于信息来源的权威性和一致性

【信息冲突】
- 如果不同来源存在矛盾，明确指出
- 如果没有冲突，写"无明显冲突"

【综合总结】
- 200-300字的综合性回答
- 客观、专业、易懂

【建议】
- 给出 2-3 条实用建议
- 如需就医，明确指出

**输出格式**：
按照上述结构输出，使用【】标记各个部分。
"""

        return prompt

    def _parse_response(
        self,
        query: str,
        response: str,
        web_results: List[SearchResult],
        kb_results: List[Dict[str, Any]]
    ) -> ResearchReport:
        """解析 LLM 响应"""
        import re

        report = ResearchReport(query=query)

        # 提取关键发现
        findings_match = re.search(r'【关键发现】(.*?)【', response, re.DOTALL)
        if findings_match:
            findings_text = findings_match.group(1).strip()
            report.key_findings = [
                line.strip('- ').strip()
                for line in findings_text.split('\n')
                if line.strip() and line.strip().startswith('-')
            ]

        # 提取证据等级
        evidence_match = re.search(r'【证据等级】(.*?)【', response, re.DOTALL)
        if evidence_match:
            evidence_text = evidence_match.group(1).strip()
            if 'A级' in evidence_text or 'A 级' in evidence_text:
                report.evidence_level = "A"
            elif 'B级' in evidence_text or 'B 级' in evidence_text:
                report.evidence_level = "B"
            else:
                report.evidence_level = "C"

        # 提取置信度
        confidence_match = re.search(r'【置信度】(.*?)【', response, re.DOTALL)
        if confidence_match:
            confidence_text = confidence_match.group(1).strip()
            # 尝试提取数字
            numbers = re.findall(r'0\.\d+|\d+\.\d+', confidence_text)
            if numbers:
                try:
                    report.confidence = float(numbers[0])
                except:
                    report.confidence = 0.5
        else:
            report.confidence = 0.5

        # 提取信息冲突
        conflicts_match = re.search(r'【信息冲突】(.*?)【', response, re.DOTALL)
        if conflicts_match:
            conflicts_text = conflicts_match.group(1).strip()
            if "无" not in conflicts_text and "没有" not in conflicts_text:
                report.conflicts = [
                    line.strip('- ').strip()
                    for line in conflicts_text.split('\n')
                    if line.strip() and line.strip().startswith('-')
                ]

        # 提取综合总结
        summary_match = re.search(r'【综合总结】(.*?)【', response, re.DOTALL)
        if summary_match:
            report.summary = summary_match.group(1).strip()
        else:
            # 降级：使用整个响应
            report.summary = response[:500]

        # 提取建议
        recommendations_match = re.search(r'【建议】(.*?)(?:【|$)', response, re.DOTALL)
        if recommendations_match:
            recommendations_text = recommendations_match.group(1).strip()
            report.recommendations = [
                line.strip('- ').strip()
                for line in recommendations_text.split('\n')
                if line.strip() and line.strip().startswith('-')
            ]

        # 收集来源
        for result in web_results[:5]:
            report.sources.append({
                "type": "web",
                "title": result.title,
                "url": result.url
            })

        for doc in kb_results[:5]:
            metadata = doc.get('metadata', {})
            report.sources.append({
                "type": "knowledge_base",
                "title": metadata.get("title", "医学知识"),
                "id": doc.get('id', 'unknown')
            })

        return report

    def format_report(self, report: ResearchReport) -> str:
        """格式化报告为可读文本"""
        output = f"""
# 深度研究报告

**研究问题**: {report.query}
**生成时间**: {report.created_at.strftime('%Y-%m-%d %H:%M:%S')}

## 【关键发现】
"""
        for i, finding in enumerate(report.key_findings, 1):
            output += f"{i}. {finding}\n"

        output += f"""
## 【证据等级】
{report.evidence_level} 级

## 【置信度】
{report.confidence:.2f}

"""

        if report.conflicts:
            output += "## 【信息冲突】\n"
            for conflict in report.conflicts:
                output += f"- {conflict}\n"
            output += "\n"

        output += f"""
## 【综合总结】
{report.summary}

"""

        if report.recommendations:
            output += "## 【建议】\n"
            for i, rec in enumerate(report.recommendations, 1):
                output += f"{i}. {rec}\n"
            output += "\n"

        if report.sources:
            output += "## 【信息来源】\n"
            for i, source in enumerate(report.sources, 1):
                if source["type"] in {"web", "authoritative_web", "medical_reference"}:
                    output += f"{i}. {source['title']}\n"
                    output += f"   {source['url']}\n"
                elif source.get("type") == "generated":
                    output += f"{i}. {source['title']} (生成背景，不可作为外部引用)\n"
                else:
                    output += f"{i}. {source['title']} (知识库)\n"

        return output
