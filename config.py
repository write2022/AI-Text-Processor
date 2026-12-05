import os
from dotenv import load_dotenv

# 加载本地 .env，线上环境变量会优先覆盖
load_dotenv()

LANG_MAP = {
    "zh": "中文",
    "en": "英文"
}

PG_DSN = os.getenv("PG_DSN", "host=localhost port=5432 dbname=ai_project user=postgres password=123456")

SILICON_API_KEY = os.getenv("SILICON_API_KEY")
SILICON_EMBED_URL = os.getenv("SILICON_EMBED_URL", "https://api.siliconflow.cn/v1/embeddings")
SILICON_CHAT_BASE = os.getenv("SILICON_CHAT_BASE", "https://api.siliconflow.cn/v1")
EMBED_MODEL = os.getenv("EMBED_MODEL", "BAAI/bge-m3")
CHAT_MODEL = os.getenv("CHAT_MODEL", "Qwen/Qwen2.5-7B-Instruct")

DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY")
DEEPSEEK_CHAT_URL = os.getenv("DEEPSEEK_CHAT_URL", "https://api.deepseek.com/chat/completions")
DEEPSEEK_TRANSLATE_URL = os.getenv("DEEPSEEK_TRANSLATE_URL", "https://api.deepseek.com/chat/completions")

# 校验必填项
if not SILICON_API_KEY or not DEEPSEEK_API_KEY:
    raise RuntimeError("缺少环境变量 API Key，请检查 .env 文件！")