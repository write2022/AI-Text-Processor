#只做「创建任务 + 发消息」，不做耗时 RAG 推理
import pika
import json
import psycopg2
import uuid
from database import create_pending_task


def publish_task(query: str, target_lang: str = "en") -> str:
    task_id = str(uuid.uuid4())

    create_pending_task(task_id, query, target_lang)

    # 1. 写入 PostgreSQL，状态为 pending
    #pending 翻译：等待中 / 待处理，这条任务已经创建好了、存入数据库，**但是还没有开始后台处理**
    # conn = psycopg2.connect(PG_DSN)
    # cur = conn.cursor()
    # cur.execute(
    #     "INSERT INTO tasks (query, status) VALUES (%s, 'pending') RETURNING id",
    #     (query,)
    # )
    # task_id = cur.fetchone()[0]
    # conn.commit()
    # cur.close()
    # conn.close()

  # 2. 推入 RabbitMQ
  #   connection = pika.BlockingConnection(pika.ConnectionParameters('localhost'))
  #   channel = connection.channel()
  #   channel.queue_declare(queue='rag_queue')
  #
  #   message = json.dumps({"task_id": task_id, "query": query})
  #   channel.basic_publish(exchange='', routing_key='rag_queue', body=message)
  #   print(f" [x] 发送任务: task_id={task_id}, query={query}")
  #
  #   connection.close()


    credentials = pika.PlainCredentials("guest", "guest")
    params = pika.ConnectionParameters(
        host="localhost",
        port=5672,
        credentials=credentials
    )

    connection = pika.BlockingConnection(params)
    channel = connection.channel()
    # 1. 声明队列（只写队列名 + durable=True）
    channel.queue_declare(queue="rag_queue",
    durable=True,
    arguments={
        "x-dead-letter-exchange": "translate.task.dlx",
        "x-dead-letter-routing-key": "rag.dead"
    }
)

    # 2. 组装消息
    message = json.dumps({
        "task_id": task_id,
        "source_text": query,
        "target_lang": target_lang,
    })

    # 3. 发布消息，这里才放 properties
    channel.basic_publish(
        exchange='',
        routing_key='rag_queue',
        body=message,
        properties=pika.BasicProperties(delivery_mode=2)
    )

    # message = json.dumps({"task_id": task_id, "query": query})
    # channel.basic_publish(exchange='', routing_key='rag_queue', body=message)
    # print(f" [x] 发送任务: task_id={task_id}, query={query}")

    # 用完关闭（推荐加上）
    connection.close()
    return task_id

if __name__ == "__main__":
    # 测试发送一个任务
    tid = publish_task("什么用来存任务记录？")
    print("已投递 task_id =", tid)