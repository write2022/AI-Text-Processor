import numpy as np
import requests

import os
import psycopg2
from psycopg2.extras import execute_batch

from config import SILICON_EMBED_URL, SILICON_API_KEY, PG_DSN,EMBED_MODEL

MODEL= "BAAI/bge-m3"
DIM = 1024
BATCH = 32

def get_embeddings(texts: list[str]) -> np.ndarray:
    """批量向量化，返回形状 (len(texts), 1024) 的归一化矩阵"""
    if not texts:
        return np.empty((0, DIM), dtype=np.float32)

    resp = requests.post(
        SILICON_EMBED_URL,
        headers={"Authorization": f"Bearer {SILICON_API_KEY}"},
        json={"model": MODEL, "input": texts},
        timeout=60,
    )
    resp.raise_for_status()
    data = resp.json()["data"]

    # 关键：按 index 字段还原顺序，不能假设返回顺序等于入参顺序
    data.sort(key=lambda d: d["index"])

    mat = np.array([d["embedding"] for d in data], dtype=np.float32)

    if mat.shape != (len(texts), DIM):
        raise ValueError(f"向量形状异常: 期望 ({len(texts)}, {DIM}), 实际 {mat.shape}")

    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return mat / norms


def get_embedding(text: str) -> np.ndarray:
    """调硅基流动，返回归一化后的向量"""
    MAX_INPUT_CHAR = 600  # 仅兜底防御极端超长单句
    if len(text) > MAX_INPUT_CHAR:
        print(f"[EMBED] 单句超长，截断 {len(text)} → {MAX_INPUT_CHAR}", flush=True)
        text = text[:MAX_INPUT_CHAR]

    resp = requests.post(
        SILICON_EMBED_URL,
        headers={"Authorization": f"Bearer {SILICON_API_KEY}"},
        json={"model": EMBED_MODEL, "input": [text]},
        timeout=60,
    )
    resp.raise_for_status()
    data = resp.json()
    vec = np.array(data["data"][0]["embedding"], dtype=np.float32)
    return vec / np.linalg.norm(vec)

def read_pairs(folder: str) -> list[tuple[str, str, str]]:
    """
    读取 txt，每行格式：原文<TAB>译文
    文件名决定 category：glossary_*.txt -> glossary，memory_*.txt -> memory
    """
    if not os.path.exists(folder):
        raise FileNotFoundError(f"知识库目录不存在: {folder}")

    pairs = []
    for filename in sorted(os.listdir(folder)):
        if not filename.endswith(".txt"):
            continue

        if filename.startswith("glossary"):
            category = "glossary"
        elif filename.startswith("memory"):
            category = "memory"
        else:
            print(f"  跳过未知类型文件: {filename}")
            continue

        with open(os.path.join(folder, filename), encoding="utf-8") as f:
            for line_no, line in enumerate(f, 1):
                line = line.strip()
                if not line:
                    continue
                parts = line.split("\t")
                if len(parts) != 2:
                    print(f"  [跳过] {filename}:{line_no} 不是两列: {line[:30]}")
                    continue
                source, target = parts[0].strip(), parts[1].strip()
                if source and target:
                    pairs.append((category, source, target))

    return pairs


def to_vector_str(vec) -> str:
    """numpy 向量 -> pgvector 能认的字符串 [0.1,0.2,...]"""
    return "[" + ",".join(f"{x:.6f}" for x in vec.tolist()) + "]"


def ingest(pairs: list[tuple[str, str, str]], batch_size: int = BATCH) -> int:
    if not pairs:
        print("没有可入库的数据")
        return 0

    conn = psycopg2.connect(PG_DSN)
    inserted = 0

    try:
        for start in range(0, len(pairs), batch_size):
            chunk = pairs[start:start + batch_size]
            # 只对原文做向量化：用户查询是原文语言，检索要原文和原文对齐
            sources = [p[1] for p in chunk]
            matrix = get_embeddings(sources)

            rows = [
                (category, source, target, to_vector_str(vec))
                for (category, source, target), vec in zip(chunk, matrix)
            ]

            with conn.cursor() as cur:
                execute_batch(
                    cur,
                    """
                    INSERT INTO kb_terms (category, source, target, embedding)
                    VALUES (%s, %s, %s, %s::vector)
                    ON CONFLICT (category, source, target) DO NOTHING
                    """,
                    rows,
                    page_size=batch_size,
                )
            conn.commit()
            inserted += len(rows)
            print(f"  已处理 {min(start + batch_size, len(pairs))}/{len(pairs)}")

    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return inserted



#TEXT
if __name__ == "__main__":
    # v = get_embeddings(["RabbitMQ 是消息队列", "PostgreSQL 用来持久化保存任务记录"])
    # print("形状:", v.shape)
    # print("模长:", np.linalg.norm(v, axis=1))
    # print("余弦相似度:", float(v[0] @ v[1]))
    pairs = read_pairs("kb_data")
    print(f"读取到 {len(pairs)} 条，开始入库...")
    n = ingest(pairs)
    print(f"提交 {n} 条")