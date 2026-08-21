"""三条链路的最小 MVP 真实检索后端（供课件复合检索工具使用）。

对应项目真实源码：
- Traditional RAG 向量检索 → modules/traditional-rag/src/traditional_rag/core/search.py
- GraphRAG 图谱检索      → modules/graph-rag/src/graph_rag/core/search.py / lightrag_service.py
- Nano Brain 关键词检索  → modules/nano-brain/src/core/search.ts
- 复合检索 + rerank      → packages/platform 的 retrieveGlobalKnowledge 窄口

真实依赖：DashScope embedding(text-embedding-v4) + DashScope rerank(qwen3-rerank)，密钥读项目 .env。
"""
from __future__ import annotations
import os
from pathlib import Path
import requests
import numpy as np
from langchain_openai import OpenAIEmbeddings

# ---------- 读取真实配置：优先当前目录 .env，其次进程环境变量 ----------
# 学员按 §环境准备 在本目录建 .env 填自己的 AGENT_*/EMBEDDING_*/RERANK_* 即可。
from dotenv import load_dotenv
load_dotenv()  # 读取 ./.env（若存在）
_ENV: dict[str, str] = dict(os.environ)
_fallback = Path(__file__).parent / ".env"
if "EMBEDDING_API_KEY" not in _ENV and _fallback.exists():
    for _line in _fallback.read_text().splitlines():
        _line = _line.strip()
        if _line and not _line.startswith("#") and "=" in _line:
            _k, _v = _line.split("=", 1)
            _ENV.setdefault(_k.strip(), _v.strip())

# ---------- 最小真实语料：公司知识（财务/HR/安全 + 一个"蓝鲸"项目组织图，用于 D1 教学）----------
DOCS = [
    {"id": "D1", "title": "差旅报销制度 v3", "scenario": "财务", "type": "policy",
     "text": "差旅报销需在回司后 15 个工作日内提交单据，超期需部门经理书面说明。报销审批流程为：员工提交→直属经理审批→财务复核→打款。"},
    {"id": "D2", "title": "报销审批权限说明", "scenario": "财务", "type": "policy",
     "text": "单笔报销金额 5000 元以下由直属经理审批，5000 元及以上需再经财务总监审批。审批流程在 OA 系统中在线完成。"},
    {"id": "D3", "title": "年假与请假管理办法", "scenario": "人事", "type": "policy",
     "text": "入职满一年享 5 天年假，满十年享 10 天。请假需提前一个工作日在考勤系统提交，病假需附医疗证明。"},
    {"id": "D4", "title": "信息保密与合规红线", "scenario": "安全", "type": "policy",
     "text": "禁止将客户数据、模型密钥、数据库密码上传至外部服务。代码提交前须移除本地 .env。违规将按合规制度处理。"},
    {"id": "D5", "title": "蓝鲸项目组织与关系", "scenario": "项目", "type": "org",
     "text": "蓝鲸项目由张三担任负责人，李四负责后端，王五负责算法。蓝鲸依赖中台的检索能力，与报销系统无直接关系。"},
    {"id": "D6", "title": "考勤打卡规范", "scenario": "人事", "type": "policy",
     "text": "工作日需在 10:00 前完成上班打卡，缺卡当日需在考勤系统补卡并说明原因。连续三次缺卡将通报。"},
]

# ---------- 引擎一：Traditional RAG —— 真实 embedding + 余弦相似度 ----------
_embeddings = OpenAIEmbeddings(
    model=_ENV["EMBEDDING_MODEL"], base_url=_ENV["EMBEDDING_BASE_URL"],
    api_key=_ENV["EMBEDDING_API_KEY"], check_embedding_ctx_length=False,
    max_retries=3,   # 抗瞬时网络/SSL 抖动
)
_DOC_VECS: list[np.ndarray] | None = None  # 懒加载：首次检索时真实嵌入全部语料

def _ensure_index() -> None:
    global _DOC_VECS
    if _DOC_VECS is None:
        vecs = _embeddings.embed_documents([d["title"] + "。" + d["text"] for d in DOCS])
        _DOC_VECS = [np.array(v) for v in vecs]

def traditional_rag_search(query: str, k: int = 3) -> list[dict]:
    """向量检索：真实嵌入 query，与语料向量做余弦相似度取 top-k。带 RRF 可用的相似度分。"""
    _ensure_index()
    qv = np.array(_embeddings.embed_query(query))
    scored = []
    for d, dv in zip(DOCS, _DOC_VECS):
        cos = float(qv @ dv / (np.linalg.norm(qv) * np.linalg.norm(dv)))
        scored.append((cos, d))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [{"engine": "traditional-rag", "score": round(s, 4), "id": d["id"],
             "source": d["title"], "scenario": d["scenario"], "type": d["type"],
             "excerpt": d["text"][:80]} for s, d in scored[:k]]

# ---------- 引擎二：GraphRAG —— 真实小型知识图谱 + 一跳遍历 ----------
# 三元组 (头实体, 关系, 尾实体)；检索=命中实体后取其一跳邻域，无相似度分（对应项目 GraphRAG 无分数）
TRIPLES = [
    ("蓝鲸项目", "负责人", "张三"), ("蓝鲸项目", "后端负责", "李四"),
    ("蓝鲸项目", "算法负责", "王五"), ("蓝鲸项目", "依赖", "中台检索能力"),
    ("报销审批", "第一步", "直属经理审批"), ("报销审批", "第二步", "财务复核"),
    ("报销审批", "系统", "OA 系统"), ("年假", "满一年", "5 天"),
]

def graph_rag_search(query: str, k: int = 3) -> list[dict]:
    """图谱检索：按实体名子串命中，取命中实体的一跳三元组。刻意无相关性分数（同项目 GraphRAG）。"""
    hits = []
    for h, r, t in TRIPLES:
        if h in query or any(tok in query for tok in [h[:2]]):
            hits.append((h, r, t))
    # 命中不到就退化为"图里与 query 有字面重叠的实体邻域"
    if not hits:
        for h, r, t in TRIPLES:
            if any(c in query for c in h):
                hits.append((h, r, t))
    return [{"engine": "graph-rag", "score": None, "id": f"G-{i}",
             "source": f"知识图谱·{h}", "scenario": "图谱", "type": "graph",
             "excerpt": f"{h} —{r}→ {t}"} for i, (h, r, t) in enumerate(hits[:k])]

# ---------- 引擎三：Nano Brain —— 真实关键词/事实检索 ----------
FACTS = [
    {"q": ["报销", "周期", "几天", "多久"], "a": "差旅报销需在回司后 15 个工作日内提交单据。", "src": "报销制度 v3"},
    {"q": ["请假", "年假", "多少天"], "a": "入职满一年享 5 天年假，满十年享 10 天。", "src": "年假管理办法"},
    {"q": ["打卡", "考勤", "缺卡"], "a": "工作日需在 10:00 前完成上班打卡，缺卡需当日补卡。", "src": "考勤规范"},
    {"q": ["保密", "密钥", "合规", ".env"], "a": "禁止将密钥、数据库密码上传外部服务，提交前须移除 .env。", "src": "保密红线"},
]

def nano_brain_search(query: str, k: int = 3) -> list[dict]:
    """关键词/事实检索：按关键词命中数打分，返回结构化事实。"""
    scored = []
    for f in FACTS:
        hit = sum(1 for kw in f["q"] if kw in query)
        if hit:
            scored.append((hit, f))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [{"engine": "nano-brain", "score": hit, "id": f["src"],
             "source": f["src"], "scenario": "事实库", "type": "fact",
             "excerpt": f["a"]} for hit, f in scored[:k]]

# ---------- 真实 rerank：DashScope qwen3-rerank ----------
def rerank(query: str, candidates: list[dict], top_n: int | None = None,
           min_score: float | None = None) -> list[dict]:
    """对候选 excerpt 用 qwen3-rerank 打统一相关度分，过滤 + 取 top-N（真实 DashScope 调用）。"""
    if not candidates:
        return []
    top_n = top_n or int(_ENV.get("RERANK_TOP_N", 5))
    min_score = min_score if min_score is not None else float(_ENV.get("RERANK_MIN_SCORE", 0.4))
    # 带重试的真实 rerank 调用（抗瞬时网络/SSL 抖动，最多 3 次）
    last_err = None
    for _attempt in range(3):
        try:
            resp = requests.post(
                _ENV["RERANK_BASE_URL"],
                headers={"Authorization": f"Bearer {_ENV['EMBEDDING_API_KEY']}", "Content-Type": "application/json"},
                json={"model": _ENV["RERANK_MODEL"],
                      "input": {"query": query, "documents": [c["excerpt"] for c in candidates]},
                      "parameters": {"return_documents": False, "top_n": len(candidates)}},
                timeout=30,
            )
            resp.raise_for_status()
            break
        except (requests.exceptions.SSLError, requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
            last_err = e
    else:
        raise last_err
    results = resp.json()["output"]["results"]
    out = []
    for r in results:
        c = dict(candidates[r["index"]])
        c["rerank_score"] = round(r["relevance_score"], 4)
        if c["rerank_score"] >= min_score:
            out.append(c)
    out.sort(key=lambda x: x["rerank_score"], reverse=True)
    return out[:top_n]

# ---------- 复合检索窄口：三引擎聚合 + 统一 rerank（对应 platform.retrieveGlobalKnowledge）----------
def composite_search(query: str) -> list[dict]:
    """全域复合检索：跨三引擎取候选 → qwen3-rerank 统一精排 → 返回结构化限长摘录。"""
    cands = traditional_rag_search(query) + graph_rag_search(query) + nano_brain_search(query)
    ranked = rerank(query, cands)
    return [{"source": c["source"], "scenario": c["scenario"], "type": c["type"],
             "excerpt": c["excerpt"], "rerank_score": c["rerank_score"]} for c in ranked]

if __name__ == "__main__":
    q = "差旅报销周期多久，审批流程是什么"
    print("== Traditional RAG(向量) =="); [print("  ", r) for r in traditional_rag_search(q)]
    print("== GraphRAG(图谱,无分数) =="); [print("  ", r) for r in graph_rag_search(q)]
    print("== Nano Brain(关键词) =="); [print("  ", r) for r in nano_brain_search(q)]
    print("== 复合检索(三引擎+rerank) =="); [print("  ", r) for r in composite_search(q)]
