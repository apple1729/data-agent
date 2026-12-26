# data-agent-py

data-agent 的 Python 后端：用 LangGraph 把 14 个节点编成一张图，通过 A2A 协议对外提供流式服务。

数据库、沙箱镜像、BIRD 业务库的准备步骤见[根目录 README](../README.md#快速安装与启动)，这里只说后端本身。

## 现在能干什么

- `GET /.well-known/agent-card.json` —— 返回 Agent 名片
- `POST /a2a/jsonrpc` —— 接收 JSON-RPC 请求，支持 `message/stream` 流式
- 收到问题后真实执行整张图：召回知识和表结构 → 判断能否分析 → 生成计划 → **停下来等人工审批** → 按批准的计划执行 SQL / Python → 生成 Markdown 报告

## 跑起来

前置：Python 3.11–3.13。

```bash
cd data-agent-py
python -m venv .venv

# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -e .
```

复制 `.env.example` 为 `.env`，填写 `DASHSCOPE_API_KEY`，然后：

```bash
# 首次启动前导入数据（重复执行会先清空已有数据）
python -m scripts.ingest_bird

python -m app.main
```

看到 `Uvicorn running on http://0.0.0.0:9933` 就是起来了。

## 验证

```bash
# 1) 体检：逐项检查配置、数据库、向量接口和检索
python -m scripts.dev doctor

# 2) 名片
curl http://localhost:9933/.well-known/agent-card.json

# 3) 流式请求（-N 关掉缓冲，否则看不到流），会停在 input-required 等待审批
curl -N -X POST http://localhost:9933/a2a/jsonrpc \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":"1","method":"message/stream",
       "params":{"message":{"messageId":"m1","role":"user","kind":"message",
       "metadata":{"databaseId":"california_schools"},
       "parts":[{"kind":"text","text":"有多少学校？"}]}}}'

# 4) 走完整的审批流程：默认直接批准，加 --reject 会先退回一次
python -m scripts.a2a_hitl_test
python -m scripts.a2a_hitl_test --reject "改一下"
```

单独调试某个节点用 `python -m scripts.dev node <节点名>`，全部命令见 `python -m scripts.dev --help`。

## 测试

```bash
pip install pytest
python -m pytest tests evals/tests -q
```

测试不调用大模型，也不连 PostgreSQL。`evals/tests/test_runner.py` 里有 2 个用例要用 BIRD 业务库，没下载时会失败。
评测框架的用法见 [evals/README.md](./evals/README.md)。

## 注意

- **前端不用改配置**：名片里的 URL 指向 Vite 代理（3500），
  代理会自动转发到 Python 后端的 9933 端口。
- 启动时报 ImportError，多半是依赖没装全，重新执行 `pip install -e .`
  （其中 `a2a-sdk` 需要带 `[fastapi]` 这个 extra）。
- 等待审批的任务只存在内存里，服务重启后会丢失，需要重新提问。
