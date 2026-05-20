# coding: utf-8
import json
import os
import queue
import random
import re
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from datetime import datetime, timezone
from pathlib import Path

from go_tutor.config import BOARD_SIZE, LETTERS
from go_tutor.domain.rules import chinese_count_lead, color_name, coordinate
from go_tutor.infrastructure.ai_call_logger import append_ai_call_log, serialize_messages


BACKEND_DIR = Path(__file__).resolve().parents[2]
AI_MODEL_CONFIG_FILE = BACKEND_DIR / "ai_model_config.json"


def env_file_value(name):
    """功能：从 backend/.env 读取单个环境变量值。

    入参：
    - name：变量名，例如 INTERN_AI_API_KEY。
    出参：变量值；不存在时返回 None。
    """
    env_file = BACKEND_DIR / ".env"
    if not env_file.exists():
        return None
    try:
        for line in env_file.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            key, value = stripped.split("=", 1)
            if key.strip() == name:
                return value.strip().strip("'\"")
    except OSError:
        return None
    return None


def env_positive_number(name, default):
    """功能：从环境变量或 backend/.env 读取正数配置。

    入参：
    - name：变量名。
    - default：变量缺失或非法时使用的默认值。
    出参：正数配置值；整数值会以 int 返回，便于日志文案展示。
    """
    value = os.environ.get(name) or env_file_value(name)
    if value is None:
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number <= 0:
        return default
    return int(number) if number.is_integer() else number


INTERN_AI_API_KEY = (
    os.environ.get("INTERN_AI_API_KEY")
    or os.environ.get("GO_TUTOR_INTERN_API_KEY")
    or env_file_value("INTERN_AI_API_KEY")
    or env_file_value("GO_TUTOR_INTERN_API_KEY")
)
INTERN_AI_BASE_URL = (
    os.environ.get("INTERN_AI_BASE_URL")
    or env_file_value("INTERN_AI_BASE_URL")
    or "https://chat.intern-ai.org.cn/api/v1/"
)
INTERN_AI_MODEL = os.environ.get("INTERN_AI_MODEL") or env_file_value("INTERN_AI_MODEL") or "intern-latest"
DEEPSEEK_AI_API_KEY = os.environ.get("DEEPSEEK_AI_API_KEY") or env_file_value("DEEPSEEK_AI_API_KEY")
DEEPSEEK_AI_BASE_URL = (
    os.environ.get("DEEPSEEK_AI_BASE_URL")
    or env_file_value("DEEPSEEK_AI_BASE_URL")
    or "https://api.deepseek.com/v1"
)
DEEPSEEK_AI_MODEL = os.environ.get("DEEPSEEK_AI_MODEL") or env_file_value("DEEPSEEK_AI_MODEL") or "deepseek-v4-flash"
LLM_TIMEOUT_SECONDS = env_positive_number("GO_TUTOR_LLM_TIMEOUT_SECONDS", 120)
LLM_POSITION_TIMEOUT_SECONDS = env_positive_number("GO_TUTOR_POSITION_TIMEOUT_SECONDS", 150)
KATAGO_PATH = os.environ.get("KATAGO_PATH") or env_file_value("KATAGO_PATH") or "/opt/homebrew/bin/katago"
KATAGO_MODEL = (
    os.environ.get("KATAGO_MODEL")
    or env_file_value("KATAGO_MODEL")
    or "/opt/homebrew/opt/katago/share/katago/g170-b40c256x2-s5095420928-d1229425124.bin.gz"
)
KATAGO_CONFIG = (
    os.environ.get("KATAGO_CONFIG")
    or env_file_value("KATAGO_CONFIG")
    or "/opt/homebrew/opt/katago/share/katago/configs/gtp_example.cfg"
)
KATAGO_ANALYSIS_CONFIG = (
    os.environ.get("KATAGO_ANALYSIS_CONFIG")
    or env_file_value("KATAGO_ANALYSIS_CONFIG")
    or "/opt/homebrew/opt/katago/share/katago/configs/analysis_example.cfg"
)
KATAGO_MAX_VISITS = os.environ.get("KATAGO_MAX_VISITS") or env_file_value("KATAGO_MAX_VISITS") or "80"
KATAGO_WHOLE_GAME_MAX_VISITS = (
    os.environ.get("KATAGO_WHOLE_GAME_MAX_VISITS")
    or env_file_value("KATAGO_WHOLE_GAME_MAX_VISITS")
    or "30"
)
KATAGO_TIMEOUT_SECONDS = (
    os.environ.get("KATAGO_TIMEOUT_SECONDS") or env_file_value("KATAGO_TIMEOUT_SECONDS") or "45"
)
KATAGO_LOG_DIR = os.environ.get("KATAGO_LOG_DIR") or env_file_value("KATAGO_LOG_DIR") or str(BACKEND_DIR / "gtp_logs")
KATAGO_ANALYSIS_LOG_DIR = (
    os.environ.get("KATAGO_ANALYSIS_LOG_DIR")
    or env_file_value("KATAGO_ANALYSIS_LOG_DIR")
    or str(BACKEND_DIR / "analysis_logs")
)
KATAGO_RUNTIME_CONFIG_DIR = (
    os.environ.get("KATAGO_RUNTIME_CONFIG_DIR")
    or env_file_value("KATAGO_RUNTIME_CONFIG_DIR")
    or str(BACKEND_DIR / "gtp_logs" / "_runtime_config")
)
KATAGO_ANALYSIS_RUNTIME_CONFIG_DIR = (
    os.environ.get("KATAGO_ANALYSIS_RUNTIME_CONFIG_DIR")
    or env_file_value("KATAGO_ANALYSIS_RUNTIME_CONFIG_DIR")
    or str(BACKEND_DIR / "analysis_logs" / "_runtime_config")
)


def now_iso():
    """功能：生成当前 UTC 时间的 ISO 8601 字符串。

    入参：无。
    出参：当前时间字符串，用于 AI 决策记录。
    """
    return datetime.now(timezone.utc).isoformat()


def load_ai_model_config(config_file=AI_MODEL_CONFIG_FILE):
    """功能：读取后端 AI 模型选择配置。

    入参：
    - config_file：配置文件路径，默认 backend/ai_model_config.json。
    出参：配置字典；文件不存在或解析失败时返回空字典。
    """
    try:
        if not config_file.exists():
            return {}
        return json.loads(config_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def resolve_ai_provider(config=None):
    """功能：把模型选择配置解析为 AI provider 名称。

    入参：
    - config：可选配置字典；为空时读取 backend/ai_model_config.json。
    出参：provider 字符串，intern/deepseek/mock 之一；未知配置默认返回 intern。

    主要流程：
    1. 优先读取配置文件中的 active_model 或 selected_model。
    2. 兼容数字 1/2/3 和字符串 intern/deepseek/katago/mock。
    3. 配置文件缺失时才回退到旧环境变量 GO_TUTOR_AI_PROVIDER。
    """
    model_config = config if config is not None else load_ai_model_config()
    selected = model_config.get("active_model", model_config.get("selected_model")) if model_config else None
    if selected is None:
        selected = os.environ.get("GO_TUTOR_AI_PROVIDER") or env_file_value("GO_TUTOR_AI_PROVIDER") or "intern"
    selected_text = str(selected).strip().lower()
    if selected_text in {"1", "intern", "intern-ai", "书生", "书生·思客"}:
        return "intern"
    if selected_text in {"2", "deepseek", "deepseek-v3.2"}:
        return "deepseek"
    if selected_text in {"3", "katago", "kata-go", "katago-gtp"}:
        return "katago"
    if selected_text in {"mock", "random"}:
        return "mock"
    return "intern"


def resolve_move_review_provider(config=None):
    """功能：解析单手复盘使用的 LLM provider。

    入参：
    - config：可选配置字典；为空时读取 backend/ai_model_config.json。
    出参：provider 字符串，默认 deepseek，可选 intern/mock。

    主要流程：
    1. 优先读取 move_review_model 或 move_review_provider。
    2. 兼容数字 1/2 和字符串 intern/deepseek/mock。
    3. 不读取 active_model，避免对弈使用 KataGo 时影响 LLM 讲解。
    """
    model_config = config if config is not None else load_ai_model_config()
    selected = None
    if model_config:
        selected = model_config.get("move_review_model", model_config.get("move_review_provider"))
    if selected is None:
        selected = os.environ.get("GO_TUTOR_MOVE_REVIEW_PROVIDER") or env_file_value("GO_TUTOR_MOVE_REVIEW_PROVIDER")
    selected_text = str(selected or "deepseek").strip().lower()
    if selected_text in {"1", "intern", "intern-ai", "书生", "书生·思客"}:
        return "intern"
    if selected_text in {"2", "deepseek", "deepseek-v3.2"}:
        return "deepseek"
    if selected_text in {"mock", "random"}:
        return "mock"
    return "deepseek"


def parse_ai_decision_text(text):
    """功能：从大模型文本中解析落子坐标和中文理由。

    入参：
    - text：大模型原始输出，可能是 JSON，也可能是“{move: \"D16\"} 理由：...”。
    出参：字典，包含 move 和 reason；解析不到 move 时返回空字典。

    主要流程：
    1. 优先解析标准 JSON。
    2. JSON 失败后用正则兼容非标准对象文本。
    3. reason 优先取 JSON 字段，其次取“理由：”之后的中文说明。
    """
    raw_text = str(text or "").strip()
    if not raw_text:
        return {}

    json_match = re.search(r"\{.*?\}", raw_text, flags=re.S)
    if json_match:
        json_text = json_match.group(0)
        try:
            parsed = json.loads(json_text)
            move = parsed.get("move")
            reason = parsed.get("reason") or parsed.get("理由")
            if move:
                return {"move": str(move), "reason": str(reason or "").strip()}
        except json.JSONDecodeError:
            pass

    move_match = re.search(
        r"move\s*[:：]\s*[\"']?([A-HJ-Ta-hj-t](?:1[0-9]|[1-9])|PASS|pass|停一手)",
        raw_text,
    )
    if not move_match:
        move_match = re.search(r"([A-HJ-Ta-hj-t](?:1[0-9]|[1-9])|PASS|pass|停一手)", raw_text)
    if not move_match:
        return {}

    reason = ""
    reason_match = re.search(r"(?:reason|理由)\s*[:：]\s*(.+)$", raw_text, flags=re.S | re.I)
    if reason_match:
        reason = reason_match.group(1).strip()
    return {"move": move_match.group(1), "reason": reason}


def parse_ai_position_text(text):
    """功能：从大模型形势判断文本中解析 JSON 内容。

    入参：
    - text：模型原始输出，优先要求为 JSON，也兼容 JSON 外包裹说明文字。
    出参：解析后的字典；解析失败时返回空字典。
    """
    raw_text = str(text or "").strip()
    if not raw_text:
        return {}

    try:
        parsed = json.loads(raw_text)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        pass

    json_match = re.search(r"\{.*\}", raw_text, flags=re.S)
    if not json_match:
        return {}

    try:
        parsed = json.loads(json_match.group(0))
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


def parse_ai_move_review_text(text):
    """功能：从大模型单手复盘文本中解析 JSON 内容。

    入参：
    - text：模型原始输出，优先要求为 JSON，也兼容 JSON 外包裹说明文字。
    出参：解析后的字典；解析失败时返回包含 commentary 的兜底字典。
    """
    raw_text = str(text or "").strip()
    if not raw_text:
        return {}

    try:
        parsed = json.loads(raw_text)
        return parsed if isinstance(parsed, dict) else {"commentary": raw_text}
    except json.JSONDecodeError:
        pass

    json_match = re.search(r"\{.*\}", raw_text, flags=re.S)
    if json_match:
        try:
            parsed = json.loads(json_match.group(0))
            return parsed if isinstance(parsed, dict) else {"commentary": raw_text}
        except json.JSONDecodeError:
            pass
    return {"commentary": raw_text}


def point_from_coord_text(coord_text):
    """功能：把人类棋盘坐标转换为内部 0 基坐标。

    入参：
    - coord_text：坐标文本，例如 D16。
    出参：二元组 (x, y)；无效坐标返回 None。
    """
    text = str(coord_text or "").strip().upper()
    if not text:
        return None
    match = re.fullmatch(r"([A-HJ-T])([1-9]|1[0-9])", text)
    if not match:
        return None
    letter, row_text = match.groups()
    if letter not in LETTERS:
        return None
    x = LETTERS.index(letter)
    row = int(row_text)
    y = BOARD_SIZE - row
    if x < 0 or x >= BOARD_SIZE or y < 0 or y >= BOARD_SIZE:
        return None
    return x, y


class RandomGoAiEngine:
    """功能：随机合法点 AI 引擎，用作 mock 和真实模型失败时的兜底。"""

    provider = "random-legal-go-engine"

    def choose_move(self, game, board, legal_candidates):
        """功能：随机选择一个合法点作为 AI 落子。

        入参：
        - game：当前棋局响应字典。
        - board：当前棋盘二维数组，当前 mock 不直接读取。
        - legal_candidates：合法候选点列表，每项包含 x、y、coord、color。
        出参：AI 决策字典，包含 move、reason、status、provider。
        """
        if not legal_candidates:
            return {
                "move": "PASS",
                "reason": "当前 mock AI 没有找到合法落点，选择停一手。",
                "status": "mock",
                "provider": self.provider,
                "created_at": now_iso(),
            }

        candidate = random.choice(legal_candidates)
        return {
            "move": candidate["coord"],
            "reason": f"当前 mock AI 随机选择 {candidate['coord']}，后续会替换为真实围棋模型判断。",
            "status": "mock",
            "provider": self.provider,
            "created_at": now_iso(),
        }

    def suggest_move(self, game, board, legal_candidates):
        """功能：随机给出 AI 辅导建议点。

        入参：
        - game：当前棋局响应字典。
        - board：当前棋盘二维数组。
        - legal_candidates：合法候选点列表。
        出参：AI 决策字典，包含 move、reason、status、provider。
        """
        decision = self.choose_move(game, board, legal_candidates)
        decision["reason"] = decision["reason"].replace("选择", "建议考虑", 1)
        return decision

    def judge_position(self, game, board, formal_score, heuristic_estimate):
        """功能：用后端启发式结果模拟 AI 形势判断。

        入参：
        - game：当前棋局响应字典。
        - board：当前棋盘二维数组，mock 阶段不直接修改。
        - formal_score：规则计分参考结果。
        - heuristic_estimate：领域层影响力估算结果。
        出参：形势判断字典，结构与真实 AI 引擎保持一致。
        """
        lead = heuristic_estimate["lead"]
        lead_text = "双方形势接近" if not lead.get("color") else (
            f"{color_name(lead['color'])}领先约 {lead['stones']} 子"
        )
        return {
            "status": "mock",
            "provider": self.provider,
            "model": "mock",
            "prompt": "mock 形势判断使用后端影响力估算，不调用外部模型。",
            "commentary": f"当前 mock AI 判断：{lead_text}。真实模型不可用时会使用该结果兜底。",
            "ownership_points": heuristic_estimate["ownership_points"],
            "estimated_territory": heuristic_estimate["estimated_territory"],
            "estimated_count": heuristic_estimate["estimated_count"],
            "lead": lead,
            "formal_score": formal_score["details"]["score"],
            "formal_count": formal_score["details"].get("count", formal_score["details"].get("chinese_count")),
            "created_at": now_iso(),
        }

    def review_move(self, game, before_board, after_board, target_move, context_moves, katago_reference=None):
        """功能：生成一条 mock 单手复盘讲解。

        入参：
        - game：当前棋局响应字典。
        - before_board：目标手落子前棋盘。
        - after_board：目标手落子后棋盘。
        - target_move：目标落子记录。
        - context_moves：目标手之前到目标手的上下文手顺。
        - katago_reference：可选 KataGo 分析参考。
        出参：单手复盘字典，结构与真实 LLM 适配器保持一致。
        """
        move_text = target_move.get("coord") or ("停一手" if target_move.get("is_pass") else "认输")
        commentary = (
            f"AI讲解暂未接入真实模型。当前仅做单手复盘占位："
            f"{color_name(target_move.get('color'))}第 {target_move.get('number')} 手下在 {move_text}。"
        )
        return {
            "status": "mock",
            "provider": self.provider,
            "model": "mock",
            "commentary": commentary,
            "summary": commentary,
            "quality": "unknown",
            "teaching_points": ["真实单手复盘会结合落子前后棋盘、最近手顺和 KataGo 参考。"],
            "next_focus": "后续接入 LangChain 模型后返回更具体的讲解。",
            "created_at": now_iso(),
        }

    def analyze_game(self, game, turns=None, top_n=5, max_visits=None, include_ownership=False):
        """功能：在未配置 KataGo 时返回可识别的复盘分析兜底结果。

        入参：
        - game：当前棋局响应字典。
        - turns：要分析的手数列表；0 表示初始局面，N 表示第 N 手后。
        - top_n：每个局面最多返回的推荐点数量。
        - max_visits：分析访问数；mock 不使用。
        - include_ownership：是否请求归属图；mock 不支持该数据，仅保留参数兼容。
        出参：KataGo 分析兼容结构，status 为 mock。
        """
        requested_turns = turns if turns is not None else list(range(1, len(game.get("moves") or []) + 1))
        return {
            "status": "mock",
            "provider": self.provider,
            "model": "mock",
            "game_id": game.get("id"),
            "top_n": top_n,
            "max_visits": max_visits,
            "analyses": [
                {
                    "turn": turn,
                    "move_number": turn,
                    "status": "mock",
                    "commentary": "当前未接入 KataGo，无法提供真实胜率、目差和推荐点。",
                    "root": {},
                    "recommendations": [],
                }
                for turn in requested_turns
            ],
            "created_at": now_iso(),
        }


class KataGoGtpEngine:
    """功能：通过本地 KataGo GTP 进程生成围棋落子。"""

    provider = "katago-gtp"

    def __init__(
        self,
        katago_path=KATAGO_PATH,
        model_path=KATAGO_MODEL,
        config_path=KATAGO_CONFIG,
        max_visits=KATAGO_MAX_VISITS,
        timeout_seconds=KATAGO_TIMEOUT_SECONDS,
        log_dir=KATAGO_LOG_DIR,
        runtime_config_dir=KATAGO_RUNTIME_CONFIG_DIR,
        fallback_engine=None,
        command_runner=None,
    ):
        """功能：初始化 KataGo GTP 引擎。

        入参：
        - katago_path：katago 可执行文件路径。
        - model_path：KataGo 权重文件路径，通常为 .bin.gz。
        - config_path：KataGo GTP 配置文件路径。
        - max_visits：每手搜索访问数；值越大棋力越强但响应越慢。
        - timeout_seconds：单次 GTP 调用超时时间，秒。
        - log_dir：KataGo GTP 交互日志目录；后端会按天汇总到一个文件。
        - runtime_config_dir：运行时配置目录，用于生成指向当日日志的临时 cfg。
        - fallback_engine：KataGo 不可用时的兜底引擎。
        - command_runner：测试替身；为空时使用 subprocess.run。
        出参：无；初始化实例。
        """
        self.katago_path = str(katago_path or "").strip()
        self.model_path = str(model_path or "").strip()
        self.config_path = str(config_path or "").strip()
        self.max_visits = self._positive_int(max_visits, default=80)
        self.timeout_seconds = self._positive_float(timeout_seconds, default=45.0)
        self.log_dir = self._backend_relative_path(log_dir)
        self.runtime_config_dir = self._backend_relative_path(runtime_config_dir)
        self.fallback_engine = fallback_engine or RandomGoAiEngine()
        self.command_runner = command_runner or self._run_subprocess
        self.model = Path(self.model_path).name if self.model_path else "katago-model"

    def choose_move(self, game, board, legal_candidates):
        """功能：调用 KataGo 选择 AI 落子。

        入参：
        - game：当前棋局响应字典。
        - board：当前棋盘二维数组；GTP 会通过手顺重放恢复局面。
        - legal_candidates：后端规则过滤后的合法候选点列表。
        出参：AI 决策字典，包含 move、reason、status、provider、raw_text。

        主要流程：
        1. 校验 katago、模型和配置文件是否存在。
        2. 生成 GTP 命令：设置棋盘、规则、贴目、搜索量并回放手顺。
        3. 发送 genmove 获取 KataGo 落点。
        4. 如果 KataGo 异常或返回不可用坐标，回退到随机合法点，保证对局不断。
        """
        return self._invoke_or_fallback(game, legal_candidates, intent="play")

    def suggest_move(self, game, board, legal_candidates):
        """功能：调用 KataGo 生成 AI 支招建议。

        入参：
        - game：当前棋局响应字典。
        - board：当前棋盘二维数组；当前实现通过手顺重放。
        - legal_candidates：合法候选点列表。
        出参：AI 决策字典，包含 move、reason、status、provider、raw_text。
        """
        decision = self._invoke_or_fallback(game, legal_candidates, intent="hint")
        if decision.get("status") == "ok" and decision.get("move"):
            decision["reason"] = decision["reason"].replace("选择", "建议考虑", 1)
        return decision

    def judge_position(self, game, board, formal_score, heuristic_estimate):
        """功能：形势判断暂时回退到本地估算。

        入参：
        - game：当前棋局响应字典。
        - board：当前棋盘二维数组。
        - formal_score：规则计分参考结果。
        - heuristic_estimate：后端启发式估算。
        出参：形势判断字典；当前前端已隐藏 AI 形势判断，因此这里保持本地兜底。
        """
        return self.fallback_engine.judge_position(game, board, formal_score, heuristic_estimate)

    def analyze_game(self, game, turns=None, top_n=5, max_visits=None, include_ownership=False):
        """功能：调用 KataGo analysis GTP 扩展分析棋局中的一个或多个局面。

        入参：
        - game：当前棋局响应字典。
        - turns：要分析的手数列表；0 表示初始局面，N 表示第 N 手后；为空时分析每一手后局面。
        - top_n：每个局面返回的推荐点数量。
        - max_visits：本次分析访问数；为空时使用实例 max_visits。
        - include_ownership：是否请求归属图；旧 GTP 分析路径暂不支持，参数仅用于接口兼容。
        出参：复盘分析字典，包含每手 rootInfo、胜率、目差和推荐点。

        主要流程：
        1. 校验 KataGo 可执行文件、模型和配置是否存在。
        2. 将每个 turn 转换为“回放到该手后再 kata-genmove_analyze”的 GTP 命令。
        3. 解析 KataGo 输出中的 info/rootInfo，提取 Top 推荐点、winrate、scoreLead 和 pv。
        4. 单个局面失败时保留错误，不影响其他局面的分析结果。
        """
        started_at = time.perf_counter()
        moves = game.get("moves") or []
        requested_turns = turns if turns is not None else list(range(1, len(moves) + 1))
        normalized_turns = self._normalize_analysis_turns(requested_turns, len(moves))
        analysis_visits = self._positive_int(max_visits, default=self.max_visits)
        requested_top_n = min(max(self._positive_int(top_n, default=5), 1), 20)
        readiness_error = self._readiness_error()
        if readiness_error:
            result = self.fallback_engine.analyze_game(game, normalized_turns, requested_top_n, analysis_visits)
            result.update(
                {
                    "status": "fallback",
                    "provider": self.provider,
                    "fallback_provider": self.fallback_engine.provider,
                    "fallback_reason": readiness_error,
                }
            )
            return result

        analyses = []
        sent_commands = []
        raw_outputs = {}
        for turn in normalized_turns:
            turn_started_at = time.perf_counter()
            try:
                analysis = self._analyze_turn(game, turn, requested_top_n, analysis_visits)
                analysis["duration_ms"] = self._duration_ms(turn_started_at)
            except Exception as exc:
                analysis = {
                    "turn": turn,
                    "move_number": turn,
                    "status": "error",
                    "error": str(exc),
                    "root": {},
                    "recommendations": [],
                    "duration_ms": self._duration_ms(turn_started_at),
                }
            sent_commands.extend(analysis.pop("_commands", []))
            raw_output = analysis.pop("_raw_output", None)
            if raw_output is not None:
                raw_outputs[str(turn)] = raw_output
            analyses.append(analysis)

        result = {
            "status": "ok" if all(item.get("status") == "ok" for item in analyses) else "partial",
            "provider": self.provider,
            "model": self.model,
            "game_id": game.get("id"),
            "board_size": BOARD_SIZE,
            "rule_set": game.get("rule_set") or "chinese",
            "komi": game.get("komi"),
            "top_n": requested_top_n,
            "max_visits": analysis_visits,
            "turns": normalized_turns,
            "analyses": analyses,
            "created_at": now_iso(),
        }
        self._log_katago_call(
            game,
            "analysis",
            sent_commands,
            result["status"],
            self._duration_ms(started_at),
            raw_output=raw_outputs,
            parsed={
                "turns": normalized_turns,
                "analysis_count": len(analyses),
                "top_n": requested_top_n,
                "max_visits": analysis_visits,
            },
            legal_candidate_count=0,
        )
        return result

    def _invoke_or_fallback(self, game, legal_candidates, intent):
        """功能：执行 KataGo 调用并在失败时兜底。

        入参：
        - game：当前棋局响应字典。
        - legal_candidates：合法候选点列表。
        - intent：play 表示实际落子，hint 表示支招。
        出参：AI 决策字典。
        """
        started_at = time.perf_counter()
        commands = self._build_gtp_commands(game)
        readiness_error = self._readiness_error()
        if readiness_error:
            self._log_katago_call(
                game,
                intent,
                commands,
                "skipped",
                self._duration_ms(started_at),
                error=readiness_error,
                legal_candidate_count=len(legal_candidates),
            )
            return self._fallback(game, legal_candidates, readiness_error)

        genmove_command = f"genmove {self._gtp_color(game.get('next_color'))}"
        full_commands = [*commands, genmove_command, "quit"]
        try:
            raw_output = self.command_runner(full_commands, self.timeout_seconds)
            responses = self._parse_gtp_responses(raw_output)
            self._raise_if_gtp_error(responses)
            move_text = self._genmove_response(responses, len(commands))
            parsed = self._parse_genmove(move_text)
            if not parsed.get("move"):
                self._log_katago_call(
                    game,
                    intent,
                    full_commands,
                    "fallback",
                    self._duration_ms(started_at),
                    raw_output=raw_output,
                    parsed=parsed,
                    error="KataGo 未返回有效落点。",
                    legal_candidate_count=len(legal_candidates),
                )
                return self._fallback(game, legal_candidates, "KataGo 未返回有效落点。", raw_output)

            reason = self._reason(parsed["move"])
            self._log_katago_call(
                game,
                intent,
                full_commands,
                "ok",
                self._duration_ms(started_at),
                raw_output=raw_output,
                parsed={"move": parsed["move"], "reason": reason},
                legal_candidate_count=len(legal_candidates),
            )
            return {
                "move": parsed["move"],
                "reason": reason,
                "status": "ok",
                "provider": self.provider,
                "model": self.model,
                "raw_text": str(raw_output),
                "created_at": now_iso(),
            }
        except Exception as exc:
            self._log_katago_call(
                game,
                intent,
                full_commands,
                "error",
                self._duration_ms(started_at),
                error=str(exc),
                legal_candidate_count=len(legal_candidates),
            )
            return self._fallback(game, legal_candidates, f"KataGo 调用失败：{exc}")

    def _build_gtp_commands(self, game, moves=None):
        """功能：把当前棋局转换为 KataGo GTP 命令。

        入参：
        - game：当前棋局响应字典。
        - moves：可选手顺切片；为空时使用 game["moves"] 全部主线手顺。
        出参：GTP 命令列表，不包含 genmove 和 quit。

        主要流程：
        1. 设置 19 路棋盘、清盘、规则、贴目和搜索访问数。
        2. 写入让子或初始摆子。
        3. 按主线手顺 replay 已下的棋，pass 会转换为 GTP pass。
        """
        commands = [
            f"boardsize {BOARD_SIZE}",
            "clear_board",
            f"kata-set-rules {self._katago_rule(game.get('rule_set'))}",
            f"komi {float(game.get('komi') if game.get('komi') is not None else 7.5)}",
        ]
        if self.max_visits:
            commands.append(f"kata-set-param maxVisits {self.max_visits}")
        commands.extend(self._setup_commands(game.get("setup_stones") or []))
        for move in (moves if moves is not None else game.get("moves") or []):
            if move.get("is_resign"):
                break
            color = self._gtp_color(move.get("color"))
            point = "pass" if move.get("is_pass") else str(move.get("coord") or "").upper()
            if not color or not point:
                continue
            commands.append(f"play {color} {point}")
        return commands

    def _analyze_turn(self, game, turn, top_n, max_visits):
        """功能：分析指定手数后的局面。

        入参：
        - game：当前棋局响应字典。
        - turn：要分析的手数；0 表示初始局面。
        - top_n：最多返回推荐点数量。
        - max_visits：KataGo 搜索访问数。
        出参：单个局面的分析字典。
        """
        moves = game.get("moves") or []
        prefix_moves = moves[:turn]
        next_color = self._next_color_for_prefix(prefix_moves, game.get("handicap_count", 0))
        commands = self._build_gtp_commands(game, moves=prefix_moves)
        commands = [
            command if not command.startswith("kata-set-param maxVisits ") else f"kata-set-param maxVisits {max_visits}"
            for command in commands
        ]
        analysis_command = (
            f"kata-genmove_analyze {self._gtp_color(next_color)} 1 "
            f"rootInfo true maxmoves {top_n}"
        )
        full_commands = [*commands, analysis_command, "quit"]
        raw_output = self.command_runner(full_commands, self.timeout_seconds)
        responses = self._parse_gtp_responses(raw_output)
        self._raise_if_gtp_error(responses)
        parsed = self._parse_katago_analysis(raw_output, top_n)
        previous_move = prefix_moves[-1] if prefix_moves else None
        return {
            "turn": turn,
            "move_number": turn,
            "position": "initial" if turn == 0 else "after_move",
            "previous_move": self._analysis_move_summary(previous_move),
            "next_color": next_color,
            "status": "ok",
            "root": parsed["root"],
            "recommendations": parsed["recommendations"],
            "generated_move": parsed.get("generated_move"),
            "duration_ms": None,
            "_commands": full_commands,
            "_raw_output": raw_output,
        }

    def _parse_katago_analysis(self, raw_output, top_n):
        """功能：解析 kata-genmove_analyze 的 GTP 输出。

        入参：
        - raw_output：KataGo 原始输出文本。
        - top_n：最多保留的推荐点数量。
        出参：字典，包含 root、recommendations 和 generated_move。

        主要流程：
        1. 将输出按空白拆成 token，并识别 info/rootInfo 分段。
        2. 每个 info 分段转换成一个候选点，pv 后的连续坐标作为变化图。
        3. rootInfo 转换为当前局面的总胜率和目差。
        """
        tokens = self._analysis_tokens(raw_output)
        sections = []
        index = 0
        while index < len(tokens):
            token = tokens[index]
            if token in {"info", "rootInfo"}:
                section_name = token
                index += 1
                values = []
                while index < len(tokens) and tokens[index] not in {"info", "rootInfo", "ownership", "ownershipStdev", "="}:
                    values.append(tokens[index])
                    index += 1
                sections.append((section_name, values))
                continue
            index += 1

        move_infos = []
        root_info = {}
        for section_name, values in sections:
            if section_name == "info":
                move_info = self._parse_analysis_key_values(values, has_pv=True)
                normalized = self._normalize_move_info(move_info)
                if normalized:
                    move_infos.append(normalized)
            elif section_name == "rootInfo":
                root_info = self._normalize_root_info(self._parse_analysis_key_values(values, has_pv=False))

        move_infos = self._dedupe_analysis_moves(move_infos)
        move_infos.sort(key=lambda item: (item.get("order", 9999), -item.get("visits", 0)))
        return {
            "root": root_info,
            "recommendations": move_infos[:top_n],
            "generated_move": self._analysis_generated_move(raw_output),
        }

    def _dedupe_analysis_moves(self, move_infos):
        """功能：合并 kata-genmove_analyze 多轮 live 输出中的重复推荐点。

        入参：
        - move_infos：解析出的推荐点列表，可能包含同一坐标的多次搜索更新。
        出参：按首次出现顺序排列的去重推荐点列表，每个坐标保留 visits 更高的记录。
        """
        deduped = {}
        order_seen = []
        for item in move_infos:
            move = item.get("move")
            if not move:
                continue
            if move not in deduped:
                order_seen.append(move)
                deduped[move] = item
                continue
            old_visits = deduped[move].get("visits") or 0
            new_visits = item.get("visits") or 0
            if new_visits >= old_visits:
                deduped[move] = item
        return [deduped[move] for move in order_seen]

    def _analysis_tokens(self, raw_output):
        """功能：把 KataGo 分析输出切分为 token。

        入参：
        - raw_output：KataGo 原始输出文本。
        出参：token 字符串列表。
        """
        text = str(raw_output or "").replace("\r", " ")
        text = re.sub(r"(^|\s)=", " = ", text)
        return [token for token in text.split() if token]

    def _parse_analysis_key_values(self, values, has_pv):
        """功能：解析 KataGo info/rootInfo 段中的键值对。

        入参：
        - values：一个分段内的 token 列表。
        - has_pv：是否允许解析 pv 变化图。
        出参：键值字典。
        """
        parsed = {}
        index = 0
        while index < len(values):
            key = values[index]
            index += 1
            if has_pv and key == "pv":
                pv = []
                while index < len(values) and self._is_gtp_vertex(values[index]):
                    pv.append(values[index].upper())
                    index += 1
                parsed["pv"] = pv
                continue
            if index >= len(values):
                break
            parsed[key] = values[index]
            index += 1
        return parsed

    def _normalize_move_info(self, move_info):
        """功能：规范化 KataGo 推荐点字段。

        入参：
        - move_info：解析后的原始 info 字段。
        出参：推荐点字典；缺少 move 时返回空字典。
        """
        move = str(move_info.get("move") or "").upper()
        if not move:
            return {}
        normalized = {
            "move": move,
            "coord": move,
            "visits": self._optional_int(move_info.get("visits")),
            "edge_visits": self._optional_int(move_info.get("edgeVisits")),
            "winrate": self._optional_float(move_info.get("winrate")),
            "winrate_percent": self._percent(self._optional_float(move_info.get("winrate"))),
            "score_lead": self._optional_float(move_info.get("scoreLead")),
            "score_mean": self._optional_float(move_info.get("scoreMean")),
            "score_stdev": self._optional_float(move_info.get("scoreStdev")),
            "prior": self._optional_float(move_info.get("prior")),
            "lcb": self._optional_float(move_info.get("lcb")),
            "utility": self._optional_float(move_info.get("utility")),
            "order": self._optional_int(move_info.get("order")),
            "pv": move_info.get("pv") or [],
        }
        return {key: value for key, value in normalized.items() if value is not None}

    def _normalize_root_info(self, root_info):
        """功能：规范化 KataGo rootInfo 字段。

        入参：
        - root_info：解析后的 rootInfo 原始字段。
        出参：当前局面总评字典。
        """
        normalized = {
            "visits": self._optional_int(root_info.get("visits")),
            "winrate": self._optional_float(root_info.get("winrate")),
            "winrate_percent": self._percent(self._optional_float(root_info.get("winrate"))),
            "score_lead": self._optional_float(root_info.get("scoreLead")),
            "score_mean": self._optional_float(root_info.get("scoreMean")),
            "score_stdev": self._optional_float(root_info.get("scoreStdev")),
            "utility": self._optional_float(root_info.get("utility")),
            "lcb": self._optional_float(root_info.get("lcb")),
        }
        return {key: value for key, value in normalized.items() if value is not None}

    def _analysis_generated_move(self, raw_output):
        """功能：从 kata-genmove_analyze 最终 GTP 响应中读取实际生成点。

        入参：
        - raw_output：KataGo 原始输出文本。
        出参：坐标、PASS、RESIGN 或 None。
        """
        responses = self._parse_gtp_responses(raw_output)
        for response in reversed(responses):
            body = "\n".join(response.get("body") or []).strip().upper()
            if self._is_gtp_vertex(body) or body in {"PASS", "RESIGN"}:
                return body
        return None

    def _analysis_move_summary(self, move):
        """功能：生成复盘分析中上一手的摘要。

        入参：
        - move：落子记录或 None。
        出参：摘要字典；初始局面返回 None。
        """
        if not move:
            return None
        return {
            "number": move.get("number"),
            "color": move.get("color"),
            "coord": move.get("coord"),
            "is_pass": bool(move.get("is_pass")),
            "is_resign": bool(move.get("is_resign")),
        }

    def _normalize_analysis_turns(self, turns, move_count):
        """功能：校验并规范化要分析的手数列表。

        入参：
        - turns：外部传入的手数列表。
        - move_count：当前棋局总手数。
        出参：去重后的有序手数列表。
        """
        normalized = []
        for turn in turns or []:
            try:
                parsed = int(turn)
            except (TypeError, ValueError):
                continue
            if 0 <= parsed <= move_count and parsed not in normalized:
                normalized.append(parsed)
        return normalized

    def _next_color_for_prefix(self, moves, handicap_count):
        """功能：根据手顺前缀计算下一手颜色。

        入参：
        - moves：手顺前缀。
        - handicap_count：让子数。
        出参：black 或 white。
        """
        if handicap_count >= 2 and not moves:
            return "white"
        return "black" if len(moves) % 2 == 0 else "white"

    def _is_gtp_vertex(self, text):
        """功能：判断文本是否为 GTP 坐标。

        入参：
        - text：待判断文本。
        出参：布尔值。
        """
        return bool(re.fullmatch(r"[A-HJ-T](?:1[0-9]|[1-9])", str(text or "").upper()))

    def _optional_int(self, value):
        """功能：把可选值转换为整数。

        入参：
        - value：待转换值。
        出参：整数；失败时返回 None。
        """
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return None

    def _optional_float(self, value):
        """功能：把可选值转换为浮点数。

        入参：
        - value：待转换值。
        出参：浮点数；失败时返回 None。
        """
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def _percent(self, value):
        """功能：把 0-1 胜率转换为百分比。

        入参：
        - value：0-1 浮点数。
        出参：保留两位小数的百分比；空值返回 None。
        """
        if value is None:
            return None
        return round(value * 100, 2)

    def _setup_commands(self, setup_stones):
        """功能：把初始摆子转换为 GTP 命令。

        入参：
        - setup_stones：初始摆子列表，每项包含 color 和 coord。
        出参：GTP 命令列表。
        """
        black_points = [
            str(stone.get("coord")).upper()
            for stone in setup_stones
            if stone.get("color") == "black" and stone.get("coord")
        ]
        white_points = [
            str(stone.get("coord")).upper()
            for stone in setup_stones
            if stone.get("color") == "white" and stone.get("coord")
        ]
        if black_points and not white_points:
            return [f"set_free_handicap {' '.join(black_points)}"]
        commands = [f"play B {point}" for point in black_points]
        commands.extend(f"play W {point}" for point in white_points)
        return commands

    def _run_subprocess(self, commands, timeout_seconds):
        """功能：启动 KataGo 进程并发送一批 GTP 命令。

        入参：
        - commands：要发送的 GTP 命令列表。
        - timeout_seconds：最多等待秒数。
        出参：KataGo stdout/stderr 合并后的文本。
        """
        input_text = "\n".join(commands) + "\n"
        completed = subprocess.run(
            [
                self.katago_path,
                "gtp",
                "-model",
                self.model_path,
                "-config",
                self._effective_config_path(),
            ],
            input=input_text,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
        if completed.returncode != 0:
            raise RuntimeError(f"KataGo 进程退出码 {completed.returncode}：{completed.stdout[-1000:]}")
        return completed.stdout

    def _backend_relative_path(self, value):
        """功能：把配置路径解析为绝对路径。

        入参：
        - value：路径配置，支持绝对路径或相对 backend 目录的路径。
        出参：Path 对象。
        """
        path = Path(str(value or "")).expanduser()
        if path.is_absolute():
            return path
        return BACKEND_DIR / path

    def _effective_config_path(self):
        """功能：生成指向当日汇总日志的 KataGo 运行时配置。

        入参：无。
        出参：运行时 cfg 文件路径字符串。

        主要流程：
        1. 读取 KATAGO_CONFIG 指向的官方基础配置。
        2. 注释掉其中互斥的 logDir、logDirDated、logFile。
        3. 写入 logFile = backend/gtp_logs/katago-YYYYMMDD.log，使当天所有 GTP 交互进入同一文件。
        """
        base_config = Path(self.config_path)
        daily_log_file = self._daily_gtp_log_file()
        self.runtime_config_dir.mkdir(parents=True, exist_ok=True)
        runtime_config = self.runtime_config_dir / f"katago-gtp-{datetime.now().strftime('%Y%m%d')}.cfg"

        source_text = base_config.read_text(encoding="utf-8")
        lines = []
        inserted = False
        for line in source_text.splitlines():
            stripped = line.strip()
            if re.match(r"^(logDir|logDirDated|logFile)\s*=", stripped):
                lines.append(f"# {line}")
                if not inserted:
                    lines.append(f"logFile = {daily_log_file}")
                    inserted = True
                continue
            lines.append(line)

        if not inserted:
            lines.append(f"logFile = {daily_log_file}")

        runtime_config.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return str(runtime_config)

    def _daily_gtp_log_file(self):
        """功能：生成当天 KataGo GTP 汇总日志路径。

        入参：无。
        出参：绝对路径 Path，例如 backend/gtp_logs/katago-20260518.log。
        """
        self.log_dir.mkdir(parents=True, exist_ok=True)
        return (self.log_dir / f"katago-{datetime.now().strftime('%Y%m%d')}.log").resolve()

    def _parse_gtp_responses(self, raw_output):
        """功能：解析 KataGo GTP 输出中的响应块。

        入参：
        - raw_output：KataGo 原始输出，可能包含启动日志和 GTP 响应。
        出参：响应列表，每项包含 status 和 body。
        """
        responses = []
        current = None
        for raw_line in str(raw_output or "").splitlines():
            line = raw_line.rstrip("\r")
            if line.startswith("=") or line.startswith("?"):
                if current is not None:
                    responses.append(current)
                current = {"status": line[0], "body": []}
                body = line[1:].strip()
                if body:
                    current["body"].append(body)
                continue
            if current is None:
                continue
            if line == "":
                responses.append(current)
                current = None
            else:
                current["body"].append(line)
        if current is not None:
            responses.append(current)
        return responses

    def _raise_if_gtp_error(self, responses):
        """功能：发现 GTP 错误响应时抛出异常。

        入参：
        - responses：_parse_gtp_responses 的解析结果。
        出参：无；遇到 ? 响应时抛出 RuntimeError。
        """
        for response in responses:
            if response.get("status") == "?":
                body = "\n".join(response.get("body") or [])
                raise RuntimeError(f"GTP 命令失败：{body or 'unknown error'}")

    def _genmove_response(self, responses, genmove_index):
        """功能：取得 genmove 命令对应的响应正文。

        入参：
        - responses：GTP 响应列表。
        - genmove_index：genmove 在命令序列中的索引。
        出参：genmove 返回文本，例如 D16 或 pass。
        """
        if len(responses) > genmove_index:
            return "\n".join(responses[genmove_index].get("body") or []).strip()
        non_empty = ["\n".join(item.get("body") or []).strip() for item in responses]
        non_empty = [item for item in non_empty if item]
        return non_empty[-1] if non_empty else ""

    def _parse_genmove(self, move_text):
        """功能：规范化 KataGo genmove 返回值。

        入参：
        - move_text：GTP 返回的落点文本。
        出参：包含 move 的字典；resign 会暂时转换为 PASS。
        """
        text = str(move_text or "").strip().upper()
        if text in {"PASS", "P"}:
            return {"move": "PASS"}
        if text == "RESIGN":
            return {"move": "PASS", "resign": True}
        if re.fullmatch(r"[A-HJ-T](?:1[0-9]|[1-9])", text):
            return {"move": text}
        return {}

    def _reason(self, move):
        """功能：为 KataGo 落子生成中文说明。

        入参：
        - move：KataGo 返回的坐标或 PASS。
        出参：中文简短说明。
        """
        if move == "PASS":
            return "KataGo 判断当前没有更有价值的落点，选择停一手。"
        return (
            f"KataGo 基于本地神经网络和搜索选择 {move}。"
            f"当前 demo 使用 {self.max_visits} visits，优先保证响应速度；后续可以把搜索数据交给大模型生成更细的中文讲解。"
        )

    def _fallback(self, game, legal_candidates, reason, raw_output=None):
        """功能：KataGo 不可用时回退到随机合法点。

        入参：
        - game：当前棋局响应字典。
        - legal_candidates：合法候选点列表。
        - reason：回退原因。
        - raw_output：可选 KataGo 原始输出。
        出参：AI 决策字典。
        """
        decision = self.fallback_engine.choose_move(game, None, legal_candidates)
        decision.update(
            {
                "status": "fallback",
                "provider": self.provider,
                "fallback_provider": self.fallback_engine.provider,
                "fallback_reason": reason,
            }
        )
        if raw_output is not None:
            decision["raw_text"] = str(raw_output)
        return decision

    def _readiness_error(self):
        """功能：检查 KataGo 运行所需文件是否可用。

        入参：无。
        出参：错误说明字符串；全部可用时返回 None。
        """
        for label, path in (
            ("KATAGO_PATH", self.katago_path),
            ("KATAGO_MODEL", self.model_path),
            ("KATAGO_CONFIG", self.config_path),
        ):
            if not path:
                return f"未配置 {label}。"
            if "/" in path and not Path(path).exists():
                return f"{label} 不存在：{path}"
        return None

    def _katago_rule(self, rule_set):
        """功能：把应用规则集转换为 KataGo 规则名。

        入参：
        - rule_set：应用内部规则集，例如 chinese。
        出参：KataGo kata-set-rules 可识别的规则名。
        """
        mapping = {
            "chinese": "chinese",
            "japanese": "japanese",
            "korean": "korean",
            "aga": "aga",
            "ing": "ing",
        }
        return mapping.get(str(rule_set or "").lower(), "chinese")

    def _gtp_color(self, color):
        """功能：把内部颜色转换为 GTP 颜色。

        入参：
        - color：black 或 white。
        出参：B、W 或空字符串。
        """
        if color == "black":
            return "B"
        if color == "white":
            return "W"
        return ""

    def _positive_int(self, value, default):
        """功能：读取正整数配置。

        入参：
        - value：待解析值。
        - default：解析失败时的默认值。
        出参：正整数。
        """
        try:
            parsed = int(value)
            return parsed if parsed > 0 else default
        except (TypeError, ValueError):
            return default

    def _positive_float(self, value, default):
        """功能：读取正浮点数配置。

        入参：
        - value：待解析值。
        - default：解析失败时的默认值。
        出参：正浮点数。
        """
        try:
            parsed = float(value)
            return parsed if parsed > 0 else default
        except (TypeError, ValueError):
            return default

    def _duration_ms(self, started_at):
        """功能：计算 KataGo 调用耗时毫秒数。

        入参：
        - started_at：time.perf_counter 返回的开始时间。
        出参：非负整数毫秒。
        """
        return max(0, int((time.perf_counter() - started_at) * 1000))

    def _log_katago_call(
        self,
        game,
        intent,
        commands,
        status,
        duration_ms,
        raw_output=None,
        parsed=None,
        error=None,
        legal_candidate_count=0,
    ):
        """功能：记录 KataGo GTP 调用日志。

        入参：
        - game：当前棋局字典。
        - intent：play 或 hint。
        - commands：本次发送给 KataGo 的 GTP 命令。
        - status：调用状态，ok/fallback/error/skipped。
        - duration_ms：耗时毫秒。
        - raw_output：KataGo 原始输出。
        - parsed：解析后的落子结果。
        - error：失败原因。
        - legal_candidate_count：后端合法候选点数量。
        出参：无；日志失败不影响对弈。
        """
        record = {
            "provider": self.provider,
            "model": self.model,
            "katago_path": self.katago_path,
            "config_path": self.config_path,
            "gtp_log_file": str(self._daily_gtp_log_file()),
            "intent": intent,
            "status": status,
            "duration_ms": duration_ms,
            "game_id": game.get("id"),
            "move_count": len(game.get("moves") or []),
            "ai_color": game.get("next_color"),
            "player_color": game.get("player_color") or "black",
            "legal_candidate_count": legal_candidate_count,
            "prompt_messages": [{"role": "gtp", "content": "\n".join(commands or [])}],
            "raw_response": str(raw_output) if raw_output is not None else None,
            "parsed_response": parsed or {},
            "token_usage": {},
            "response_metadata": {
                "max_visits": self.max_visits,
                "timeout_seconds": self.timeout_seconds,
            },
        }
        if error:
            record["error"] = error
        try:
            append_ai_call_log(record)
        except Exception:
            pass


class KataGoAnalysisJsonEngine(KataGoGtpEngine):
    """功能：通过 KataGo analysis JSON 常驻进程批量分析棋局。"""

    provider = "katago-analysis-json"

    def __init__(
        self,
        katago_path=KATAGO_PATH,
        model_path=KATAGO_MODEL,
        analysis_config_path=KATAGO_ANALYSIS_CONFIG,
        max_visits=KATAGO_WHOLE_GAME_MAX_VISITS,
        timeout_seconds=KATAGO_TIMEOUT_SECONDS,
        log_dir=KATAGO_ANALYSIS_LOG_DIR,
        runtime_config_dir=KATAGO_ANALYSIS_RUNTIME_CONFIG_DIR,
        fallback_engine=None,
        gtp_fallback_engine=None,
        analysis_runner=None,
    ):
        """功能：初始化 KataGo analysis JSON 引擎。

        入参：
        - katago_path：katago 可执行文件路径。
        - model_path：KataGo 权重文件路径。
        - analysis_config_path：analysis 模式配置文件路径。
        - max_visits：批量复盘默认访问数；默认比对弈低，用于快速扫全盘。
        - timeout_seconds：单次 JSON 请求等待上限。
        - log_dir：analysis 引擎日志目录。
        - runtime_config_dir：运行时配置目录，用于把日志写到按天汇总文件。
        - fallback_engine：KataGo 不可用时的 mock 兜底。
        - gtp_fallback_engine：analysis JSON 不可用时回退到旧 GTP 分析引擎。
        - analysis_runner：测试替身；为空时启动真实 KataGo analysis 进程。
        出参：无；初始化实例。
        """
        super().__init__(
            katago_path=katago_path,
            model_path=model_path,
            config_path=analysis_config_path,
            max_visits=max_visits,
            timeout_seconds=timeout_seconds,
            log_dir=log_dir,
            runtime_config_dir=runtime_config_dir,
            fallback_engine=fallback_engine,
        )
        self.analysis_config_path = str(analysis_config_path or "").strip()
        self.analysis_runner = analysis_runner
        self.gtp_fallback_engine = gtp_fallback_engine
        self._analysis_process = None
        self._analysis_stdout_queue = queue.Queue()
        self._analysis_process_lock = threading.Lock()

    def analyze_game(self, game, turns=None, top_n=5, max_visits=None, include_ownership=False):
        """功能：使用 KataGo analysis JSON 协议批量分析多个局面。

        入参：
        - game：当前棋局响应字典。
        - turns：要分析的手数列表；0 表示初始局面。
        - top_n：每个局面最多保留的候选点数量。
        - max_visits：本次批量分析访问数。
        - include_ownership：是否让 KataGo 返回 ownership 归属图；形势判断会开启，整盘复盘默认关闭。
        出参：复盘分析字典，结构与旧 GTP 分析引擎保持兼容。

        主要流程：
        1. 构造一个包含 analyzeTurns 的 JSON 请求，一次交给 KataGo 常驻进程。
        2. 等待同一个 request id 返回所有 turn 的分析结果。
        3. 将 BLACK 视角的 JSON 结果转换为应用层旧约定的“下一手方视角”。
        4. 如果 analysis 模式不可用，自动回退到旧 GTP 分析，保证功能不中断。
        """
        started_at = time.perf_counter()
        moves = game.get("moves") or []
        analysis_move_count = len(self._analysis_json_moves(moves))
        requested_turns = turns if turns is not None else list(range(1, analysis_move_count + 1))
        normalized_turns = self._normalize_analysis_turns(requested_turns, analysis_move_count)
        analysis_visits = self._positive_int(max_visits, default=self.max_visits)
        requested_top_n = min(max(self._positive_int(top_n, default=5), 1), 20)
        readiness_error = self._analysis_readiness_error()
        if readiness_error:
            return self._fallback_analysis(game, normalized_turns, requested_top_n, analysis_visits, readiness_error)

        request_payloads = self._analysis_json_requests(
            game,
            normalized_turns,
            requested_top_n,
            analysis_visits,
            include_ownership=include_ownership,
        )
        try:
            json_responses = []
            for request_payload, expected_count, response_turns in request_payloads:
                responses = self._run_analysis_json_request(request_payload, expected_count)
                responses = self._attach_analysis_turn_numbers(responses, response_turns)
                json_responses.extend(responses)
            analyses = self._analysis_json_responses_to_analyses(game, normalized_turns, json_responses, requested_top_n)
            result = {
                "status": "ok" if all(item.get("status") == "ok" for item in analyses) else "partial",
                "provider": self.provider,
                "model": self.model,
                "game_id": game.get("id"),
                "board_size": BOARD_SIZE,
                "rule_set": game.get("rule_set") or "chinese",
                "komi": game.get("komi"),
                "top_n": requested_top_n,
                "max_visits": analysis_visits,
                "turns": normalized_turns,
                "analyses": analyses,
                "created_at": now_iso(),
            }
            self._log_katago_call(
                game,
                "analysis_json",
                [json.dumps(item[0], ensure_ascii=False) for item in request_payloads],
                result["status"],
                self._duration_ms(started_at),
                raw_output={"response_count": len(json_responses)},
                parsed={
                    "turns": normalized_turns,
                    "analysis_count": len(analyses),
                    "top_n": requested_top_n,
                    "max_visits": analysis_visits,
                    "protocol": "analysis-json",
                    "include_ownership": bool(include_ownership),
                },
                legal_candidate_count=0,
            )
            return result
        except Exception as exc:
            self._log_katago_call(
                game,
                "analysis_json",
                [json.dumps(item[0], ensure_ascii=False) for item in request_payloads],
                "fallback",
                self._duration_ms(started_at),
                error=str(exc),
                legal_candidate_count=0,
            )
            return self._fallback_analysis(game, normalized_turns, requested_top_n, analysis_visits, str(exc))

    def _analysis_json_requests(self, game, turns, top_n, max_visits, include_ownership=False):
        """功能：按 KataGo JSON 协议拆分批量请求。

        入参：
        - game：当前棋局响应字典。
        - turns：要分析的手数列表。
        - top_n：候选点数量。
        - max_visits：访问数。
        - include_ownership：是否请求归属图。
        出参：请求元组列表，每项为 (payload, expected_count, response_turns)。

        主要流程：
        1. 第 0 手初始局面不用 analyzeTurns，改用空手顺单独请求。
        2. 其余手数使用 analyzeTurns 批量请求，最大化 analysis 引擎并行能力。
        3. KataGo 批量响应通常不带 turnNumber，因此保留请求手数列表用于按返回顺序补齐。
        """
        requests = []
        if 0 in turns:
            initial_game = {**game, "moves": []}
            requests.append((
                self._analysis_json_request(
                    initial_game,
                    [],
                    top_n,
                    max_visits,
                    include_ownership=include_ownership,
                ),
                1,
                [0],
            ))
        positive_turns = [turn for turn in turns if turn > 0]
        if positive_turns:
            requests.append((
                self._analysis_json_request(
                    game,
                    positive_turns,
                    top_n,
                    max_visits,
                    include_ownership=include_ownership,
                ),
                len(positive_turns),
                positive_turns,
            ))
        return requests

    def _analysis_json_request(self, game, turns, top_n, max_visits, include_ownership=False):
        """功能：构造 KataGo analysis JSON 请求。

        入参：
        - game：当前棋局响应字典。
        - turns：要分析的手数列表。
        - top_n：候选点数量。
        - max_visits：访问数。
        - include_ownership：是否请求 KataGo 返回 ownership 数组。
        出参：可序列化为 JSON 行的请求字典。
        """
        request_payload = {
            "id": f"{game.get('id') or 'game'}-{uuid_like_timestamp()}",
            "moves": self._analysis_json_moves(game.get("moves") or []),
            "rules": self._analysis_json_rule(game.get("rule_set")),
            "komi": float(game.get("komi") if game.get("komi") is not None else 7.5),
            "boardXSize": BOARD_SIZE,
            "boardYSize": BOARD_SIZE,
            "maxVisits": max_visits,
            "includePolicy": False,
            "includeOwnership": bool(include_ownership),
        }
        if turns:
            request_payload["analyzeTurns"] = turns
        initial_stones = self._analysis_json_initial_stones(game.get("setup_stones") or [])
        if initial_stones:
            request_payload["initialStones"] = initial_stones
        return request_payload

    def _analysis_json_moves(self, moves):
        """功能：把内部手顺转换为 KataGo analysis JSON moves。

        入参：
        - moves：应用内部落子列表。
        出参：列表，每项形如 ["B", "Q4"] 或 ["W", "pass"]。
        """
        json_moves = []
        for move in moves:
            if move.get("is_resign"):
                break
            color = self._gtp_color(move.get("color"))
            if not color:
                continue
            point = "pass" if move.get("is_pass") else str(move.get("coord") or "").upper()
            if not point:
                continue
            json_moves.append([color, point])
        return json_moves

    def _analysis_json_initial_stones(self, setup_stones):
        """功能：把初始摆子转换为 KataGo analysis JSON initialStones。

        入参：
        - setup_stones：初始棋子列表。
        出参：列表，每项形如 ["B", "D4"]。
        """
        stones = []
        for stone in setup_stones:
            color = self._gtp_color(stone.get("color"))
            coord = str(stone.get("coord") or "").upper()
            if color and coord:
                stones.append([color, coord])
        return stones

    def _run_analysis_json_request(self, request_payload, expected_count):
        """功能：向 KataGo analysis 常驻进程发送请求并收集响应。

        入参：
        - request_payload：请求字典。
        - expected_count：期望返回的 turn 数量。
        出参：响应字典列表。

        主要流程：
        1. 使用锁保证同一进程同一时间只处理一个后端请求。
        2. 确保 analysis 进程可用；不可用则重新启动。
        3. 按 request id 收集 JSON 行，直到数量满足或超时。
        """
        if self.analysis_runner:
            return self.analysis_runner(request_payload, self.timeout_seconds)

        with self._analysis_process_lock:
            self._ensure_analysis_process()
            request_id = request_payload["id"]
            line = json.dumps(request_payload, ensure_ascii=False)
            try:
                self._analysis_process.stdin.write(line + "\n")
                self._analysis_process.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                self._stop_analysis_process()
                raise RuntimeError(f"KataGo analysis 进程写入失败：{exc}") from exc

            deadline = time.perf_counter() + self.timeout_seconds
            responses = []
            expected = max(1, int(expected_count or 1))
            while len(responses) < expected:
                remaining = deadline - time.perf_counter()
                if remaining <= 0:
                    raise TimeoutError(
                        f"KataGo analysis JSON 超时：已收到 {len(responses)}/{expected} 个局面。"
                    )
                if self._analysis_process.poll() is not None:
                    self._stop_analysis_process()
                    raise RuntimeError("KataGo analysis 进程异常退出。")
                try:
                    item = self._analysis_stdout_queue.get(timeout=min(0.2, remaining))
                except queue.Empty:
                    continue
                if item.get("_invalid_json"):
                    continue
                if item.get("id") != request_id:
                    continue
                if item.get("warning"):
                    continue
                if item.get("isDuringSearch"):
                    continue
                if "moveInfos" not in item and "rootInfo" not in item and not item.get("error"):
                    continue
                responses.append(item)
            return responses

    def _attach_analysis_turn_numbers(self, responses, response_turns):
        """功能：为 KataGo analysis JSON 批量响应补齐手数。

        入参：
        - responses：KataGo 返回的有效分析响应列表。
        - response_turns：本次请求对应的手数列表。
        出参：补齐 turnNumber 后的新响应列表。

        主要流程：
        KataGo 对 analyzeTurns 的多行响应通常按请求手数顺序返回，但 JSON 行里不总是带
        turnNumber；这里按顺序把请求手数写回响应，后续统一用 turnNumber 归位。
        """
        normalized = []
        for index, response in enumerate(responses):
            if self._optional_int(response.get("turnNumber")) is None and index < len(response_turns):
                response = {**response, "turnNumber": response_turns[index]}
            normalized.append(response)
        return normalized

    def _ensure_analysis_process(self):
        """功能：确保 KataGo analysis 常驻进程已经启动。

        入参：无。
        出参：无；启动失败时抛出异常。
        """
        if self._analysis_process and self._analysis_process.poll() is None:
            return
        self._stop_analysis_process()
        command = [
            self.katago_path,
            "analysis",
            "-model",
            self.model_path,
            "-config",
            self._effective_analysis_config_path(),
            "-quit-without-waiting",
        ]
        self._analysis_process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
        )
        reader = threading.Thread(
            target=self._read_analysis_stdout,
            args=(self._analysis_process, self._analysis_stdout_queue),
            daemon=True,
        )
        reader.start()

    def _read_analysis_stdout(self, process, output_queue):
        """功能：后台读取 KataGo analysis stdout 的 JSON 行。

        入参：
        - process：KataGo analysis 进程。
        - output_queue：线程安全队列。
        出参：无；读取结果写入队列。
        """
        try:
            for raw_line in process.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    output_queue.put(json.loads(line))
                except json.JSONDecodeError:
                    output_queue.put({"_invalid_json": True, "raw": line})
        except Exception:
            return

    def _stop_analysis_process(self):
        """功能：停止当前 KataGo analysis 常驻进程。

        入参：无。
        出参：无。
        """
        process = self._analysis_process
        self._analysis_process = None
        if not process:
            return
        try:
            if process.poll() is None:
                process.terminate()
        except Exception:
            pass

    def _analysis_json_responses_to_analyses(self, game, turns, responses, top_n):
        """功能：把 KataGo JSON 响应转换成旧 GTP 分析兼容结构。

        入参：
        - game：当前棋局响应字典。
        - turns：请求分析的手数列表。
        - responses：KataGo 返回的 JSON 行列表。
        - top_n：最多保留候选点数量。
        出参：analysis 列表。
        """
        response_by_turn = {}
        for response in responses:
            turn = self._optional_int(response.get("turnNumber"))
            if turn is None:
                turn = self._optional_int(response.get("turn"))
            if turn is not None:
                response_by_turn[turn] = response

        moves = game.get("moves") or []
        analyses = []
        for turn in turns:
            response = response_by_turn.get(turn)
            prefix_moves = moves[:turn]
            next_color = self._next_color_for_prefix(prefix_moves, game.get("handicap_count", 0))
            previous_move = prefix_moves[-1] if prefix_moves else None
            if not response:
                analyses.append({
                    "turn": turn,
                    "move_number": turn,
                    "position": "initial" if turn == 0 else "after_move",
                    "previous_move": self._analysis_move_summary(previous_move),
                    "next_color": next_color,
                    "status": "error",
                    "error": "KataGo analysis JSON 未返回该手数。",
                    "root": {},
                    "recommendations": [],
                    "duration_ms": None,
                })
                continue
            if response.get("error"):
                analyses.append({
                    "turn": turn,
                    "move_number": turn,
                    "position": "initial" if turn == 0 else "after_move",
                    "previous_move": self._analysis_move_summary(previous_move),
                    "next_color": next_color,
                    "status": "error",
                    "error": str(response.get("error")),
                    "root": {},
                    "recommendations": [],
                    "duration_ms": None,
                })
                continue

            move_infos = []
            for order, item in enumerate(response.get("moveInfos") or []):
                normalized = self._normalize_json_move_info(item, next_color, order)
                if normalized:
                    move_infos.append(normalized)
            move_infos.sort(key=lambda item: (item.get("order", 9999), -item.get("visits", 0)))
            analyses.append({
                "turn": turn,
                "move_number": turn,
                "position": "initial" if turn == 0 else "after_move",
                "previous_move": self._analysis_move_summary(previous_move),
                "next_color": next_color,
                "status": "ok",
                "root": self._normalize_json_root_info(response.get("rootInfo") or {}, next_color),
                "recommendations": move_infos[:top_n],
                "ownership": self._normalize_json_ownership(response.get("ownership")),
                "ownership_stdev": self._normalize_json_ownership(response.get("ownershipStdev")),
                "generated_move": None,
                "duration_ms": None,
            })
        return analyses

    def _normalize_json_move_info(self, move_info, next_color, order):
        """功能：规范化 KataGo JSON moveInfo。

        入参：
        - move_info：KataGo 原始 moveInfo。
        - next_color：当前局面下一手方。
        - order：返回顺序。
        出参：候选点字典。
        """
        move = str(move_info.get("move") or "").upper()
        if not move:
            return {}
        winrate = self._black_value_to_next_color_winrate(move_info.get("winrate"), next_color)
        score_lead = self._black_value_to_next_color_score(move_info.get("scoreLead"), next_color)
        score_mean = self._black_value_to_next_color_score(move_info.get("scoreMean"), next_color)
        normalized = {
            "move": move,
            "coord": move,
            "visits": self._optional_int(move_info.get("visits")),
            "edge_visits": self._optional_int(move_info.get("edgeVisits")),
            "winrate": winrate,
            "winrate_percent": self._percent(winrate),
            "score_lead": score_lead,
            "score_mean": score_mean,
            "score_stdev": self._optional_float(move_info.get("scoreStdev")),
            "prior": self._optional_float(move_info.get("prior")),
            "lcb": self._black_value_to_next_color_winrate(move_info.get("lcb"), next_color),
            "utility": self._optional_float(move_info.get("utility")),
            "order": self._optional_int(move_info.get("order")) if move_info.get("order") is not None else order,
            "pv": [str(point).upper() for point in move_info.get("pv") or []],
        }
        return {key: value for key, value in normalized.items() if value is not None}

    def _normalize_json_root_info(self, root_info, next_color):
        """功能：规范化 KataGo JSON rootInfo。

        入参：
        - root_info：KataGo 原始 rootInfo。
        - next_color：当前局面下一手方。
        出参：当前局面总评字典。
        """
        winrate = self._black_value_to_next_color_winrate(root_info.get("winrate"), next_color)
        score_lead = self._black_value_to_next_color_score(root_info.get("scoreLead"), next_color)
        score_mean = self._black_value_to_next_color_score(root_info.get("scoreMean"), next_color)
        normalized = {
            "visits": self._optional_int(root_info.get("visits")),
            "winrate": winrate,
            "winrate_percent": self._percent(winrate),
            "score_lead": score_lead,
            "score_mean": score_mean,
            "score_stdev": self._optional_float(root_info.get("scoreStdev")),
            "utility": self._optional_float(root_info.get("utility")),
            "lcb": self._black_value_to_next_color_winrate(root_info.get("lcb"), next_color),
            "black_winrate": self._optional_float(root_info.get("winrate")),
            "black_winrate_percent": self._percent(self._optional_float(root_info.get("winrate"))),
            "black_score_lead": self._optional_float(root_info.get("scoreLead")),
            "black_score_mean": self._optional_float(root_info.get("scoreMean")),
            "current_player": root_info.get("currentPlayer"),
        }
        return {key: value for key, value in normalized.items() if value is not None}

    def _normalize_json_ownership(self, ownership):
        """功能：规范化 KataGo ownership 数组。

        入参：
        - ownership：KataGo 返回的 ownership 或 ownershipStdev 数组。
        出参：长度为 361 的浮点数列表；缺失或格式异常时返回空列表。
        """
        if not isinstance(ownership, list):
            return []
        normalized = []
        for value in ownership:
            parsed = self._optional_float(value)
            if parsed is None:
                return []
            normalized.append(parsed)
        if len(normalized) != BOARD_SIZE * BOARD_SIZE:
            return []
        return normalized

    def _black_value_to_next_color_winrate(self, value, next_color):
        """功能：把 BLACK 视角胜率转换为下一手方视角。

        入参：
        - value：BLACK 视角 0-1 胜率。
        - next_color：black 或 white。
        出参：下一手方视角胜率。
        """
        parsed = self._optional_float(value)
        if parsed is None:
            return None
        if next_color == "white":
            return 1 - parsed
        return parsed

    def _black_value_to_next_color_score(self, value, next_color):
        """功能：把 BLACK 视角目差转换为下一手方视角。

        入参：
        - value：BLACK 视角目差。
        - next_color：black 或 white。
        出参：下一手方视角目差。
        """
        parsed = self._optional_float(value)
        if parsed is None:
            return None
        if next_color == "white":
            return -parsed
        return parsed

    def _analysis_json_rule(self, rule_set):
        """功能：把应用规则集转换为 KataGo analysis JSON 规则名。

        入参：
        - rule_set：应用规则集。
        出参：KataGo JSON rules 字符串。
        """
        mapping = {
            "chinese": "Chinese",
            "japanese": "Japanese",
            "korean": "Japanese",
            "aga": "AGA",
            "ing": "Chinese",
        }
        return mapping.get(str(rule_set or "").lower(), "Chinese")

    def _fallback_analysis(self, game, turns, top_n, max_visits, reason):
        """功能：analysis JSON 不可用时回退到旧 GTP 分析。

        入参：
        - game：当前棋局响应字典。
        - turns：分析手数。
        - top_n：候选点数量。
        - max_visits：访问数。
        - reason：回退原因。
        出参：兼容分析结果。
        """
        fallback = self.gtp_fallback_engine or KataGoGtpEngine(
            katago_path=self.katago_path,
            model_path=self.model_path,
            max_visits=max_visits,
            timeout_seconds=self.timeout_seconds,
        )
        result = fallback.analyze_game(game, turns=turns, top_n=top_n, max_visits=max_visits)
        result.update({
            "status": "fallback" if result.get("status") == "ok" else result.get("status"),
            "provider": self.provider,
            "fallback_provider": fallback.provider,
            "fallback_reason": reason,
        })
        return result

    def _analysis_readiness_error(self):
        """功能：检查 analysis JSON 模式依赖文件是否可用。

        入参：无。
        出参：错误说明；全部可用时返回 None。
        """
        for label, path in (
            ("KATAGO_PATH", self.katago_path),
            ("KATAGO_MODEL", self.model_path),
            ("KATAGO_ANALYSIS_CONFIG", self.analysis_config_path),
        ):
            if not path:
                return f"未配置 {label}。"
            if "/" in path and not Path(path).exists():
                return f"{label} 不存在：{path}"
        return None

    def _effective_analysis_config_path(self):
        """功能：生成 analysis 模式运行时配置。

        入参：无。
        出参：运行时 cfg 文件路径字符串。

        主要流程：
        1. 读取官方 analysis 配置。
        2. 注释掉 logDir/logDirDated/logFile，改写为按天汇总 logFile。
        3. 保持 reportAnalysisWinratesAs=BLACK，后端统一转换到下一手方视角。
        """
        base_config = Path(self.analysis_config_path)
        daily_log_file = self._daily_gtp_log_file()
        self.runtime_config_dir.mkdir(parents=True, exist_ok=True)
        runtime_config = self.runtime_config_dir / f"katago-analysis-{datetime.now().strftime('%Y%m%d')}.cfg"

        source_text = base_config.read_text(encoding="utf-8")
        lines = []
        inserted_log = False
        inserted_perspective = False
        for line in source_text.splitlines():
            stripped = line.strip()
            if re.match(r"^(logDir|logDirDated|logFile)\s*=", stripped):
                lines.append(f"# {line}")
                if not inserted_log:
                    lines.append(f"logFile = {daily_log_file}")
                    inserted_log = True
                continue
            if re.match(r"^reportAnalysisWinratesAs\s*=", stripped):
                lines.append(f"# {line}")
                if not inserted_perspective:
                    lines.append("reportAnalysisWinratesAs = BLACK")
                    inserted_perspective = True
                continue
            lines.append(line)

        if not inserted_log:
            lines.append(f"logFile = {daily_log_file}")
        if not inserted_perspective:
            lines.append("reportAnalysisWinratesAs = BLACK")

        runtime_config.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return str(runtime_config)

    def _daily_gtp_log_file(self):
        """功能：生成当天 KataGo analysis 汇总日志路径。

        入参：无。
        出参：绝对路径 Path，例如 backend/analysis_logs/katago-analysis-20260519.log。
        """
        self.log_dir.mkdir(parents=True, exist_ok=True)
        return (self.log_dir / f"katago-analysis-{datetime.now().strftime('%Y%m%d')}.log").resolve()


def uuid_like_timestamp():
    """功能：生成适合作为 KataGo analysis 请求 id 后缀的短字符串。

    入参：无。
    出参：包含毫秒时间和线程 id 的字符串，降低并发请求 id 冲突概率。
    """
    return f"{int(time.time() * 1000)}-{threading.get_ident()}"


class InternLangChainGoAiEngine:
    """功能：通过 LangChain 调用书生·思客模型的围棋 AI 引擎。"""

    provider = "intern-langchain"

    def __init__(
        self,
        api_key=INTERN_AI_API_KEY,
        base_url=INTERN_AI_BASE_URL,
        model=INTERN_AI_MODEL,
        fallback_engine=None,
        timeout_seconds=LLM_TIMEOUT_SECONDS,
        position_timeout_seconds=LLM_POSITION_TIMEOUT_SECONDS,
        provider=None,
        api_key_name="INTERN_AI_API_KEY",
    ):
        """功能：初始化书生·思客 LangChain AI 引擎。

        入参：
        - api_key：书生·思客 API key，建议来自环境变量 INTERN_AI_API_KEY。
        - base_url：兼容 OpenAI Chat Completions 的服务地址。
        - model：模型名称，当前默认 intern-latest。
        - fallback_engine：真实调用失败时使用的兜底引擎。
        - timeout_seconds：单次模型调用超时时间。
        - position_timeout_seconds：形势判断接口硬等待上限，防止前端一直等待。
        - provider：日志和响应中记录的引擎名称；为空时使用类默认 provider。
        - api_key_name：缺少密钥时写入错误提示的变量名。
        出参：无；初始化实例。
        """
        self.api_key = api_key
        self.base_url = base_url
        self.model = model
        self.fallback_engine = fallback_engine or RandomGoAiEngine()
        self.timeout_seconds = timeout_seconds
        self.position_timeout_seconds = position_timeout_seconds
        self.provider = provider or self.provider
        self.api_key_name = api_key_name

    def choose_move(self, game, board, legal_candidates):
        """功能：调用书生·思客模型选择 AI 落子。

        入参：
        - game：当前棋局响应字典。
        - board：当前棋盘二维数组。
        - legal_candidates：合法候选点列表。
        出参：AI 决策字典，包含 move、reason、status、provider、raw_text。

        主要流程：
        1. 若依赖或 key 不可用，则回退到随机合法点。
        2. 构造专业围棋教练提示词，把合法候选点明确交给模型。
        3. 调用 LangChain ChatOpenAI，解析模型返回的 move 和 reason。
        4. 解析失败时回退到随机合法点，并保留失败原因。
        """
        return self._invoke_or_fallback(game, board, legal_candidates, intent="play")

    def suggest_move(self, game, board, legal_candidates):
        """功能：调用书生·思客模型生成 AI 支招建议。

        入参：
        - game：当前棋局响应字典。
        - board：当前棋盘二维数组。
        - legal_candidates：合法候选点列表。
        出参：AI 决策字典，包含 move、reason、status、provider、raw_text。
        """
        return self._invoke_or_fallback(game, board, legal_candidates, intent="hint")

    def judge_position(self, game, board, formal_score, heuristic_estimate):
        """功能：调用模型生成 AI 形势判断。

        入参：
        - game：当前棋局响应字典。
        - board：当前棋盘二维数组。
        - formal_score：规则计分参考结果。
        - heuristic_estimate：后端启发式归属估算，用作模型参考和兜底。
        出参：形势判断字典，包含所有权点、估算子数、领先方和中文点评。
        """
        return self._invoke_position_or_fallback(game, board, formal_score, heuristic_estimate)

    def review_move(self, game, before_board, after_board, target_move, context_moves, katago_reference=None):
        """功能：调用 LangChain 模型生成当前一手的复盘讲解。

        入参：
        - game：当前棋局响应字典。
        - before_board：目标手落子前棋盘。
        - after_board：目标手落子后棋盘。
        - target_move：目标落子记录。
        - context_moves：目标手之前到目标手的上下文手顺。
        - katago_reference：可选 KataGo 分析参考，包含目标手前后的胜率、目差和推荐点。
        出参：单手复盘字典，包含 commentary、summary、quality、teaching_points 等。
        """
        messages = self._move_review_messages(
            game,
            before_board,
            after_board,
            target_move,
            context_moves,
            katago_reference,
        )
        started_at = time.perf_counter()
        if not self.api_key:
            self._log_ai_call(
                game=game,
                intent="single_move_review",
                messages=messages,
                status="skipped",
                duration_ms=self._duration_ms(started_at),
                error=f"未配置 {self.api_key_name}。",
            )
            return self._move_review_fallback(
                target_move,
                f"未配置 {self.api_key_name}。",
                katago_reference=katago_reference,
            )

        raw_text = None
        response = None
        try:
            client = self._chat_client()
            response = self._invoke_model_with_deadline(client, messages, self.timeout_seconds, "AI单手复盘")
            raw_text = getattr(response, "content", response)
            parsed = parse_ai_move_review_text(raw_text)
            if not parsed.get("commentary"):
                self._log_ai_call(
                    game=game,
                    intent="single_move_review",
                    messages=messages,
                    status="fallback",
                    duration_ms=self._duration_ms(started_at),
                    response=response,
                    raw_text=raw_text,
                    parsed=parsed,
                    error="模型返回中未解析到 commentary。",
                )
                return self._move_review_fallback(
                    target_move,
                    "模型返回中未解析到 commentary。",
                    raw_text,
                    katago_reference,
                )

            result = self._move_review_result_from_parsed(target_move, parsed, raw_text)
            result["token_usage"] = self._token_usage(response)
            result["response_metadata"] = self._response_metadata(response)
            self._log_ai_call(
                game=game,
                intent="single_move_review",
                messages=messages,
                status="ok",
                duration_ms=self._duration_ms(started_at),
                response=response,
                raw_text=raw_text,
                parsed=parsed,
            )
            return result
        except Exception as exc:
            self._log_ai_call(
                game=game,
                intent="single_move_review",
                messages=messages,
                status="error",
                duration_ms=self._duration_ms(started_at),
                response=response,
                raw_text=raw_text,
                error=str(exc),
            )
            return self._move_review_fallback(
                target_move,
                f"模型调用失败：{exc}",
                raw_text,
                katago_reference,
            )

    def _invoke_or_fallback(self, game, board, legal_candidates, intent):
        """功能：执行模型调用并在失败时兜底。

        入参：
        - game：当前棋局响应字典。
        - board：当前棋盘二维数组。
        - legal_candidates：合法候选点列表。
        - intent：play 表示真实落子，hint 表示支招。
        出参：AI 决策字典。
        """
        messages = self._messages(game, board, legal_candidates, intent)
        started_at = time.perf_counter()
        if not self.api_key:
            self._log_ai_call(
                game=game,
                intent=intent,
                messages=messages,
                status="skipped",
                duration_ms=self._duration_ms(started_at),
                error=f"未配置 {self.api_key_name}。",
                legal_candidate_count=len(legal_candidates),
            )
            return self._fallback(game, board, legal_candidates, f"未配置 {self.api_key_name}。")

        raw_text = None
        response = None
        try:
            client = self._chat_client()
            response = client.invoke(messages)
            raw_text = getattr(response, "content", response)
            parsed = parse_ai_decision_text(raw_text)
            if not parsed.get("move"):
                self._log_ai_call(
                    game=game,
                    intent=intent,
                    messages=messages,
                    status="fallback",
                    duration_ms=self._duration_ms(started_at),
                    response=response,
                    raw_text=raw_text,
                    parsed=parsed,
                    error="模型返回中未解析到 move。",
                    legal_candidate_count=len(legal_candidates),
                )
                return self._fallback(game, board, legal_candidates, "模型返回中未解析到 move。", raw_text)

            self._log_ai_call(
                game=game,
                intent=intent,
                messages=messages,
                status="ok",
                duration_ms=self._duration_ms(started_at),
                response=response,
                raw_text=raw_text,
                parsed=parsed,
                legal_candidate_count=len(legal_candidates),
            )
            return {
                "move": parsed["move"],
                "reason": parsed.get("reason") or "模型给出了候选点，但没有附加理由。",
                "status": "ok",
                "provider": self.provider,
                "model": self.model,
                "raw_text": str(raw_text),
                "created_at": now_iso(),
            }
        except Exception as exc:
            self._log_ai_call(
                game=game,
                intent=intent,
                messages=messages,
                status="error",
                duration_ms=self._duration_ms(started_at),
                response=response,
                raw_text=raw_text,
                error=str(exc),
                legal_candidate_count=len(legal_candidates),
            )
            return self._fallback(game, board, legal_candidates, f"模型调用失败：{exc}")

    def _invoke_position_or_fallback(self, game, board, formal_score, heuristic_estimate):
        """功能：执行形势判断模型调用并在失败时兜底。

        入参：
        - game：当前棋局响应字典。
        - board：当前棋盘二维数组。
        - formal_score：规则计分参考结果。
        - heuristic_estimate：后端启发式估算。
        出参：形势判断字典。
        """
        messages = self._position_messages(game, board, formal_score, heuristic_estimate)
        started_at = time.perf_counter()
        if not self.api_key:
            self._log_ai_call(
                game=game,
                intent="position",
                messages=messages,
                status="skipped",
                duration_ms=self._duration_ms(started_at),
                error=f"未配置 {self.api_key_name}。",
            )
            return self._position_fallback(game, formal_score, heuristic_estimate, f"未配置 {self.api_key_name}。")

        raw_text = None
        response = None
        try:
            client = self._chat_client()
            response = self._invoke_model_with_deadline(
                client,
                messages,
                self.position_timeout_seconds,
                "AI形势判断",
            )
            raw_text = getattr(response, "content", response)
            parsed = parse_ai_position_text(raw_text)
            if not parsed:
                self._log_ai_call(
                    game=game,
                    intent="position",
                    messages=messages,
                    status="fallback",
                    duration_ms=self._duration_ms(started_at),
                    response=response,
                    raw_text=raw_text,
                    parsed=parsed,
                    error="模型返回中未解析到形势判断 JSON。",
                )
                return self._position_fallback(
                    game,
                    formal_score,
                    heuristic_estimate,
                    "模型返回中未解析到形势判断 JSON。",
                    raw_text=raw_text,
                )

            result = self._position_result_from_parsed(
                game,
                board,
                formal_score,
                heuristic_estimate,
                parsed,
                raw_text,
            )
            self._log_ai_call(
                game=game,
                intent="position",
                messages=messages,
                status="ok",
                duration_ms=self._duration_ms(started_at),
                response=response,
                raw_text=raw_text,
                parsed=parsed,
            )
            return result
        except Exception as exc:
            self._log_ai_call(
                game=game,
                intent="position",
                messages=messages,
                status="error",
                duration_ms=self._duration_ms(started_at),
                response=response,
                raw_text=raw_text,
                error=str(exc),
            )
            return self._position_fallback(
                game,
                formal_score,
                heuristic_estimate,
                f"模型调用失败：{exc}",
                raw_text=raw_text,
            )

    def _chat_client(self):
        """功能：创建 LangChain ChatOpenAI 客户端。

        入参：无。
        出参：ChatOpenAI 实例。
        """
        try:
            from langchain_openai import ChatOpenAI
        except Exception as exc:
            raise RuntimeError("未安装 langchain-openai 或其依赖不可用。") from exc

        try:
            return ChatOpenAI(
                api_key=self.api_key,
                base_url=self.base_url,
                model=self.model,
                temperature=0.2,
                timeout=self.timeout_seconds,
            )
        except TypeError:
            return ChatOpenAI(
                openai_api_key=self.api_key,
                openai_api_base=self.base_url,
                model_name=self.model,
                temperature=0.2,
                request_timeout=self.timeout_seconds,
            )

    def _invoke_model_with_deadline(self, client, messages, timeout_seconds, timeout_label="AI调用"):
        """功能：在独立线程中调用模型，并为 HTTP 接口提供硬超时保护。

        入参：
        - client：LangChain ChatOpenAI 客户端。
        - messages：发送给模型的消息列表。
        - timeout_seconds：最多等待秒数。
        - timeout_label：超时错误里展示的调用场景，例如 AI单手复盘、AI形势判断。
        出参：模型响应对象。

        主要流程：
        1. 把可能长时间阻塞的 client.invoke 放入后台线程。
        2. 主请求线程只等待 timeout_seconds 秒。
        3. 超时后抛出 TimeoutError，让上层记录日志并按对应场景返回兜底结果。
        """
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="go-position-ai")
        future = executor.submit(client.invoke, messages)
        try:
            return future.result(timeout=timeout_seconds)
        except FutureTimeoutError as exc:
            future.cancel()
            raise TimeoutError(f"{timeout_label}超过 {timeout_seconds} 秒未返回。") from exc
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

    def _messages(self, game, board, legal_candidates, intent):
        """功能：构造专业围棋对弈提示词。

        入参：
        - game：当前棋局响应字典。
        - board：当前棋盘二维数组。
        - legal_candidates：合法候选点列表。
        - intent：play 或 hint。
        出参：LangChain 消息列表。
        """
        ai_color = game.get("next_color")
        player_color = game.get("player_color") or "black"
        recent_moves = [
            f"{move.get('number')}. {color_name(move.get('color'))} {move.get('coord') or 'PASS'}"
            for move in (game.get("moves") or [])[-24:]
        ]
        candidate_text = ", ".join(candidate["coord"] for candidate in legal_candidates)
        board_text = self._board_text(board)
        intent_text = "直接落子" if intent == "play" else "给玩家支招"

        system_prompt = (
            "你是一位严谨的职业围棋教练，同时也是当前对局中的 AI 对手。"
            "你需要用中文交流，并遵守中国规则、19路棋盘和简单劫。"
            "你必须只从用户给出的合法候选点中选择一个坐标；除非明显已经终局，否则不要轻易 PASS。"
            "你不是 KataGo，但要采用围棋教练的思路：优先考虑角、边、势力、厚薄、急所、攻防方向、"
            "大场价值、棋形效率和对上一手的回应。"
            "输出必须是单行 JSON，不要 Markdown，不要代码块，格式为："
            "{\"move\":\"D16\",\"reason\":\"中文简短理由\"}。"
        )
        user_prompt = (
            f"任务：{intent_text}。\n"
            f"AI 执{color_name(ai_color)}，玩家执{color_name(player_color)}。\n"
            f"当前手数：{len(game.get('moves') or [])}，贴目：{game.get('komi')}。\n"
            f"最近手顺：{'；'.join(recent_moves) if recent_moves else '无'}。\n"
            f"棋盘：每行从 19 路到 1 路，X=黑，O=白，.=空。\n{board_text}\n"
            f"合法候选点：{candidate_text or '无'}。\n"
            "请选择一步，并用一句中文说明这步的战术意图、全局价值，或对玩家上一手的评价。"
        )
        return [("system", system_prompt), ("human", user_prompt)]

    def _position_messages(self, game, board, formal_score, heuristic_estimate):
        """功能：构造专业围棋形势判断提示词。

        入参：
        - game：当前棋局响应字典。
        - board：当前棋盘二维数组。
        - formal_score：规则计分参考结果。
        - heuristic_estimate：后端启发式归属估算。
        出参：LangChain 消息列表。
        """
        recent_moves = [
            f"{move.get('number')}. {color_name(move.get('color'))} {move.get('coord') or 'PASS'}"
            for move in (game.get("moves") or [])[-30:]
        ]
        formal_summary = self._compact_formal_score_summary(formal_score)
        heuristic_black = self._ownership_coord_text(heuristic_estimate, "black")
        heuristic_white = self._ownership_coord_text(heuristic_estimate, "white")
        system_prompt = (
            "你是一位职业围棋形势判断教练。请基于当前 19 路棋盘、中国规则数子口径、贴目和最近手顺，"
            "给出中文形势判断。你可以参考系统提供的后端启发式归属点，但需要像教练一样说明厚薄、实地、"
            "攻防方向和领先原因。输出必须是单行 JSON，不要 Markdown，不要代码块。"
        )
        user_prompt = (
            "请返回如下 JSON 字段："
            "{\"commentary\":\"中文短评\","
            "\"black_ownership\":[\"黑方占领的全部空点坐标\"],"
            "\"white_ownership\":[\"白方占领的全部空点坐标\"],"
            "\"estimated_territory\":{\"black\":0,\"white\":0},"
            "\"estimated_count\":{\"black\":0,\"white\":0},"
            "\"lead\":{\"color\":\"black|white|null\",\"stones\":0,\"points\":0}}。\n"
            "black_ownership 和 white_ownership 必须填写你判断归属的完整空点坐标列表，不是示例字段，"
            "不要只返回一两个点；不确定时请沿用后端候选归属点。\n"
            f"当前手数：{len(game.get('moves') or [])}，贴目：{game.get('komi')}，规则：{game.get('rule_set')}。\n"
            f"最近手顺：{'；'.join(recent_moves) if recent_moves else '无'}。\n"
            f"正式规则计分摘要：{json.dumps(formal_summary, ensure_ascii=False)}。\n"
            f"后端候选归属：黑方 {heuristic_black or '无'}；白方 {heuristic_white or '无'}。\n"
            f"棋盘：每行从 19 路到 1 路，X=黑，O=白，.=空。\n{self._board_text(board)}"
        )
        return [("system", system_prompt), ("human", user_prompt)]

    def _move_review_messages(self, game, before_board, after_board, target_move, context_moves, katago_reference):
        """功能：构造单手复盘提示词。

        入参：
        - game：当前棋局响应字典。
        - before_board：目标手落子前棋盘。
        - after_board：目标手落子后棋盘。
        - target_move：目标落子记录。
        - context_moves：目标手之前到目标手的上下文手顺。
        - katago_reference：可选 KataGo 分析参考。
        出参：LangChain 消息列表。

        主要流程：
        1. 明确要求模型只评价目标这一手，不展开整盘长评。
        2. 提供落子前后棋盘、最近手顺和目标手基本信息。
        3. 如果有 KataGo 参考，则让模型基于推荐点、胜率和目差解释优劣。
        """
        target_text = self._move_review_move_text(target_move)
        recent_moves = [
            f"{move.get('number')}. {color_name(move.get('color'))} {self._move_review_move_text(move)}"
            for move in (context_moves or [])[-18:]
        ]
        system_prompt = (
            "你是一位职业围棋复盘老师，正在做“单手复盘”。"
            "请只分析用户指定的这一手，不要把整盘棋从头讲起，也不要编造没有依据的胜率。"
            "如果 KataGo 参考存在，请把它当作强棋力参考，并优先围绕首选点、实战点、胜率损失、目差损失和 PV 变化图讲解。"
            "评判这手优劣时必须优先使用 KataGo参考.comparison_to_best、actual_result_from_target_color_perspective 和 problem_reference；"
            "after_root 是落子后下一手方视角的原始值，不能直接当成目标落子方收益。"
            "如果 suggested_quality 为 bad 或 questionable，必须按问题手讲，不要把目标手夸成妙手；"
            "如果实战点进入推荐列表，请说明它的排名和与首选点的差距。"
            "输出必须是单行 JSON，不要 Markdown，不要代码块。"
        )
        user_prompt = (
            "请返回如下 JSON 字段："
            "{\"commentary\":\"120到240字中文讲解\","
            "\"summary\":\"一句话总结\","
            "\"quality\":\"good|normal|questionable|bad|tesuji|unknown\","
            "\"teaching_points\":[\"最多3条要点\"],"
            "\"next_focus\":\"下一步关注方向\"}。\n"
            f"规则：{game.get('rule_set') or 'chinese'}，贴目：{game.get('komi')}。\n"
            f"目标手：第 {target_move.get('number')} 手，{color_name(target_move.get('color'))} {target_text}。\n"
            f"该手已有人工/SGF讲解：{target_move.get('comment') or '无'}。\n"
            f"最近手顺：{'；'.join(recent_moves) if recent_moves else '无'}。\n"
            f"KataGo参考：{json.dumps(self._compact_katago_reference(katago_reference, target_move), ensure_ascii=False)}。\n"
            f"落子前棋盘：每行从 19 路到 1 路，X=黑，O=白，.=空。\n{self._board_text(before_board)}\n"
            f"落子后棋盘：每行从 19 路到 1 路，X=黑，O=白，.=空。\n{self._board_text(after_board)}\n"
            "讲解重点：先给出 KataGo 数据结论，再解释这手的局部形状、方向、攻防价值、与推荐变化的差异，以及下一手应该关注什么。"
        )
        return [("system", system_prompt), ("human", user_prompt)]

    def _compact_katago_reference(self, katago_reference, target_move):
        """功能：压缩单手复盘中提供给 LLM 的 KataGo 参考。

        入参：
        - katago_reference：应用层生成的 KataGo 分析参考。
        - target_move：目标落子记录。
        出参：适合进入提示词的精简字典。
        """
        if not isinstance(katago_reference, dict) or katago_reference.get("status") == "unavailable":
            return {"available": False, "reason": (katago_reference or {}).get("reason")}

        before = katago_reference.get("before") or {}
        after = katago_reference.get("after") or {}
        problem_reference = katago_reference.get("problem_reference") or {}
        recommendations = before.get("recommendations") or []
        target_coord = str(target_move.get("coord") or "").upper()
        target_rank = None
        target_info = None
        for index, item in enumerate(recommendations, start=1):
            if str(item.get("move") or "").upper() == target_coord:
                target_rank = index
                target_info = item
                break
        before_root = before.get("root") or {}
        after_root = after.get("root") or {}
        best = recommendations[0] if recommendations else {}
        best_winrate = self._number_or_none(best.get("winrate_percent"))
        best_score = self._number_or_none(best.get("score_lead"))
        after_winrate = self._number_or_none(after_root.get("winrate_percent"))
        after_score = self._number_or_none(after_root.get("score_lead"))
        converted_after_winrate = self._rounded_number(100 - after_winrate) if after_winrate is not None else None
        converted_after_score = self._rounded_number(-after_score) if after_score is not None else None
        actual_winrate = self._number_or_none((target_info or {}).get("winrate_percent"))
        actual_score = self._number_or_none((target_info or {}).get("score_lead"))
        actual_source = "before_top_recommendations" if target_info else "converted_from_after_root_opponent_to_move"
        if actual_winrate is None:
            actual_winrate = converted_after_winrate
            actual_source = "converted_from_after_root_opponent_to_move"
        if actual_score is None:
            actual_score = converted_after_score
            actual_source = "converted_from_after_root_opponent_to_move"
        winrate_loss = self._positive_loss(best_winrate, actual_winrate)
        score_loss = self._positive_loss(best_score, actual_score)
        suggested_quality = self._suggested_move_quality(
            target_rank=target_rank,
            winrate_loss=winrate_loss,
            score_loss=score_loss,
        )
        if problem_reference.get("severity") == "blunder":
            suggested_quality = "bad"
        elif problem_reference.get("severity") in {"mistake", "inaccuracy", "question"} and suggested_quality == "normal":
            suggested_quality = "questionable"
        return {
            "available": True,
            "provider": katago_reference.get("provider"),
            "model": katago_reference.get("model"),
            "target": katago_reference.get("target") or {
                "number": target_move.get("number"),
                "color": target_move.get("color"),
                "coord": target_coord,
            },
            "target_rank_before_move": target_rank,
            "target_move_info": target_info,
            "before_root": before_root,
            "after_root": after_root,
            "actual_result_from_target_color_perspective": {
                "winrate_percent": actual_winrate,
                "score_lead": actual_score,
                "source": actual_source,
                "converted_from_after_root": {
                    "winrate_percent": converted_after_winrate,
                    "score_lead": converted_after_score,
                },
            },
            "comparison_to_best": {
                "best_move": best.get("move"),
                "actual_move": target_coord,
                "actual_in_top_recommendations": target_rank is not None,
                "actual_rank": target_rank,
                "actual_source": actual_source,
                "best_winrate_percent": best_winrate,
                "actual_winrate_percent": actual_winrate,
                "winrate_loss_percent": winrate_loss,
                "best_score_lead": best_score,
                "actual_score_lead": actual_score,
                "score_loss": score_loss,
                "best_visits": best.get("visits"),
                "actual_visits": (target_info or {}).get("visits"),
                "best_pv": (best.get("pv") or [])[:10],
                "actual_pv": ((target_info or {}).get("pv") or [])[:10],
                "suggested_quality": suggested_quality,
                "problem_severity": problem_reference.get("severity"),
                "problem_severity_label": problem_reference.get("severity_label"),
                "mistake_type": problem_reference.get("mistake_type"),
                "mistake_type_label": problem_reference.get("mistake_type_label"),
                "problem_reason": problem_reference.get("reason"),
            },
            "top_recommendations_before_move": [
                {
                    "rank": index,
                    "move": item.get("move"),
                    "visits": item.get("visits"),
                    "winrate_percent": item.get("winrate_percent"),
                    "score_lead": item.get("score_lead"),
                    "pv": (item.get("pv") or [])[:8],
                }
                for index, item in enumerate(recommendations[:5], start=1)
            ],
            "problem_reference": {
                key: problem_reference.get(key)
                for key in (
                    "severity",
                    "severity_label",
                    "mistake_type",
                    "mistake_type_label",
                    "mistake_type_reason",
                    "reason",
                    "best_move",
                    "actual_move",
                    "score_loss",
                    "winrate_loss",
                )
                if problem_reference.get(key) is not None
            },
            "note": (
                "before_root 和 top_recommendations_before_move 是目标落子方行棋前视角；"
                "after_root 是落子后下一手方视角的原始值，评价目标手时请使用 "
                "actual_result_from_target_color_perspective、comparison_to_best 和 problem_reference。"
            ),
        }

    def _number_or_none(self, value):
        """功能：把可能为空或字符串形式的数字转为 float。

        入参：
        - value：任意值，通常来自 KataGo 结构化字段。
        出参：float；无法转换时返回 None。
        """
        if value is None:
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def _rounded_number(self, value, digits=2):
        """功能：按指定精度四舍五入数值。

        入参：
        - value：待处理数值。
        - digits：保留小数位数。
        出参：round 后的数值；输入无效时返回 None。
        """
        number = self._number_or_none(value)
        return round(number, digits) if number is not None else None

    def _positive_loss(self, best_value, actual_value):
        """功能：计算实战手相对 KataGo 首选点的正向损失。

        入参：
        - best_value：首选点指标。
        - actual_value：实战点指标。
        出参：非负损失值；任一输入缺失时返回 None。
        """
        if best_value is None or actual_value is None:
            return None
        return round(max(0.0, best_value - actual_value), 2)

    def _suggested_move_quality(self, target_rank, winrate_loss, score_loss):
        """功能：根据 KataGo 损失给 LLM 一个优劣方向提示。

        入参：
        - target_rank：实战手在推荐点中的排名；None 表示不在 TopN。
        - winrate_loss：胜率损失百分比。
        - score_loss：目差损失。
        出参：good、normal、questionable、bad 或 unknown。
        """
        if target_rank == 1:
            return "good"
        if (score_loss is not None and score_loss >= 5) or (winrate_loss is not None and winrate_loss >= 12):
            return "bad"
        if (score_loss is not None and score_loss >= 1.5) or (winrate_loss is not None and winrate_loss >= 5):
            return "questionable"
        if target_rank is None:
            return "questionable"
        return "normal"

    def _move_review_result_from_parsed(self, target_move, parsed, raw_text):
        """功能：把单手复盘模型 JSON 转换为前端结构。

        入参：
        - target_move：目标落子记录。
        - parsed：模型 JSON 解析结果。
        - raw_text：模型原始文本。
        出参：单手复盘结果字典。
        """
        teaching_points = parsed.get("teaching_points") or parsed.get("points") or []
        if isinstance(teaching_points, str):
            teaching_points = [teaching_points]
        if not isinstance(teaching_points, list):
            teaching_points = []
        quality = str(parsed.get("quality") or "unknown")
        if quality not in {"good", "normal", "questionable", "bad", "tesuji", "unknown"}:
            quality = "unknown"
        return {
            "status": "ok",
            "provider": self.provider,
            "model": self.model,
            "move": {
                "number": target_move.get("number"),
                "color": target_move.get("color"),
                "coord": target_move.get("coord"),
                "is_pass": bool(target_move.get("is_pass")),
                "is_resign": bool(target_move.get("is_resign")),
            },
            "commentary": str(parsed.get("commentary") or "").strip(),
            "summary": str(parsed.get("summary") or "").strip(),
            "quality": quality,
            "teaching_points": [str(item) for item in teaching_points[:3]],
            "next_focus": str(parsed.get("next_focus") or "").strip(),
            "raw_text": str(raw_text),
            "created_at": now_iso(),
        }

    def _move_review_fallback(self, target_move, reason, raw_text=None, katago_reference=None):
        """功能：单手复盘模型不可用时生成兜底讲解。

        入参：
        - target_move：目标落子记录。
        - reason：回退原因。
        - raw_text：可选模型原始文本。
        - katago_reference：可选 KataGo 分析参考，用于兜底时仍给出数据化复盘。
        出参：单手复盘兜底字典。
        """
        move_text = self._move_review_move_text(target_move)
        compact = self._compact_katago_reference(katago_reference, target_move)
        quality = "unknown"
        teaching_points = ["比较本手与 KataGo 首选点的方向差异。"]
        next_focus = "观察本手之后双方的急所和形状弱点。"
        if compact.get("available"):
            comparison = compact.get("comparison_to_best") or {}
            best_move = comparison.get("best_move") or "未知"
            actual_move = comparison.get("actual_move") or move_text
            winrate_loss = comparison.get("winrate_loss_percent")
            score_loss = comparison.get("score_loss")
            actual_rank = comparison.get("actual_rank")
            suggested_quality = comparison.get("suggested_quality") or "unknown"
            quality = suggested_quality if suggested_quality in {"good", "normal", "questionable", "bad"} else "unknown"
            loss_parts = []
            if winrate_loss is not None:
                loss_parts.append(f"胜率差约 {float(winrate_loss):.1f}%")
            if score_loss is not None:
                loss_parts.append(f"目差约 {float(score_loss):.1f} 目")
            rank_text = f"实战点在候选中排第 {actual_rank}。" if actual_rank else "实战点未进入当前 TopN 候选。"
            best_pv = comparison.get("best_pv") or []
            pv_text = f"首选变化参考：{' -> '.join(best_pv[:6])}。" if best_pv else ""
            problem_reason = comparison.get("problem_reason") or ""
            quality_text = "这手需要按问题手复核。" if quality in {"bad", "questionable"} else "这手整体接近可行选择。"
            commentary = (
                f"AI讲解暂时不可用，先基于 KataGo 数据给出复盘："
                f"{color_name(target_move.get('color'))}第 {target_move.get('number')} 手为 {move_text}。"
                f"KataGo 首选 {best_move}，实战为 {actual_move}，{rank_text}"
                f"{'；'.join(loss_parts) + '。' if loss_parts else ''}"
                f"{quality_text}{problem_reason}{pv_text}"
                f"回退原因：{reason}"
            )
            teaching_points = [
                f"先比较实战 {actual_move} 与首选 {best_move} 的方向。",
                "重点看胜率损失和目差损失是否来自局部攻防或全局大场。",
            ]
            if best_pv:
                teaching_points.append("按首选变化图在棋盘上摆一遍，观察双方最佳应对。")
            next_focus = "优先复盘 KataGo 首选点的 PV，以及实战后对手最强应对。"
        else:
            commentary = (
                f"AI讲解暂时不可用，先给出基础说明："
                f"{color_name(target_move.get('color'))}第 {target_move.get('number')} 手为 {move_text}。"
                f"建议结合左侧 KataGo 推荐点，看这手是否兼顾局部形状、先手价值和全局方向。"
                f"回退原因：{reason}"
            )
        result = {
            "status": "fallback",
            "provider": self.provider,
            "fallback_provider": self.fallback_engine.provider,
            "fallback_reason": reason,
            "model": self.model,
            "commentary": commentary,
            "summary": "模型暂不可用，已返回基础讲解。",
            "quality": quality,
            "teaching_points": teaching_points[:3],
            "next_focus": next_focus,
            "created_at": now_iso(),
        }
        if raw_text is not None:
            result["raw_text"] = str(raw_text)
        return result

    def _move_review_move_text(self, move):
        """功能：把落子记录转换为单手复盘中的显示文本。

        入参：
        - move：落子记录。
        出参：坐标、停一手、认输或未知。
        """
        if move.get("is_resign"):
            return "认输"
        if move.get("is_pass"):
            return "停一手"
        return move.get("coord") or "未知坐标"

    def _compact_formal_score_summary(self, formal_score):
        """功能：把正式计分结果压缩为适合发送给模型的摘要。

        入参：
        - formal_score：领域层 score_game 返回的完整计分结果。
        出参：只包含关键数值和少量坐标的字典。

        主要流程：
        1. 保留规则、贴目、棋子数、面积数、胜负和领先差这些模型判断需要的字段。
        2. 只把归属空点转成坐标数组，不携带内部 x/y/kind 大对象。
        3. 丢弃单官、公气、双活棋串等大数组，避免提示词过长导致接口超时。
        """
        details = formal_score.get("details") or {}
        territory_points = details.get("territory_points") or {}
        return {
            "rule_set": details.get("rule_set"),
            "method": details.get("method"),
            "board_size": details.get("board_size"),
            "komi": details.get("komi"),
            "stones": details.get("stones"),
            "territory": details.get("territory"),
            "territory_points": {
                "black": self._coords_from_points(territory_points.get("black")),
                "white": self._coords_from_points(territory_points.get("white")),
            },
            "neutral_points": details.get("neutral_points"),
            "area": details.get("area"),
            "count": details.get("count", details.get("chinese_count")),
            "score": details.get("score"),
            "winner": details.get("winner"),
            "margin": details.get("margin"),
            "lead": details.get("lead"),
            "note": details.get("note"),
        }

    def _coords_from_points(self, points):
        """功能：从点对象列表中提取坐标文本。

        入参：
        - points：包含 coord 或 x/y 的点对象列表。
        出参：坐标字符串列表；无法识别的点会被忽略。
        """
        coords = []
        for point in points or []:
            if not isinstance(point, dict):
                continue
            coord = point.get("coord")
            if coord:
                coords.append(str(coord))
                continue
            x = point.get("x")
            y = point.get("y")
            if isinstance(x, int) and isinstance(y, int) and 0 <= x < BOARD_SIZE and 0 <= y < BOARD_SIZE:
                coords.append(coordinate(x, y))
        return coords

    def _position_result_from_parsed(self, game, board, formal_score, heuristic_estimate, parsed, raw_text):
        """功能：把模型 JSON 转换为前端形势判断结构。

        入参：
        - game：当前棋局响应字典。
        - board：当前棋盘二维数组。
        - formal_score：规则计分参考结果。
        - heuristic_estimate：后端启发式估算。
        - parsed：模型 JSON 解析结果。
        - raw_text：模型原始文本。
        出参：形势判断字典。
        """
        parsed_ownership_points = self._ownership_points_from_parsed(parsed, board)
        ownership_points = self._ownership_points_or_heuristic(parsed_ownership_points, heuristic_estimate)
        parsed_territory = self._count_pair_from_value(
            parsed.get("estimated_territory") or parsed.get("territory")
        )
        ownership_territory = {
            "black": len(ownership_points.get("black") or []),
            "white": len(ownership_points.get("white") or []),
        }
        estimated_territory = parsed_territory or ownership_territory or heuristic_estimate["estimated_territory"]
        parsed_count = self._count_pair_from_value(parsed.get("estimated_count") or parsed.get("score"))
        stones = heuristic_estimate.get("stones") or {"black": 0, "white": 0}
        estimated_count = parsed_count or {
            "black": stones.get("black", 0) + estimated_territory.get("black", 0),
            "white": stones.get("white", 0) + estimated_territory.get("white", 0),
        }
        lead = self._lead_from_parsed(parsed, estimated_count, game.get("komi"))
        commentary = (
            parsed.get("commentary")
            or parsed.get("analysis")
            or parsed.get("reason")
            or "AI 已返回形势判断，但未附加中文短评。"
        )
        formal_details = formal_score["details"]
        return {
            "status": "ok",
            "provider": self.provider,
            "model": self.model,
            "prompt": "形势判断提示词已写入 backend/log 的 AI 调用日志。",
            "commentary": str(commentary),
            "ownership_points": ownership_points,
            "estimated_territory": estimated_territory,
            "estimated_count": estimated_count,
            "lead": lead,
            "formal_score": formal_details["score"],
            "formal_count": formal_details.get("count", formal_details.get("chinese_count")),
            "raw_text": str(raw_text),
            "created_at": now_iso(),
        }

    def _ownership_points_or_heuristic(self, parsed_ownership_points, heuristic_estimate):
        """功能：在模型归属点过少时回退到后端候选归属点。

        入参：
        - parsed_ownership_points：模型返回并规范化后的归属点。
        - heuristic_estimate：后端启发式形势估算。
        出参：用于前端渲染黑白小方块的归属点字典。

        主要流程：
        1. 如果模型没有返回有效归属点，直接使用启发式结果。
        2. 如果模型只返回极少数点，而候选归属明显更多，认为模型误把示例当成答案。
        3. 其余情况下保留模型返回结果。
        """
        heuristic_points = heuristic_estimate.get("ownership_points") or {"black": [], "white": []}
        if not parsed_ownership_points:
            return heuristic_points

        parsed_total = len(parsed_ownership_points.get("black") or []) + len(parsed_ownership_points.get("white") or [])
        heuristic_total = len(heuristic_points.get("black") or []) + len(heuristic_points.get("white") or [])
        sparse_threshold = max(6, int(heuristic_total * 0.15))
        if heuristic_total > 0 and parsed_total < sparse_threshold:
            return heuristic_points
        return parsed_ownership_points

    def _position_fallback(self, game, formal_score, heuristic_estimate, reason, raw_text=None):
        """功能：真实形势判断失败时回退到启发式估算。

        入参：
        - game：当前棋局响应字典。
        - formal_score：规则计分参考结果。
        - heuristic_estimate：后端启发式估算。
        - reason：回退原因。
        - raw_text：可选模型原始输出。
        出参：形势判断字典。
        """
        fallback = self.fallback_engine.judge_position(game, None, formal_score, heuristic_estimate)
        fallback.update(
            {
                "status": "fallback",
                "provider": self.provider,
                "fallback_provider": self.fallback_engine.provider,
                "fallback_reason": reason,
                "commentary": f"{fallback['commentary']}（AI 形势判断回退：{reason}）",
            }
        )
        if raw_text is not None:
            fallback["raw_text"] = str(raw_text)
        return fallback

    def _ownership_coord_text(self, heuristic_estimate, color):
        """功能：把候选归属点压缩为坐标文本。

        入参：
        - heuristic_estimate：后端启发式估算。
        - color：black 或 white。
        出参：逗号分隔坐标字符串。
        """
        points = heuristic_estimate.get("ownership_points", {}).get(color) or []
        return ",".join(point.get("coord", "") for point in points if point.get("coord"))

    def _ownership_points_from_parsed(self, parsed, board):
        """功能：从模型 JSON 中读取归属点并转换为前端标记。

        入参：
        - parsed：模型 JSON 字典。
        - board：当前棋盘，用于过滤非空点。
        出参：包含 black、white 两组点的字典；没有有效点时返回 None。
        """
        source = parsed.get("ownership_points") if isinstance(parsed.get("ownership_points"), dict) else parsed
        result = {"black": [], "white": []}
        seen = set()

        for color in ("black", "white"):
            raw_points = (
                source.get(color)
                or source.get(f"{color}_ownership")
                or source.get(f"{color}_points")
                or []
            )
            for item in raw_points:
                point = self._ownership_point_from_item(item, color, board)
                if not point:
                    continue
                key = (point["x"], point["y"])
                if key in seen:
                    continue
                seen.add(key)
                result[color].append(point)

        if not result["black"] and not result["white"]:
            return None
        return result

    def _ownership_point_from_item(self, item, color, board):
        """功能：规范化单个模型归属点。

        入参：
        - item：字符串坐标或包含 x/y/coord 的字典。
        - color：归属颜色。
        - board：当前棋盘，用于过滤已有棋子。
        出参：归属点字典；无效时返回 None。
        """
        confidence = 0.65
        if isinstance(item, dict):
            x = item.get("x")
            y = item.get("y")
            confidence = item.get("confidence", confidence)
            if not isinstance(x, int) or not isinstance(y, int):
                point = point_from_coord_text(item.get("coord"))
                if not point:
                    return None
                x, y = point
        else:
            point = point_from_coord_text(item)
            if not point:
                return None
            x, y = point

        if x < 0 or x >= BOARD_SIZE or y < 0 or y >= BOARD_SIZE:
            return None
        if board and board[y][x] is not None:
            return None
        return {
            "x": x,
            "y": y,
            "coord": coordinate(x, y),
            "color": color,
            "confidence": float(confidence) if isinstance(confidence, (int, float)) else 0.65,
            "source": "ai",
        }

    def _count_pair_from_value(self, value):
        """功能：规范化模型返回的黑白数量。

        入参：
        - value：可能包含 black/white 的字典。
        出参：包含 black、white 的数字字典；无效时返回 None。
        """
        if not isinstance(value, dict):
            return None
        if "black" not in value or "white" not in value:
            return None
        try:
            return {
                "black": float(value["black"]),
                "white": float(value["white"]),
            }
        except (TypeError, ValueError):
            return None

    def _lead_from_parsed(self, parsed, estimated_count, komi):
        """功能：规范化模型返回的领先方。

        入参：
        - parsed：模型 JSON 字典。
        - estimated_count：估算子数字典。
        - komi：贴目。
        出参：领先信息字典。
        """
        raw_lead = parsed.get("lead") if isinstance(parsed.get("lead"), dict) else {}
        raw_color = raw_lead.get("color", parsed.get("lead_color"))
        color = str(raw_color).lower() if raw_color is not None else None
        if color in {"黑", "黑棋"}:
            color = "black"
        if color in {"白", "白棋"}:
            color = "white"
        if color in {"none", "null", "jigo", "draw", "balanced", "平", "持平"}:
            color = None
        if color not in {"black", "white", None}:
            color = None

        raw_stones = raw_lead.get("stones", raw_lead.get("margin", parsed.get("lead_margin_stones")))
        try:
            stones = abs(float(raw_stones))
        except (TypeError, ValueError):
            stones = None

        if color is not None and stones is not None:
            try:
                points = float(raw_lead.get("points", round(stones * 2, 1)))
            except (TypeError, ValueError):
                points = round(stones * 2, 1)
            return {
                "color": color,
                "stones": stones,
                "points": points,
                "target": (BOARD_SIZE * BOARD_SIZE) / 2,
                "compensation_stones": float(komi or 0) / 2,
            }
        return chinese_count_lead(estimated_count.get("black", 0), komi)

    def _board_text(self, board):
        """功能：把棋盘转换为 LLM 易读的文本。

        入参：
        - board：二维数组棋盘。
        出参：棋盘文本，每行包含路数和 19 个点。
        """
        lines = []
        for y, row in enumerate(board):
            line = "".join("X" if cell == "black" else "O" if cell == "white" else "." for cell in row)
            lines.append(f"{BOARD_SIZE - y:02d} {line}")
        lines.append("   " + "".join(LETTERS))
        return "\n".join(lines)

    def _fallback(self, game, board, legal_candidates, reason, raw_text=None):
        """功能：在真实模型不可用时回退到随机合法点。

        入参：
        - game：当前棋局响应字典。
        - board：当前棋盘二维数组。
        - legal_candidates：合法候选点列表。
        - reason：回退原因。
        - raw_text：可选模型原始输出。
        出参：AI 决策字典，status 为 fallback。
        """
        decision = self.fallback_engine.choose_move(game, board, legal_candidates)
        decision.update(
            {
                "status": "fallback",
                "provider": self.provider,
                "fallback_provider": self.fallback_engine.provider,
                "fallback_reason": reason,
            }
        )
        if raw_text is not None:
            decision["raw_text"] = str(raw_text)
        return decision

    def _duration_ms(self, started_at):
        """功能：计算模型调用耗时毫秒数。

        入参：
        - started_at：time.perf_counter 返回的开始时间。
        出参：非负整数毫秒。
        """
        return max(0, int((time.perf_counter() - started_at) * 1000))

    def _token_usage(self, response):
        """功能：从 LangChain 响应中提取 token 消耗。

        入参：
        - response：LangChain AIMessage 或兼容响应对象。
        出参：字典，包含 input/output/total 或 provider 原始 token_usage；没有时返回空字典。
        """
        if response is None:
            return {}
        usage_metadata = getattr(response, "usage_metadata", None)
        response_metadata = getattr(response, "response_metadata", None) or {}
        token_usage = {}
        if isinstance(response_metadata, dict):
            token_usage = response_metadata.get("token_usage") or response_metadata.get("usage") or {}
        return {
            "usage_metadata": usage_metadata or {},
            "token_usage": token_usage or {},
        }

    def _response_metadata(self, response):
        """功能：提取模型响应元数据。

        入参：
        - response：LangChain AIMessage 或兼容响应对象。
        出参：字典，包含 finish_reason、模型名等可序列化信息。
        """
        if response is None:
            return {}
        metadata = getattr(response, "response_metadata", None)
        return metadata if isinstance(metadata, dict) else {}

    def _log_ai_call(
        self,
        game,
        intent,
        messages,
        status,
        duration_ms,
        response=None,
        raw_text=None,
        parsed=None,
        error=None,
        legal_candidate_count=0,
    ):
        """功能：记录一次 AI 引擎调用或调用失败的审计日志。

        入参：
        - game：当前棋局字典，用于记录 game_id、手数和执棋方。
        - intent：调用意图，play 表示对弈落子，hint 表示 AI 支招。
        - messages：发送给模型的提示词消息。
        - status：调用状态，ok/fallback/error/skipped。
        - duration_ms：本次调用耗时毫秒。
        - response：可选 LangChain 原始响应对象。
        - raw_text：可选模型原始文本返回。
        - parsed：可选解析后的 move/reason。
        - error：可选失败原因。
        - legal_candidate_count：合法候选点数量。
        出参：无；日志写入失败不会影响正常对弈。
        """
        record = {
            "provider": self.provider,
            "model": self.model,
            "base_url": self.base_url,
            "intent": intent,
            "status": status,
            "duration_ms": duration_ms,
            "game_id": game.get("id"),
            "move_count": len(game.get("moves") or []),
            "ai_color": game.get("next_color"),
            "player_color": game.get("player_color") or "black",
            "legal_candidate_count": legal_candidate_count,
            "prompt_messages": serialize_messages(messages),
            "raw_response": str(raw_text) if raw_text is not None else None,
            "parsed_response": parsed or {},
            "token_usage": self._token_usage(response),
            "response_metadata": self._response_metadata(response),
        }
        if error:
            record["error"] = error
        try:
            append_ai_call_log(record)
        except Exception:
            pass


class DeepSeekLangChainGoAiEngine(InternLangChainGoAiEngine):
    """功能：通过 LangChain 调用 DeepSeek 模型的围棋 AI 引擎。"""

    provider = "deepseek-langchain"

    def __init__(
        self,
        api_key=DEEPSEEK_AI_API_KEY,
        base_url=DEEPSEEK_AI_BASE_URL,
        model=DEEPSEEK_AI_MODEL,
        fallback_engine=None,
        timeout_seconds=LLM_TIMEOUT_SECONDS,
        position_timeout_seconds=LLM_POSITION_TIMEOUT_SECONDS,
    ):
        """功能：初始化 DeepSeek LangChain AI 引擎。

        入参：
        - api_key：DeepSeek API key，建议来自 backend/.env 的 DEEPSEEK_AI_API_KEY。
        - base_url：DeepSeek OpenAI 兼容接口地址。
        - model：模型名称，当前默认 deepseek-v4-flash。
        - fallback_engine：真实调用失败时使用的兜底引擎。
        - timeout_seconds：单次模型调用超时时间。
        - position_timeout_seconds：形势判断接口硬等待上限，防止前端一直等待。
        出参：无；初始化实例。
        """
        super().__init__(
            api_key=api_key,
            base_url=base_url,
            model=model,
            fallback_engine=fallback_engine,
            timeout_seconds=timeout_seconds,
            position_timeout_seconds=position_timeout_seconds,
            provider=self.provider,
            api_key_name="DEEPSEEK_AI_API_KEY",
        )


def create_go_ai_engine():
    """功能：根据后端配置文件创建当前使用的围棋 AI 引擎。

    入参：无。
    出参：AI 引擎实例；1 为书生·思客，2 为 DeepSeek，3 为 KataGo，mock 为随机合法点。
    """
    provider = resolve_ai_provider()
    if provider == "mock":
        return RandomGoAiEngine()
    if provider == "katago":
        return KataGoGtpEngine()
    if provider == "deepseek":
        return DeepSeekLangChainGoAiEngine()
    return InternLangChainGoAiEngine()


def create_move_review_engine():
    """功能：创建单手复盘使用的 LLM 讲解引擎。

    入参：无。
    出参：具备 review_move 方法的引擎实例；默认 DeepSeek，便于和 KataGo 对弈引擎解耦。
    """
    provider = resolve_move_review_provider()
    if provider == "mock":
        return RandomGoAiEngine()
    if provider == "intern":
        return InternLangChainGoAiEngine()
    return DeepSeekLangChainGoAiEngine()
