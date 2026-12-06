# 智能文本修复与翻译系统

## 项目简介
本项目是一个从零手写并持续演进的**企业级全栈 AI 应用**。基于 Docker 容器化部署分布式微服务架构，不仅支持常规的文本与图片（OCR）翻译，还深度集成了 **RAG (检索增强生成)** 技术。通过 RabbitMQ 异步任务分发、PostgreSQL 状态追踪、Redis 缓存优化，彻底实现了 Web 接口与耗时 AI 任务的解耦。同时，系统引入了多候选生成、LLM 自检打分以及死信队列（DLQ）手动重投，保障了全链路的高可用与翻译结果的极高质量。

## 技术栈
- **后端与框架**：Python 3.11, Flask
- **消息队列**：RabbitMQ (Pika, 死信队列 DLQ, 消息持久化)
- **数据库**：PostgreSQL (Psycopg 3, pgvector 向量检索, tsvector 全文检索), Redis (缓存降本)
- **AI 与多模态**：DeepSeek API (翻译/修复/裁判), RapidOCR (图片文字提取), BAAI/bge-m3 (Embedding)
- **前端交互**：HTML5, CSS3, JavaScript (Fetch API, FormData, 异步轮询, 死信管理面板)
- **部署与运维**：Docker Compose

## 核心功能与架构亮点

1. **分布式异步解耦与死信容错**：Flask 接口接收请求后立即返回 `202` 与 `task_id`，将任务投递至 RabbitMQ。后台独立 Consumer 进程消费。引入死信队列（DLQ）处理不可逆异常，落库 `dead_tasks` 表，前端提供**死信管理面板**，支持人工**一键重投**，实现系统自愈。
2. **RAG 增强翻译**：利用 PostgreSQL 的 `pgvector` 与 `tsvector` 实现双路混合召回（向量 + BM25），通过 **RRF（倒数排名融合）** 算法排序。在翻译前检索命中术语并注入 Prompt，强约束大模型的译法规范。
3. **多候选与 AI 自检**：针对长文本，系统会按句切片进行 RAG 检索，避免长文本向量稀释；一次性生成 3 组不同温度（Temperature）的候选译文，调用 LLM 作为裁判进行多维度打分择优，极大提升输出稳定性。
4. **多模态文本修复**：集成 RapidOCR 提取图片文字，针对识别出的乱码、断行，自动调用大模型进行修复清洗，再进入翻译流程。
5. **防雪崩与长文本防御**：Embedding 接口层实现智能截断（保留完整断句）；前端实现轮询超时保护与防连点机制，后端自检接口支持异常静默降级。
6. **原生 HTTP 封装**：未依赖官方 SDK，完全基于 `requests` 库手写 HTTP 请求，独立处理鉴权、JSON 序列化与异常重试。

## 本地部署指南
1. 启动中间件：`docker-compose up -d` (启动 RabbitMQ, PostgreSQL, Redis)
2. 初始化知识库：运行 `python ingest.py`
3. 启动 Web 服务：运行 `python app.py`
4. 启动消费者：运行 `python consumer.py`
5. 启动死信监控：运行 `python dlq_worker.py`
6. 浏览器访问：`http://127.0.0.1:5000`

## 效果展示
<img width="647" height="644" alt="屏幕截图 2026-12-06 003249" src="https://github.com/user-attachments/assets/f427c568-ce5b-4aa3-ba18-a66a2fc7e2e8" />

# 效果展示
<img width="540" height="704" alt="屏幕截图 2026-12-06 135203" src="https://github.com/user-attachments/assets/f6aeeb95-bd5c-488a-a123-5bb4cddbeeec" />

