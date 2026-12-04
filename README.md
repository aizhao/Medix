# MediX：证据优先的多智能体医学问答系统

> 把医学问答从“模型直接生成”升级为可检索、可核验、可拒答、可追溯的完整工作流。

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi&logoColor=white)
![Vue](https://img.shields.io/badge/Vue-3.5-42B883?logo=vuedotjs&logoColor=white)
![Status](https://img.shields.io/badge/status-alpha-E8A317)

MediX 是一个 Python、FastAPI 与 Vue 3 构建的医学 AI 应用。它将急症分流、Skills-Agent、多 Agent 协作、本地与网络证据检索、论文对齐的 KGCC/KADS 流程、引用门禁，以及可恢复的知识库生命周期整合在同一条问答链路中。

> [!CAUTION]
> MediX 仅用于医学信息检索、健康教育和研究辅助，不能替代医生诊断、处方或急救服务。出现胸痛伴呼吸困难、意识不清、大出血、卒中征象、自伤风险等情况时，应立即联系当地急救服务；中国大陆请拨打 120。

## 项目简介

普通 RAG 可以找回相关文本，却不天然保证来源权威、结论得到原文支持，也无法阻止模型把生成内容包装成引用。MediX 将“答案是否可信”拆成一组可审计的工程步骤：

- 医学事实问题强制进入证据流程，危险信号优先走急症响应。
- 本地知识库按来源类型分别检索，降低单一大语料挤占候选的风险。
- KGCC 先提取检索文档中的有效信息，再识别知识缺口并生成背景文档。
- KADS 显式识别知识需求、映射候选段落、选择互补证据。
- 生成背景只能参与推理，不能成为对外引用。
- 关键结论必须携带真实来源 ID，并通过原文支持性核验；证据不足时拒答。

当前版本定位为单机 Alpha：核心前后端、知识库生命周期、可信问答链路和首版固定问答评测已实现；认证、多租户、分布式任务队列及大规模人工复核评测集仍在 Roadmap 中。

它主要面向需要搭建医学 RAG 原型的 AI 工程师、希望管理私有医学资料的研究人员，以及关注答案来源与拒答能力的技术评审。项目的目标不是替代临床决策，而是提供一个能观察检索、生成、核验和失败状态的工程基线。

## 界面预览

### 医学问答与证据侧栏

![MediX 医学问答界面](output/playwright/beautiful-chat-desktop.png)

### 知识库工作台

![MediX 知识库工作台](output/playwright/beautiful-knowledge-desktop.png)

### 切片检索与全文预览

![MediX 切片预览](output/playwright/beautiful-chunks-dialog.png)

前端参考 [Beautiful UI](https://github.com/slev12397/beautiful-ui) 的设计令牌和组件模式，以原生 Vue 3 与 CSS 重写，支持桌面端、移动端、明暗主题、键盘焦点管理和异常状态反馈。第三方声明见 [frontend/THIRD_PARTY_NOTICES.md](frontend/THIRD_PARTY_NOTICES.md)。

典型输入：

```text
高血压患者日常饮食和运动需要注意什么？请给出可核验来源。
```

系统不会只返回一段自由文本，还会同时给出 `citations`、`evidence_trace`、`warnings`、参与 Agent、建议和免责声明；前端将这些字段分别呈现在答案区和证据侧栏。

## 已实现能力

### 可信医学问答

- 确定性安全路由：急症、非医学操作、普通医学问题和高风险医学问题采用不同策略。
- Consultation、Diagnostic、Research 三类 Worker，由 LeadAgent 按任务复杂度选择单 Agent 或并行 Swarm。
- 医学子任务先执行 MedRGAG 与 Evidence Gate，再把通过核验的证据注入 Worker；多 Worker 模式会去重、融合各自的证据包后再生成最终回答。
- 9 个自动发现的 Skill：知识检索、临床指南、深度研究、风险评估、症状分析、ICD-10、生活方式、历史会话与相似案例。
- 本地 Milvus Lite 与医学网络来源并行检索，支持 RRF 融合、来源平衡和候选重排。
- 网络搜索优先尝试 DDGS 多后端，失败后降级到百度和 Bing HTML 搜索；每个后端受独立超时限制，避免长时间阻塞医学问答。
- 回答返回引用、原文片段、标题路径、文档/chunk 定位、检索分数、权威度、证据轨迹和警告。
- 证据缺失、引用无效、生成文档冒充来源或高风险问题缺乏权威证据时安全降级或拒答。

### 可恢复的知识库生命周期

- 支持 PDF、DOCX、XLSX、XLSM、TXT 和 Markdown。
- 上传内容真实写入 `data/uploads/`，使用随机存储名与 SHA-256 去重，元数据写入 SQLite。
- 解析与切片合并为一个用户动作；向量化是单独的显式确认步骤。
- PDF 提取正文块与表格，并清理重复页眉、页脚、页码和水印；Word、Excel、文本统一为中间表示。
- 按标题树、句子边界、表格行组和主题连贯性切分，默认上限 384 tokens、语义单元重叠最多 48 tokens。
- 向量化前使用 Embedding 模型 tokenizer 再次校验；超限块会安全重切，避免超过模型 512 token 上限。
- 原文件可在线预览或下载；切片可搜索、分页、展开全文；任务记录和失败原因可查看。
- 支持重新解析、重新向量化、失败重试和完整删除；删除同时覆盖原文件、SQLite 记录、chunks、任务与 Milvus 向量。
- 服务重启会将未完成任务标记为可见、可重试的 `interrupted`，不会伪造完成进度。

### 产品化 Web 工作台

- 账号体系：用户名+密码注册登录、PBKDF2 哈希、JWT、管理员重置密码与登录失败限流。
- 前端登录页与路由守卫：Vue Router + Pinia + TypeScript 管理登录态和令牌，未登录访问受保护页面自动跳转登录；后端为 history 路由提供 SPA 回退。
- 数据归属：会话、记忆、文档、分析与轨迹均按用户隔离，旧匿名数据在首次启动时迁移给管理员。
- SSE 工作流状态、增量答案呈现、停止请求和 Markdown 渲染。
- 会话创建、搜索、重命名、删除与历史回答证据回看。
- 引用侧栏与来源详情弹窗；本地引用可定位到持久化 chunk，并打开原文件。
- 文档分类、标签、来源类型、权威级别、出版机构和许可信息维护。
- 批量解析、批量向量化、批量删除，配合真实任务进度轮询。
- 审批中心：发起 HITL 请求、批准/拒绝待办、查看已决记录与完整审计日志。
- 轨迹可视化：问答流水线阶段自动记入轨迹，按相对耗时渲染瀑布图并列出事件明细。
- 数据分析：CSV/TSV 上传后自动推断列类型、计算分布与 Pearson 相关性，并导出 Word / Excel。
- 档案分析：zip/tar 成员清单、类型分布与文本预览，不落盘解压。
- 服务健康/就绪状态、知识库统计、响应式布局与明暗主题。

### 任务导向智能体基础设施

- 任务运行器：一条消息即一个任务，状态机（排队/运行/暂停/等待审批/完成/失败/取消/中断）、步骤、带序号事件与交付物四表持久化；TaskRunner 经 Runtime DAG 执行，按任务预算记账，超限降级交付，取消在步骤边界生效。
- 录制回放：LLM 交换按请求哈希落盘 JSONL，任务步骤结果按任务 ID 落盘；`replay` 模式不联网、不调模型，用于离线演示与稳定回归。
- Deep Agent Runtime：LLM 生成结构化 DAG 计划（确定性校验依赖与无环、失败带反馈重试），按拓扑批次并发执行，联合 token/工具/时间预算，JSON Checkpoint 断点恢复。
- 上下文工程：token 预算管理、优先级排序、最新用户消息固定、头尾抽取压缩、字符 2-gram 相似去重与 LRU 工具结果卸载。
- Skill 渐进式加载与 MCP 网关：Skill 首次调用时才解析工厂，工具白名单缓存；MCP 服务经 HTTP JSON-RPC 接入并转成 OpenAI tools 格式。
- 动态 SubAgent 管理：按能力路由、空闲实例复用、最大并发与空闲回收。
- 工作区与代码沙箱：任务级目录隔离、路径穿越防护；`python -I` 受限环境子进程执行、超时强杀与输出截断。
- 深度研究流水线：检索规划 → 知识库/网络并行检索 → MedRGAG 融合 → 证据综合 → 报告成稿，全流程可检查点恢复。
- PubMed 适配器：Europe PMC REST 优先、NCBI E-utilities 兜底，返回 PMID/DOI/期刊/年份/作者与摘要（不取全文），可被 `pubmed_search` Skill 直接调用。
- 研究任务模板：PICO 解析 → PubMed/知识库并行检索 → 自主检索子 Agent（ReAct 补证）→ 证据综合与门禁成稿；检索子 Agent 受任务工具预算与单步上限双重约束，综合阶段显式标注信息冲突，只有通过原文支持性核验且引用真实来源的结论才会放行（高风险问题还需权威来源，否则安全拒答）。任务完成后统一产出报告（Markdown/Word）、证据表（Excel）、参考文献（BibTeX）与证据轨迹（JSON）五件套交付物。
- 数据分析与交付物：CSV/TSV 列类型检测、描述统计与 Pearson 相关性；Markdown 报告转 Word（标题/表格/粗体）、多工作表 Excel；zip/tar 档案只读分析与防 zip-slip 文本抽取。
- Harness Hooks 控制面：生命周期钩子（task/step/tool 事件）、优先级调度、门控事件否决、异常隔离与连续失败熔断。
- HITL 审批：敏感操作识别、策略自动放行/拒绝、人工审批、超时过期与全流程审计日志。
- 可观测与评测：执行轨迹记录与 HTML 瀑布图/Mermaid 甘特图渲染；轨迹评测（步骤/耗时/预算加权评分）与组件级消融实验框架。

### 持久化与可审计状态

| 数据 | 当前事实源 | 内容 |
|---|---|---|
| 会话与回答 | SQLite | session、消息、结构化回答元数据、引用和建议 |
| 知识库控制面 | SQLite | 文档、版本、状态、任务、错误、解析 chunks、用户记忆 |
| 原始文件 | 本地文件系统 / Docker volume | 上传原文件与 MiniBench 语料 |
| 语义向量 | Milvus Lite | Embedding 与检索元数据 |
| 跨会话语义记忆 | Mem0，可选 | 按 `user_id` 保存和检索会话摘要 |
| Redis | 预留组件 | Compose 当前会启动 Redis，但主 API 的会话事实源仍为 SQLite |

## 应用场景

- **医学 RAG 工程验证**：比较切分、来源平衡、KGCC/KADS 与证据门禁对回答可信度的影响。
- **私有医学资料问答**：上传指南、药品说明书、教材和论文，在可查看原文与 chunk 的前提下进行检索问答。
- **医学研究辅助**：组合本地语料和网络来源，追踪每条结论的出处、权威度及未解决知识点。
- **多智能体系统教学**：观察 LeadAgent、专业 Worker、Skills、SharedContext 与最终融合如何协同。
- **作品集与面试演示**：展示前后端、持久化、RAG、Agent、安全门禁和异常恢复组成的完整工程闭环。

## 安装部署

### 环境要求

- Python 3.10+，Docker 镜像使用 Python 3.12
- Node.js 22+ 与 npm，仅本地构建前端时需要
- Docker Desktop 与 Docker Compose，容器方式需要
- 一个支持 OpenAI Chat Completions/Tools 语义的兼容 LLM 接口
- 首次向量化需下载 `BAAI/bge-small-zh-v1.5`，建议预留至少 4 GB 内存

### 方式一：Docker Compose，推荐

```bash
git clone git@github.com:aizhao/Medix.git
cd Medix
cp .env.example .env
```

编辑 `.env`，至少填写自己的密钥和接口地址：

```dotenv
MEDIX_LLM_API_KEY=your-api-key
MEDIX_LLM_BASE_URL=https://your-openai-compatible-endpoint/v1
MEDIX_LLM_MODEL=your-model-name
```

启动：

```bash
docker compose up --build
```

访问以下地址：

- Web 工作台：<http://localhost:8000/>
- Swagger API：<http://localhost:8000/docs>
- 存活检查：<http://localhost:8000/api/v1/health>
- 就绪检查：<http://localhost:8000/api/v1/ready>

`docker-compose.yml` 已为 SQLite、Milvus Lite、Hugging Face 缓存和 Redis 配置持久化 volume。若 Docker Hub 访问受限，项目默认使用镜像代理地址；如代理不可用，可将 Dockerfile 与 Compose 中的镜像前缀改回官方 Registry。

也可以使用启动脚本；当 `.env` 不存在时，它会先生成配置文件并提示补充密钥：

```bash
./start.sh
```

### 方式二：本地运行

```bash
git clone git@github.com:aizhao/Medix.git
cd Medix

python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

cp .env.example .env
# 编辑 .env，填写 MEDIX_LLM_API_KEY、MEDIX_LLM_BASE_URL 和 MEDIX_LLM_MODEL

cd frontend
npm ci
npm run build
cd ..

uvicorn backend.app:app --host 0.0.0.0 --port 8000 --reload
```

需要命令行问答时运行：

```bash
python main.py
```

### 方式三：交给 AI 编码助手安装

```text
请在本机部署 MediX：
1. 克隆 git@github.com:aizhao/Medix.git
2. 检查 Python 3.10+、Node.js 22+ 与 Docker 环境
3. 复制 .env.example 为 .env，但不要替我填写或打印任何 API Key
4. 优先使用 Docker Compose；不可用时创建 Python venv 并构建 Vue 前端
5. 启动后检查 /api/v1/health、/api/v1/ready 和 /docs
6. 运行项目测试并汇报失败项，不要删除已有数据
```

## 快速开始

### 1. 上传第一份医学文档

打开“知识库”，设置分类、来源类型和权威等级后上传文件。上传成功只表示原文件和元数据已保存，尚不能参与检索。

### 2. 解析并切片

点击“解析并切片”。系统将解析正文、标题树和表格，把 chunks 持久化到 SQLite。此时可以打开“切片”检查结构与内容。

### 3. 生成向量

确认切片质量后点击“生成向量”。任务完成并显示“可检索”后，该文档才会进入医学问答检索范围。

### 4. 发起带证据的问答

在“医学问答”输入：

```text
高血压患者日常饮食和运动需要注意什么？请给出可核验来源。
```

答案完成后，可在右侧查看证据数量、门禁状态和引用来源；点击来源可查看对应 chunk 或打开原文件。

## 知识库状态机

```mermaid
stateDiagram-v2
    [*] --> uploaded: 上传并完成 SHA256 登记
    uploaded --> processing: 解析并切片
    processing --> parsed: chunks 持久化成功
    processing --> failed: 解析失败
    parsed --> indexing: 用户确认生成向量
    indexing --> indexed: Milvus 写入成功
    indexing --> failed: Embedding 或写入失败
    processing --> interrupted: 服务重启恢复
    indexing --> interrupted: 服务重启恢复
    failed --> processing: 无 chunks 时重试
    failed --> indexing: 已有 chunks 时重试
    interrupted --> processing: 无 chunks 时重试
    interrupted --> indexing: 已有 chunks 时重试
    indexed --> processing: 重新解析
    indexed --> indexing: 重新生成向量
```

进度来自持久化任务阶段，而不是前端计时动画：

| 阶段 | 典型进度 | 含义 |
|---|---:|---|
| `parse_queued` | 0% | 等待进程内解析并发槽 |
| `parsing` | 10% | 读取文档和构建统一结构 |
| `chunking` | 60% | 生成并持久化逻辑切片 |
| `parsed` | 100% | 切片可预览，尚未向量化 |
| `index_queued` | 0% | 等待 Milvus Lite 单写者锁 |
| `embedding` | 10% | tokenizer 校验与 Embedding |
| `milvus_insert` | 40% | 清理旧向量并写入新向量 |
| `indexed` | 100% | 可参与检索 |
| `parse_failed` / `index_failed` | 100% | 错误码与错误信息已持久化 |

## API 使用

### 注册与登录

首个注册账号自动成为管理员，其余账号为普通用户。密码使用 PBKDF2-SHA256 存储，接口返回 HS256 JWT。

```bash
# 注册（响应中的 token 用于后续 Authorization: Bearer <token>）
curl -X POST http://localhost:8000/api/v1/auth/register \
  -H 'Content-Type: application/json' \
  -d '{"username":"demo","password":"demo-pass-123"}'

# 登录
curl -X POST http://localhost:8000/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"demo","password":"demo-pass-123"}'

# 当前用户 / 管理员查看用户
curl http://localhost:8000/api/v1/auth/me -H 'Authorization: Bearer <token>'
curl http://localhost:8000/api/v1/auth/users -H 'Authorization: Bearer <admin-token>'
```

连续 5 次登录失败后，同一 IP 与用户名组合会被锁定 5 分钟。

### 任务接口

一条用户消息对应一个任务；会话只负责分组。任务列表默认不含 Quick 模式，可用 `include_quick=true` 显示。

```bash
# 创建任务（mode: quick/research/document/data/health）
curl -X POST http://localhost:8000/api/v1/tasks \
  -H 'Authorization: Bearer <token>' -H 'Content-Type: application/json' \
  -d '{"message":"二甲双胍心血管获益的证据","mode":"research"}'

# 列表、详情、取消、重跑
curl 'http://localhost:8000/api/v1/tasks?status=running' -H 'Authorization: Bearer <token>'
curl http://localhost:8000/api/v1/tasks/<task_id> -H 'Authorization: Bearer <token>'
curl -X POST http://localhost:8000/api/v1/tasks/<task_id>/cancel -H 'Authorization: Bearer <token>'
curl -X POST http://localhost:8000/api/v1/tasks/<task_id>/rerun -H 'Authorization: Bearer <token>'

# 事件回放与实时流（after_seq 从 0 开始；EventSource 会自动带 Last-Event-ID）
curl 'http://localhost:8000/api/v1/tasks/<task_id>/events?after_seq=0' -H 'Authorization: Bearer <token>'
curl -N 'http://localhost:8000/api/v1/tasks/<task_id>/stream?after_seq=0' -H 'Authorization: Bearer <token>'

# 交付物下载（任务详情 artifacts 列表中按 id 取文件）
curl -OJ 'http://localhost:8000/api/v1/tasks/<task_id>/artifacts/<artifact_id>' -H 'Authorization: Bearer <token>'
```

`mode=research` 的任务走研究模板：PICO 解析 → PubMed/知识库并行检索 → 自主检索子 Agent 补证 → 证据综合与门禁成稿，步骤与阶段事件同样可通过 `/events` 回放。任务完成后自动产出五件套交付物并登记为 `artifacts`（`kind=deliverable`）：Markdown 报告 `report.md`、Word 报告 `report.docx`、证据与引用清单 `evidence.xlsx`、BibTeX 参考文献 `references.bib`、证据轨迹与门禁 `trace.json`，默认写入 `MEDIX_WORKSPACE_DIR/tasks/<task_id>/` 并可按 `artifacts/{artifact_id}` 下载；重跑会覆盖旧交付物。

### 非流式问答

```bash
curl -X POST http://localhost:8000/api/v1/chat \
  -H 'Content-Type: application/json' \
  -d '{
    "message": "高血压患者日常生活需要注意什么？",
    "user_id": "demo-user",
    "enable_swarm": true
  }'
```

### SSE 问答

```bash
curl -N -X POST http://localhost:8000/api/v1/chat/stream \
  -H 'Content-Type: application/json' \
  -d '{"message":"二甲双胍有哪些常见不良反应？","user_id":"demo-user"}'
```

事件顺序为 `accepted` → `stage` → `answer_delta` → `completed`，失败时返回 `error`。当前 `answer_delta` 是 Agent 工作流完成后按片段发送，用于渐进渲染；尚不是 LLM 原生 token streaming。

### 上传、解析和索引

```bash
# 1. 上传
curl -X POST http://localhost:8000/api/v1/knowledge/upload \
  -F 'file=@knowledge/data/documents/20_guideline_hypertension.txt' \
  -F 'category=clinical_guideline' \
  -F 'source_type=internal' \
  -F 'authority_level=high'

# 2. 解析并切片
curl -X POST http://localhost:8000/api/v1/knowledge/documents/1/parse

# 3. 查看任务和切片
curl http://localhost:8000/api/v1/knowledge/documents/1/jobs
curl 'http://localhost:8000/api/v1/knowledge/documents/1/chunks/search?page=1&page_size=12'

# 4. 生成向量
curl -X POST http://localhost:8000/api/v1/knowledge/documents/1/index
```

### 主要端点

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/v1/health` | 进程存活检查 |
| GET | `/api/v1/ready` | SQLite、上传目录和 LLM Key 就绪检查 |
| POST | `/api/v1/chat` | 结构化医学问答 |
| POST | `/api/v1/chat/stream` | SSE 工作流与增量答案 |
| GET/PATCH/DELETE | `/api/v1/sessions/{session_id}` | 会话读取、重命名和删除 |
| GET/POST | `/api/v1/memories` | 查询和创建用户作用域的持久化记忆 |
| PATCH/DELETE | `/api/v1/memories/{memory_id}` | 更新和软删除一条用户记忆 |
| POST | `/api/v1/knowledge/upload` | 上传和 SHA-256 去重 |
| GET/PATCH/DELETE | `/api/v1/knowledge/documents/{id}` | 文档详情、元数据更新和完整删除 |
| GET | `/api/v1/knowledge/documents/{id}/preview` | 浏览器内联预览原文件 |
| GET | `/api/v1/knowledge/documents/{id}/file` | 下载原文件 |
| POST | `/api/v1/knowledge/documents/{id}/parse` | 解析并持久化 chunks |
| POST | `/api/v1/knowledge/documents/{id}/index` | Embedding 并写入 Milvus Lite |
| POST | `/api/v1/knowledge/documents/{id}/retry` | 按持久化状态恢复失败任务 |
| GET | `/api/v1/knowledge/documents/{id}/chunks/search` | 搜索和分页查看切片 |
| GET | `/api/v1/knowledge/documents/{id}/jobs` | 查看文档任务历史 |
| GET | `/api/v1/knowledge/citations/{citation_id}` | 定位引用对应的本地 chunk |

完整请求模型和响应字段以启动后的 `/docs` 为准。

## 系统架构

```mermaid
flowchart TD
    User[用户] --> UI[Vue 3 工作台]
    User --> CLI[CLI]
    UI --> API[FastAPI REST 与 SSE]
    CLI --> Coordinator[SwarmCoordinator]
    API --> Coordinator

    Coordinator --> Router[确定性安全与证据策略]
    Router --> Emergency[急症安全响应]
    Router --> Lead[LeadAgent 任务分解]
    Lead --> WorkerEvidence[每个 Worker 的 MedRGAG]
    WorkerEvidence --> Workers[Consultation / Diagnostic / Research]
    Workers --> Loop[Agent Loop 与 SkillRegistry]
    Loop --> Skills[9 个医学 Skills]

    WorkerEvidence --> Research[子任务证据包]
    Research --> Local[Milvus Lite 本地检索]
    Research --> Web[医学网络检索]
    Research --> Gate[Worker 级 Evidence Gate]
    Gate --> Final[LeadAgent 证据融合与最终生成]

    API --> SQLite[(SQLite)]
    API --> Files[(上传文件)]
    Local --> Milvus[(Milvus Lite)]
    Coordinator -. 可选 .-> Mem0[Mem0]
```

| 模块 | 职责 |
|---|---|
| `backend/` | REST/SSE、知识库任务、文件服务、SQLite 持久化 |
| `agents/` | 三类专业 Agent、LeadAgent、Swarm 协作与 Deep Agent Runtime |
| `.claude/skills/` | 可自动发现、转成 function calling 的医学工具 |
| `knowledge/` | 解析检索、网络搜索、PubMed 适配、MedRGAG、证据综合与 Evidence Gate、深度研究与数据分析、交付物生成、档案分析 |
| `memory/` | SQLite 短期上下文、可选 Mem0、摘要与熵管理 |
| `constraints/` | Agent 能力约束、禁用行为、输出自动修复与 Harness Hooks 控制面 |
| `core/` | LLMClient、SkillRegistry、MCP 网关、上下文管理、工作区与沙箱、HITL 审批、轨迹可视化 |
| `evals/` | 固定问答集、确定性指标、DeepEval 适配、任务轨迹评测与消融实验框架 |
| `frontend/` | Vue 3 聊天、证据和知识库工作台 |

## 医学问答工作流

```mermaid
flowchart LR
    Q[问题] --> H[读取会话与可选长期记忆]
    H --> R{确定性路由}
    R -->|危险信号| U[立即急症提示]
    R -->|非急症| L[LeadAgent 分解任务]
    L -->|单任务| A[单 Worker]
    L -->|多任务| S[Worker 并行协作]
    A --> M[该 Worker MedRGAG]
    S --> M
    M --> G[各 Worker Evidence Gate]
    G --> W[Worker 基于证据生成]
    W --> O[LeadAgent 融合与最终生成]
    G -->|证据不足| F[拒答]
    U --> Save[持久化结果]
    O --> Save
    F --> Save
```

1. API 先保存用户消息，并按 `session_id` 与 `user_id` 载入上下文。
2. `classify_query` 对急症、高风险和证据需求做确定性判断，避免由 Agent 自行决定是否检索。
3. 非急症问题进入统一 Agent 图；LeadAgent 只负责拆分与汇总，Worker 自主调用被允许的 Skill。
4. 每个 Worker 先针对自己的子任务执行独立 MedRGAG 和 Evidence Gate，再基于证据生成专业分析。
5. LeadAgent 融合多个 Worker 的证据包和分析，处理冲突后生成最终答案；全部证据不足时安全拒答。
6. API 再检查回答中的引用 ID 是否真实存在，最后连同证据轨迹、警告和免责声明写入 SQLite。

## MedRGAG、KGCC 与 KADS

实现位于 `knowledge/medrgag.py`，KGCC 顺序与项目所参考论文的方法保持一致：

```mermaid
flowchart TD
    Query[医学问题] --> Retrieve[分源检索与 RRF 融合]
    Retrieve --> Balance[来源平衡与重排]
    Balance --> Summary[KGCC 1 文档逐篇摘要]
    Summary --> Missing[KGCC 2 识别缺失知识]
    Missing --> Generate[KGCC 3 生成补充背景]
    Generate --> Requirements[KADS 1 识别知识需求]
    Requirements --> Mapping[KADS 2 需求映射到候选]
    Mapping --> Selection[KADS 3 平衡选择证据]
    Selection --> Synthesis[证据综合]
    Synthesis --> Verify[逐条原文支持性核验]
```

关键安全差异是“推理上下文”和“可引用来源”严格分离：KGCC 生成文档的 `source_kind` 固定为 `generated`、权威度为 0、`citation_allowed=false`。它可以帮助 KADS 补足推理视角，但不会出现在最终外部引用中。

LLM 阶段失败时，摘要和 KADS 均有确定性降级策略；降级信息写入 `evidence_trace.degraded_stages`，不会静默掩盖。

## Prompt 与 Agent 约束

- LeadAgent Prompt 负责判断最小必要 Worker 集合，不直接执行 Worker。
- Worker 的系统 Prompt、可用 Tools 和对话历史由 Agent Loop 组合。
- `constraints/agent_constraints.yaml` 定义每个 Agent 的能力、允许工具、禁止行为和输出规则。
- `constraints/swarm_constraints.yaml` 限制并行任务、超时和协作规模。
- 证据摘要、缺口探索、背景生成、KADS 选择及 claim-evidence 核验分别使用独立 Prompt，降低一个 Prompt 同时承担检索、推理和裁决的耦合。

## MiniBench 小型权威语料

项目提供可恢复下载的 `MediX MiniBench v0.1` 构建脚本，用于在不下载全量 PubMed、PMC 或 DailyMed 的情况下准备 45 份冻结语料：

| 来源 | 数量 | 类型 |
|---|---:|---|
| WHO | 5 | 临床指南 / 权威报告 |
| 中国国家卫生健康委 | 5 | 临床指南 |
| FDA / openFDA | 12 | 药品说明书 |
| PMC Open Access | 23 | 系统综述等研究文献 |

下载并登记到 SQLite：

```bash
python knowledge/scripts/build_minibench_corpus.py --register
```

脚本支持断点续传，记录 URL、出版机构、许可、外部 ID、下载时间、文件大小与 SHA-256。登记后保持 `uploaded`，需要在知识库 UI 中显式解析和向量化。

离线校验已下载快照：

```bash
python knowledge/scripts/build_minibench_corpus.py --verify-only
```

MiniBench 现配套 `medix_qa_bench_v0.1`：16 条人工核验种子题覆盖 FDA、NHC、WHO 的可回答问题、证据不足拒答和急症分流。评测 runner 可冻结 API 原始响应，并输出 reranker Recall@K/MRR/nDCG、KADS 最终证据 Recall@K、引用有效性、金标准来源精确率/召回率、动作准确率和拒答 precision/recall/F1。可选 DeepEval 4.3.1 进一步评估 Answer Relevancy、Faithfulness 与 Contextual Precision/Recall/Relevancy。

> [!NOTE]
> 16 条种子题用于跑通和回归验证，不足以支持统计性或临床性能声明；正式比较模型前应扩展到至少 100–200 条双人复核样本。项目不会用单元测试通过率冒充医学回答质量。

更多说明见 [evals/README.md](evals/README.md)。部分 NHC 文档页面未声明通用开放内容许可，请仅在本地使用，除非已另行确认再分发权限。

## 技术栈

| 层级 | 技术 | 用途 | 选择理由 |
|---|---|---|---|
| 前端 | Vue 3、Vue Router、Pinia、TypeScript、Vite | 登录鉴权、聊天、证据、知识库运营 | 类型化状态与路由，便于多页面工作台演进 |
| API | FastAPI、Uvicorn、Pydantic | REST、SSE、OpenAPI | 异步友好、类型清晰 |
| Agent | Python asyncio、OpenAI Tools | Agent Loop 与并行 Worker | 与现有 LLM 生态兼容 |
| LLM | OpenAI-compatible API | 路由、任务拆分、综合和核验 | 可替换供应商与模型 |
| Embedding | Sentence Transformers、BGE small zh | 中文语义向量 | 本地运行与中文检索平衡 |
| 向量存储 | Milvus Lite | 单机语义检索 | 无需独立服务，便于开发 |
| 关系存储 | SQLite | 会话、文档、任务、chunks、记忆 | 事务简单，状态易审计 |
| 长期记忆 | Mem0，可选 | 跨会话相似记忆 | 未配置时可安全关闭 |
| 文档解析 | PyMuPDF、pdfplumber、python-docx、openpyxl | 文本、标题和表格提取 | 覆盖常用办公格式 |
| 网络检索 | DDGS、httpx、BeautifulSoup | 医学网页搜索与正文抓取 | 失败时可降级到本地知识库 |
| 评测 | 自研确定性指标、DeepEval（隔离环境） | 检索、生成、引用、拒答评测 | 可复算并区分检索与证据选择失败 |
| 交付 | Docker、Docker Compose | 前后端一体化运行 | 统一 Python/Node/模型缓存环境 |

## 项目结构

```text
medix-agent-swarm/
├── .claude/skills/            # 9 个可自动发现的医学 Skill
├── agents/                    # 三类 Worker、LeadAgent、Swarm 协作
│   └── runtime/               # Deep Agent Runtime（Planner/Scheduler/Executor/预算/Checkpoint）
├── backend/                   # FastAPI、Pydantic Schema、SQLiteStore
├── constraints/               # 约束校验、自动修复与 Harness Hooks 控制面
├── core/                      # LLMClient、SkillRegistry、上下文管理、MCP 网关、HITL、轨迹可视化
├── evals/                     # 问答评测 runner、任务轨迹评测与消融实验框架
├── frontend/                  # Vue 3 产品化工作台
├── knowledge/                 # 知识库、MedRGAG、Evidence Gate、深度研究、数据分析与交付物
│   ├── parser/                # PDF、Word、Excel、Text 解析器
│   ├── scripts/               # 本地批量导入与 MiniBench 构建
│   ├── chunking.py            # token 安全的语义切分
│   └── milvus_kb.py           # Embedding 与 Milvus Lite
├── memory/                    # SQLite 上下文、Mem0 与熵管理
├── config.py                  # 环境变量配置入口
├── docker-compose.yml
├── Dockerfile
├── main.py                    # CLI 入口
└── start.sh                   # 一键启动脚本
```

## 配置说明

所有密钥只从环境变量读取。`.env` 已被 Git 忽略，请勿把真实 Key 写入源码、README、日志或截图。

| 配置项 | 必需 | 默认值 | 说明 |
|---|---|---|---|
| `MEDIX_LLM_API_KEY` | 问答必需 | 空 | OpenAI 兼容接口密钥 |
| `MEDIX_LLM_BASE_URL` | 否 | `https://api.openai.com/v1` | OpenAI 兼容端点；生产请显式配置 |
| `MEDIX_LLM_MODEL` | 否 | `gpt-4o-mini` | 模型名，需支持项目调用方式 |
| `MEDIX_LLM_MODEL_STRONG` | 否 | 空（回退默认模型） | 规划/证据综合使用的强模型 |
| `MEDIX_LLM_MODEL_FAST` | 否 | 空（回退默认模型） | 检索子 Agent 使用的快模型 |
| `MEDIX_LLM_TEMPERATURE` | 否 | `0.7` | 普通生成温度；核验阶段代码内使用低温 |
| `MEDIX_LLM_MAX_TOKENS` | 否 | `8192` | 单次模型输出上限 |
| `MEM0_API_KEY` | 否 | 空 | 未设置时关闭跨会话语义记忆 |
| `MEDIX_JWT_SECRET` | 生产必需 | 空 | JWT 签名密钥；留空时开发环境生成 `data/.secrets/jwt_secret` |
| `MEDIX_JWT_TTL_HOURS` | 否 | `168` | 登录令牌有效期（小时） |
| `MEDIX_REQUIRE_AUTH` | 否 | `0` | 设为 `1` 后全部业务接口要求登录；前端登录页上线后开启 |
| `MEDIX_TASK_RUNNER` | 否 | `1` | 进程内任务执行器开关；`0` 仅保留任务 API |
| `MEDIX_TASK_PARALLEL` | 否 | `1` | 单个任务计划步骤的最大并发数 |
| `MEDIX_TASK_RESUME` | 否 | `1` | 启动时自动续跑排队/中断任务；`0` 仅标记中断等待手动重跑 |
| `MEDIX_CASSETTE_MODE` | 否 | `off` | LLM 交换录像模式：`off`/`record`/`replay`；回放不联网 |
| `MEDIX_TASK_CASSETTE` | 否 | `off` | 任务级步骤录像模式：`off`/`record`/`replay` |
| `MEDIX_CASSETTE_DIR` | 否 | `data/cassettes` | 录像目录；LLM 交换为 `<name>.jsonl`，任务为 `tasks/<id>.json` |
| `MEDIX_CASSETTE_NAME` | 否 | `default` | LLM 录像文件名，用于区分不同录制批次 |
| `MEDIX_PUBMED_SOURCE` | 否 | `auto` | PubMed 提供方：`auto`/`europepmc`/`eutils` |
| `MEDIX_PUBMED_TIMEOUT` | 否 | `10` | 单次 PubMed 请求超时（秒） |
| `MEDIX_PUBMED_RETRIES` | 否 | `1` | 每个 PubMed 提供方的失败重试次数 |
| `MEDIX_RESEARCH_RETRIEVAL_TOOLS` | 否 | `6` | 研究任务自主检索子 Agent 的单步工具上限 |
| `MEDIX_DB_PATH` | 否 | `data/medix.db` | SQLite 文件路径 |
| `MEDIX_REDIS_URL` | 否 | `redis://localhost:6379/0` | 预留 Redis 地址；当前主 API 尚未读取该变量 |
| `MEDIX_CORS_ORIGINS` | 否 | 空（仅同源） | 逗号分隔的允许跨域来源；留空不启用 CORS |
| `MEDIX_MAX_UPLOAD_MB` | 否 | `50` | 单文件上传大小上限（MB），超限返回 413 |
| `MEDIX_MILVUS_DB_PATH` | 否 | `knowledge/data/milvus_lite.db` | Milvus Lite 数据路径 |
| `MEDIX_EMBEDDING_MODEL` | 否 | `BAAI/bge-small-zh-v1.5` | Embedding 模型 |
| `MEDIX_EMBEDDING_BATCH_SIZE` | 否 | `16` | Embedding 批大小，内存不足时调低 |
| `MEDIX_PARSE_CONCURRENCY` | 否 | `2` | 大文档解析并发上限 |
| `MEDIX_CHUNK_MAX_TOKENS` | 否 | `384` | 默认 chunk token 上限 |
| `MEDIX_CHUNK_OVERLAP_TOKENS` | 否 | `48` | 语义单元重叠上限 |
| `MEDIX_MIN_TOPIC_TOKENS` | 否 | `96` | 允许按主题变化切分前的最小累计长度 |
| `MEDIX_TOPIC_BOUNDARY_THRESHOLD` | 否 | `0.08` | 相邻语义单元的主题边界阈值 |
| `MEDIX_TOKENIZER_MODEL` | 否 | `BAAI/bge-small-zh-v1.5` | 解析阶段本地 token 计数器模型 |
| `MEDIX_KB_SOURCE_TYPES` | 否 | 7 类来源 | 按来源独立检索的类型列表 |
| `MEDIX_RETRIEVAL_PER_SOURCE` | 否 | `3` | 每种来源、每个查询的候选配额 |
| `MEDIX_DNS_PRIMARY` / `MEDIX_DNS_SECONDARY` / `MEDIX_DNS_FALLBACK` | 否 | `223.5.5.5` / `119.29.29.29` / `1.1.1.1` | Docker API 容器的外部 DNS；网络受限时可替换为云主机 DNS |
| `MEDIX_WEB_SEARCH_TIMEOUT` | 否 | `8` | 单个网络搜索后端超时（秒） |
| `MEDIX_MEDRGAG_TIMEOUT` | 否 | `120` | MedRGAG 证据阶段总超时（秒） |
| `MEDIX_WORKER_TIMEOUT` | 否 | `180` | Worker（含其专属 MedRGAG）总超时（秒） |
| `HTTP_PROXY` / `HTTPS_PROXY` / `ALL_PROXY` | 否 | 空 | 云主机必须经代理访问外网时配置 |
| `HF_ENDPOINT` | 否 | `https://hf-mirror.com` | Hugging Face 下载端点 |
| `HF_HOME` | 否 | 用户缓存目录 | Hugging Face 模型缓存目录；容器中固定为 `/root/.cache/huggingface` |
| `HF_HUB_DOWNLOAD_TIMEOUT` | 否 | `120` | 模型下载超时，秒 |
| `HF_HUB_ETAG_TIMEOUT` | 否 | `120` | Hugging Face 元数据请求超时，秒 |
| `NCBI_API_KEY` | 否 | 空 | MiniBench 获取 PMC 元数据时提高 NCBI 配额 |

## 测试与验证

后端测试使用标准库 `unittest`，不要求额外安装 pytest：

```bash
python -m unittest discover -s tests -v
```

当前测试覆盖：

- API 健康检查、会话持久化、SSE 事件和知识库生命周期。
- 超长文本/表格的 token 安全切分与 overlap 边界。
- RRF、来源平衡、KGCC、KADS 和生成内容不可引用约束。
- 医学问题强制检索、高风险权威来源要求和证据不足拒答。
- MiniBench 来源元数据、许可校验、内容哈希和去重。
- 固定问答 Schema、语料引用、Recall@K/MRR/nDCG、引用和拒答混淆矩阵。
- Deep Agent Runtime（计划校验/依赖调度/预算/检查点恢复）、上下文管理、Skill 渐进加载、MCP 网关、工作区与沙箱。
- 深度研究流水线、数据分析、交付物生成、档案安全分析、Hooks 控制面、HITL 审批、轨迹可视化与评测、消融框架。

评测集校验与完整运行方式见 [evals/README.md](evals/README.md)。无需模型调用即可先校验 16 条 goldens：

```bash
python -m evals.run validate
```

如果日志出现 `DNSError: error resolving DNS`，先检查 Docker 容器内的域名解析：

```bash
docker compose exec api getent hosts www.google.com
docker compose exec api getent hosts html.duckduckgo.com
```

`docker-compose.yml` 已为 API 容器配置备用 DNS；如果服务器只能通过代理访问外网，在 `.env` 中填写 `HTTP_PROXY`、`HTTPS_PROXY` 和 `ALL_PROXY` 后重建容器。

前端生产构建：

```bash
cd frontend
npm ci
npm run build
```

## 性能与扩展性

- Embedding 模型和 Milvus 客户端采用进程内单例，减少重复加载。
- 解析使用 `MEDIX_PARSE_CONCURRENCY` 限流；Milvus Lite 写入使用进程级单写者锁，避免文件锁冲突。
- Worker 使用 `asyncio.wait` 保留超时前已经完成的贡献，再取消未完成任务；MedRGAG 另有独立总超时，超时后返回安全拒答而不是无依据答案。
- 网络搜索默认单后端超时 8 秒且不重复重试，依次尝试 DDGS、百度 HTML 和 Bing HTML，全部失败后降级到本地知识库。
- 大 PDF 的主要成本是解析内存、chunk 数量和 CPU Embedding；遇到退出码 137 时，应先降低解析并发与 Embedding batch，而不是并行提交更多索引任务。
- SQLite、FastAPI BackgroundTasks 与 Milvus Lite 适合本地/单机工作负载，不支持安全的多实例任务调度。
- 横向扩展需要把 BackgroundTasks 替换为持久任务队列，将 SQLite/Milvus Lite 替换为共享数据库与独立 Milvus，并把原文件迁移至对象存储。
- 网络研究依赖第三方搜索和站点可用性；失败状态会进入证据轨迹，本地知识库仍可作为降级来源。

## 安全与当前边界

已实现：

- 密钥仅从环境变量读取，`.env`、数据库、上传文件和模型缓存默认不提交 Git。
- 上传扩展名白名单、SHA-256 去重、随机存储名和下载目录边界检查。
- 会话历史按 `session_id` 读取；Mem0 与 memories API 按 `user_id` 查询；引用区分检索来源与模型生成背景。
- 急症优先分流、Agent 禁止行为、来源门禁、claim-evidence 核验和统一免责声明。
- 向量删除失败时中止文档删除，避免控制面显示已删而检索面仍残留。

尚未实现，生产使用前必须补齐：

- 登录认证、RBAC、多租户强隔离和管理员审计日志。
- 内容安全扫描、速率限制和 API 配额（上传大小上限已由 `MEDIX_MAX_UPLOAD_MB` 支持）。
- 跨域访问默认关闭；确需跨域时通过 `MEDIX_CORS_ORIGINS` 显式 allowlist。
- SQLite 中的 `user_id` 是调用方提供的逻辑边界，不是经过认证的身份。
- Web 抓取需要进一步加强 SSRF、DNS 重绑定与出站网络策略。
- 数据加密、备份恢复、隐私脱敏和医疗合规评审。

## 项目亮点

1. **从“相关性”升级到“可支持性”**：召回之后继续做需求映射、引用授权和逐条原文支持核验。
2. **论文方法与工程安全结合**：保留 KGCC/KADS 主流程，同时禁止生成背景成为伪引用。
3. **知识库不是上传 Demo**：原文件、chunks、向量、任务、错误和重试形成持久化生命周期。
4. **可解释的失败**：超时、来源不可用、解析失败、引用不合法和证据不足均进入结构化状态。
5. **生成前证据核验**：每个医学子任务先完成 MedRGAG 和 Evidence Gate，再让 Worker 基于证据生成；LeadAgent 只融合已携带证据状态的贡献。
6. **产品与工程同步**：Vue 3 工作台覆盖会话、证据、知识库运营、移动端和无障碍交互，而不只是接口演示。

## Roadmap

- [x] FastAPI + Vue 3 全栈工作台
- [x] 单 Agent / Agent Swarm 与自动发现 Skills
- [x] 医学问题确定性证据路由与急症分流
- [x] 来源平衡检索、KGCC/KADS 与 Evidence Gate
- [x] Worker 级证据前置、超时保留部分结果与网络搜索多级降级
- [x] SQLite 会话、记忆、文档、任务和 chunks 持久化
- [x] 多格式上传、解析切片、预览、向量化、重试与删除
- [x] 45 文档 MiniBench 冻结语料构建与哈希验证
- [ ] LLM 原生 token streaming 和可取消的后端推理任务
- [x] 16 条固定医学问答种子集、确定性检索/引用/拒答指标与 DeepEval 语义报告
- [x] Deep Agent Runtime：DAG 计划、联合预算、检查点恢复与任务级工具预算
- [x] 上下文工程：预算管理、语义压缩、相似去重与工具结果卸载
- [x] Skill 渐进式加载、MCP 工具网关与动态 SubAgent 管理
- [x] 工作区隔离、受限代码沙箱、深度研究流水线与数据分析/交付物生成
- [x] Harness Hooks 控制面、HITL 审批、轨迹可视化、轨迹评测与消融实验框架
- [ ] 扩充至 100–200 条双人复核 goldens，并建立版本间回归阈值
- [ ] 认证、RBAC、多租户、审计、限流和上传安全扫描
- [ ] 持久任务队列、对象存储、共享 SQL 数据库与独立 Milvus
- [ ] 文档 OCR、版面模型、表格质量评分和人工 chunk 审核
- [ ] 可观测性、成本追踪、Prompt/模型版本和回归评测面板

## 贡献指南

1. Fork 仓库并创建分支：`git checkout -b feature/your-feature`。
2. 保持知识库状态转换、引用来源和错误路径可审计。
3. 为新功能补充单元测试，运行后端测试和前端生产构建。
4. 不要提交 `.env`、真实密钥、患者数据、模型缓存、本地数据库或下载语料。
5. 提交 Pull Request，并说明行为变化、验证方式和安全影响。

推荐提交前运行：

```bash
python -m unittest discover -s tests -v
cd frontend && npm ci && npm run build
```

## FAQ

### 没有 LLM API Key 能启动吗？

API 和前端可以启动，`/api/v1/ready` 会显示 `degraded`；解析、切片和部分离线测试仍可使用，但 Agent 问答、KGCC/KADS 与证据核验需要 LLM。

### 为什么首次生成向量很慢？

首次运行需要下载并加载 BGE Embedding 模型。Docker 会把 Hugging Face 缓存持久化，后续启动会优先使用本地快照。

### 为什么解析完成后还不能检索？

“解析并切片”只把可检查的 chunks 保存到 SQLite；需要人工确认后再点击“生成向量”。只有 `indexed` 状态的文档才进入 Milvus 检索。

### 为什么批量向量化要串行？

Milvus Lite 的单个数据库文件不适合多个并发写入者。项目使用进程级锁串行执行索引任务，避免 `DataDirLockedError` 和重复加载模型导致的内存峰值。

### 退出码 137 怎么处理？

它通常表示容器因内存不足被终止。先把 `MEDIX_PARSE_CONCURRENCY` 调为 `1`、`MEDIX_EMBEDDING_BATCH_SIZE` 调为 `4` 或 `8`，一次只索引一份大型文档，并提高 Docker Desktop 的内存上限。

### Redis 是否保存了当前会话？

当前 Web/CLI 主路径使用 SQLite 作为会话事实源。代码保留了 Redis 短期记忆实现，Compose 也启动 Redis，但尚未把主 API 切换到 Redis。

### 能替换 LLM 或 Embedding 模型吗？

可以通过环境变量替换。LLM 需要兼容项目使用的 Chat/Tools 行为；Embedding 模型更换后向量维度可能变化，应清理并重建 Milvus collection 后重新索引全部文档。

### MiniBench 是否已经给出 RAG 分数？

代码已提供可运行的评分体系，但仓库不提交某次模型调用的“预制高分”。先启动 API、确认语料已向量化，再按 [评测说明](evals/README.md)采集原始响应和生成报告。16 条 v0.1 种子题只适合工程回归，不能视为临床验证结果。

## License

当前仓库根目录尚未提供项目级 `LICENSE`，因此不要默认把 MediX 本身视为 MIT 或其他开源许可证。公开发布或接受外部贡献前，应由维护者选择并添加明确许可证。

前端使用的 Beautiful UI 设计模式按其 MIT 许可保留声明，详见 [frontend/THIRD_PARTY_NOTICES.md](frontend/THIRD_PARTY_NOTICES.md)。下载到本地的 MiniBench 文档仍受各自来源许可约束。
