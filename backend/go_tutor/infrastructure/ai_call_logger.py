# coding: utf-8
import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


BACKEND_DIR = Path(__file__).resolve().parents[2]
DEFAULT_LOG_DIR = BACKEND_DIR / "log"


def now_iso():
    """功能：生成当前 UTC 时间的 ISO 8601 字符串。

    入参：无。
    出参：当前时间字符串，用于日志创建时间。
    """
    return datetime.now(timezone.utc).isoformat()


def line_time_text():
    """功能：生成日志行前缀时间。

    入参：无。
    出参：本机时间字符串，格式为 YYYY-MM-DD HH:MM:SS。
    """
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def serialize_messages(messages):
    """功能：把 LangChain 消息转换为可写入 JSON 的结构。

    入参：
    - messages：LangChain 支持的消息列表；当前主要是 (role, content) 元组。
    出参：列表，每项包含 role 和 content。
    """
    serialized = []
    for message in messages or []:
        if isinstance(message, tuple) and len(message) >= 2:
            serialized.append({"role": str(message[0]), "content": str(message[1])})
            continue

        role = getattr(message, "type", None) or getattr(message, "role", None) or message.__class__.__name__
        content = getattr(message, "content", message)
        serialized.append({"role": str(role), "content": str(content)})
    return serialized


def json_safe(value):
    """功能：把任意对象转换为 JSON 可序列化对象。

    入参：
    - value：任意 Python 对象，可能包含 LangChain/OpenAI 返回的复杂结构。
    出参：可被 json.dumps 序列化的对象。

    主要流程：
    1. 标量和列表/字典递归保留。
    2. 不可序列化对象转为字符串，避免日志写入失败影响对弈。
    """
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [json_safe(item) for item in value]
    return str(value)


def append_ai_call_log(record, log_dir=DEFAULT_LOG_DIR):
    """功能：追加写入一条 AI 调用审计日志。

    入参：
    - record：日志字段字典，包含模型、提示词、返回值、token、耗时等。
    - log_dir：日志目录，默认 backend/log。
    出参：日志文件路径字符串。

    主要流程：
    1. 自动创建 backend/log 目录。
    2. 按日志行本机日期写入 ai_calls-YYYYMMDD.jsonl。
    3. 每行格式为“YYYY-MM-DD HH:MM:SS|JSON”，方便人眼查看和机器解析。
    """
    log_dir.mkdir(parents=True, exist_ok=True)
    created_at = record.get("created_at") or now_iso()
    line_time = line_time_text()
    date_part = line_time[:10].replace("-", "")
    log_file = log_dir / f"ai_calls-{date_part}.jsonl"
    payload = {
        "event_id": record.get("event_id") or uuid4().hex,
        "created_at": created_at,
        **record,
    }
    with log_file.open("a", encoding="utf-8") as file:
        file.write(f"{line_time}|{json.dumps(json_safe(payload), ensure_ascii=False)}\n")
    return str(log_file)
