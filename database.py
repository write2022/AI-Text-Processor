# import pymysql

import psycopg2
import os
import psycopg

import json
#dict_row 是 psycopg3 内置的行工厂函数，来自 psycopg.rows 子模块，不是你自己写的，也不是第三方库。
from psycopg.rows import dict_row
from config import PG_DSN

# ALTER TABLE translate_task
# ADD COLUMN IF NOT EXISTS task_type VARCHAR(20) DEFAULT 'text',  -- 标识 OCR/纯文本
# ADD COLUMN IF NOT EXISTS candidates JSONB,                      -- 多候选存档
# ADD COLUMN IF NOT EXISTS score FLOAT,                           -- 自检分数
# ADD COLUMN IF NOT EXISTS rag_reference TEXT,                    -- RAG命中记录
# ADD COLUMN IF NOT EXISTS error_type VARCHAR(50);                -- 细化异常类型

def create_dead_tasks_table():
    """创建死信任务表（幂等，可重复执行）"""
    sql = """
    CREATE TABLE IF NOT EXISTS dead_tasks (
        id              SERIAL PRIMARY KEY,
        task_id         TEXT UNIQUE NOT NULL,
        original_msg    JSONB NOT NULL,
        fail_reason     TEXT,
        fail_stage      TEXT,
        retry_count     INT DEFAULT 0,
        status          TEXT DEFAULT 'dead',
        created_at      TIMESTAMP DEFAULT NOW(),
        requeued_at     TIMESTAMP
    );
    """
    with get_pg_conn() as conn, conn.cursor() as cur:
        cur.execute(sql)
    print("[migrate] dead_tasks 表就绪")

def run_migrations():
    """
    数据库表结构自动升级（幂等执行）
    """
    # 提取成列表，方便后续继续追加新的 DDL 语句
    migrations = [
        """
        ALTER TABLE translate_task 
        ADD COLUMN IF NOT EXISTS task_type VARCHAR(20) DEFAULT 'text',
        ADD COLUMN IF NOT EXISTS candidates JSONB,
        ADD COLUMN IF NOT EXISTS score FLOAT,
        ADD COLUMN IF NOT EXISTS rag_reference TEXT,
        ADD COLUMN IF NOT EXISTS error_type VARCHAR(50);
        """
    ]


    with get_pg_conn() as conn, conn.cursor() as cur:
        for sql in migrations:
            cur.execute(sql)
    # 自动 commit
    print("✅ 数据库表结构检查/升级完成")
    create_dead_tasks_table()

def insert_dead_task(task_id, original_msg, fail_reason, fail_stage, retry_count=0):
    """死信落库，ON CONFLICT 防重复消费"""
    sql = """
        INSERT INTO dead_tasks (task_id, original_msg, fail_reason, fail_stage, retry_count)
        VALUES (%s, %s::jsonb, %s, %s, %s)
        ON CONFLICT (task_id) DO UPDATE
          SET fail_reason = EXCLUDED.fail_reason,
              fail_stage  = EXCLUDED.fail_stage,
              retry_count = EXCLUDED.retry_count,
              created_at  = NOW()
    """
    with get_pg_conn() as conn, conn.cursor() as cur:
        cur.execute(sql, (task_id, json.dumps(original_msg), fail_reason, fail_stage, retry_count))
    print(f"[DB] dead_tasks 写入成功: task_id={task_id}")


# def mark_requeued(task_id):
#     """重投后标记，防止重复重投"""
#     with get_pg_conn() as conn, conn.cursor() as cur:
#         cur.execute(
#             "UPDATE dead_tasks SET status='requeued', requeued_at=NOW() "
#             "WHERE task_id=%s AND status='dead'",
#             (task_id,),
#         )

# def init_knowledge_table():
#     """初始化翻译知识库表（术语/例句），幂等，可重复调用"""
#     conn = get_pg_conn()
#     cur = conn.cursor()
#     cur.execute("""
#         CREATE TABLE IF NOT EXISTS translation_knowledge (
#             id SERIAL PRIMARY KEY,
#             source_term TEXT NOT NULL,
#             target_term TEXT NOT NULL,
#             example TEXT,
#             created_at TIMESTAMP DEFAULT NOW()
#         )
#     """)
#     conn.commit()
#     cur.close()
#     conn.close()
#     print("translation_knowledge 表已就绪")

#qihang postgre oracle
# 1. 提取一个获取连接的公共方法，方便复用
# def get_conn():
#     # return pymysql.connect(
#     #     host='localhost',
#     #     user='root',
#     #     password='123456',
#     #     database='ai_chat_system',
#     #     charset='utf8mb4'
#     # )
#     # 改动：优先读环境变量，没有就默认localhost（适配你原来本地Navicat）
#
#
#     host = os.getenv("DB_HOST", "localhost")
#     user = os.getenv("DB_USER", "root")
#     password = os.getenv("DB_PASSWORD", "123456")
#     database = os.getenv("DB_NAME", "ai_chat_system")
#     return pymysql.connect(
#         host=host,
#         user=user,
#         password=password,
#         database=database,
#         charset='utf8mb4'
#     )

def get_all_dead_tasks():
    """获取所有状态为 dead 的死信任务"""
    with get_pg_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM dead_tasks WHERE status='dead' ORDER BY created_at DESC")
        return cur.fetchall()

def mark_requeued(task_id):
    """将死信状态标记为已重投，防止重复投递"""
    with get_pg_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE dead_tasks SET status='requeued', requeued_at=NOW() WHERE task_id=%s",
            (task_id,)
        )

PG_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS translate_task (
    task_id TEXT PRIMARY KEY,
    source_text TEXT NOT NULL,
    target_lang TEXT NOT NULL,
    result TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ
)
"""

PG_INSERT_TASK_SQL = """
    INSERT INTO translate_task (task_id, source_text, target_lang, task_type)
    VALUES (%s, %s, %s, %s)
    ON CONFLICT (task_id) DO NOTHING
"""

#成功和失败用两条独立 UPDATE 而非单条带 COALESCE 的语句，因为 COALESCE 只能保留原值、无法清空字段——重试成功时必须显式清除上一次的 error，否则会留下 status=done 但 error 有值的矛盾数据
PG_MARK_DONE_SQL = """
    UPDATE translate_task
    SET result = %s, status = 'done', error = NULL, finished_at = now()
    WHERE task_id = %s
"""
PG_MARK_FAILED_SQL = """
    UPDATE translate_task
    SET error = %s, status = 'failed', finished_at = now()
    WHERE task_id = %s
"""
#def get_task_by_id(task_id)
PG_GET_TASK_SQL = """
SELECT task_id, source_text, target_lang, result, status, error, created_at, finished_at
FROM translate_task
WHERE task_id = %s
"""

PG_SAVE_RESULT_SQL = """
    UPDATE translate_task
    SET status = %s,
        result = %s,
        candidates = %s,
        score = %s,
        rag_reference = %s,
        error_type = %s,
        error = %s, 
        finished_at = now()
    WHERE task_id = %s
"""

def get_pg_conn():
    """统一使用 config 中 PG_DSN 连接数据库"""
    return psycopg.connect(
        PG_DSN,
        row_factory=dict_row,
    )

def create_pg_table():
    #get_pg_conn() 这一句自己就会抛异常（容器没起、密码错、驱动没装）。没有这行，finally 里 conn.close() 会撞上 NameError: name 'conn' is not defined——真正的错误被这个次生错误盖掉了，你排障时会看到一条完全无关的报错，非常坑。这是 try/finally 配资源变量的固定写法。
    conn=None
    try:
        conn=get_pg_conn()
        with conn.transaction():
            conn.execute(PG_CREATE_TABLE_SQL)
        #验证
        print("translate_task 建表完成")
    except psycopg.Error as e:
        print("PG建表失败:",e)
        #这是启动自检入口。建表失败意味着后面所有 DAO 全会炸——如果你只 print 然后继续跑，接下来 create_pending_task 会抛一串"表不存在"的第二现场报错，你会去查翻译逻辑，其实问题在第一步。让异常冒出去，程序停在真正的失败点。
        raise
    finally:
        if conn is not None:
            conn.close()


# 2. 建表方法
# def create_table():
#     conn = get_conn()
#     cursor = conn.cursor()
#     cursor.execute("""
#     CREATE TABLE IF NOT EXISTS messages (
#         id INT AUTO_INCREMENT PRIMARY KEY,
#         user_input TEXT NOT NULL,
#         ai_reply TEXT NOT NULL,
#         created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
#     )
#     """)
#     conn.commit()
#     cursor.close()
#     conn.close()
#     print("表建好了，去 Navicat 刷新看看")

#"登记一个刚开始的任务"，它的语义被写死在名字里：状态必然是 pending，结果必然是空。让调用方能传 status，就等于允许出现"任务还没跑，状态已经是 done"这种自相矛盾的数据
def create_pending_task(task_id, source_text, target_lang, task_type="text"):
    conn = None
    try:
        conn = get_pg_conn()
        with conn.transaction():
            cur = conn.execute(PG_INSERT_TASK_SQL, (task_id, source_text, target_lang, task_type))
            return cur.rowcount
    except psycopg.Error:
        raise
    finally:
        if conn is not None:
            conn.close()

def save_task_result(task_id, result=None, error=None,error_type=None,candidates = None, score = None, rag_reference = None):

    """
    统一落库函数
    """
    # conn = psycopg2.connect(PG_DSN)
    # cur = conn.cursor()

    # try:
    #     if error:
    #         # 失败：记录错误信息和具体的错误类型（如 network_error, model_error）
    #         status = 'failed'
    #         cur.execute("""
    #                UPDATE translate_task
    #                SET status = %s, result = %s, error_type = %s
    #                WHERE task_id = %s
    #            """, (status, str(error), error_type, task_id))
    #     else:
    #         # 成功：写入结果、多候选JSONB、得分和RAG记录
    #         status = 'done'
    #         # 如果 candidates 是列表，需要转成 JSON 字符串存入 JSONB 字段
    #         candidates_json = json.dumps(candidates, ensure_ascii=False) if candidates else None
    #
    #         cur.execute("""
    #                UPDATE translate_task
    #                SET status = %s, result = %s, candidates = %s, score = %s, rag_reference = %s
    #                WHERE task_id = %s
    #            """, (status, result, candidates_json, score, rag_reference, task_id))
    #
    #     conn.commit()
    # except Exception as e:
    #     conn.rollback()
    #     raise e
    # finally:
    #     cur.close()
    #     conn.close()


    # 自动推导状态：如果没有报错，就是 done；有错就是 failed
    status = "failed" if error else "done"

    conn = None
    try:
        conn = get_pg_conn()
        with conn.transaction():
            # 关键：candidates 是 list/dict，必须 dumps 成字符串再入库
            candidates_json = json.dumps(candidates, ensure_ascii=False) if candidates else None
            conn.execute(PG_SAVE_RESULT_SQL, (
                status, result, candidates_json, score,
                rag_reference, error_type, error, task_id
            ))
    except psycopg.Error:
        raise
    finally:
        if conn is not None:
            conn.close()

#查询函数
def get_task_by_id(task_id):
    conn = None
    try:
        conn = get_pg_conn()
        with conn.transaction():
            cur = conn.execute(PG_GET_TASK_SQL, (task_id,))
            row = cur.fetchone()
        return row
    except psycopg.Error:
        raise
    finally:
        if conn is not None:
            conn.close()


# 3. 保存聊天记录的方法（把用户的话和 AI 的话存进去）
# def save_message(user_text, ai_text):
#     conn = get_conn()
#     cursor = conn.cursor()
#     sql = "INSERT INTO messages (user_input, ai_reply) VALUES (%s, %s)"
#     cursor.execute(sql, (user_text, ai_text))
#     conn.commit()
#     cursor.close()
#     conn.close()

# 4. create_table,读取历史记录的方法
# def get_history():
#     conn = get_conn()
#     cursor = conn.cursor()
#     sql = "SELECT user_input, ai_reply, created_at FROM messages ORDER BY id DESC"
#     cursor.execute(sql)
#     results = cursor.fetchall()
#     cursor.close()
#     conn.close()
#     return results

if __name__ == "__main__":
    # 测试：写入死信并读取
    print("=== 测试死信落库 ===")
    insert_dead_task("test-123", {"source_text": "hi"}, "test_reason", "test_stage")
    tasks = get_all_dead_tasks()
    print("死信数量:", len(tasks))

    print("=== 测试重投标记 ===")
    mark_requeued("test-123")
    print("标记成功")