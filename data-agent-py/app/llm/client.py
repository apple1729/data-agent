"""聊天模型客户端。

对应 Java 版 ChatClientConfig 里那个 deepseekClient。

【和 embeddings.py 的区别】
  embeddings.py 调的是"向量化"接口（文本 → 一串数字）。
  这个文件调的是"对话"接口（文本 → 文本）。两个是不同的模型、不同的活。
"""

import logging
from urllib.parse import urlsplit

from openai import OpenAI, Timeout

from app import settings

logger = logging.getLogger(__name__)

_client: OpenAI | None = None


class ReplyTruncated(RuntimeError):
    """回复写到 CHAT_MAX_TOKENS 上限被截断。text 是已经写出来的部分。"""

    def __init__(self, text: str):
        super().__init__(f"模型回复超过 {settings.CHAT_MAX_TOKENS} token 被截断，可调大 CHAT_MAX_TOKENS")
        self.text = text


def _get_client() -> OpenAI:
    global _client
    if _client is None:
        if not settings.CHAT_API_KEY:
            raise RuntimeError(
                "没有配置 CHAT_API_KEY。请在 data-agent-py/.env 里填上你的 key。"
            )
        _client = OpenAI(
            api_key=settings.CHAT_API_KEY,
            base_url=settings.CHAT_BASE_URL,
            timeout=Timeout(settings.CHAT_TIMEOUT, connect=5.0),
        )
    return _client


def _thinking_off() -> dict:
    """关闭"思考模式"的请求参数。

    思考模式必须关：又慢又贵，思维链还会混进返回内容，让 JSON 和 SQL 解析大面积失败。
    各家的写法不一样，而且**写错了不会报错，只会悄悄不生效**，所以 chat() 会检查用量。
    """
    host = urlsplit(settings.CHAT_BASE_URL).hostname
    if host == "api.deepseek.com":
        return {"thinking": {"type": "disabled"}}
    if host == "openrouter.ai":
        return {"reasoning": {"effort": "none"}}
    return {"enable_thinking": False}   # 百炼，以及其他没单独适配的服务


def chat(prompt: str, temperature: float = 0) -> str:
    """发一次对话请求，返回模型输出的纯文本（不会是空的）。

    【prompt 一律当 user 消息发】
      只发 system、没有 user 消息时，模型可能不是回答，而是顺着提示词往下续写。
      SQL 节点以前就是这么发的，加上思考模式没关掉，在 OpenRouter 上
      有三分之二的输出是坏的。

    【温度默认为 0】
      不写温度就用服务商的默认值（DeepSeek 是 1.0），同一个问题每次的计划和 SQL 都可能不同，
      改完代码再评测，分不清分数变化是改动带来的还是碰巧。

    空回复或被截断的回复会自动重试一次，仍然不行就抛错。
    重试时温度改成 1：温度为 0 时原样再问一遍，多半还是同一个坏回复。
    """
    for value in (temperature, 1):
        response = _get_client().chat.completions.create(
            model=settings.CHAT_MODEL,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=settings.CHAT_MAX_TOKENS,
            temperature=value,
            extra_body=_thinking_off(),
        )
        details = getattr(response.usage, "completion_tokens_details", None)
        if thinking := getattr(details, "reasoning_tokens", None):
            logger.warning("思考模式没有关掉，这次用了 %d 个思考 token，请检查 _thinking_off()", thinking)

        choice = response.choices[0] if response.choices else None
        text = getattr(choice and choice.message, "content", None) or ""
        if not text.strip():
            # 有的服务出错时也返回 200，只是没有内容，原因放在 error 里
            error = getattr(response, "error", None)
            reason = error.get("message", error) if isinstance(error, dict) else error
            problem = RuntimeError(f"模型没有返回内容：{reason or '空回复，请稍后重试'}")
        elif choice.finish_reason == "length":
            problem = ReplyTruncated(text)
        else:
            logger.debug("LLM 返回 %d 字符", len(text))
            return text
        logger.warning("%s", problem)
    raise problem
