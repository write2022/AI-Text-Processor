import faiss
import numpy as np
import requests
import psycopg2
import json
import os
import re


from psycopg2.extras import RealDictCursor

from config import PG_DSN, SILICON_API_KEY, SILICON_EMBED_URL, EMBED_MODEL, SILICON_CHAT_BASE,CHAT_MODEL


DIM = 1024
INDEX_FILE = "kb.index"

from openai import OpenAI
client = OpenAI(
    api_key=SILICON_API_KEY,
    base_url=SILICON_CHAT_BASE
)


RRF_K=60
RECALL_TOP=20
BGE_QUERY_INSTRUCTION = "为这个句子生成表示以用于检索相关文章："

def hybrid_search(query: str, k: int = 3, dsn: str = PG_DSN):
    # 查询向量：bge 系列查询句要加指令前缀
    vec = get_embedding(BGE_QUERY_INSTRUCTION + query)
    vec_str = "[" + ",".join(f"{x:.6f}" for x in vec.tolist()) + "]"

    sql = """
    WITH vector_search AS (
        SELECT id,
               row_number() OVER (ORDER BY embedding <=> %(vec)s::vector) AS rank
        FROM kb_terms
        ORDER BY embedding <=> %(vec)s::vector
        LIMIT %(top)s
    ),
    keyword_search AS (
    SELECT
        t.id,
        row_number() OVER (ORDER BY ts_rank_cd(t.fts, sub.qry, 32) DESC) AS rank
    FROM kb_terms t,
    LATERAL (SELECT websearch_to_tsquery('simple', %(q)s) AS qry) sub
    WHERE t.fts @@ sub.qry
    ),
    rrf AS (
        SELECT COALESCE(v.id, k.id) AS id,
               COALESCE(1.0/(%(kk)s + v.rank), 0.0)
             + COALESCE(1.0/(%(kk)s + k.rank), 0.0) AS rrf_score
        FROM vector_search v
        FULL OUTER JOIN keyword_search k ON v.id = k.id
    )
    SELECT kb.source, kb.target, r.rrf_score
    FROM rrf r JOIN kb_terms kb ON r.id = kb.id
    ORDER BY r.rrf_score DESC
    LIMIT %(k)s
    """

    conn = psycopg2.connect(dsn)
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(sql, {
                "vec": vec_str,
                "q": query,
                "top": RECALL_TOP,
                "kk": RRF_K,   # 平滑常数 60
                "k": k,        # 返回条数
            })
            return cur.fetchall()
    finally:
        conn.close()

# def init_task_table():
#     """初始化异步任务表"""
#     conn = psycopg2.connect(PG_DSN)
#     cur = conn.cursor()
#     cur.execute("""
#         CREATE TABLE IF NOT EXISTS tasks (
#             id SERIAL PRIMARY KEY,
#             query TEXT NOT NULL,
#             status VARCHAR(20) DEFAULT 'pending',
#             result TEXT,
#             created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
#         );
#     """)
#     conn.commit()
#     cur.close()
#     conn.close()
#     print("tasks 表初始化完成")

#faiss
# def ask(query: str):
#     # 1. 先检索
#     results = search(query, top_k=3)
#
#     # 2. 拼上下文
#     context = "\n".join([f"[{i + 1}] {content}" for i, (_, content, _, _) in enumerate(results)])
#
#     # 3. 拼 Prompt
#     prompt = f"""你是一个技术问答助手。请根据以下参考资料回答用户的问题。
# 如果参考资料中没有相关信息，就说"根据现有资料无法回答"。
#
# 参考资料：
# {context}
#
# 用户问题：{query}
#
# 请给出准确、简洁的回答："""
#
#     # 4. 调 DeepSeek
#     resp = requests.post(
#         DEEPSEEK_URL,
#         headers={"Authorization": f"Bearer {DEEPSEEK_API_KEY}"},
#         json={
#             "model": "deepseek-chat",
#             "messages": [{"role": "user", "content": prompt}],
#             "temperature": 0.3,
#         },
#         timeout=60,
#     )
#     resp.raise_for_status()
#     answer = resp.json()["choices"][0]["message"]["content"]
#     return answer

def ask(query: str, k: int = 2) -> str:
    # 1. 检索
    # results = search(query, k=k)
    results = hybrid_search(query, k=k)

    # 2. 拼 Prompt
    context = "\n".join(
        # f"- {r['source']} 应译为 {r['target']}"
        f"- {r['source']} 是指 {r['target']}"
        for r in results
    )

#     prompt = f"""你是技术文档翻译助手。请严格按照以下术语表翻译用户输入。
#
# 术语表：
# {context}
#
# 要求：
# 1. 术语必须使用术语表中的译法，不得自行翻译
# 2. 只输出译文，不要解释
#
# 用户输入：{query}"""

    prompt = f"""你是一位资深技术文档翻译专家，精通中间件与分布式系统领域。
    请将用户输入翻译成英文，严格遵守以下术语表。

    <术语表>
    {context}
    </术语表>

    <用户输入>
    {query}
    </用户输入>

    翻译要求：
    1. 术语表中出现的词，必须使用对应译法，不得自行翻译
    2. 术语表未覆盖的部分，按技术文档惯例自然翻译
    3. 只输出英文译文，不要输出术语表、不要解释、不要加引号"""""

    # 3. 调 LLM
    response = client.chat.completions.create(
        model=CHAT_MODEL,
        messages=[{"role": "user", "content": prompt}],
        temperature=0
    )

    return response.choices[0].message.content

def get_embedding(text: str) -> np.ndarray:
    """调硅基流动，返回归一化后的向量"""
    # BGE‑large‑zh‑v1.5 安全字符上限，预留指令前缀空间
    MAX_INPUT_CHAR = 1000
    # if len(text) > MAX_INPUT_CHAR:
    #     print(f"[EMBED] 输入文本超长，原始长度{len(text)}，截断至{MAX_INPUT_CHAR}", flush=True)
    #     text = text[:MAX_INPUT_CHAR]
    # 尝试在 1000 个字符内找最后一个标点符号，防止把话截断
    cut_idx = max(
        text.rfind('。', 0, MAX_INPUT_CHAR),
        text.rfind('.', 0, MAX_INPUT_CHAR),
        text.rfind('！', 0, MAX_INPUT_CHAR),
        text.rfind('!', 0, MAX_INPUT_CHAR),
        text.rfind('\n', 0, MAX_INPUT_CHAR)
    )

    # 如果找到了标点，就在标点处截断；否则强行截断
    if cut_idx > MAX_INPUT_CHAR // 2:
        text = text[:cut_idx + 1]
    else:
        text = text[:MAX_INPUT_CHAR]

    print(f"[EMBED] 输入文本超长，已智能截断至 {len(text)} 字符", flush=True)

    resp = requests.post(
        # SILICON_URL,
        # headers={"Authorization": f"Bearer {SILICON_API_KEY}"},
        # json={"model": MODEL, "input": text},
        # timeout=30,
        SILICON_EMBED_URL,
        headers={"Authorization": f"Bearer {SILICON_API_KEY}"},
        json={"model": EMBED_MODEL, "input": [text]},
        timeout=60,
    )
    resp.raise_for_status()
    data = resp.json()
    vec = np.array(data["data"][0]["embedding"], dtype=np.float32)
    norm_vec = vec / np.linalg.norm(vec)  # 归一化，配合内积=余弦
    return norm_vec

def ingest(docs: list[str], category: str = "term"):
    """
    入库：docs 写进 PG，向量写进 Faiss，两边按插入顺序对齐
    """
    conn = psycopg2.connect(PG_DSN)
    cur = conn.cursor()

    index = faiss.IndexFlatIP(DIM)   # 内积，越大越相似
    id_map = []  # 新增：记录每行对应的 PG id

    for doc in docs:
        # 1. 先写 PG，拿到自增 id
        cur.execute(
            "INSERT INTO knowledge_base (content, category) VALUES (%s, %s) RETURNING id",
            (doc, category),
        )
        row_id = cur.fetchone()[0]
        id_map.append(row_id)  # 按顺序记录

        # 2. 向量化，按顺序加进 Faiss
        vec = get_embedding(doc)
        index.add(vec.reshape(1, -1))

        print(f"  [{row_id}] {doc[:30]}...")

    conn.commit()
    cur.close()
    conn.close()

    # 3. Faiss 索引落盘
    faiss.write_index(index, INDEX_FILE)
    with open("kb_ids.json", "w") as f:  # 新增：id 映射落盘
        json.dump(id_map, f)
    print(f"入库完成，共 {len(docs)} 条，索引已存 {INDEX_FILE}")

#读取本地文档
def build_kb_from_folder(folder: str):
    """读取文件夹下所有 txt 文件，按行切片并入库"""
    docs = []
    if not os.path.exists(folder):
        print(f"文件夹 {folder} 不存在！")
        return

    for filename in os.listdir(folder):
        if filename.endswith('.txt'):
            filepath = os.path.join(folder, filename)
            with open(filepath, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if line:  # 跳过空行
                        docs.append(line)

    print(f"共加载 {len(docs)} 条文档，开始入库...")
    ingest(docs, category="project_doc")


# def search(query: str, top_k: int = 3):
#     """
#     检索：query 向量化 → Faiss 搜 TopK 拿行号 → 回 PG 取原文
#     返回 [(id, content, category, score), ...]
#     """
#     # 1. 加载 Faiss 索引
#     index = faiss.read_index(INDEX_FILE)
#     with open("kb_ids.json", "r") as f:
#         id_map = json.load(f)  # 读 id 映射
#
#     # 2. query 加 bge 指令前缀（关键！）
#     instruction = "为这个句子生成表示以用于检索相关文章："
#     q_vec = get_embedding(instruction + query)
#
#     # 3. Faiss 搜 TopK，返回相似度 D 和行号 I
#     D, I = index.search(q_vec.reshape(1, -1), k=top_k)
#
#     # 4. 行号 → PG id → 取原文
#     conn = psycopg2.connect(PG_DSN)
#     cur = conn.cursor()
#     results = []
#     for score, row_id in zip(D[0], I[0]):
#         # Faiss 行号从 0 开始，PG id 从 1 开始，+1 对齐
#         pg_id = id_map[int(row_id)]
#         cur.execute(
#             "SELECT content, category FROM knowledge_base WHERE id = %s",
#             (pg_id,),
#         )
#         row = cur.fetchone()
#         if row:
#             results.append((pg_id, row[0], row[1], float(score)))
#     cur.close()
#     conn.close()
#     return results

def search(query: str, k: int = 3, category: str | None = None) -> list[dict]:
    """
    向量检索知识库。
    返回 [{'category':..., 'source':..., 'target':..., 'similarity':...}, ...]
    """
    # instruction = "为这个句子生成表示以用于检索相关文章："
    vec = get_embedding(query)          # 已归一化的 1024 维
    vec_str = "[" + ",".join(f"{x:.6f}" for x in vec.tolist()) + "]"

    sql = """
        SELECT category, source, target,
               1 - (embedding <=> %s::vector) AS similarity
        FROM kb_terms
    """
    params = [vec_str]

    if category:
        sql += " WHERE category = %s"
        params.append(category)

    sql += " ORDER BY embedding <=> %s::vector LIMIT %s"
    params.extend([vec_str, k])

    conn = psycopg2.connect(PG_DSN)
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()
    finally:
        conn.close()

    return [
        {"category": c, "source": s, "target": t, "similarity": float(sim)}
        for c, s, t, sim in rows
    ]


def retrieve_terms_for_translation(text: str, k: int = 5):
    """专门给翻译用的术语检索，复用底层的hybrid_search"""
    # try:
    #     results = hybrid_search(text, k=k)
    #     if not results:
    #         return ""
    #     context = "\n".join([f"- {r['source']} 应译为 {r['target']}" for r in results])
    #     return context
    # except Exception as e:
    #     print(f"[WARN] 术语向量检索失败，降级跳过RAG，err={repr(e)}", flush=True)
    #     # 检索出错返回空字符串，translate_with_rag就不带术语约束继续翻译
    #     return ""
    try:
        sentences = [s.strip() for s in re.split(r'[。.\n！!？?]', text) if s.strip()]
        # 保护：限制最大句子数量，防止大量句子循环调用embedding触发限流、超时
        MAX_SENT = 15
        sentences = sentences[:MAX_SENT]

        merged, seen = [], set()
        for sent in sentences:
            results = hybrid_search(sent, k=k)
            for r in hybrid_search(sent, k=k):
                src_term = r["source"]
                if r['source'] not in seen:
                    seen.add(r['source'])
                    merged.append(r)
        if not merged:
            return ""
        return "\n".join([f"- {r['source']} 应译为 {r['target']}" for r in merged])
    except Exception as e:
        print(f"[WARN] 术语检索失败，降级跳过RAG，err={repr(e)}", flush=True)
        return ""

if __name__ == "__main__":
    long_str = "测试" * 1500   # 模拟超长OCR文本
    emb = get_embedding(long_str)
    print("向量维度：", emb.shape)