# # test_send.py
# import pika
# import json
# import uuid
#
# RABBITMQ_HOST = '127.0.0.1'
# RABBITMQ_PORT = 5672
# RABBITMQ_USER = 'guest'
# RABBITMQ_PASS = 'guest'
# VHOST = '/'
# TASK_QUEUE = 'translate.task'
#
# task_id = str(uuid.uuid4())
# payload = {
#     "task_id": task_id,
#     "source_text": "你好，这是一条测试文本",
#     "target_lang": "英文"
# }
#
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
# channel.queue_declare(queue=TASK_QUEUE, durable=True)
#
# channel.basic_publish(
#     exchange="",
#     routing_key=TASK_QUEUE,
#     body=json.dumps(payload),
#     properties=pika.BasicProperties(delivery_mode=2)
# )
# conn.close()
# print(f"消息发送成功，task_id={task_id}")
import requests

payload = {
    "text": """As I sat there, brooding on the old unknown world, I thought a lot about many trivial things around me, the cool night breeze brushing my cheeks, the faint sound of crickets from the grass, the dim street lamps stretching far along the quiet road, the scattered stars hanging loosely in the dark sky, and all those ordinary, unremarkable moments that people usually ignore in their busy daily lives. I kept recalling the story I had read a long time ago, a story about longing, obsession and unattainable dreams. And I thought of Gatsby's wonder when he first picked out the green light at the end of Daisy's dock. He had come a long way to this blue lawn, and his dream must have seemed so close that he could hardly fail to grasp it. He did not know that it was already behind him, somewhere back in that vast obscurity beyond the city, where the dark fields of the republic rolled on under the night. Gatsby believed in the green light, the orgastic future that year by year recedes before us. It eluded us then, but that’s no matter — tomorrow we will run faster, stretch out our arms farther… And one fine morning — So we beat on, boats against the current, borne back ceaselessly into the past.""",
    "target_lang": "zh"
}
resp = requests.post("http://127.0.0.1:5000/chat", json=payload, timeout=10)
print(resp.json())
