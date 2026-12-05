# 异步RAG翻译服务
基于 RabbitMQ + PostgreSQL + DeepSeek + RapidOCR 实现的异步翻译后端项目，支持文本翻译、图片OCR翻译、RAG术语增强、死信队列与失败任务重投，附带简易前端页面。

## 项目简介
本项目是一个从零手写并持续演进的**企业级全栈 AI 翻译系统**。基于 Docker Compose 编排微服务底座，实现了前端异步轮询、图片 OCR 提取修复、以及结合 RAG 术语知识库的强约束翻译。引入 RabbitMQ 死信队列（DLQ）保障全链路容错，通过多候选生成与 LLM 裁判打分机制，解决了大模型翻译的随机性痛点。

## 技术栈
- **后端与框架**：Python 3.11, Flask
- **消息队列**：RabbitMQ (Pika, 死信队列 DLQ, 消息持久化, 手动 ACK)
- **数据库与缓存**：PostgreSQL (pgvector 向量检索, tsvector 全文检索), Redis (缓存降本)
- **AI 与多模态**：DeepSeek API (翻译/修复/裁判), RapidOCR (图片文字提取), BAAI/bge-m3 (Embedding)
- **前端交互**：HTML5, CSS3, JavaScript (Fetch API, FormData, 异步状态轮询)
- **部署与运维**：Docker Compose

## 核心功能与架构亮点

1. **分布式异步解耦与容错**：Flask 接口接收请求后立即返回 `202 (Accepted)` 与 `task_id`，将任务投递至 RabbitMQ。后台独立 Consumer 进程消费并调用 AI。引入死信队列（DLQ）处理不可逆异常（如文本超长、API 报错），落库 `dead_tasks` 表，并提供 API 实现**一键重投**。
2. **RAG 增强翻译**：利用 PostgreSQL 的 `pgvector` 与 `tsvector` 实现双路混合召回（Vector + BM25），通过 **RRF（倒数排名融合）**算法对结果进行排序。在翻译前检索命中术语并注入 Prompt，强约束大模型的译法规范。
3. **多候选与 AI 自检**：针对同一段文本一次性生成 3 组不同温度（Temperature）的候选译文，再调用 LLM 作为裁判，从准确性、通顺度等维度打分，择优落库，极大提升输出稳定性。
4. **多模态文本修复**：集成 RapidOCR 提取图片文字，针对识别出的乱码、断行，自动调用大模型进行修复清洗，再进入翻译流程。
5. **防雪崩与长文本防御**：在 Embedding 接口层实现了文本超长的智能截断（保留完整断句）；前端实现轮询超时保护，防止后端死信导致前端永久卡死。

## 本地部署指南
1. 启动中间件：`docker-compose up -d` (启动 RabbitMQ, PostgreSQL, Redis)
2. 初始化知识库：运行 `python ingest.py`
3. 启动 Web 服务：运行 `python app.py`
4. 启动消费者：运行 `python consumer.py`
5. 浏览器访问：`http://127.0.0.1:5000`

## 效果展示
<img width="647" height="644" alt="屏幕截图 2026-12-06 003249" src="https://github.com/user-attachments/assets/ae504d6a-39de-4a51-9d2d-ee1db2459e8e" />


## 架构说明
- **Web 层**：`app.py` 负责路由与状态机流转。
- **消息层**：`consumer.py` 执行核心业务，`dlq_worker.py` 负责死信兜底。
- **RAG 层**：`rag.py` 封装混合检索与 RRF 算法。
