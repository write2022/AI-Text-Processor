import pika
import json
from rag import ask
import psycopg2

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


def translate(text, target_lang="English"):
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

    if resp.status_code != 200:
        print("HTTP", resp.status_code)
        print(resp.text)
        resp.raise_for_status()


    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"].strip()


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
    #flush=True的含义：强制立刻清空缓冲区，把缓冲区里的内容马上打印到终端，不等攒数据、不等换行
    try:
        data = json.loads(body)
        print("\n===== 收到翻译任务 =====")
        task_id = data["task_id"]
        print("task_id:", task_id, flush=True)
        print("原文：", data["source_text"])
        print("目标语言：", data["target_lang"])
        result = translate(data["source_text"], data["target_lang"])
        if not result:
            raise RuntimeError("模型返回空内容")
        print("译文：", result)
        # 写入数据库，把pending改为done
        save_task_result(task_id, result=result)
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
        routing_key="translate.task",
    )

    # RAG 队列
    channel.queue_declare(
        queue='rag_queue',
        durable=True,
        arguments={
            'x-dead-letter-exchange': 'translate.task.dlx',
            'x-dead-letter-routing-key': 'rag.dead'
        }
    )

    # 4. 主队列，带 DLX
    channel.queue_declare(
        queue="translate.task",
        durable=True,
        arguments={"x-dead-letter-exchange": "translate.task.dlx"},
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
