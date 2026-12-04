import redis

# 和你项目里配置保持一致
rd = redis.Redis(
    host="127.0.0.1",
    port=6379,
    db=0,
    decode_responses=True
)

if __name__ == "__main__":
    try:
        res = rd.ping()
        print("✅ Redis ping 成功：", res)
        # 测试读写
        rd.set("test_key", "hello_redis")
        val = rd.get("test_key")
        print("✅ 写入读取测试，value =", val)
        rd.delete("test_key")
        print("✅ 删除key成功")
    except Exception as e:
        print("❌ Redis 连接失败：", e)
