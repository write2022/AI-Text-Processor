import pika
import json
from rag import ask
import psycopg2

from ocr import get_text
from config import LANG_MAP
import requests
from rag import retrieve_terms_for_translation

from database import save_task_result
import requests

RABBITMQ_HOST = '127.0.0.1'
RABBITMQ_PORT = 5672
RABBITMQ_USER = 'guest'
RABBITMQ_PASS = 'guest'
VHOST = '/'

EXCHANGE_NAME = 'translate.exchange'
TASK_QUEUE = 'translate.task'

from config import (
    DEEPSEEK_CHAT_URL,
    DEEPSEEK_API_KEY,
    CHAT_MODEL,
    PG_DSN
)


def  translate(text, target_lang="English"):
    resp = requests.post(
        DEEPSEEK_CHAT_URL,
        headers={
            "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
            "Content-Type": "application/json"
        },
        json={
            "model":"deepseek-chat",
            "messages":[
                    {
                        "role": "system",
                        "content": f"你是专业翻译引擎。把用户给的文本翻译成{target_lang}，只输出译文，不要任何解释、引号或markdown标记。",
                    },
                    {"role": "user", "content": text},
                ],
                "temperature": 0.3
        },
        timeout=30,
    )

    # if resp.status_code != 200:
    #     print("HTTP", resp.status_code)
    #     print(resp.text)
    #     resp.raise_for_status()
    #
    #
    # resp.raise_for_status()
    # return resp.json()["choices"][0]["message"]["content"].strip()
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"].strip()

def translate_with_rag(text, target_lang: str, n_candidates=3):
    # 语言代码转模型可读自然语言
    lang_name = LANG_MAP.get(target_lang)
    if not lang_name:
        raise ValueError(f"不支持的目标语言代码: {target_lang}")

    # 1. 混合检索命中的术语
    term_context = retrieve_terms_for_translation(text)

    system_prompt = f"你是专业翻译引擎。把用户给的文本翻译成{target_lang}，只输出译文，不要任何解释。\n"
    if term_context:
        system_prompt += f"【强制术语约束】：\n{term_context}\n请严格遵循上述术语译法。"

    #candidates：JSONB 字段，用来存多份候选译文。
    candidates = []
    for i in range(n_candidates):
        resp = requests.post(
            DEEPSEEK_CHAT_URL,
            headers={"Authorization": f"Bearer {DEEPSEEK_API_KEY}", "Content-Type": "application/json"},
            json={
                "model": "deepseek-chat",
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": text},
                ],
                "temperature": 0.5 + i * 0.2  # 温度递增，生成不同版本
            },
            timeout=30,
        )
        resp.raise_for_status()
        candidates.append(resp.json()["choices"][0]["message"]["content"].strip())

    return candidates, term_context

def select_best_candidate(candidates, source_text):
    """用 LLM 当裁判，选最优译文"""
    if len(candidates) == 1:
        return candidates[0], 90.0

    candidates_text = "\n".join([f"【候选 {i + 1}】: {c}" for i, c in enumerate(candidates)])
    judge_prompt = f"""你是一个严苛的翻译质检员。原文：{source_text}
    请从以下 {len(candidates)} 个候选译文中，选择最准确、最通顺的一个，并给出它的得分（0-100）。
    {candidates_text}

    请按以下格式输出（只输出两行，不要解释）：
    序号: 2
    分数: 95"""

    resp = requests.post(
        DEEPSEEK_CHAT_URL,
        headers={"Authorization": f"Bearer {DEEPSEEK_API_KEY}", "Content-Type": "application/json"},
        json={
            "model": "deepseek-chat",
            "messages": [{"role": "user", "content": judge_prompt}],
            "temperature": 0.1  # 裁判要理性，温度设低
        },
        timeout=30,
    )
    resp.raise_for_status()
    # best_idx_str = resp.json()["choices"][0]["message"]["content"].strip()
    content = resp.json()["choices"][0]["message"]["content"].strip()

    import re
    best_idx = 0
    score = 0.0

    # 尝试提取序号
    idx_match = re.search(r'序号:\s*(\d+)', content)
    if idx_match:
        best_idx = int(idx_match.group(1)) - 1
        if best_idx < 0 or best_idx >= len(candidates):
            best_idx = 0

    # 尝试提取分数
    score_match = re.search(r'分数:\s*(\d+)', content)
    if score_match:
        score = float(score_match.group(1))

    return candidates[best_idx], score

#     try:
#         best_idx = int(best_idx_str) - 1
#         if 0 <= best_idx < len(candidates):
#             return candidates[best_idx]
#     except ValueError:
#         pass
#
#     return candidates[0]  # 兜底返回第一个
# #- `result`：最终选定好的那一条,`candidates`：本次生成出来的全部备选集合

def check_terminology_consistency(source, result, term_context):
    """只做术语校验，若命中术语表则校验，否则直接返回原结果"""
    # 条件触发：只有命中了 RAG 术语，才启动自检
    if not term_context:
        return result

    prompt = f"""下面是一段原文、它的译文、以及必须遵守的术语对照表。
【术语表】
{term_context}
【原文】
{source}
【译文】
{result}

请只做两件事：
1) 找出译文中违反术语表的词并改正；
2) 指出原文有但译文漏掉的内容。
若都无问题，原样输出译文，不加解释。"""

    try:
        resp = requests.post(
            DEEPSEEK_CHAT_URL,
            headers={"Authorization": f"Bearer {DEEPSEEK_API_KEY}", "Content-Type": "application/json"},
            json={"model": "deepseek-chat", "messages": [{"role": "user", "content": prompt}], "temperature": 0.1},
            timeout=30, # 必须设 timeout，防止卡死
        )
        resp.raise_for_status()
        checked_result = resp.json()["choices"][0]["message"]["content"].strip()
        print(">>> [自检] 术语一致性校验完成", flush=True)
        return checked_result
    except Exception as e:
        # 极其重要：自检失败必须静默降级，绝不能让正常任务进死信
        print(f">>> [自检] 术语校验失败，使用原译文: {e}", flush=True)
        return result


def repair_ocr_text(text):
    """用大模型修复 OCR 的乱码和断行"""
    prompt = (
        "你是一个文本修复助手。以下是一段 OCR 识别出的文本，"
        "可能包含乱码、错字或断行。请修复它，只输出修复后的纯文本，不要解释：\n"
        f"{text}"
    )
    try:
        resp = requests.post(
            DEEPSEEK_CHAT_URL,
            headers={
                "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
                "Content-Type": "application/json",
            },
            json={
                "model": "deepseek-chat",
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.1,
            },
            timeout=30,
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"].strip()
    except Exception as e:
        print(f"OCR 文本修复失败，使用原文本: {e}", flush=True)
        return text

def rag_callback(ch, method, properties, body):
    data = json.loads(body)
    task_id = data["task_id"]
    query = data["source_text"]

    print(f"\n[RAG] 收到任务 task_id={task_id}")
    print(f"  问题：{query}")

    try:
        # 调用 RAG 核心函数
        result = ask(query)

        print(f"  回答：{result[:100]}...")  # 只打印前100字符

        # # 成功后：写结果 + 改状态
        # conn = psycopg2.connect(PG_DSN);
        # cur = conn.cursor()
        # cur.execute(
        #     "UPDATE tasks SET status='completed', result=%s WHERE id=%s",
        #     (result, task_id)
        # )
        # conn.commit();cur.close();conn.close()

        # 统一落库：save_task_result 内部把状态改 done
        save_task_result(task_id, result=result)
        ch.basic_ack(delivery_tag=method.delivery_tag)
        print(f"[RAG] task_id={task_id} 处理完成")

        # # 手动 ack，确认消费成功
        # ch.basic_ack(delivery_tag=method.delivery_tag)
        # print(f"[RAG] task_id={task_id} 处理完成")

    except Exception as e:
        print(f"[RAG] task_id={task_id} 处理失败：{e}")

        # # 第1件（业务层）：告诉客户端任务失败了 + 原因
        # conn = psycopg2.connect(PG_DSN);cur = conn.cursor()
        # cur.execute("UPDATE tasks SET status='failed', result=%s WHERE id=%s", (str(e), task_id))
        # conn.commit();cur.close();conn.close()
        #
        # # 第2件（MQ层）：消息进死信，不重复重投
        #
        # # 不重新入队，消息会进入死信队列
        # ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)

        # 失败也走同一函数，内部把状态改 failed
        save_task_result(task_id, error=str(e))
        ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)

def callback(channel, method, properties, body):
    #flush=True的含义：强制立刻清空缓冲区，把缓冲区里的内容马上打印到终端，不等攒数据、不等换行
    try:
        data = json.loads(body)
        print("\n===== 收到任务 =====", flush=True)
        task_id = data["task_id"]
        task_type = data.get("task_type", "text")
        source_text = data["source_text"]
        target_lang = data.get("target_lang", "zh")

        print("task_id:", task_id, flush=True)
        print("原文：", source_text, flush=True)
        print("目标语言：", target_lang, flush=True)

        # # ===== 测试死信：在这里加这一行 =====
        # raise Exception("test dlq simulate error")
        # # ==================================

        # 1. 根据任务类型获取待翻译文本
        # if task_type == "ocr":
        #     print(f"正在 OCR 识别图片: {source_text}", flush=True)
        #     ocr_lines = get_text(source_text)
        #     if not ocr_lines:
        #         raise RuntimeError("图片中未识别出文字")
        #     text_to_translate = "\n".join(ocr_lines)
        #     print(f"OCR 识别完成，文本长度: {len(text_to_translate)}", flush=True)
        # else:
        #     text_to_translate = source_text
        text_to_translate = None
        if task_type == "ocr":
            print(f"正在 OCR 识别图片: {source_text}", flush=True)
            ocr_lines = get_text(source_text)
            if not ocr_lines:
                raise RuntimeError("图片中未识别出文字")
            raw_text = "\n".join(ocr_lines)
            # 新增：调用大模型修复乱码/断行
            print(f"OCR 原始长度: {len(raw_text)}，正在调用大模型修复...", flush=True)
            text_to_translate = repair_ocr_text(raw_text)
            print(f"修复完成，修复后长度: {len(text_to_translate)}", flush=True)
        elif task_type == "text":
            text_to_translate = source_text
        else:
            raise ValueError(f"不支持的 task_type: {task_type}")

        # 判空校验
        if not text_to_translate or not text_to_translate.strip():
            raise RuntimeError("待翻译文本为空")

        # 2. 调用 RAG 增强翻译（内部已包含降级逻辑）
        candidates, term_context = translate_with_rag(text_to_translate, target_lang)
        # best_result = select_best_candidate(candidates, text_to_translate)
        best_result, score = select_best_candidate(candidates, text_to_translate)

        if not best_result:
            raise RuntimeError("模型返回空内容")

            #新增，AI自检：带条件触发的术语一致性自检
        if term_context:
            print("正在执行术语一致性自检...", flush=True)
            best_result = check_terminology_consistency(text_to_translate, best_result, term_context)

        # 3. 落库（带 RAG 上下文和多候选）
        save_task_result(
            task_id,
            result=best_result,
            candidates=candidates,
            score=score,
            rag_reference=term_context
        )

        print("处理成功，已 ack", flush=True)
        channel.basic_ack(delivery_tag=method.delivery_tag)

    except Exception as e:
        print("!! 处理失败，消息进 DLQ：", repr(e), flush=True)
        save_task_result(task_id, error=str(e))
        channel.basic_nack(delivery_tag=method.delivery_tag, requeue=False)

def main():
    # credentials = pika.PlainCredentials(RABBITMQ_USER, RABBITMQ_PASS)
    # params = pika.ConnectionParameters(
    #     host=RABBITMQ_HOST,
    #     port=RABBITMQ_PORT,
    #     virtual_host=VHOST,
    #     credentials=credentials,
    #     heartbeat=600
    # )
    # conn = pika.BlockingConnection(params)
    # channel = conn.channel()
    #
    # channel.basic_qos(prefetch_count=1)
    #
    # channel.queue_declare(queue=TASK_QUEUE, durable=True)
    #
    # channel.basic_consume(queue=TASK_QUEUE, on_message_callback=callback)
    if not DEEPSEEK_API_KEY:
        raise SystemExit("请先设置环境变量 DEEPSEEK_API_KEY")

    params = pika.ConnectionParameters("localhost")
    conn = pika.BlockingConnection(params)
    channel = conn.channel()

    # 业务主交换机
    channel.exchange_declare(
        exchange="translate.exchange",
        exchange_type="direct",
        durable=True
    )

    # 1. 死信交换机
    channel.exchange_declare(
        exchange="translate.task.dlx",
        exchange_type="direct",
        durable=True,
    )

    # 2. 死信队列
    channel.queue_declare(queue="translate.task.dlq", durable=True)

    # 3. 死信绑定
    channel.queue_bind(
        queue="translate.task.dlq",
        exchange="translate.task.dlx",
        routing_key="translate",
    )

    # RAG 队列
    channel.queue_declare(
        queue='rag_queue',
        durable=True,
        arguments={
            'x-dead-letter-exchange': 'translate.task.dlx',
            'x-dead-letter-routing-key': 'translate.dead'
        }
    )

    # 4. 主队列，带 DLX
    channel.queue_declare(
        queue="translate.task",
        durable=True,
        arguments={
            "x-dead-letter-exchange": "translate.task.dlx",
            "x-dead-letter-routing-key": "translate.dead"
        }
    )

    # 绑定：translate.exchange + routing_key=translate → 送到 translate.task
    channel.queue_bind(
        queue="translate.task",
        exchange="translate.exchange",
        routing_key="translate"
    )

    # 消费注册放到绑定之后
    channel.basic_consume(
        queue="translate.task",
        on_message_callback=callback,
        auto_ack=False,
    )
    channel.basic_consume(queue='rag_queue', on_message_callback=rag_callback, auto_ack=False)

    # 加上 qos，控制预取
    channel.basic_qos(prefetch_count=1)

    print("Worker 启动，等待任务...", flush=True)
    channel.start_consuming()


if __name__ == '__main__':
    main()
