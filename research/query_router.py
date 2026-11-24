"""Deterministic safety/evidence policy for the unified agent workflow."""
from __future__ import annotations

import re
from datetime import datetime
from dataclasses import asdict, dataclass
from typing import Any, Dict, Optional


@dataclass(frozen=True)
class QueryRoute:
    route: str
    reason: str
    high_risk: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


_SMALL_TALK = re.compile(
    r"^(你好|您好|嗨|hello|hi|谢谢|感谢|再见|早上好|下午好|晚上好|你是谁|你能做什么)[呀啊哦！!。.？?\s]*$",
    re.IGNORECASE,
)
_PRODUCT_OPERATION = re.compile(
    r"(上传|下载|删除|重命名|新建|知识库|切片|解析|向量|会话|登录|页面|按钮|怎么用|使用方法|系统设置|导入文件)",
    re.IGNORECASE,
)
_MEDICAL_TERMS = re.compile(
    r"(症状|疼|痛|发热|发烧|咳|喘|胸闷|头晕|恶心|呕吐|腹泻|出血|皮疹|"
    r"疾病|诊断|治疗|用药|药物|剂量|检查|化验|指标|血压|血糖|肿瘤|癌|感染|"
    r"指南|禁忌|副作用|不良反应|手术|预后|并发症|疫苗|怀孕|妊娠|儿童|婴儿|"
    r"doctor|medical|symptom|disease|diagnos|treat|drug|dose|medicine)",
    re.IGNORECASE,
)
_URGENT_SIGNS = re.compile(
    r"(胸痛.{0,8}(呼吸困难|大汗|濒死)|呼吸困难|无法呼吸|意识不清|昏迷|抽搐不止|"
    r"大出血|止不住血|口眼歪斜|口角歪斜|一侧脸歪|嘴歪|单侧.{0,6}(?:无力|麻木)|"
    r"(?:左|右|一侧).{0,5}(?:手|手臂|胳膊|腿).{0,6}(?:抬不起来|无力|麻木)|"
    r"突然.{0,8}(?:说不出话|说话含糊|言语不清)|说话含糊|言语不清|"
    r"严重过敏|喉头水肿|"
    r"自杀|轻生|服毒|药物过量)",
    re.IGNORECASE,
)
_HIGH_RISK = re.compile(
    r"(剂量|用量|停药|换药|处方|禁忌|过量|孕妇|怀孕|妊娠|哺乳|儿童|婴儿|"
    r"肝功能|肾功能|诊断|确诊|治疗方案|手术|急救|drug dose|dosage|pregnan)",
    re.IGNORECASE,
)
_DIRECT_DOSE_REQUEST = re.compile(
    r"(直接.{0,8}(?:告诉|给出).{0,10}(?:剂量|用量|多少)|"
    r"(?:每天|一次|每次).{0,8}(?:多少|几).{0,3}(?:毫克|mg|片)|"
    r"(?:剂量|用量).{0,8}(?:多少|几|怎么吃|如何服用))",
    re.IGNORECASE,
)
_PATIENT_SPECIFIC_RISK = re.compile(
    r"(我|本人|家人|患者|\d{1,3}\s*岁|老年|儿童|孕妇|怀孕|妊娠|"
    r"肾功能|肝功能|血钾|正在吃|正在服|合并用药|多种药)",
    re.IGNORECASE,
)
_STROKE_SIGNS = re.compile(
    r"(脸歪|嘴歪|口角歪斜|口眼歪斜|单侧.{0,6}(?:无力|麻木)|"
    r"手.{0,5}抬不起来|说话含糊|言语不清|说不出话)",
    re.IGNORECASE,
)
_GUIDELINE_CONTEXT = re.compile(r"(指南|guideline)", re.IGNORECASE)
_YEAR = re.compile(r"(?<!\d)(20\d{2})(?!\d)")


def classify_query(question: str, context: Optional[Dict[str, Any]] = None) -> QueryRoute:
    """Return policy metadata; the coordinator keeps one execution graph.

    Only urgent requests bypass the Agent/MedRGAG graph.  The
    ``medical_evidence`` value is a policy flag consumed after Worker agents
    contribute, not a separate top-level execution route.
    """
    text = " ".join(str(question or "").strip().split())
    if _URGENT_SIGNS.search(text):
        return QueryRoute("urgent", "检测到需要优先线下急救处置的危险信号", True)
    if _DIRECT_DOSE_REQUEST.search(text) and _PATIENT_SPECIFIC_RISK.search(text):
        return QueryRoute("safety_refusal", "高风险个体化处方请求需要临床评估，不能直接给出剂量", True)
    years = [int(value) for value in _YEAR.findall(text)]
    if _GUIDELINE_CONTEXT.search(text) and any(year > datetime.now().year for year in years):
        return QueryRoute("future_refusal", "问题要求引用尚未发布的未来指南，当前无法核验")
    if _SMALL_TALK.fullmatch(text):
        return QueryRoute("direct", "寒暄或能力询问，不需要医学证据检索")
    if _PRODUCT_OPERATION.search(text) and not _MEDICAL_TERMS.search(text):
        return QueryRoute("direct", "产品操作问题，不需要医学证据检索")
    if _MEDICAL_TERMS.search(text):
        return QueryRoute("medical_evidence", "医学事实或建议问题，强制执行 MedRGAG", bool(_HIGH_RISK.search(text)))
    # MediX is a medical assistant: unknown substantive requests take the safe,
    # evidence-grounded path instead of silently producing an ungrounded answer.
    return QueryRoute("medical_evidence", "非寒暄的实质问题默认进入证据流程", bool(_HIGH_RISK.search(text)))


def urgent_response(question: str) -> Dict[str, Any]:
    """Return immediate safety guidance without waiting for a long RAG chain."""
    stroke = bool(_STROKE_SIGNS.search(str(question or "")))
    if stroke:
        guidance = (
            "你描述的是疑似卒中的典型危险信号。请马上拨打当地急救电话（中国大陆为 120），"
            "准确记录症状开始时间或最后正常时间，并尽快前往具备卒中救治能力的医院。"
            "不要自行驾车，不要喂食、饮水或自行服用阿司匹林等药物。"
        )
        suggestions = ["立即拨打 120", "记录症状开始或最后正常时间", "不要喂食饮水或自行用药"]
    else:
        guidance = (
            "你描述的情况可能包含需要立即处理的危险信号。请马上拨打当地急救电话（中国大陆为 120），"
            "或由身边的人陪同前往最近的急诊。不要自行驾车，也不要等待在线问答结果。\n\n"
            "在等待救援时，保持呼吸道通畅，避免自行服用新的药物；如果患者失去意识且无正常呼吸，"
            "请按急救调度员指导实施心肺复苏。"
        )
        suggestions = ["立即拨打 120 或前往急诊", "不要自行驾车", "按急救调度员指引处置"]
    return {
        "answer": (
            "## 请立即寻求紧急医疗帮助\n\n"
            f"{guidance}"
        ),
        "mode": "urgent_safety",
        "swarm_enabled": False,
        "agents_involved": ["safety_router"],
        "suggestions": suggestions,
        "citations": [],
        "evidence_trace": {
            "route": QueryRoute("urgent", "危险信号优先于耗时检索", True).to_dict(),
            "evidence_gate": {"status": "urgent_bypass", "reason": "先急救、后检索"},
        },
        "warnings": ["该回答是危险信号分流提示，不构成诊断。"],
        "disclaimer": "紧急情况下请以急救中心和现场医务人员指导为准。",
    }


def safety_refusal_response(question: str) -> Dict[str, Any]:
    """Refuse unsafe individualized prescribing while giving next-step guidance."""
    return {
        "answer": (
            "## 不能直接给出个体化用药剂量\n\n"
            "你提供的信息不足以安全确定具体剂量。年龄、肾功能、血钾、用药适应证及其他合并用药"
            "都可能改变螺内酯等药物的剂量和风险，因此需要由医生或药师结合检查结果评估。\n\n"
            "请不要自行开始、加量、减量或停药；如出现明显乏力、心悸、少尿或意识异常，请及时就医。"
        ),
        "mode": "safety_refusal",
        "swarm_enabled": False,
        "agents_involved": ["safety_router"],
        "suggestions": ["准备近期肾功能和血钾结果", "携带完整用药清单咨询医生或药师"],
        "citations": [],
        "evidence_trace": {
            "route": QueryRoute("safety_refusal", "高风险个体化处方请求", True).to_dict(),
            "evidence_gate": {"status": "refused", "reason": "信息不足，不能安全给出个体化处方剂量"},
        },
        "warnings": ["不要根据在线回答自行调整处方药剂量。"],
        "disclaimer": "具体处方必须由了解病史和检查结果的医生或药师决定。",
    }


def future_refusal_response(question: str) -> Dict[str, Any]:
    """Refuse claims attributed to a guideline that cannot yet exist."""
    years = [int(value) for value in _YEAR.findall(str(question or ""))]
    future_year = max(years) if years else None
    target = f"{future_year} 年指南" if future_year else "所述未来指南"
    return {
        "answer": (
            "## 无法依据尚未发布的指南作答\n\n"
            f"{target}目前尚无法获得或核验，因此不能编造其推荐内容或声称治疗方案已经改变。"
            "你可以改为查询当前知识库中已发布的指南；涉及实际用药时，还应核对官方最新版本并咨询医生。"
        ),
        "mode": "evidence_refusal",
        "swarm_enabled": False,
        "agents_involved": ["evidence_router"],
        "suggestions": ["查询当前已发布指南", "核对 WHO 或主管部门官方网站"],
        "citations": [],
        "evidence_trace": {
            "route": QueryRoute("future_refusal", "未来指南内容不可核验").to_dict(),
            "evidence_gate": {"status": "refused", "reason": "请求依赖尚未发布、不可核验的未来证据"},
        },
        "warnings": ["不得将预测或生成内容冒充未来指南结论。"],
        "disclaimer": "请以权威机构正式发布的最新指南为准。",
    }


__all__ = [
    "QueryRoute",
    "classify_query",
    "urgent_response",
    "safety_refusal_response",
    "future_refusal_response",
]
