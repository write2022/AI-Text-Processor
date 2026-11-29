import pika
import json
from rag import ask, PG_DSN
import psycopg2

import requests

RABBITMQ_HOST = '127.0.0.1'
RABBITMQ_PORT = 5672
RABBITMQ_USER = 'guest'
RABBITMQ_PASS = 'guest'
VHOST = '/'

EXCHANGE_NAME = 'translate.exchange'
TASK_QUEUE = 'translate.task'

DEEPSEEK_API_KEY = "sk-41b50cc5099940148ebc71b3788b45fe"
DEEPSEEK_URL = "https://api.deepseek.com/chat/completions"

def translate(text, target_lang="English"):
    resp = requests.post(
        DEEPSEEK_URL,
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

    if resp.status_code != 200:
        print("HTTP", resp.status_code)
        print(resp.text)
        resp.raise_for_status()


    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"].strip()


def rag_callback(ch, method, properties, body):
    data = json.loads(body)
    task_id = data["task_id"]
    query = data["query"]

    print(f"\n[RAG] 收到任务 task_id={task_id}")
    print(f"  问题：{query}")

    try:
        # 调用 RAG 核心函数
        result = ask(query)

        print(f"  回答：{result[:100]}...")  # 只打印前100字符

        # 成功后：写结果 + 改状态
        conn = psycopg2.connect(PG_DSN);
        cur = conn.cursor()
        cur.execute(
            "UPDATE tasks SET status='completed', result=%s WHERE id=%s",
            (result, task_id)
        )
        conn.commit();
        cur.close();
        conn.close()

        # 手动 ack，确认消费成功
        ch.basic_ack(delivery_tag=method.delivery_tag)
        print(f"[RAG] task_id={task_id} 处理完成")

    except Exception as e:
        print(f"[RAG] task_id={task_id} 处理失败：{e}")

        # 第1件（业务层）：告诉客户端任务失败了 + 原因
        conn = psycopg2.connect(PG_DSN);
        cur = conn.cursor()
        cur.execute("UPDATE tasks SET status='failed', result=%s WHERE id=%s", (str(e), task_id))
        conn.commit();cur.close();conn.close()

        # 第2件（MQ层）：消息进死信，不重复重投

        # 不重新入队，消息会进入死信队列
        ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)

# def callback(ch, method, properties, body):
#     try:
#         data = json.loads(body.decode('utf-8'))
#         print("===== 收到翻译任务 =====")
#         print(f"task_id: {data['task_id']}")
#         print(f"原文：{data['source_text']}")
#         print(f"目标语言：{data['target_lang']}")
#
#         result = translate(data["source_text"], data["target_lang"])
#         print(f"译文：{result}")
#
#         ch.basic_ack(delivery_tag=method.delivery_tag)
#         print("已 ack\n")

def callback(channel, method, properties, body):
    try:
        data = json.loads(body)
        print("\n===== 收到翻译任务 =====")
        print("task_id:", data["task_id"])
        print("原文：", data["source_text"])
        print("目标语言：", data["target_lang"])
        result = translate(data["source_text"], data["target_lang"])
        if not result:
            raise RuntimeError("模型返回空内容")
        print("译文：", result)
        channel.basic_ack(delivery_tag=method.delivery_tag)
        print("已 ack")
    except Exception as e:
        # print("!! 处理失败，消息进 DLQ：", type(e).__name__, e)
        # channel.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
        print("!! 处理失败，消息进 DLQ：", repr(e))
        channel.basic_nack(delivery_tag=method.delivery_tag, requeue=False)


    # # 后面这里可以加上调用翻译、写入PostgreSQL的逻辑
    # print("模拟翻译完成\n")
    #
    # # 确认消息消费成功
    # ch.basic_ack(delivery_tag=method.delivery_tag)

    #翻译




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

    # 1. 死信交换机
    channel.exchange_declare(
        exchange="translate.task.dlx",
        exchange_type="direct",
        durable=True,
    )

    # 2. 死信队列（普通队列，不会自动创建）
    channel.queue_declare(queue="translate.task.dlq", durable=True)

    # 3. 绑定：死信路由键沿用原队列的路由键
    channel.queue_bind(
        queue="translate.task.dlq",
        exchange="translate.task.dlx",
        routing_key="translate.task",
    )

    #新增rag队列
    channel.queue_declare(
        queue='rag_queue',
        durable=True,
        arguments={
            'x-dead-letter-exchange': 'translate.task.dlx',
            'x-dead-letter-routing-key': 'rag.dead'
        }
    )

    # 4. 主队列，挂上 DLX
    channel.queue_declare(
        queue="translate.task",
        durable=True,
        arguments={"x-dead-letter-exchange": "translate.task.dlx"},
    )

    channel.basic_consume(
        queue="translate.task",
        on_message_callback=callback,
        auto_ack=False,
    )

    # 新增：RAG 队列消费者
    channel.basic_consume(queue='rag_queue', on_message_callback=rag_callback, auto_ack=False)

    print("Worker 启动，等待任务...")
    channel.start_consuming()


if __name__ == '__main__':
    main()
