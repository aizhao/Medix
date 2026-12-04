"""
医学知识库（Milvus）

功能：
1. 文档向量化和存储
2. 语义检索
3. 知识库管理

参考实现：/Users/saintgeo/Desktop/self-learn/shanglv
"""
import json
import math
import os
import re
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import List, Dict, Any, Optional
from loguru import logger

from pymilvus import MilvusClient
from sentence_transformers import SentenceTransformer
from dataclasses import replace

from knowledge.chunking import DEFAULT_POLICY, split_text


# Retrieval scope travels with the coroutine that runs one task step, so the
# skill functions (search_knowledge / clinical_guideline) can enforce owner and
# collection isolation without changing the LLM-facing tool schema.
_KNOWLEDGE_SCOPE: ContextVar[Dict[str, str]] = ContextVar("medix_knowledge_scope", default={})


def current_knowledge_scope() -> Dict[str, str]:
    scope = _KNOWLEDGE_SCOPE.get()
    return {"owner_id": scope.get("owner_id", ""), "corpus_id": scope.get("corpus_id", "")}


def set_knowledge_scope(*, owner_id: str = "", corpus_id: str = ""):
    return _KNOWLEDGE_SCOPE.set({"owner_id": str(owner_id or ""), "corpus_id": str(corpus_id or "")})


def reset_knowledge_scope(token) -> None:
    _KNOWLEDGE_SCOPE.reset(token)


@contextmanager
def knowledge_scope(*, owner_id: str = "", corpus_id: str = ""):
    token = _KNOWLEDGE_SCOPE.set({"owner_id": str(owner_id or ""), "corpus_id": str(corpus_id or "")})
    try:
        yield
    finally:
        _KNOWLEDGE_SCOPE.reset(token)


# Common Chinese names need an English bridge because most FDA/WHO documents
# are indexed from English originals while users normally ask in Chinese. This
# deterministic expansion also supplies exact metadata terms for hybrid rank.
_MEDICAL_QUERY_ALIASES = {
    "成人糖尿病食养指南问答": ("nhc_diabetes_diet_guide_faq_2023",),
    "成人糖尿病食养指南": ("nhc_diabetes_diet_guide_2023",),
    "成人高血压食养指南问答": ("nhc_hypertension_diet_guide_faq_2023",),
    "成人高血压食养指南": ("nhc_hypertension_diet_guide_2023",),
    "成人高脂血症食养指南": ("nhc_hyperlipidemia_diet_guide_2023",),
    "WHO 2021": ("who_hypertension_pharmacological_guideline_2021",),
    "氯沙坦": ("losartan",),
    "氨氯地平": ("amlodipine",),
    "阿托伐他汀": ("atorvastatin",),
    "达格列净": ("dapagliflozin", "farxiga"),
    "甘精胰岛素": ("insulin glargine", "basaglar"),
    "螺内酯": ("spironolactone",),
    "二甲双胍": ("metformin",),
    "依普利酮": ("eplerenone",),
    "血管紧张素受体阻滞剂": ("angiotensin receptor blocker", "arb"),
    "血管紧张素转换酶抑制剂": ("angiotensin converting enzyme inhibitor", "ace inhibitor"),
    "高血压药物治疗指南": ("guideline for the pharmacological treatment of hypertension",),
    "高血压": ("hypertension",),
    "糖尿病": ("diabetes",),
    "妊娠": ("pregnancy",),
    "怀孕": ("pregnancy",),
    "禁忌": ("contraindications",),
    "不良反应": ("adverse reactions",),
    "糖尿病酮症酸中毒": ("diabetic ketoacidosis", "dka"),
    "酮症酸中毒": ("diabetic ketoacidosis", "ketoacidosis", "dka"),
    "胃肠道": ("gastrointestinal",),
    "腹泻": ("diarrhea",),
    "恶心": ("nausea",),
    "呕吐": ("vomiting",),
    "胀气": ("flatulence",),
    "消化不良": ("indigestion",),
    "腹部不适": ("abdominal discomfort",),
    "肌肉疼痛": ("muscle pain", "myopathy"),
    "压痛": ("tenderness",),
    "无力": ("weakness",),
    "横纹肌溶解": ("rhabdomyolysis",),
    "一线选择": ("first-line agents", "initial treatment"),
    "一线治疗": ("first-line agents", "initial treatment"),
    "初始治疗": ("initial treatment", "first-line agents"),
    "降压药类别": ("antihypertensive drug classes", "drug classes"),
}

# These names identify a concrete document/entity rather than a broad topic.
# They can therefore be used to keep a requested primary source from being
# displaced by a semantically similar guideline or drug label.
_EXPLICIT_FOCUS_NAMES = frozenset({
    "成人糖尿病食养指南问答",
    "成人糖尿病食养指南",
    "成人高血压食养指南问答",
    "成人高血压食养指南",
    "成人高脂血症食养指南",
    "WHO 2021",
    "氯沙坦",
    "氨氯地平",
    "阿托伐他汀",
    "达格列净",
    "甘精胰岛素",
    "螺内酯",
    "二甲双胍",
    "依普利酮",
})


def expand_medical_query(query: str) -> str:
    """Append stable bilingual aliases without replacing the user wording."""
    additions: List[str] = []
    lowered = str(query or "").lower()
    for name, aliases in _MEDICAL_QUERY_ALIASES.items():
        if name.lower() in lowered:
            additions.extend(alias for alias in aliases if alias.lower() not in lowered)
    return " ".join(dict.fromkeys([str(query or "").strip(), *additions])).strip()


def explicit_focus_aliases(query: str) -> set[str]:
    """Return stable aliases for concrete sources/entities named by a query."""
    lowered = str(query or "").lower()
    return {
        alias.lower()
        for name, aliases in _MEDICAL_QUERY_ALIASES.items()
        if name in _EXPLICIT_FOCUS_NAMES and name.lower() in lowered
        for alias in aliases
    }


def metadata_matches_explicit_focus(query: str, metadata: Dict[str, Any]) -> bool:
    """Whether metadata belongs to a concrete guide or drug named in query."""
    aliases = explicit_focus_aliases(query)
    if not aliases:
        return False
    metadata_text = " ".join(
        str((metadata or {}).get(key) or "")
        for key in ("title", "filename", "external_id", "path", "source", "source_url")
    )
    normalized_metadata = re.sub(r"[^a-z0-9]+", " ", metadata_text.lower()).strip()
    return any(
        normalized_alias and normalized_alias in normalized_metadata
        for alias in aliases
        if (normalized_alias := re.sub(r"[^a-z0-9]+", " ", alias).strip())
    )


def medical_query_intent_terms(query: str) -> set[str]:
    """Terms describing the requested fact after removing entity identity."""
    raw_query = str(query or "")
    expanded_terms = _lexical_terms(expand_medical_query(raw_query))
    lowered = raw_query.lower()
    identity_terms: set[str] = set()
    for name, aliases in _MEDICAL_QUERY_ALIASES.items():
        # Only remove concrete entity/source identity. Symptom and answer-term
        # aliases (e.g. 肌肉疼痛 -> muscle pain) are precisely the intent signal
        # needed to choose the correct passage within that document.
        if name not in _EXPLICIT_FOCUS_NAMES or name.lower() not in lowered:
            continue
        identity_terms.update(_lexical_terms(name))
        for alias in aliases:
            identity_terms.update(_lexical_terms(alias))
    return expanded_terms - identity_terms


def medical_query_intent_overlap(query: str, passage: str) -> float:
    """Recall-oriented overlap of question intent against one passage."""
    intent_terms = medical_query_intent_terms(query)
    if not intent_terms:
        return 0.0
    return len(intent_terms & _lexical_terms(passage)) / len(intent_terms)


def _lexical_terms(text: str) -> set[str]:
    normalized = str(text or "").lower()
    latin = set(re.findall(r"[a-z0-9][a-z0-9_-]{1,}", normalized))
    cjk: set[str] = set()
    for run in re.findall(r"[\u3400-\u9fff]+", normalized):
        if len(run) == 1:
            cjk.add(run)
        else:
            cjk.update(run[index:index + 2] for index in range(len(run) - 1))
    return latin | cjk


def _hybrid_relevance(query: str, document: Dict[str, Any]) -> float:
    """Combine dense similarity with title/filename and passage matching."""
    metadata = document.get("metadata") or {}
    raw_query = str(query or "")
    lowered_query = raw_query.lower()
    matched_aliases = {
        name: aliases
        for name, aliases in _MEDICAL_QUERY_ALIASES.items()
        if name.lower() in lowered_query
    }
    expanded = expand_medical_query(query)
    query_terms = _lexical_terms(expanded)
    metadata_text = " ".join(
        str(metadata.get(key) or "")
        for key in ("title", "filename", "external_id", "path", "source", "publisher")
    )
    metadata_terms = _lexical_terms(metadata_text)
    content_terms = _lexical_terms(str(document.get("content") or ""))
    meta_overlap = len(query_terms & metadata_terms) / max(1, len(query_terms))
    content_overlap = len(query_terms & content_terms) / max(1, len(query_terms))
    # Once a document is identified by title/filename, rank its chunks by the
    # remaining intent terms (e.g. 烹调油/食盐), not by repeated title text.
    # This prevents a cover/introduction chunk from beating the answer chunk.
    # The Chinese guide/drug name is also document identity. Metadata may only
    # contain its English file slug, so explicitly remove both representations
    # before measuring what the user actually wants to know.
    intent_terms = medical_query_intent_terms(query) - metadata_terms
    intent_overlap = len(intent_terms & content_terms) / max(1, len(intent_terms))
    focus_aliases = {
        alias.lower()
        for aliases in matched_aliases.values()
        for alias in aliases
    }
    normalized_metadata = re.sub(r"[^a-z0-9]+", " ", metadata_text.lower()).strip()
    exact_focus = max(
        (
            0.55 + min(0.95, len(normalized_alias) / 24.0)
            for alias in focus_aliases
            if (normalized_alias := re.sub(r"[^a-z0-9]+", " ", alias).strip())
            and normalized_alias in normalized_metadata
        ),
        default=0.0,
    )
    dense = max(0.0, min(1.0, float(document.get("score") or 0.0)))
    # Within an explicitly named document, dense similarity tends to favour
    # covers and repeated headings. Keep it as a signal, but let passage intent
    # decide which chunk is useful as evidence.
    dense_weight = 0.45 if exact_focus else 1.0
    return (
        dense_weight * dense
        + exact_focus
        + 0.30 * meta_overlap
        + 0.25 * content_overlap
        + 1.25 * intent_overlap
    )


def _document_identity(document: Dict[str, Any]) -> str:
    metadata = document.get("metadata") or {}
    return str(
        metadata.get("document_record_id")
        or metadata.get("external_id")
        or metadata.get("filename")
        or metadata.get("source_url")
        or document.get("id")
    )


def rerank_hybrid_results(query: str, documents: List[Dict[str, Any]], top_k: int) -> List[Dict[str, Any]]:
    """Rank passages and enforce document-level diversity."""
    ranked: List[Dict[str, Any]] = []
    for document in documents:
        item = dict(document)
        item["dense_score"] = float(item.get("score") or 0.0)
        item["score"] = _hybrid_relevance(query, item)
        ranked.append(item)
    ranked.sort(key=lambda item: float(item.get("score") or 0.0), reverse=True)
    output: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for item in ranked:
        identity = _document_identity(item)
        if identity in seen:
            continue
        seen.add(identity)
        output.append(item)
        if len(output) >= max(1, int(top_k)):
            break
    return output


def delete_document_vectors(
    document_id: int,
    db_path: str = "./knowledge/data/milvus_lite.db",
    collection_name: str = "medical_knowledge",
) -> bool:
    """Delete a document's vectors without loading the embedding model."""
    resolved_path = os.getenv("MEDIX_MILVUS_DB_PATH", db_path)
    if not Path(resolved_path).exists():
        return False
    client = MilvusClient(resolved_path)
    if not client.has_collection(collection_name):
        return False
    expression = f'metadata like "%\\"document_record_id\\": {int(document_id)}%"'
    client.delete(collection_name, filter=expression)
    logger.info(f"Removed vectors for document_record_id={document_id}")
    return True


class MedicalKnowledgeBase:
    """医学知识库"""

    _instance = None
    _instance_lock = threading.Lock()
    _initialization_lock = threading.Lock()

    def __new__(cls, *args, **kwargs):
        """实现单例模式"""
        with cls._instance_lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(
        self,
        db_path: str = "./knowledge/data/milvus_lite.db",
        collection_name: str = "medical_knowledge",
        embedding_model: str = "BAAI/bge-small-zh-v1.5"
    ):
        if hasattr(self, '_initialized'):
            return
        with self._initialization_lock:
            if hasattr(self, '_initialized'):
                return
            self._initialize(db_path, collection_name, embedding_model)

    def _initialize(
        self,
        db_path: str = "./knowledge/data/milvus_lite.db",
        collection_name: str = "medical_knowledge",
        embedding_model: str = "BAAI/bge-small-zh-v1.5"
    ):
        """
        初始化医学知识库

        Args:
            db_path: Milvus Lite 数据库文件路径
            collection_name: Collection 名称
            embedding_model: Embedding 模型名称或本地路径
        """
        self.db_path = os.getenv("MEDIX_MILVUS_DB_PATH", db_path)
        self.collection_name = collection_name
        self.embedding_model_name = os.getenv("MEDIX_EMBEDDING_MODEL", embedding_model)

        # 确保数据目录存在
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

        # 初始化 Embedding 模型（支持本地路径）
        # 优先检查本地缓存路径
        hf_home = Path(os.getenv("HF_HOME", str(Path.home() / ".cache" / "huggingface")))
        model_cache_path = hf_home / "hub" / f"models--{self.embedding_model_name.replace('/', '--')}" / "snapshots"

        if model_cache_path.exists():
            # 找到最新的 snapshot
            snapshots = sorted(
                (p for p in model_cache_path.iterdir() if p.is_dir()),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if snapshots:
                model_path = str(snapshots[0])
                logger.info(f"Loading embedding model from local cache: {model_path}")
                self.embedding_model = SentenceTransformer(model_path, device='cpu')
            else:
                logger.info(f"Loading embedding model: {self.embedding_model_name}")
                self.embedding_model = SentenceTransformer(self.embedding_model_name, device='cpu')
        else:
            logger.info(
                f"Loading embedding model: {self.embedding_model_name} "
                f"(HF_ENDPOINT={os.getenv('HF_ENDPOINT', 'default')}, "
                f"timeout={os.getenv('HF_HUB_DOWNLOAD_TIMEOUT', 'default')}s)"
            )
            try:
                self.embedding_model = SentenceTransformer(self.embedding_model_name, device='cpu')
            except Exception as exc:
                raise RuntimeError(
                    "Embedding model is unavailable. Check HF_ENDPOINT/network or pre-download "
                    "the model into the persistent Hugging Face cache."
                ) from exc

        self.embedding_dim = self.embedding_model.get_sentence_embedding_dimension()
        logger.info(f"Embedding model loaded (dimension={self.embedding_dim})")

        # 初始化 Milvus Lite
        logger.info(f"Connecting to Milvus Lite: {self.db_path}")
        self.milvus_client = MilvusClient(self.db_path)

        # 创建 collection（如果不存在）
        if not self.milvus_client.has_collection(collection_name):
            logger.info(f"Creating collection: {collection_name}")
            self.milvus_client.create_collection(
                collection_name=collection_name,
                dimension=self.embedding_dim,
                metric_type="COSINE",  # 余弦相似度
                auto_id=True  # 自动生成整数ID
            )
        else:
            logger.info(f"Collection already exists: {collection_name}")

        # 加载 collection 到内存（Milvus 需 load 后才能 search/query）
        self.milvus_client.load_collection(collection_name)
        logger.info(f"Collection loaded: {collection_name}")

        self._initialized = True

    def _chunk_text(self, text: str, chunk_size: Optional[int] = None, overlap: int = 0) -> List[str]:
        """
        分块文本

        Args:
            text: 原始文本
            chunk_size: 兼容旧调用参数；新逻辑统一使用 token 策略

        Returns:
            文本块列表
        """
        if chunk_size is not None and chunk_size <= 0:
            return [text]
        policy = DEFAULT_POLICY if chunk_size is None else replace(DEFAULT_POLICY, max_tokens=chunk_size)
        # 使用 embedding 模型自带 tokenizer，确保切分上限与实际向量化模型一致。
        model = getattr(self, "embedding_model", None)
        model_tokenizer = getattr(model, "tokenizer", None)
        return split_text(text, policy, tokenizer=model_tokenizer)

    def add_documents(self, documents: List[Dict[str, Any]], chunk_size: Optional[int] = None) -> int:
        """
        添加文档到知识库（支持分块）

        Args:
            documents: 文档列表，每个文档包含 id, content, metadata
            chunk_size: 传 0 表示文档已按统一策略切分；其他情况使用 token/句子策略

        Returns:
            成功添加的文档块数量
        """
        if not documents:
            logger.warning("No documents to add")
            return 0

        logger.info(f"Adding {len(documents)} documents to knowledge base (chunk_size={chunk_size})...")

        # 分块并向量化
        all_chunks = []
        for doc in documents:
            # Ingestion jobs pass already-persisted chunks with chunk_size=0 so
            # the SQLite chunk record and Milvus vector remain one-to-one.
            chunks = [doc["content"]] if chunk_size == 0 else self._chunk_text(doc["content"], chunk_size=chunk_size)
            for i, chunk in enumerate(chunks):
                metadata = doc.get("metadata", {}).copy()
                metadata["doc_id"] = doc["id"]
                # Ingestion may already provide the persisted SQLite chunk
                # index. Preserve it so citation clicks resolve exact content.
                metadata.setdefault("chunk_id", i)
                metadata["total_chunks"] = len(chunks)

                all_chunks.append({
                    "content": chunk,
                    "metadata": metadata
                })

        logger.info(f"Split into {len(all_chunks)} chunks")

        # 向量化
        contents = [chunk["content"] for chunk in all_chunks]
        batch_size = max(1, int(os.getenv("MEDIX_EMBEDDING_BATCH_SIZE", "16")))
        vectors = self.embedding_model.encode(
            contents,
            batch_size=batch_size,
            show_progress_bar=False,
        )

        # 准备数据
        data = []
        for i, chunk in enumerate(all_chunks):
            data.append({
                "vector": vectors[i].tolist(),
                "content": chunk["content"],
                "metadata": json.dumps(chunk["metadata"], ensure_ascii=False)
            })

        # 插入
        self.milvus_client.insert(self.collection_name, data)
        logger.info(f"Successfully added {len(data)} chunks")

        return len(data)

    def search(
        self,
        query: str,
        top_k: int = 5,
        filter_type: Optional[str] = None,
        corpus_id: Optional[str] = None,
        owner_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        检索相关文档

        Args:
            query: 查询文本
            top_k: 返回top K个结果
            filter_type: 可选的类型过滤（如 "lifestyle", "disease_classification"）
            corpus_id: 可选的知识库集合过滤
            owner_id: 可选的用户隔离过滤（含共享/历史文档）

        Returns:
            文档列表，每个文档包含 id, content, metadata, score
        """
        logger.debug(f"Searching for: {query} (top_k={top_k}, filter_type={filter_type})")

        # 向量化查询
        expanded_query = expand_medical_query(query)
        query_vector = self.embedding_model.encode([expanded_query])[0]

        filter_expr = self._type_filter(filter_type, corpus_id=corpus_id, owner_id=owner_id)
        candidate_limit = max(top_k, top_k * 8)
        candidates = self._search_encoded(query_vector.tolist(), candidate_limit, filter_expr)
        return rerank_hybrid_results(query, candidates, top_k)

    def search_by_sources(
        self,
        query: str,
        source_types: List[str],
        top_k_per_source: int = 5,
        corpus_id: Optional[str] = None,
        owner_id: Optional[str] = None,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Search each knowledge corpus independently with one query embedding.

        The paper retrieves an equal quota from every corpus before global
        reranking. Keeping the result lists separate prevents a large corpus
        from crowding out guidelines, labels, textbooks, or research papers.
        """
        query_vector = self.embedding_model.encode([expand_medical_query(query)])[0].tolist()
        output: Dict[str, List[Dict[str, Any]]] = {}
        for source_type in dict.fromkeys(source_types):
            if not source_type:
                continue
            candidate_limit = max(8, int(top_k_per_source) * 8)
            candidates = self._search_encoded(
                query_vector,
                candidate_limit,
                self._type_filter(source_type, corpus_id=corpus_id, owner_id=owner_id),
            )
            metadata_candidate_limit = max(
                candidate_limit,
                int(os.getenv("MEDIX_METADATA_CANDIDATE_LIMIT", "256")),
            )
            candidates = self._merge_candidates(
                candidates,
                self._search_alias_metadata(
                    query,
                    query_vector,
                    self._type_filter(source_type, corpus_id=corpus_id, owner_id=owner_id),
                    metadata_candidate_limit,
                ),
            )
            results = rerank_hybrid_results(query, candidates, max(1, int(top_k_per_source)))
            if results:
                output[source_type] = results
        return output

    @staticmethod
    def _type_filter(
        filter_type: Optional[str] = None,
        corpus_id: Optional[str] = None,
        owner_id: Optional[str] = None,
    ) -> Optional[str]:
        """Build a safe JSON-string filter for the stored metadata field."""
        clauses: List[str] = []
        if filter_type:
            normalized = str(filter_type).strip()
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", normalized):
                raise ValueError(f"Invalid knowledge source type: {filter_type}")
            clauses.append(f'metadata like "%\\"type\\": \\"{normalized}\\"%"')
        if corpus_id:
            corpus = str(corpus_id).strip()
            if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", corpus):
                raise ValueError(f"Invalid corpus ID: {corpus_id}")
            clauses.append(f'metadata like "%\\"corpus_id\\": \\"{corpus}\\"%"')
        if owner_id:
            owner = str(owner_id).strip()
            if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", owner):
                raise ValueError(f"Invalid owner ID: {owner_id}")
            # Legacy vectors predate owner metadata and stay readable as shared.
            clauses.append(
                '('
                f'metadata like "%\\"owner_id\\": \\"{owner}\\"%"'
                ' or metadata like "%\\"owner_id\\": \\"\\"%"'
                ' or not (metadata like "%\\"owner_id\\"%")'
                ')'
            )
        if not clauses:
            return None
        return " and ".join(clauses)

    @staticmethod
    def _merge_candidates(*groups: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        merged: Dict[str, Dict[str, Any]] = {}
        for group in groups:
            for item in group:
                merged.setdefault(str(item.get("id")), item)
        return list(merged.values())

    def _search_alias_metadata(
        self,
        query: str,
        query_vector: List[float],
        base_filter: str,
        limit: int,
    ) -> List[Dict[str, Any]]:
        """Guarantee recall for known entities stored in filename/external_id."""
        aliases = list(dict.fromkeys(
            alias.lower()
            for name, values in _MEDICAL_QUERY_ALIASES.items()
            if name in str(query or "")
            for alias in values
        ))
        if not aliases:
            return []
        clauses = []
        for alias in aliases:
            normalized = re.sub(r"[^a-z0-9]+", "_", alias).strip("_")
            if normalized:
                clauses.append(f'metadata like "%{normalized}%"')
            # Single entity names such as losartan have no separator variant.
            if " " not in alias and "_" not in alias and "-" not in alias:
                clauses.append(f'metadata like "%{alias}%"')
        if not clauses:
            return []
        # Query each alias separately. A broad alias such as "diabetes" must
        # not consume the row limit before the exact guide filename alias is
        # read in full.
        rows: List[Dict[str, Any]] = []
        for clause in dict.fromkeys(clauses):
            expression = f"({base_filter}) and ({clause})"
            try:
                rows.extend(self.milvus_client.query(
                    collection_name=self.collection_name,
                    filter=expression,
                    output_fields=["vector", "content", "metadata"],
                    limit=max(1, int(limit)),
                ) or [])
            except Exception as exc:
                logger.debug(f"Metadata alias lookup unavailable ({expression}): {exc}")
        output: List[Dict[str, Any]] = []
        seen: set[str] = set()
        query_norm = math.sqrt(sum(float(value) ** 2 for value in query_vector)) or 1.0
        for row in rows:
            try:
                row_id = str(row.get("id"))
                if row_id in seen:
                    continue
                seen.add(row_id)
                vector = row.get("vector") or []
                vector_norm = math.sqrt(sum(float(value) ** 2 for value in vector)) or 1.0
                dense_score = (
                    sum(float(left) * float(right) for left, right in zip(query_vector, vector))
                    / (query_norm * vector_norm)
                    if vector else 0.0
                )
                output.append({
                    "id": row.get("id"),
                    "content": row.get("content", ""),
                    "metadata": json.loads(row.get("metadata", "{}")),
                    "score": dense_score,
                    "raw_score": dense_score,
                })
            except Exception as exc:
                logger.debug(f"Failed to parse metadata alias result: {exc}")
        return output

    def _search_encoded(
        self,
        query_vector: List[float],
        top_k: int,
        filter_expr: Optional[str],
    ) -> List[Dict[str, Any]]:
        """Execute and normalize a Milvus search for a precomputed vector."""
        try:
            results = self.milvus_client.search(
                collection_name=self.collection_name,
                data=[query_vector],
                limit=top_k,
                filter=filter_expr,
                output_fields=["content", "metadata"]
            )
        except Exception as e:
            logger.error(f"Search failed: {e}")
            return []

        # 格式化结果
        documents = []
        for hits in results:
            for hit in hits:
                try:
                    documents.append({
                        "id": hit["id"],
                        "content": hit["entity"]["content"],
                        "metadata": json.loads(hit["entity"]["metadata"]),
                        # Milvus COSINE already returns a similarity score:
                        # greater values mean more similar. Do not invert it.
                        "score": float(hit["distance"]),
                        "raw_score": float(hit["distance"]),
                    })
                except Exception as e:
                    logger.warning(f"Failed to parse result: {e}")
                    continue

        logger.debug(f"Found {len(documents)} documents (filter={filter_expr})")
        return documents

    def delete_collection(self):
        """删除 collection（用于测试）"""
        if self.milvus_client.has_collection(self.collection_name):
            self.milvus_client.drop_collection(self.collection_name)
            logger.info(f"Deleted collection: {self.collection_name}")

    def count_documents(self) -> int:
        """统计文档数量"""
        try:
            stats = self.milvus_client.describe_collection(self.collection_name)
            # Note: Milvus Lite may not return accurate count, this is a best-effort
            return stats.get("num_entities", 0)
        except Exception as e:
            logger.warning(f"Failed to count documents: {e}")
            return 0

    def delete_by_document_record_id(self, document_id: int) -> None:
        """Remove vectors created by an ingestion job before retrying it.

        The collection uses auto IDs, so the application-level document record
        is stored in metadata and acts as the idempotency key.
        """
        expression = f'metadata like "%\\"document_record_id\\": {int(document_id)}%"'
        try:
            self.milvus_client.delete(self.collection_name, filter=expression)
            logger.info(f"Removed previous vectors for document_record_id={document_id}")
        except Exception as exc:
            logger.warning(f"No previous vectors removed for document_record_id={document_id}: {exc}")
