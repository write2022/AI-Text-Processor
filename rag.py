import faiss
import numpy as np
import requests
import psycopg2
import json
import os

SILICON_API_KEY = "sk-kkmudiecowsfutegeumookheyllbiiyxfoqwydyvfwcqdyog"
SILICON_URL = "https://api.siliconflow.cn/v1/embeddings"
MODEL = "BAAI/bge-large-zh-v1.5"
DIM = 1024
INDEX_FILE = "kb.index"

PG_DSN = "host=localhost port=5432 dbname=ai_project user=postgres password=123456"

DEEPSEEK_URL = "https://api.deepseek.com/chat/completions"
DEEPSEEK_API_KEY = "sk-41b50cc5099940148ebc71b3788b45fe"

def init_task_table():
    """初始化异步任务表"""
    conn = psycopg2.connect(PG_DSN)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS tasks (
            id SERIAL PRIMARY KEY,
            query TEXT NOT NULL,
            status VARCHAR(20) DEFAULT 'pending',
            result TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """)
    conn.commit()
    cur.close()
    conn.close()
    print("tasks 表初始化完成")

def ask(query: str):
    # 1. 先检索
    results = search(query, top_k=3)

    # 2. 拼上下文
    context = "\n".join([f"[{i + 1}] {content}" for i, (_, content, _, _) in enumerate(results)])

    # 3. 拼 Prompt
    prompt = f"""你是一个技术问答助手。请根据以下参考资料回答用户的问题。
如果参考资料中没有相关信息，就说"根据现有资料无法回答"。

参考资料：
{context}

用户问题：{query}

请给出准确、简洁的回答："""

    # 4. 调 DeepSeek
    resp = requests.post(
        DEEPSEEK_URL,
        headers={"Authorization": f"Bearer {DEEPSEEK_API_KEY}"},
        json={
            "model": "deepseek-chat",
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.3,
        },
        timeout=60,
    )
    resp.raise_for_status()
    answer = resp.json()["choices"][0]["message"]["content"]
    return answer

def get_embedding(text: str) -> np.ndarray:
    """调硅基流动，返回归一化后的向量"""
    resp = requests.post(
        SILICON_URL,
        headers={"Authorization": f"Bearer {SILICON_API_KEY}"},
        json={"model": MODEL, "input": text},
        timeout=30,
    )
    resp.raise_for_status()
    vec = np.array(resp.json()["data"][0]["embedding"], dtype=np.float32)
    return vec / np.linalg.norm(vec)   # 归一化，配合内积=余弦
    # print(f"  向量模长: {np.linalg.norm(normalized):.6f}")  # 临时调试
    # return normalized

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


def search(query: str, top_k: int = 3):
    """
    检索：query 向量化 → Faiss 搜 TopK 拿行号 → 回 PG 取原文
    返回 [(id, content, category, score), ...]
    """
    # 1. 加载 Faiss 索引
    index = faiss.read_index(INDEX_FILE)
    with open("kb_ids.json", "r") as f:
        id_map = json.load(f)  # 读 id 映射

    # 2. query 加 bge 指令前缀（关键！）
    instruction = "为这个句子生成表示以用于检索相关文章："
    q_vec = get_embedding(instruction + query)

    # 3. Faiss 搜 TopK，返回相似度 D 和行号 I
    D, I = index.search(q_vec.reshape(1, -1), k=top_k)

    # 4. 行号 → PG id → 取原文
    conn = psycopg2.connect(PG_DSN)
    cur = conn.cursor()
    results = []
    for score, row_id in zip(D[0], I[0]):
        # Faiss 行号从 0 开始，PG id 从 1 开始，+1 对齐
        pg_id = id_map[int(row_id)]
        cur.execute(
            "SELECT content, category FROM knowledge_base WHERE id = %s",
            (pg_id,),
        )
        row = cur.fetchone()
        if row:
            results.append((pg_id, row[0], row[1], float(score)))
    cur.close()
    conn.close()
    return results

# if __name__ == "__main__":
#     terms = [
#         "RabbitMQ是消息队列，用来分发异步任务",
#         "Redis适合做高速缓存，减少重复请求",
#         "PostgreSQL用来持久化保存任务记录",
#     ]
#     ingest(terms)

