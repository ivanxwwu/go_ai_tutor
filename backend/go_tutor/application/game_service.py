import re
import random
import sqlite3
import time
from datetime import datetime, timezone
from uuid import uuid4

from go_tutor.config import (
    BOARD_SIZE,
    DEFAULT_KO_RULE,
    DEFAULT_RULE_SET,
    LETTERS,
    SUPPORTED_KO_RULES,
    SUPPORTED_RULE_SETS,
)
from go_tutor.domain.rules import (
    board_from_moves,
    board_without_dead_stones,
    clone_board,
    coordinate,
    color_name,
    estimate_position_ownership,
    group_and_liberties,
    handicap_setup_stones,
    is_on_board,
    ko_violation_type,
    next_color_for_game,
    place_stone_and_capture,
    score_game,
)
from go_tutor.domain.sgf import (
    SgfError,
    apply_setup_properties_to_board,
    board_to_setup_stones,
    game_to_sgf,
    game_to_sgf_tree,
    move_from_node,
    node_properties,
    parse_sgf,
    sgf_collection_to_text,
    sgf_collection_with_comment_at_path,
    sgf_collection_with_mainline_comments,
)
from go_tutor.domain.time_control import (
    TimeControlError,
    apply_time_spent,
    initial_time_state,
    normalize_time_control,
    time_state_after_moves,
)


def now_iso():
    """功能：生成当前 UTC 时间的 ISO 8601 字符串。

    入参：无。
    出参：当前时间字符串，用于 created_at、updated_at、ended_at 等字段。
    """
    return datetime.now(timezone.utc).isoformat()


LATEST_PARENT = object()

PROBLEM_TYPE_LABELS = {
    "opening_direction": "布局方向错误",
    "joseki_choice": "定式选择错误",
    "attack_defense_urgent": "攻防急所遗漏",
    "life_and_death": "死活误判",
    "endgame_loss": "官子损失",
    "ko_fight": "劫争判断错误",
}

KATAGO_OWNERSHIP_DISPLAY_THRESHOLD = 0.22
KATAGO_DEAD_STONE_THRESHOLD = 0.6
KATAGO_DEAD_STONE_LIBERTY_THRESHOLD = 0.5


class ApplicationError(Exception):
    """功能：表示应用层可预期的业务错误。"""

    def __init__(self, error, status=409, message=None):
        """功能：创建一个可转换为 HTTP 响应的业务异常。

        入参：
        - error：机器可读错误码。
        - status：建议 HTTP 状态码，默认 409。
        - message：用户可读中文提示，可为空。
        出参：无；初始化异常实例。
        """
        super().__init__(error)
        self.error = error
        self.status = status
        self.message = message

    def to_response(self):
        """功能：把业务异常转换为 JSON 响应体字典。

        入参：无。
        出参：字典，至少包含 error，存在中文提示时包含 message。
        """
        payload = {"error": self.error}
        if self.message:
            payload["message"] = self.message
        return payload


class GameApplicationService:
    """功能：棋局应用服务，编排领域规则、仓储和 AI 点评适配器。"""

    def __init__(
        self,
        repository,
        advisor,
        ai_engine=None,
        analysis_engine=None,
        move_reviewer=None,
        ai_call_logger=None,
    ):
        """功能：注入应用服务依赖。

        入参：
        - repository：棋局仓储，负责 SQLite 持久化。
        - advisor：AI 点评适配器，当前为 mock LangChain 接入点。
        - ai_engine：可选围棋 AI 对弈引擎；可以是 LangChain、KataGo、绝艺等适配器。
        - analysis_engine：可选复盘分析引擎；当前主要是 KataGo analysis。
        - move_reviewer：可选单手复盘 LLM 讲解引擎；默认可与对弈引擎解耦。
        - ai_call_logger：可选 AI 审计日志函数；生产环境写入 backend/log/ai_calls-YYYYMMDD.jsonl。
        出参：无；初始化服务实例。
        """
        self.repository = repository
        self.advisor = advisor
        self.ai_engine = ai_engine
        self.analysis_engine = analysis_engine or ai_engine
        self.move_reviewer = move_reviewer or ai_engine
        self.ai_call_logger = ai_call_logger

    def bootstrap(self):
        """功能：启动时初始化后端依赖数据。

        入参：无。
        出参：无。

        主要流程：
        1. 初始化 SQLite 表结构和索引。
        2. 导入旧版 sessions.json 数据，避免历史 demo 数据丢失。
        """
        self.repository.initialize()
        self.repository.migrate_legacy_json()

    def health(self):
        """功能：返回服务健康检查信息。

        入参：无。
        出参：字典，包含服务状态、服务名和存储类型。
        """
        return {
            "ok": True,
            "service": "go-ai-tutor-backend",
            "storage": "sqlite",
        }

    def schema_comments(self):
        """功能：查询数据库表和字段中文注释。

        入参：无。
        出参：列表，每项包含 table_name、column_name 和 comment。
        """
        return self.repository.schema_comments()

    def create_game(self, metadata=None):
        """功能：创建一盘新棋局。

        入参：
        - metadata：可选棋局元信息，例如棋手名、贴目、规则集、让子数。
        出参：棋局响应字典，包含棋局元信息、手顺、下一手颜色等。

        主要流程：
        1. 校验让子数只允许 0 或 2-9。
        2. 按让子数生成标准初始黑子 setup_stones。
        3. 让子棋若未显式传入贴目，则默认使用 0.5 贴目。
        4. 创建数据库主记录，正常手顺从白棋第一手开始。
        """
        game_id = uuid4().hex[:12]
        prepared_metadata = self._prepare_game_metadata(metadata or {})
        return self.repository.create_game(game_id, prepared_metadata)

    def get_game(self, game_id):
        """功能：获取指定棋局。

        入参：
        - game_id：棋局 ID。
        出参：棋局响应字典。
        异常：棋局不存在时抛出 game_not_found。
        """
        game = self.repository.get_game(game_id)
        if not game:
            raise ApplicationError("game_not_found", status=404)
        return game

    def export_sgf(self, game_id):
        """功能：导出指定棋局为 SGF。

        入参：
        - game_id：棋局 ID。
        出参：字典，包含 sgf 文本、建议文件名和导出来源。

        主要流程：
        1. 读取棋局，若不存在则抛出 game_not_found。
        2. 如果棋局来自 SGF 导入且主线未被改动，优先导出原始 SGF 语法树，保留变化图、标记和未知属性。
        3. 如果棋局已被继续落子、撤销或清空，则按当前主线重新生成线性 SGF。
        4. 返回前端可下载或复制的文本。
        """
        game = self.get_game(game_id)
        summary = game.get("sgf_import_summary") or {}
        preserved_collection = None
        if hasattr(self.repository, "get_sgf_collection"):
            preserved_collection = self.repository.get_sgf_collection(game_id)
        all_moves = self._all_moves_for_game(game_id)
        move_tree = self._move_tree_stats(all_moves)

        if (
            preserved_collection
            and summary
            and not move_tree["has_variations"]
            and len(all_moves) == summary.get("mainline_move_count")
        ):
            collection = sgf_collection_with_mainline_comments(preserved_collection, all_moves)
            sgf_text = sgf_collection_to_text(collection)
            source = "preserved_sgf"
        else:
            if move_tree["has_variations"]:
                sgf_text = game_to_sgf_tree({**game, "moves": all_moves})
                source = "generated_tree"
            else:
                sgf_text = game_to_sgf({**game, "moves": all_moves or game.get("moves") or []})
                source = "generated"

        return {
            "game_id": game_id,
            "filename": f"go-game-{game_id}.sgf",
            "sgf": sgf_text,
            "source": source,
        }

    def sgf_tree(self, game_id):
        """功能：返回导入 SGF 的完整多分支复盘树。

        入参：
        - game_id：棋局 ID。
        出参：字典，包含 available、summary、root、mainline_path。

        主要流程：
        1. 读取棋局和导入时保存的完整 SGF collection。
        2. 从根节点初始摆子开始，递归回放所有 variation。
        3. 每个落子节点生成棋盘快照、提子、注释和可用于前端选择的 children。
        """
        game = self.get_game(game_id)
        if not hasattr(self.repository, "get_sgf_collection"):
            return {"available": False, "reason": "repository_not_supported"}

        all_moves = self._all_moves_for_game(game_id)
        move_tree = self._move_tree_stats(all_moves)
        if move_tree["has_variations"]:
            return self._build_persisted_move_replay_tree(game, all_moves)

        collection = self.repository.get_sgf_collection(game_id)
        if not collection:
            return {
                "available": False,
                "reason": "not_imported_from_sgf",
                "summary": {
                    "mainline_move_count": len(game.get("moves") or []),
                    "variation_count": 0,
                },
            }

        try:
            return self._build_sgf_replay_tree(game, collection)
        except SgfError as exc:
            raise ApplicationError(exc.error, status=400, message=exc.message) from exc

    def import_sgf(self, sgf_text):
        """功能：导入 SGF 并创建一盘新棋局。

        入参：
        - sgf_text：SGF 原始文本。
        出参：字典，包含新建 game、导入手数和来源格式。

        主要流程：
        1. 解析 SGF 根节点、初始摆子和第一变化主线。
        2. 从初始摆子开始逐手回放，计算提子、快照并校验基本规则。
        3. 写入新的 games 和 moves 记录。
        4. 返回新棋局，前端切换到导入后的棋盘。
        """
        try:
            parsed = parse_sgf(sgf_text)
            metadata = self._prepare_game_metadata(parsed["metadata"])
            parsed["metadata"] = metadata
            moves = self._build_moves_from_sgf(parsed)
        except SgfError as exc:
            raise ApplicationError(exc.error, status=400, message=exc.message) from exc

        game_id = uuid4().hex[:12]
        game_updates = {}
        result = parsed.get("result")
        if result:
            game_updates.update(
                {
                    "result": result,
                    "end_reason": "resign" if "+R" in result.upper() else "sgf_result",
                    "ended_at": moves[-1]["created_at"] if moves else now_iso(),
                }
            )

        try:
            game = self.repository.create_game_with_moves(
                game_id,
                metadata,
                moves,
                game_updates,
            )
        except sqlite3.IntegrityError as exc:
            raise ApplicationError("sgf_import_conflict") from exc

        return {
            "game": game,
            "imported_moves": len(moves),
            "source": "sgf",
        }

    def position_judgment(self, game_id):
        """功能：生成当前棋局的形势判断。

        入参：
        - game_id：棋局 ID。
        出参：形势判断字典，优先包含 KataGo ownership、scoreLead、winrate；KataGo 不可用时返回本地估算。

        主要流程：
        1. 读取棋局并从手顺恢复当前棋盘。
        2. 调用当前棋局规则集得到正式终局口径的参考计分。
        3. 始终先计算本地启发式形势，作为兜底和对照。
        4. 优先调用 KataGo analysis JSON 并开启 includeOwnership。
        5. 如果 KataGo 返回有效 ownership，则用 KataGo 归属图、目差和胜率作为主结果；否则回退本地结果。
        """
        game = self.get_game(game_id)
        board = board_from_moves(game["moves"], game.get("setup_stones"))
        dead_stones = game.get("dead_stones") or []
        analysis_board = board_without_dead_stones(board, dead_stones) if dead_stones else board
        rule_set = game.get("rule_set") or DEFAULT_RULE_SET
        formal_score = score_game(
            analysis_board,
            game["komi"],
            rule_set=rule_set,
            moves=game["moves"],
            dead_stones=dead_stones,
            trigger="position_judgment",
        )
        estimate = estimate_position_ownership(analysis_board, game["komi"])
        local_judgment = self.advisor.judge_position(game, analysis_board, formal_score, estimate)
        katago_judgment = self._katago_position_judgment(
            game,
            analysis_board,
            formal_score,
            estimate,
        )
        active_judgment = katago_judgment or local_judgment
        source = "katago" if katago_judgment else "local"
        details = formal_score["details"]
        response = {
            "board_size": BOARD_SIZE,
            "rule_set": rule_set,
            "ko_rule": game.get("ko_rule") or DEFAULT_KO_RULE,
            "komi": details["komi"],
            "result": formal_score["result"],
            "ended": bool(game["ended_at"]),
            "scoring_status": game.get("scoring_status"),
            "dead_stones": dead_stones,
            "source": source,
            "local_judgment": {
                "status": local_judgment["status"],
                "provider": local_judgment["provider"],
                "prompt": local_judgment["prompt"],
                "commentary": local_judgment["commentary"],
                "created_at": local_judgment["created_at"],
            },
            "stones": estimate["stones"],
            "territory": active_judgment["estimated_territory"],
            "territory_points": details["territory_points"],
            "ownership_points": active_judgment["ownership_points"],
            "ownership_summary": active_judgment.get("ownership_summary"),
            "ownership_mode": active_judgment.get("ownership_mode", source),
            "dead_stone_points": active_judgment.get("dead_stone_points", {"black": [], "white": []}),
            "estimated_territory": active_judgment["estimated_territory"],
            "estimated_count": active_judgment["estimated_count"],
            "neutral_points": details["neutral_points"],
            "area": details["area"],
            "formal_score": active_judgment["formal_score"],
            "formal_count": active_judgment["formal_count"],
            "score": active_judgment["estimated_count"],
            "lead": active_judgment["lead"],
            "lead_color": active_judgment["lead"]["color"],
            "lead_margin": active_judgment["lead"]["stones"],
            "lead_points": active_judgment["lead"]["points"],
            "generated_at": now_iso(),
            "note": (
                "形势判断分为两层：AI 预计目差直接来自 KataGo scoreLead；棋盘归属来自宽口径 ownership 小方块。"
                "KataGo 不可用时自动回退本地影响力估算。正式终局仍按双方确认死子后的棋盘和当前规则集计分。"
            ),
        }
        if katago_judgment:
            response["katago_judgment"] = {
                "status": katago_judgment["status"],
                "provider": katago_judgment["provider"],
                "model": katago_judgment["model"],
                "commentary": katago_judgment["commentary"],
                "root": katago_judgment["root"],
                "winrate": katago_judgment["winrate"],
                "score_lead": katago_judgment["score_lead"],
                "dead_stone_points": katago_judgment["dead_stone_points"],
                "ownership_summary": katago_judgment["ownership_summary"],
                "ownership_mode": katago_judgment["ownership_mode"],
                "ownership_threshold": katago_judgment["ownership_threshold"],
                "ownership_display_threshold": katago_judgment["ownership_display_threshold"],
                "dead_stone_threshold": katago_judgment["dead_stone_threshold"],
                "created_at": katago_judgment["created_at"],
            }
        return response

    def _katago_position_judgment(self, game, board, formal_score, heuristic_estimate):
        """功能：调用 KataGo analysis JSON 生成形势判断主结果。

        入参：
        - game：当前棋局响应字典。
        - board：当前用于形势判断的棋盘快照，通常是当前棋盘或移除死子后的棋盘。
        - formal_score：规则计分参考结果。
        - heuristic_estimate：本地启发式估算结果，KataGo 缺字段时用于补齐基础统计。
        出参：KataGo 形势判断字典；不可用、超时或缺少 ownership 时返回 None。

        主要流程：
        1. 检查分析引擎是否支持 analyze_game。
        2. 用当前有效手顺请求最后一个局面的 KataGo analysis，并开启 include_ownership。
        3. 把 KataGo ownership 数组转换为前端可渲染的黑白小方块。
        4. 用 scoreLead 生成领先目数，用 winrate 生成胜率摘要。
        """
        analysis_engine = self.analysis_engine or self.ai_engine
        if not analysis_engine or not hasattr(analysis_engine, "analyze_game"):
            return None

        analysis_moves = [
            move
            for move in game.get("moves") or []
            if not move.get("is_resign")
        ]
        analysis_game = {
            **game,
            "moves": analysis_moves,
            "next_color": next_color_for_game(analysis_moves, game.get("handicap_count", 0)),
        }
        turn = len(analysis_moves)
        try:
            result = analysis_engine.analyze_game(
                analysis_game,
                turns=[turn],
                top_n=5,
                max_visits=80,
                include_ownership=True,
            )
        except Exception:
            return None

        analyses = result.get("analyses") if isinstance(result, dict) else None
        analysis = analyses[0] if analyses else None
        if not analysis or analysis.get("status") != "ok":
            return None

        ownership = analysis.get("ownership") or []
        if len(ownership) != BOARD_SIZE * BOARD_SIZE:
            return None

        threshold = KATAGO_OWNERSHIP_DISPLAY_THRESHOLD
        ownership_points = self._katago_ownership_points(board, ownership, threshold)
        if not ownership_points["black"] and not ownership_points["white"]:
            return None

        stones = heuristic_estimate["stones"]
        dead_stone_points = {
            color: [point for point in ownership_points[color] if point.get("kind") == "dead_stone"]
            for color in ("black", "white")
        }
        dead_stones_by_color = {"black": 0, "white": 0}
        for color in ("black", "white"):
            for point in dead_stone_points[color]:
                dead_color = point.get("dead_color")
                if dead_color in dead_stones_by_color:
                    dead_stones_by_color[dead_color] += 1
        dead_stones_by_owner = {
            color: len(dead_stone_points[color])
            for color in ("black", "white")
        }
        estimated_territory = {
            color: sum(1 for point in ownership_points[color] if point.get("kind") != "dead_stone")
            for color in ("black", "white")
        }
        ownership_summary = {
            "mode": "broad",
            "display_threshold": threshold,
            "dead_stone_threshold": KATAGO_DEAD_STONE_THRESHOLD,
            "territory": estimated_territory,
            "dead_stones": dead_stones_by_color,
            "dead_stones_by_color": dead_stones_by_color,
            "dead_stones_by_owner": dead_stones_by_owner,
            "total_markers": {
                color: len(ownership_points[color])
                for color in ("black", "white")
            },
        }
        estimated_count = {
            "black": stones["black"] + estimated_territory["black"],
            "white": stones["white"] + estimated_territory["white"],
        }
        root = analysis.get("root") or {}
        black_score_lead = root.get("black_score_lead")
        black_winrate = root.get("black_winrate")
        lead = self._katago_lead_from_score(black_score_lead)
        commentary = self._katago_position_commentary(black_winrate, black_score_lead, lead)
        return {
            "status": "ok",
            "provider": result.get("provider") or "katago-analysis-json",
            "model": result.get("model") or "katago",
            "commentary": commentary,
            "ownership_points": ownership_points,
            "dead_stone_points": dead_stone_points,
            "ownership_summary": ownership_summary,
            "ownership_mode": "broad",
            "estimated_territory": estimated_territory,
            "estimated_count": estimated_count,
            "lead": lead,
            "winrate": {
                "black": round(float(black_winrate), 4) if black_winrate is not None else None,
                "white": round(1 - float(black_winrate), 4) if black_winrate is not None else None,
                "black_percent": round(float(black_winrate) * 100, 1) if black_winrate is not None else None,
                "white_percent": round((1 - float(black_winrate)) * 100, 1) if black_winrate is not None else None,
            },
            "score_lead": {
                "black_points": round(float(black_score_lead), 1) if black_score_lead is not None else None,
                "color": lead["color"],
                "points": lead["points"],
            },
            "root": root,
            "ownership_threshold": threshold,
            "ownership_display_threshold": threshold,
            "dead_stone_threshold": KATAGO_DEAD_STONE_THRESHOLD,
            "formal_score": formal_score["details"]["score"],
            "formal_count": formal_score["details"].get("count", formal_score["details"].get("chinese_count")),
            "created_at": now_iso(),
        }

    def _katago_ownership_points(self, board, ownership, threshold):
        """功能：把 KataGo ownership 数组转换为前端棋盘标记点。

        入参：
        - board：当前棋盘二维数组。
        - ownership：长度 361 的 KataGo ownership 数组，正值偏黑、负值偏白。
        - threshold：空点归属显示阈值；当前采用宽口径，低置信点会用更透明的小方块表达。
        出参：字典，包含 black 和 white 两组标记；空点表示归属，棋子点表示被对方 ownership 覆盖的疑似死子。
        """
        points = {"black": [], "white": []}
        for y in range(BOARD_SIZE):
            for x in range(BOARD_SIZE):
                value = ownership[y * BOARD_SIZE + x]
                stone_color = board[y][x]
                owner_color = "black" if value > 0 else "white"
                if stone_color is None:
                    if abs(value) < threshold:
                        continue
                    points[owner_color].append(
                        {
                            "x": x,
                            "y": y,
                            "coord": coordinate(x, y),
                            "color": owner_color,
                            "confidence": round(abs(value), 3),
                            "ownership": round(value, 3),
                            "opacity": self._ownership_marker_opacity(abs(value), "territory"),
                            "kind": "territory",
                            "source": "katago",
                        }
                    )
                    continue
        for group in self._katago_dead_stone_groups(
            board,
            ownership,
            KATAGO_DEAD_STONE_THRESHOLD,
            KATAGO_DEAD_STONE_LIBERTY_THRESHOLD,
        ):
            opponent = "white" if group["color"] == "black" else "black"
            for stone in group["stones"]:
                x = stone["x"]
                y = stone["y"]
                raw_value = ownership[y * BOARD_SIZE + x]
                confidence = self._opponent_ownership_confidence(raw_value, group["color"])
                points[opponent].append(
                    {
                        "x": x,
                        "y": y,
                        "coord": coordinate(x, y),
                            "color": opponent,
                            "confidence": round(confidence or group["confidence"], 3),
                            "group_confidence": round(group["confidence"], 3),
                            "ownership": round(raw_value, 3),
                            "opacity": self._ownership_marker_opacity(confidence or group["confidence"], "dead_stone"),
                            "kind": "dead_stone",
                            "source": "katago",
                            "stone_color": group["color"],
                            "dead_color": group["color"],
                        }
                )
        return points

    def _ownership_marker_opacity(self, confidence, kind):
        """功能：把 ownership 置信度转换为前端小方块透明度。

        入参：
        - confidence：0 到 1 的归属置信度。
        - kind：标记类型，territory 表示空点归属，dead_stone 表示疑似死子。
        出参：0 到 1 的 opacity 数值；低置信点更透明，高置信点更接近实心。
        """
        value = max(0.0, min(1.0, float(confidence or 0)))
        if kind == "dead_stone":
            return round(max(0.55, min(0.95, 0.35 + value * 0.6)), 2)
        return round(max(0.28, min(0.92, 0.18 + value * 0.74)), 2)

    def _katago_dead_stone_groups(self, board, ownership, dead_stone_threshold, liberty_threshold):
        """功能：按棋串聚合 KataGo ownership，判断疑似死子串。

        入参：
        - board：当前棋盘二维数组。
        - ownership：长度 361 的 KataGo ownership 数组。
        - dead_stone_threshold：棋子点被对方归属覆盖的强证据阈值。
        - liberty_threshold：气点被对方控制的阈值。
        出参：疑似死子棋串列表，每项包含 color、stones 和 confidence。

        主要流程：
        1. 找出每一串相连同色棋子及其气。
        2. 计算棋子自身被对方 ownership 覆盖的置信度。
        3. 如果棋串中有强证据点，并且整串平均偏向对方或全部气点都偏向对方，则整串标记为疑似死子。
        """
        visited = set()
        dead_groups = []
        for y in range(BOARD_SIZE):
            for x in range(BOARD_SIZE):
                color = board[y][x]
                if color not in {"black", "white"} or (x, y) in visited:
                    continue
                group = self._stone_group_with_liberties(board, x, y, visited)
                stone_confidences = [
                    self._opponent_ownership_confidence(
                        ownership[stone["y"] * BOARD_SIZE + stone["x"]],
                        color,
                    )
                    for stone in group["stones"]
                ]
                liberty_confidences = [
                    self._opponent_ownership_confidence(
                        ownership[liberty["y"] * BOARD_SIZE + liberty["x"]],
                        color,
                    )
                    for liberty in group["liberties"]
                ]
                max_stone_confidence = max(stone_confidences) if stone_confidences else 0
                avg_stone_confidence = (
                    sum(stone_confidences) / len(stone_confidences) if stone_confidences else 0
                )
                controlled_liberties = [
                    confidence for confidence in liberty_confidences if confidence >= liberty_threshold
                ]
                liberties_are_controlled = (
                    bool(group["liberties"])
                    and len(controlled_liberties) == len(group["liberties"])
                )
                if max_stone_confidence < dead_stone_threshold:
                    continue
                if avg_stone_confidence < 0.35 and not liberties_are_controlled:
                    continue
                dead_groups.append(
                    {
                        "color": color,
                        "stones": group["stones"],
                        "confidence": max(max_stone_confidence, avg_stone_confidence),
                    }
                )
        return dead_groups

    def _stone_group_with_liberties(self, board, start_x, start_y, visited):
        """功能：查找一个棋串和它的气点。

        入参：
        - board：当前棋盘二维数组。
        - start_x/start_y：起点坐标。
        - visited：全局已访问集合，会在本方法中更新。
        出参：字典，包含 stones 和 liberties。
        """
        color = board[start_y][start_x]
        stack = [(start_x, start_y)]
        stones = []
        liberties = {}
        visited.add((start_x, start_y))
        while stack:
            x, y = stack.pop()
            stones.append({"x": x, "y": y})
            for nx, ny in self._neighbors(x, y):
                neighbor_color = board[ny][nx]
                if neighbor_color is None:
                    liberties[(nx, ny)] = {"x": nx, "y": ny}
                elif neighbor_color == color and (nx, ny) not in visited:
                    visited.add((nx, ny))
                    stack.append((nx, ny))
        return {"stones": stones, "liberties": list(liberties.values())}

    def _neighbors(self, x, y):
        """功能：返回棋盘内上下左右相邻点。

        入参：
        - x/y：棋盘坐标。
        出参：相邻点坐标列表。
        """
        candidates = ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1))
        return [
            (nx, ny)
            for nx, ny in candidates
            if 0 <= nx < BOARD_SIZE and 0 <= ny < BOARD_SIZE
        ]

    def _opponent_ownership_confidence(self, ownership_value, color):
        """功能：计算某点被对方 ownership 覆盖的置信度。

        入参：
        - ownership_value：KataGo ownership 原始值，正值偏黑，负值偏白。
        - color：当前棋串颜色。
        出参：0-1 之间的对方归属置信度；若该点偏本方则返回 0。
        """
        value = float(ownership_value or 0)
        if color == "black":
            return abs(value) if value < 0 else 0
        if color == "white":
            return abs(value) if value > 0 else 0
        return 0

    def _katago_lead_from_score(self, black_score_lead):
        """功能：把 KataGo 黑方视角目差转换为前端领先结构。

        入参：
        - black_score_lead：KataGo rootInfo.scoreLead，正值表示黑方领先，负值表示白方领先。
        出参：lead 字典，包含领先方、折算子数和目数。
        """
        if black_score_lead is None:
            return {
                "color": None,
                "stones": 0.0,
                "points": 0.0,
                "target": None,
                "compensation_stones": None,
            }
        points = round(abs(float(black_score_lead)), 1)
        if points == 0:
            color = None
        else:
            color = "black" if float(black_score_lead) > 0 else "white"
        return {
            "color": color,
            "stones": round(points / 2, 2),
            "points": points,
            "target": None,
            "compensation_stones": None,
        }

    def _katago_position_commentary(self, black_winrate, black_score_lead, lead):
        """功能：生成 KataGo 形势判断中文摘要。

        入参：
        - black_winrate：黑方胜率，0-1。
        - black_score_lead：黑方视角目差。
        - lead：_katago_lead_from_score 返回的领先结构。
        出参：中文摘要字符串。
        """
        if black_winrate is None and black_score_lead is None:
            return "KataGo 已返回归属图，但本次没有返回胜率或目差信息。"
        winrate_text = ""
        if black_winrate is not None:
            winrate_text = f"黑胜率约 {round(float(black_winrate) * 100, 1)}%。"
        lead_text = "目差接近。"
        if lead.get("color"):
            lead_text = f"{color_name(lead['color'])}预计领先约 {lead['points']} 目。"
        return (
            f"KataGo 形势判断：{winrate_text}{lead_text} "
            "棋盘归属采用宽口径 ownership：小方块透明度表示置信度，空点表示预计归属，棋子上表示疑似死子。"
        )

    def katago_analysis(self, game_id, turns=None, top_n=5, max_visits=None, include_initial=False, moves_override=None):
        """功能：使用 KataGo analysis 能力分析棋局局面。

        入参：
        - game_id：棋局 ID。
        - turns：可选手数列表；0 表示初始局面，N 表示第 N 手后。
        - top_n：每个局面返回的推荐点数量。
        - max_visits：本次分析访问数；为空时使用 KataGo 引擎默认配置。
        - include_initial：未显式传 turns 时是否包含第 0 手初始局面。
        - moves_override：可选前端当前复盘分支手顺；传入时按该分支分析，不读取主线手顺。
        出参：KataGo 分析结果，包含每手胜率、目差和推荐点。

        主要流程：
        1. 读取棋局并检查当前 AI 引擎是否支持 analyze_game。
        2. 如果前端传入当前分支手顺，则构造虚拟棋局用于分析该局面。
        3. 未指定 turns 时默认分析每一手后的局面，可按需包含初始局面。
        4. 委托 KataGo 引擎执行分析并返回结构化结果。
        """
        game = self.get_game(game_id)
        analysis_engine = self.analysis_engine or self.ai_engine
        if not analysis_engine or not hasattr(analysis_engine, "analyze_game"):
            raise ApplicationError(
                "katago_analysis_not_available",
                status=400,
                message="当前 AI 引擎不支持 KataGo analysis 分析。",
            )

        analysis_game = game
        if moves_override is not None:
            analysis_game = {
                **game,
                "moves": self._normalize_analysis_moves(moves_override),
            }

        move_count = len(analysis_game.get("moves") or [])
        if turns is None:
            turns = list(range(1, move_count + 1))
            if include_initial:
                turns = [0, *turns]
        normalized_turns = self._normalize_analysis_turns(turns, move_count)
        if not normalized_turns:
            normalized_turns = [0] if include_initial or move_count == 0 else [move_count]

        return analysis_engine.analyze_game(
            analysis_game,
            turns=normalized_turns,
            top_n=top_n,
            max_visits=max_visits,
        )

    def review_single_move(self, game_id, moves, target_index):
        """功能：对当前分支中的指定一手生成 AI 单手复盘讲解。

        入参：
        - game_id：棋局 ID。
        - moves：前端当前可见分支手顺，每项包含颜色、坐标、提子等。
        - target_index：要讲解的 0 基索引；0 表示第一手。
        出参：单手复盘结果，包含 LLM 讲解、目标手和 KataGo 参考。

        主要流程：
        1. 读取棋局并规范化前端可见手顺，支持 SGF 分支和数据库变化分支。
        2. 只截取目标手前后局面，避免对整盘做长篇复盘。
        3. 尝试调用 KataGo analysis 获取目标手前后的推荐点和胜率参考。
        4. 委托单手复盘 LLM 适配器生成中文讲解；LLM 与对弈引擎解耦。
        """
        game = self.get_game(game_id)
        review_moves = self._normalize_review_moves(moves)
        if not review_moves:
            raise ApplicationError(
                "review_moves_empty",
                status=400,
                message="当前没有可讲解的落子。",
            )
        if target_index < 0 or target_index >= len(review_moves):
            raise ApplicationError(
                "target_index_out_of_range",
                status=400,
                message="要讲解的手数不在当前分支中。",
            )
        if not self.move_reviewer or not hasattr(self.move_reviewer, "review_move"):
            raise ApplicationError(
                "move_review_not_available",
                status=400,
                message="当前未配置单手复盘 LLM 引擎。",
            )

        target_move = review_moves[target_index]
        before_moves = review_moves[:target_index]
        context_moves = review_moves[: target_index + 1]
        setup_stones = game.get("setup_stones") or []
        before_board = board_from_moves(before_moves, setup_stones)
        after_board = board_from_moves(context_moves, setup_stones)
        review_game = {
            **game,
            "moves": context_moves,
            "next_color": next_color_for_game(context_moves, game.get("handicap_count", 0)),
        }
        katago_reference = self._single_move_katago_reference(
            game,
            review_moves,
            target_index,
        )
        review = self.move_reviewer.review_move(
            review_game,
            before_board,
            after_board,
            target_move,
            context_moves,
            katago_reference,
        )
        return {
            "status": review.get("status", "ok"),
            "game_id": game_id,
            "target_index": target_index,
            "target_move": self._review_move_summary(target_move),
            "review": review,
            "katago_reference": katago_reference,
            "created_at": now_iso(),
        }

    def review_whole_game(self, game_id, moves=None, max_problem_count=300, top_n=8, max_visits=30):
        """功能：对当前棋局或当前复盘分支做整盘复盘并生成问题手列表。

        入参：
        - game_id：棋局 ID。
        - moves：可选前端当前可见分支手顺；为空时使用数据库当前主线。
        - max_problem_count：最多返回的问题手数量。
        - top_n：每个局面请求 KataGo 返回的候选点数量。
        - max_visits：每个局面的 KataGo 搜索访问数。
        出参：整盘复盘结果，包含问题手列表、分析摘要和 KataGo 原始分析概览。

        主要流程：
        1. 读取棋局并规范化当前分支手顺。
        2. 请求 KataGo 分析第 0 手到最后一手后的所有局面。
        3. 对每一手比较“落子前首选点”和“实战点”的胜率/目差差距。
        4. 按问题严重程度和损失大小排序，返回可供前端展示的问题手列表。
        """
        game = self.get_game(game_id)
        review_moves = self._normalize_review_moves(moves) if moves is not None else self._normalize_review_moves(game.get("moves") or [])
        if not review_moves:
            raise ApplicationError(
                "whole_game_review_empty",
                status=400,
                message="当前棋局没有可复盘的落子。",
            )

        analysis_engine = self.analysis_engine or self.ai_engine
        if not analysis_engine or not hasattr(analysis_engine, "analyze_game"):
            raise ApplicationError(
                "whole_game_review_not_available",
                status=400,
                message="当前未配置整盘复盘分析引擎。",
            )

        limit = self._bounded_int(max_problem_count, default=300, minimum=1, maximum=300)
        requested_top_n = self._bounded_int(top_n, default=8, minimum=1, maximum=20)
        requested_visits = self._bounded_int(max_visits, default=30, minimum=1, maximum=5000)
        analysis_moves = self._katago_review_analysis_moves(review_moves)
        analysis_game = {
            **game,
            "moves": analysis_moves,
            "next_color": next_color_for_game(analysis_moves, game.get("handicap_count", 0)),
        }
        turns = list(range(0, len(analysis_moves) + 1))
        started_at = time.perf_counter()
        analysis_result = analysis_engine.analyze_game(
            analysis_game,
            turns=turns,
            top_n=requested_top_n,
            max_visits=requested_visits,
        )
        problem_result = self._build_whole_game_problem_list(
            analysis_moves,
            analysis_result,
            limit,
            game.get("handicap_count", 0),
        )
        result = {
            "status": analysis_result.get("status", "ok"),
            "game_id": game_id,
            "provider": analysis_result.get("provider"),
            "model": analysis_result.get("model"),
            "move_count": len(review_moves),
            "analyzed_move_count": problem_result["checked_count"],
            "problem_count": problem_result["total_problem_count"],
            "returned_problem_count": len(problem_result["problems"]),
            "llm_review_count": 0,
            "problems": problem_result["problems"],
            "winrate_curve": problem_result["winrate_curve"],
            "summary": problem_result["summary"],
            "top_n": requested_top_n,
            "max_visits": requested_visits,
            "created_at": now_iso(),
        }
        self._log_whole_game_review_completed(
            game,
            result,
            analysis_result,
            duration_ms=round((time.perf_counter() - started_at) * 1000),
        )
        return result

    def ai_hint(self, game_id):
        """功能：生成 AI 辅导模式下的一条 mock 支招建议。

        入参：
        - game_id：棋局 ID。
        出参：AI 支招字典，包含候选点、说明、建议列表和生成时间。

        主要流程：
        1. 校验棋局存在且处于 AI 辅导模式。
        2. 从当前棋盘中枚举所有合法落点。
        3. 随机选取一个合法点作为 mock 建议；无合法点则建议停一手。
        """
        game = self.get_game(game_id)
        if game.get("game_mode") != "ai_tutor":
            raise ApplicationError(
                "ai_hint_not_enabled",
                status=400,
                message="只有 AI辅导 模式可以使用 AI支招。",
            )

        board = board_from_moves(game["moves"], game.get("setup_stones"))
        legal_candidates = self._legal_candidates(game)
        decision = self._ai_decision(game, board, legal_candidates, intent="hint")
        candidate = self._candidate_from_ai_decision(decision, legal_candidates)
        if decision.get("is_pass") or not candidate:
            commentary = decision.get("reason") or "AI 判断当前没有合适落点，建议停一手。"
            suggestions = ["停一手"]
        else:
            commentary = decision.get("reason") or f"AI 建议下一手考虑 {candidate['coord']}。"
            suggestions = [
                f"候选点：{candidate['coord']}",
                commentary,
            ]
        return {
            "status": decision.get("status", "ok"),
            "provider": decision.get("provider", "go-ai-engine"),
            "candidate": candidate,
            "commentary": commentary,
            "suggestions": suggestions,
            "raw_text": decision.get("raw_text"),
            "created_at": now_iso(),
        }

    def play_mock_ai_move(self, game_id):
        """功能：在 AI 对弈/AI 辅导模式下执行一手 mock AI 落子。

        入参：
        - game_id：棋局 ID。
        出参：与普通落子接口一致的字典，包含更新后的 game、move 和 ai_review。

        主要流程：
        1. 校验棋局模式必须是 ai_game 或 ai_tutor，且当前轮到 AI。
        2. 枚举当前棋盘上的合法落点并随机选择。
        3. 有合法点时复用普通落子流程；无合法点时复用停一手流程。
        """
        game = self.get_game(game_id)
        if game.get("game_mode") not in {"ai_game", "ai_tutor"}:
            raise ApplicationError(
                "ai_move_not_enabled",
                status=400,
                message="当前对局类型未启用 AI 自动落子。",
            )

        ai_color = next_color_for_game(game["moves"], game.get("handicap_count", 0))
        if ai_color == (game.get("player_color") or "black"):
            raise ApplicationError(
                "not_ai_turn",
                status=409,
                message="当前轮到玩家落子。",
            )

        board = board_from_moves(game["moves"], game.get("setup_stones"))
        legal_candidates = self._legal_candidates(game)
        decision = self._ai_decision(game, board, legal_candidates, intent="play")
        candidate = self._candidate_from_ai_decision(decision, legal_candidates)
        reason = decision.get("reason") or "AI 已完成本手决策。"
        status_note = ""
        if decision.get("status") == "fallback":
            status_note = f"（已兜底：{decision.get('fallback_reason', '真实模型暂不可用')}）"
        comment = f"AI教练：{reason}{status_note}"
        if decision.get("is_pass") or not candidate:
            return self.pass_move(game_id, comment=comment, time_spent_ms=0)
        return self.play_move(
            game_id,
            candidate["x"],
            candidate["y"],
            comment=comment,
            time_spent_ms=0,
        )

    def play_move(self, game_id, x, y, comment=None, time_spent_ms=None, parent_move_id=LATEST_PARENT):
        """功能：执行普通落子。

        入参：
        - game_id：棋局 ID。
        - x：落子横坐标，0-18。
        - y：落子纵坐标，0-18。
        - comment：可选备注。
        - time_spent_ms：可选思考耗时，毫秒。
        - parent_move_id：可选分支父节点；仅多媒体教室允许从历史节点创建变化。
        出参：字典，包含更新后的 game、本手 move 和 ai_review。

        主要流程：
        1. 校验棋局存在且未结束。
        2. 根据手数确定落子颜色，检查占点。
        3. 模拟落子并执行提子。
        4. 检查自杀禁入，并按棋局配置检查简单劫或超级劫禁入。
        5. 按本手耗时扣减棋钟，必要时判定超时终局。
        6. 生成手顺记录、调用 AI mock 点评、写入仓储。
        """
        game = self.get_game(game_id)
        if game["ended_at"]:
            raise ApplicationError(
                "game_already_ended",
                message="棋局已结束，不能继续落子。",
            )
        if game.get("scoring_status") == "confirming":
            raise ApplicationError(
                "scoring_confirmation_in_progress",
                message="正在进行死子确认，不能继续落子。",
            )

        path_moves = self._moves_for_parent(game, parent_move_id)
        setup_stones = game.get("setup_stones") or []
        board = board_from_moves(path_moves, setup_stones)
        if board[y][x] is not None:
            raise ApplicationError("point_occupied")

        color = next_color_for_game(path_moves, game.get("handicap_count", 0))
        next_board, captured_stones = place_stone_and_capture(board, x, y, color)
        _, own_liberties = group_and_liberties(next_board, x, y)
        if not own_liberties:
            raise ApplicationError(
                "suicide_not_allowed",
                message="自杀禁入：该点落子后本方棋串无气。",
            )
        ko_violation = ko_violation_type(
            path_moves,
            next_board,
            captured_stones,
            setup_stones,
            game.get("handicap_count", 0),
            game.get("ko_rule") or DEFAULT_KO_RULE,
        )
        if ko_violation == "simple_ko":
            raise ApplicationError(
                "ko_not_allowed",
                message="打劫禁入：不能立即回提形成重复局面。",
            )
        if ko_violation == "positional_superko":
            raise ApplicationError(
                "superko_not_allowed",
                message="位置超级劫禁入：该手会重现历史全局局面。",
            )
        if ko_violation == "situational_superko":
            raise ApplicationError(
                "superko_not_allowed",
                message="局面超级劫禁入：该手会重现历史全局局面且下一手方相同。",
            )

        move = {
            "parent_move_id": path_moves[-1]["id"] if path_moves else None,
            "number": self._next_move_number(game_id, path_moves),
            "x": x,
            "y": y,
            "coord": coordinate(x, y),
            "color": color,
            "is_pass": False,
            "is_resign": False,
            "captured_stones": captured_stones,
            "comment": comment,
            "time_spent_ms": time_spent_ms,
            "created_at": now_iso(),
            "board_snapshot": next_board,
        }
        ai_review = self.advisor.review({**game, "moves": path_moves}, move)
        move["ai_interaction"] = ai_review
        game_updates, timeout = self._time_updates_for_move(
            game,
            color,
            time_spent_ms,
            move["created_at"],
        )
        if timeout:
            ai_review["commentary"] = (
                f"{ai_review['commentary']} {color_name(color)}超时，棋局结束。"
            )
            move["ai_interaction"] = ai_review

        try:
            updated_game = self.repository.add_move(
                game_id,
                move,
                game_updates,
            )
        except sqlite3.IntegrityError as exc:
            raise ApplicationError("move_conflict") from exc

        return {"game": updated_game, "move": move, "ai_review": ai_review}

    def pass_move(self, game_id, comment=None, time_spent_ms=None):
        """功能：执行停一手。

        入参：
        - game_id：棋局 ID。
        - comment：可选备注。
        - time_spent_ms：可选思考耗时，毫秒。
        出参：字典，包含更新后的 game、本手 move 和 ai_review。

        主要流程：
        1. 校验棋局存在且未结束。
        2. 记录 pass 手，棋盘快照不变。
        3. 按本手耗时扣减棋钟，超时则直接判负。
        4. 如果上一手也是 pass，则调用 AI mock 自动识别候选死子。
        5. 写入死子确认阶段，等待用户确认计分。
        6. 返回最新棋局和 AI mock 点评。
        """
        game = self.get_game(game_id)
        if game["ended_at"]:
            raise ApplicationError(
                "game_already_ended",
                message="棋局已结束，不能继续停一手。",
            )
        if game.get("scoring_status") == "confirming":
            raise ApplicationError(
                "scoring_confirmation_in_progress",
                message="正在进行死子确认，不能继续停一手。",
            )

        board = board_from_moves(game["moves"], game.get("setup_stones"))
        move = {
            "parent_move_id": game["moves"][-1]["id"] if game["moves"] else None,
            "number": len(game["moves"]) + 1,
            "x": None,
            "y": None,
            "coord": None,
            "color": next_color_for_game(game["moves"], game.get("handicap_count", 0)),
            "is_pass": True,
            "is_resign": False,
            "captured_stones": [],
            "board_snapshot": board,
            "comment": comment,
            "time_spent_ms": time_spent_ms,
            "created_at": now_iso(),
        }
        ai_review = self.advisor.review(game, move)
        move["ai_interaction"] = ai_review
        game_updates, timeout = self._time_updates_for_move(
            game,
            move["color"],
            time_spent_ms,
            move["created_at"],
        )
        if timeout:
            ai_review["commentary"] = (
                f"{ai_review['commentary']} {color_name(move['color'])}超时，棋局结束。"
            )
            move["ai_interaction"] = ai_review

        is_terminal_pass = bool(game["moves"] and game["moves"][-1]["is_pass"])
        if is_terminal_pass and not timeout:
            dead_stone_detection = self.advisor.mark_dead_stones(game, board)
            auto_dead_stones = self._normalize_dead_stones(
                board,
                dead_stone_detection.get("dead_stones", []),
            )
            dead_stone_detection["dead_stones"] = auto_dead_stones
            ai_review["dead_stone_detection"] = dead_stone_detection
            ai_review["commentary"] = (
                f"{ai_review['commentary']} {dead_stone_detection['commentary']}"
            )
            game_updates.update({
                "end_reason": "two_passes",
                "result": None,
                "ended_at": None,
                "black_score": None,
                "white_score": None,
                "scoring_details": None,
                "scoring_status": "confirming",
                "dead_stones": auto_dead_stones,
                "scoring_confirmations": [],
                "scoring_started_at": move["created_at"],
                "updated_at": move["created_at"],
            })

        updated_game = self.repository.add_move(game_id, move, game_updates)
        return {"game": updated_game, "move": move, "ai_review": ai_review}

    def resign_game(self, game_id, comment=None, time_spent_ms=None):
        """功能：执行认输并结束棋局。

        入参：
        - game_id：棋局 ID。
        - comment：可选备注。
        - time_spent_ms：可选思考耗时，毫秒。
        出参：字典，包含更新后的 game、本手 move 和 ai_review。

        主要流程：
        1. 校验棋局存在且未结束。
        2. 根据当前手番确定认输方和胜方。
        3. 写入 resign 手顺和 games.result。
        4. 清空数子分数，因为认输终局不走数子计分。
        """
        game = self.get_game(game_id)
        if game["ended_at"]:
            raise ApplicationError(
                "game_already_ended",
                message="棋局已结束，不能重复认输。",
            )
        if game.get("scoring_status") == "confirming":
            raise ApplicationError(
                "scoring_confirmation_in_progress",
                message="正在进行死子确认，不能认输。",
            )

        resign_color = next_color_for_game(game["moves"], game.get("handicap_count", 0))
        result = "W+R" if resign_color == "black" else "B+R"
        ended_at = now_iso()
        move = {
            "parent_move_id": game["moves"][-1]["id"] if game["moves"] else None,
            "number": len(game["moves"]) + 1,
            "x": None,
            "y": None,
            "coord": None,
            "color": resign_color,
            "is_pass": False,
            "is_resign": True,
            "captured_stones": [],
            "board_snapshot": board_from_moves(game["moves"], game.get("setup_stones")),
            "comment": comment,
            "time_spent_ms": time_spent_ms,
            "created_at": ended_at,
        }
        ai_review = self.advisor.review(game, move)
        move["ai_interaction"] = ai_review

        updated_game = self.repository.add_move(
            game_id,
            move,
            {
                "result": result,
                "end_reason": "resign",
                "ended_at": ended_at,
                "black_score": None,
                "white_score": None,
                "scoring_details": None,
                "scoring_status": None,
                "dead_stones": [],
                "scoring_confirmations": [],
                "scoring_started_at": None,
                "updated_at": ended_at,
            },
        )
        return {"game": updated_game, "move": move, "ai_review": ai_review}

    def set_dead_stones(self, game_id, stones):
        """功能：在死子确认阶段保存双方确认的死子列表。

        入参：
        - game_id：棋局 ID。
        - stones：前端传入的死子坐标列表，每项包含 x、y。
        出参：字典，包含更新后的 game 和规范化后的 dead_stones。

        主要流程：
        1. 校验棋局已经因为双方连续停一手进入死子确认阶段。
        2. 从手顺恢复终局棋盘。
        3. 校验每个坐标必须在棋盘内且当前有棋子。
        4. 补齐 coord、color 后写入 games.dead_stones，供复盘和确认计分使用。
        """
        game = self.get_game(game_id)
        if game.get("scoring_status") != "confirming":
            raise ApplicationError(
                "dead_stone_confirmation_not_active",
                message="当前不在死子确认阶段。",
            )

        board = board_from_moves(game["moves"], game.get("setup_stones"))
        normalized_dead_stones = self._normalize_dead_stones(board, stones)
        updated_game = self.repository.update_game(
            game_id,
            {
                "dead_stones": normalized_dead_stones,
                "scoring_confirmations": [],
                "updated_at": now_iso(),
            },
        )
        return {"game": updated_game, "dead_stones": normalized_dead_stones}

    def confirm_score(self, game_id, color=None):
        """功能：记录一方死子确认，并在黑白双方都确认后完成终局计分。

        入参：
        - game_id：棋局 ID。
        - color：确认方颜色，black 或 white；为空时按当前待确认方自动填写。
        出参：字典，包含更新后的 game、confirmation 记录和可选 score 计分结果。

        主要流程：
        1. 校验棋局处于死子确认阶段。
        2. 按黑棋先、白棋后的顺序记录确认，重复或越序确认会被拒绝。
        3. 如果只有一方确认，则仅保存确认记录并继续等待另一方。
        4. 黑白双方都确认后，从手顺恢复棋盘并移除确认死子。
        5. 对移除死子后的棋盘按 rule_set 执行计分，并写入终局结果。
        """
        game = self.get_game(game_id)
        if game.get("scoring_status") != "confirming":
            raise ApplicationError(
                "dead_stone_confirmation_not_active",
                message="当前不在死子确认阶段，不能确认计分。",
            )

        confirmations = game.get("scoring_confirmations") or []
        expected_color = self._next_scoring_confirmation_color(confirmations)
        if expected_color is None:
            raise ApplicationError(
                "scoring_confirmation_complete",
                message="黑白双方已经确认死子，不能重复确认。",
            )
        confirmation_color = color or expected_color
        if confirmation_color not in {"black", "white"}:
            raise ApplicationError(
                "invalid_scoring_confirmation_color",
                status=400,
                message="确认方必须是 black 或 white。",
            )
        if confirmation_color != expected_color:
            raise ApplicationError(
                "scoring_confirmation_wrong_turn",
                message=f"当前需要{color_name(expected_color)}先确认死子。",
            )
        if any(item.get("color") == confirmation_color for item in confirmations if isinstance(item, dict)):
            raise ApplicationError(
                "scoring_confirmation_already_recorded",
                message=f"{color_name(confirmation_color)}已经确认过死子。",
            )

        confirmed_at = now_iso()
        dead_stones = game.get("dead_stones") or []
        confirmation = {
            "color": confirmation_color,
            "confirmed_at": confirmed_at,
            "move_number": len(game["moves"]),
            "dead_stone_count": len(dead_stones),
            "dead_stones": dead_stones,
        }
        confirmations = [*confirmations, confirmation]
        if self._next_scoring_confirmation_color(confirmations) is not None:
            updated_game = self.repository.update_game(
                game_id,
                {
                    "scoring_confirmations": confirmations,
                    "updated_at": confirmed_at,
                },
            )
            return {
                "game": updated_game,
                "confirmation": confirmation,
                "score": None,
                "scoring_ready": False,
            }

        dead_stones = game.get("dead_stones") or []
        board = board_from_moves(game["moves"], game.get("setup_stones"))
        scoring_board = board_without_dead_stones(board, dead_stones)
        score = score_game(
            scoring_board,
            game["komi"],
            rule_set=game.get("rule_set") or DEFAULT_RULE_SET,
            moves=game["moves"],
            dead_stones=dead_stones,
            trigger="dead_stone_confirmation",
        )
        dead_count = {
            "black": sum(1 for stone in dead_stones if stone.get("color") == "black"),
            "white": sum(1 for stone in dead_stones if stone.get("color") == "white"),
            "total": len(dead_stones),
        }
        score["details"]["dead_stones"] = dead_stones
        score["details"]["dead_stone_count"] = dead_count
        score["details"]["scoring_confirmations"] = confirmations
        score["details"]["note"] = "已按黑白双方确认的死子列表移除棋子后，使用当前棋局规则集计分。"

        ended_at = now_iso()
        updated_game = self.repository.update_game(
            game_id,
            {
                "result": score["result"],
                "end_reason": "two_passes",
                "ended_at": ended_at,
                "black_score": score["black_score"],
                "white_score": score["white_score"],
                "scoring_details": score["details"],
                "scoring_status": "confirmed",
                "scoring_confirmations": confirmations,
                "updated_at": ended_at,
            },
        )
        return {
            "game": updated_game,
            "confirmation": confirmation,
            "score": score,
            "scoring_ready": True,
        }

    def dispute_scoring(self, game_id, reason=None):
        """功能：处理死子确认异议并恢复对局。

        入参：
        - game_id：棋局 ID。
        - reason：可选异议原因，前端未传时使用默认说明。
        出参：字典，包含恢复后的 game 和本次 dispute 异议记录。

        主要流程：
        1. 校验棋局正处于死子确认阶段，只有此阶段才能提出异议。
        2. 把当前 AI/mock 候选死子、确认开始时间、当前手数和恢复后手番写入异议记录。
        3. 清空当前计分状态和候选死子，但保留已经写入的两手 pass。
        4. 返回恢复后的棋局，下一手按 pass 之后的手番继续落子。
        """
        game = self.get_game(game_id)
        if game.get("scoring_status") != "confirming":
            raise ApplicationError(
                "dead_stone_confirmation_not_active",
                message="当前不在死子确认阶段，不能恢复对局。",
            )

        disputed_at = now_iso()
        dispute = {
            "disputed_at": disputed_at,
            "reason": reason or "用户对 AI/mock 死子确认有异议，恢复对局。",
            "move_number": len(game["moves"]),
            "scoring_started_at": game.get("scoring_started_at"),
            "dead_stones": game.get("dead_stones") or [],
            "scoring_confirmations": game.get("scoring_confirmations") or [],
            "resume_next_color": next_color_for_game(
                game["moves"],
                game.get("handicap_count", 0),
            ),
        }
        scoring_disputes = [*(game.get("scoring_disputes") or []), dispute]
        updated_game = self.repository.update_game(
            game_id,
            {
                "result": None,
                "end_reason": None,
                "ended_at": None,
                "black_score": None,
                "white_score": None,
                "scoring_details": None,
                "scoring_status": None,
                "dead_stones": [],
                "scoring_confirmations": [],
                "scoring_disputes": scoring_disputes,
                "scoring_started_at": None,
                "updated_at": disputed_at,
            },
        )
        return {"game": updated_game, "dispute": dispute}

    def update_move_comment(self, game_id, move_id, comment):
        """功能：保存某一手棋的人工讲解。

        入参：
        - game_id：棋局 ID。
        - move_id：要编辑的 moves.id。
        - comment：讲解文本；空字符串表示清空。
        出参：字典，包含更新后的 game 和 move_comment。

        主要流程：
        1. 校验棋局存在，避免对不存在棋局写入。
        2. 校验 move_id 类型和 comment 长度。
        3. 调用仓储更新 moves.comment。
        4. 如果该棋局存在持久化 SGF 变化树，则重新构建复盘树时会带上最新讲解。
        """
        self.get_game(game_id)
        if isinstance(move_id, bool) or not isinstance(move_id, int):
            raise ApplicationError(
                "invalid_move_id",
                status=400,
                message="落子 ID 必须是整数。",
            )
        if not isinstance(comment, str):
            raise ApplicationError(
                "comment_must_be_string",
                status=400,
                message="讲解内容必须是字符串。",
            )
        if len(comment) > 5000:
            raise ApplicationError(
                "comment_too_long",
                status=400,
                message="讲解内容过长，请控制在 5000 字以内。",
            )
        if not hasattr(self.repository, "update_move_comment"):
            raise ApplicationError(
                "move_comment_not_supported",
                status=500,
                message="当前仓储不支持保存落子讲解。",
            )

        normalized_comment = comment.strip()
        updated_game = self.repository.update_move_comment(
            game_id,
            move_id,
            normalized_comment or None,
        )
        if not updated_game:
            raise ApplicationError(
                "move_not_found",
                status=404,
                message="未找到要编辑讲解的这手棋。",
            )
        return {
            "game": updated_game,
            "move_comment": {
                "move_id": move_id,
                "comment": normalized_comment,
            },
        }

    def update_sgf_node_comment(self, game_id, path, comment):
        """功能：保存导入 SGF 复盘节点的人工讲解。

        入参：
        - game_id：棋局 ID。
        - path：前端 SGF 复盘树节点路径。
        - comment：讲解文本；空字符串表示清空。
        出参：字典，包含更新后的 game 和 move_comment。

        主要流程：
        1. 校验棋局存在、path 结构和 comment 长度。
        2. 读取导入时保存的完整 SGF collection。
        3. 按 path 修改对应 SGF 节点的 C[] 注释。
        4. 如果该 path 属于第一变化主线，同时同步 moves.comment，便于普通主线导出和历史列表读取。
        """
        game = self.get_game(game_id)
        if not isinstance(path, list) or any(isinstance(item, bool) or not isinstance(item, int) or item < 0 for item in path):
            raise ApplicationError(
                "invalid_sgf_path",
                status=400,
                message="SGF 复盘节点路径不正确。",
            )
        if not isinstance(comment, str):
            raise ApplicationError(
                "comment_must_be_string",
                status=400,
                message="讲解内容必须是字符串。",
            )
        if len(comment) > 5000:
            raise ApplicationError(
                "comment_too_long",
                status=400,
                message="讲解内容过长，请控制在 5000 字以内。",
            )
        if not hasattr(self.repository, "get_sgf_collection"):
            raise ApplicationError(
                "sgf_comment_not_supported",
                status=500,
                message="当前仓储不支持保存 SGF 节点讲解。",
            )

        collection = self.repository.get_sgf_collection(game_id)
        if not collection:
            raise ApplicationError(
                "sgf_collection_not_found",
                status=404,
                message="当前棋局没有可编辑的 SGF 复盘树。",
            )

        normalized_comment = comment.strip()
        try:
            updated_collection = sgf_collection_with_comment_at_path(
                collection,
                path,
                normalized_comment or None,
            )
        except SgfError as exc:
            raise ApplicationError(exc.error, status=400, message=exc.message) from exc

        updated_game = self.repository.update_game(
            game_id,
            {
                "sgf_collection": updated_collection,
                "updated_at": now_iso(),
            },
        )
        mainline_path = self.sgf_tree(game_id).get("mainline_path") or []
        is_mainline_node = path == mainline_path[: len(path)]
        if is_mainline_node:
            move = next(
                (item for item in (self._all_moves_for_game(game_id) or []) if item.get("number") == len(path)),
                None,
            )
            if move and move.get("id") is not None and hasattr(self.repository, "update_move_comment"):
                updated_game = self.repository.update_move_comment(
                    game_id,
                    move["id"],
                    normalized_comment or None,
                )

        return {
            "game": updated_game,
            "move_comment": {
                "path": path,
                "comment": normalized_comment,
            },
        }

    def _time_updates_for_move(self, game, color, time_spent_ms, timestamp):
        """功能：计算一手棋后的棋钟更新字段。

        入参：
        - game：当前棋局响应字典。
        - color：本手颜色，black 或 white。
        - time_spent_ms：本手耗时，单位毫秒。
        - timestamp：本手记录时间，用于 ended_at 和 updated_at。
        出参：二元组，第一项为 games 更新字段，第二项为超时信息；未超时则为 None。

        主要流程：
        1. 调用领域层 apply_time_spent 按棋局 time_control 扣减棋钟。
        2. 正常情况下只写回 time_state 和 updated_at。
        3. 若触发超时，则写入 result=W+T/B+T、end_reason=timeout 并清理终局计分状态。
        """
        try:
            next_time_state, timeout = apply_time_spent(
                game.get("time_control"),
                game.get("time_state"),
                color,
                time_spent_ms or 0,
            )
        except TimeControlError as exc:
            raise ApplicationError(exc.error, status=400, message=exc.message) from exc

        updates = {
            "time_state": next_time_state,
            "updated_at": timestamp,
        }
        if timeout:
            updates.update(
                {
                    "result": timeout["result"],
                    "end_reason": "timeout",
                    "ended_at": timestamp,
                    "black_score": None,
                    "white_score": None,
                    "scoring_details": None,
                    "scoring_status": None,
                    "dead_stones": [],
                    "scoring_confirmations": [],
                    "scoring_started_at": None,
                }
            )
        return updates, timeout

    def _next_scoring_confirmation_color(self, confirmations):
        """功能：根据已有死子确认记录推导下一位确认方。

        入参：
        - confirmations：当前确认阶段已经保存的确认记录列表。
        出参：black、white 或 None；None 表示双方都已经确认。

        主要流程：
        1. 黑棋先确认，符合常见终局确认流程的固定顺序。
        2. 如果黑棋已经确认，则轮到白棋。
        3. 如果黑白都确认，则返回 None，应用层随后进入正式计分。
        """
        confirmed_colors = {
            confirmation.get("color")
            for confirmation in confirmations or []
            if isinstance(confirmation, dict)
        }
        if "black" not in confirmed_colors:
            return "black"
        if "white" not in confirmed_colors:
            return "white"
        return None

    def _all_moves_for_game(self, game_id):
        """功能：读取棋局全部落子节点，包括主线和变化。

        入参：
        - game_id：棋局 ID。
        出参：全部 move 列表；仓储不支持时返回当前路径手顺。
        """
        if hasattr(self.repository, "get_all_moves"):
            return self.repository.get_all_moves(game_id)
        return self.get_game(game_id).get("moves") or []

    def _next_move_number(self, game_id, path_moves):
        """功能：生成下一条 moves 记录的全局序号。

        入参：
        - game_id：棋局 ID。
        - path_moves：当前路径手顺，仓储不支持全局序号时用于兜底。
        出参：下一条记录序号。
        """
        if hasattr(self.repository, "next_move_number"):
            return self.repository.next_move_number(game_id)
        return len(path_moves) + 1

    def _move_tree_stats(self, all_moves):
        """功能：统计 moves 树中的变化数量。

        入参：
        - all_moves：全部 move 节点。
        出参：字典，包含 variation_count 和 has_variations。
        """
        children_by_parent = {}
        for move in all_moves or []:
            children_by_parent.setdefault(move.get("parent_move_id"), []).append(move)
        variation_count = sum(max(0, len(children) - 1) for children in children_by_parent.values())
        return {
            "branch_node_count": len(all_moves or []),
            "variation_count": variation_count,
            "has_variations": variation_count > 0,
        }

    def _moves_for_parent(self, game, parent_move_id):
        """功能：根据可选父节点获取本次落子所基于的分支路径。

        入参：
        - game：当前棋局响应。
        - parent_move_id：LATEST_PARENT 表示沿当前分支末端继续；None 表示从初始局面创建变化；整数表示从指定历史手创建变化。
        出参：父节点之前含父节点的路径手顺。

        主要流程：
        1. 未传父节点时沿当前分支继续，保持普通对局行为。
        2. 传入父节点时只允许多媒体教室使用。
        3. 对 None 返回空路径，对整数父节点从完整 moves 树回溯路径。
        """
        if parent_move_id is LATEST_PARENT:
            return game.get("moves") or []

        if game.get("game_mode") != "classroom":
            raise ApplicationError(
                "variation_only_in_classroom",
                status=400,
                message="只有多媒体教室模式可以从历史手创建变化分支。",
            )

        if parent_move_id is None:
            return []
        if isinstance(parent_move_id, bool) or not isinstance(parent_move_id, int):
            raise ApplicationError(
                "invalid_parent_move_id",
                status=400,
                message="变化分支父节点必须是落子 ID。",
            )

        all_moves = self._all_moves_for_game(game["id"])
        move_by_id = {move["id"]: move for move in all_moves if move.get("id") is not None}
        if parent_move_id not in move_by_id:
            raise ApplicationError(
                "parent_move_not_found",
                status=404,
                message="未找到要创建变化的父节点。",
            )

        path = []
        cursor_id = parent_move_id
        seen = set()
        while cursor_id is not None and cursor_id in move_by_id and cursor_id not in seen:
            seen.add(cursor_id)
            move = move_by_id[cursor_id]
            path.append(move)
            cursor_id = move.get("parent_move_id")
        return list(reversed(path))

    def _build_persisted_move_replay_tree(self, game, all_moves):
        """功能：把数据库中保存的 parent_move_id 树转换为前端复盘树。

        入参：
        - game：棋局响应字典。
        - all_moves：同一棋局全部 move 节点。
        出参：与 SGF 导入复盘树相同结构的字典。
        """
        children_by_parent = {}
        for move in sorted(all_moves or [], key=lambda item: item.get("number") or 0):
            children_by_parent.setdefault(move.get("parent_move_id"), []).append(move)

        root = {
            "id": "root",
            "type": "root",
            "comment": None,
            "name": None,
            "setup_stones": game.get("setup_stones") or [],
            "board_snapshot": board_from_moves([], game.get("setup_stones")),
            "children": [],
        }

        def build_children(parent_id, depth):
            children = []
            for move in children_by_parent.get(parent_id) or []:
                display_move = {**move, "number": depth}
                children.append(
                    {
                        "id": "",
                        "type": "move",
                        "move": display_move,
                        "name": None,
                        "comment": move.get("comment"),
                        "children": build_children(move.get("id"), depth + 1),
                    }
                )
            return children

        root["children"] = build_children(None, 1)
        self._assign_sgf_replay_paths(root)
        current_path = self._path_for_move_id(root, game.get("current_move_id"))
        stats = self._move_tree_stats(all_moves)
        return {
            "available": True,
            "source": "persisted_moves",
            "game_id": game.get("id"),
            "summary": {
                **stats,
                "max_depth": self._sgf_tree_max_depth(root),
            },
            "mainline_path": self._sgf_first_child_path(root),
            "current_path": current_path,
            "root": root,
        }

    def _path_for_move_id(self, root, move_id):
        """功能：在复盘树中查找某个数据库 move id 对应的 path。

        入参：
        - root：复盘树根节点。
        - move_id：数据库 moves.id。
        出参：path 数组；找不到时返回空数组。
        """
        if move_id is None:
            return []

        found = []

        def visit(node):
            nonlocal found
            if found:
                return
            if node.get("move", {}).get("id") == move_id:
                found = node.get("path") or []
                return
            for child in node.get("children") or []:
                visit(child)

        visit(root)
        return found

    def _build_moves_from_sgf(self, parsed):
        """功能：把已解析的 SGF 主线回放为系统手顺。

        入参：
        - parsed：parse_sgf 返回的解析结果。
        出参：moves 列表，每手已包含 captured_stones、board_snapshot 和 AI mock 记录。

        主要流程：
        1. 从 SGF 根节点和 setup 节点建立初始棋盘。
        2. 按第一变化主线逐节点处理 AB/AW/AE setup 属性和 B/W 落子属性。
        3. 普通落子执行提子、自杀禁入，并按 SGF/棋局配置校验劫规则。
        4. 中盘 setup 会影响后续快照，但不会伪造为普通手顺。
        5. 为每手补齐复盘坐标、创建时间和 AI mock 点评。
        """
        metadata = parsed["metadata"]
        setup_stones = metadata.get("setup_stones") or []
        handicap_count = metadata.get("handicap_count", 0)
        ko_rule = metadata.get("ko_rule") or DEFAULT_KO_RULE
        board = board_from_moves([], setup_stones)
        moves = []
        mainline_nodes = parsed.get("mainline_nodes") or []

        for node in mainline_nodes[1:]:
            props = node_properties(node)
            if any(prop_name in props for prop_name in ("AB", "AW", "AE")):
                board = apply_setup_properties_to_board(board, node)
                if not moves:
                    setup_stones = board_to_setup_stones(board)
                    metadata["setup_stones"] = setup_stones
                    handicap_count = metadata.get("handicap_count", 0)

            sgf_move = move_from_node(node)
            if not sgf_move:
                continue

            index = len(moves) + 1
            color = sgf_move["color"]
            is_pass = bool(sgf_move.get("is_pass"))
            captured_stones = []
            x = sgf_move.get("x")
            y = sgf_move.get("y")

            if is_pass:
                next_board = clone_board(board)
                coord = None
            else:
                if not is_on_board(x, y):
                    raise SgfError("sgf_move_out_of_board", f"SGF 第 {index} 手坐标超出棋盘。")
                if board[y][x] is not None:
                    raise SgfError(
                        "sgf_point_occupied",
                        f"SGF 第 {index} 手 {coordinate(x, y)} 已有棋子。",
                    )

                next_board, captured_stones = place_stone_and_capture(board, x, y, color)
                _, own_liberties = group_and_liberties(next_board, x, y)
                if not own_liberties:
                    raise SgfError(
                        "sgf_suicide_not_allowed",
                        f"SGF 第 {index} 手 {coordinate(x, y)} 违反自杀禁入。",
                    )
                ko_violation = ko_violation_type(
                    moves,
                    next_board,
                    captured_stones,
                    setup_stones,
                    handicap_count,
                    ko_rule,
                )
                if ko_violation == "simple_ko":
                    raise SgfError(
                        "sgf_ko_not_allowed",
                        f"SGF 第 {index} 手 {coordinate(x, y)} 违反简单打劫。",
                    )
                if ko_violation == "positional_superko":
                    raise SgfError(
                        "sgf_superko_not_allowed",
                        f"SGF 第 {index} 手 {coordinate(x, y)} 违反位置超级劫。",
                    )
                if ko_violation == "situational_superko":
                    raise SgfError(
                        "sgf_superko_not_allowed",
                        f"SGF 第 {index} 手 {coordinate(x, y)} 违反局面超级劫。",
                    )
                coord = coordinate(x, y)

            move = {
                "parent_move_id": None,
                "number": index,
                "x": x if not is_pass else None,
                "y": y if not is_pass else None,
                "coord": coord,
                "color": color,
                "is_pass": is_pass,
                "is_resign": False,
                "captured_stones": captured_stones,
                "comment": sgf_move.get("comment"),
                "time_spent_ms": None,
                "created_at": now_iso(),
                "board_snapshot": next_board,
            }
            game_stub = {
                "id": "sgf-import",
                "moves": moves,
                "komi": metadata.get("komi"),
                "setup_stones": setup_stones,
                "rule_set": metadata.get("rule_set"),
                "ko_rule": ko_rule,
            }
            move["ai_interaction"] = self.advisor.review(game_stub, move)
            moves.append(move)
            board = next_board

        return moves

    def _build_sgf_replay_tree(self, game, collection):
        """功能：把完整 SGF collection 转换成前端可复盘的节点树。

        入参：
        - game：棋局响应字典，包含 setup_stones、规则和导入摘要。
        - collection：SGF 完整语法树。
        出参：多分支复盘树字典。
        """
        game_trees = collection.get("game_trees") or []
        if not game_trees:
            raise SgfError("invalid_sgf", "SGF 未包含有效 game tree。")

        root_tree = game_trees[0]
        root_nodes = root_tree.get("nodes") or []
        if not root_nodes:
            raise SgfError("invalid_sgf", "SGF game tree 必须包含根节点。")

        setup_stones = game.get("setup_stones") or []
        board = board_from_moves([], setup_stones)
        root_props = node_properties(root_nodes[0])
        root = {
            "id": "root",
            "type": "root",
            "comment": self._sgf_first_text(root_props, "C"),
            "name": self._sgf_first_text(root_props, "GN") or self._sgf_first_text(root_props, "N"),
            "setup_stones": setup_stones,
            "board_snapshot": board,
            "children": [],
        }

        root["children"] = self._build_sgf_replay_children(
            root_nodes[1:],
            root_tree.get("children") or [],
            board,
            [],
            setup_stones,
            game,
        )
        self._assign_sgf_replay_paths(root)
        summary = game.get("sgf_import_summary") or {}
        summary = {
            **summary,
            "max_depth": self._sgf_tree_max_depth(root),
            "branch_node_count": self._sgf_tree_move_node_count(root),
        }
        return {
            "available": True,
            "game_id": game.get("id"),
            "summary": summary,
            "mainline_path": self._sgf_first_child_path(root),
            "root": root,
        }

    def _build_sgf_replay_children(self, nodes, child_trees, board, path_moves, setup_stones, game):
        """功能：递归构造某个 SGF 树片段下的复盘子节点。

        入参：
        - nodes：当前 game tree 的顺序节点。
        - child_trees：当前顺序节点之后的 variation 子树。
        - board：进入当前片段时的棋盘。
        - path_moves：进入当前片段前已经完成的落子列表。
        - setup_stones：当前路径起始摆子。
        - game：棋局响应字典。
        出参：复盘子节点列表。
        """
        children = []
        append_target = children
        current_board = clone_board(board)
        current_moves = list(path_moves)
        current_setup = list(setup_stones or [])

        for node in nodes:
            props = node_properties(node)
            if any(prop_name in props for prop_name in ("AB", "AW", "AE")):
                current_board = apply_setup_properties_to_board(current_board, node)
                if not current_moves:
                    current_setup = board_to_setup_stones(current_board)

            sgf_move = move_from_node(node)
            if not sgf_move:
                continue

            replay_node, next_board, next_moves = self._sgf_replay_move_node(
                node,
                sgf_move,
                current_board,
                current_moves,
                current_setup,
                game,
            )
            append_target.append(replay_node)
            append_target = replay_node["children"]
            current_board = next_board
            current_moves = next_moves

        for child_tree in child_trees or []:
            append_target.extend(
                self._build_sgf_replay_children(
                    child_tree.get("nodes") or [],
                    child_tree.get("children") or [],
                    current_board,
                    current_moves,
                    current_setup,
                    game,
                )
            )
        return children

    def _sgf_replay_move_node(self, node, sgf_move, board, path_moves, setup_stones, game):
        """功能：把一个 SGF 落子节点转换为复盘节点并生成棋盘快照。

        入参：
        - node：SGF 原始节点。
        - sgf_move：move_from_node 返回的落子信息。
        - board：落子前棋盘。
        - path_moves：落子前路径手顺。
        - setup_stones：当前路径初始摆子。
        - game：棋局响应字典。
        出参：三元组，包含复盘节点、落子后棋盘、落子后路径手顺。
        """
        number = len(path_moves) + 1
        color = sgf_move["color"]
        is_pass = bool(sgf_move.get("is_pass"))
        captured_stones = []
        x = sgf_move.get("x")
        y = sgf_move.get("y")

        if is_pass:
            next_board = clone_board(board)
            coord = None
        else:
            if not is_on_board(x, y):
                raise SgfError("sgf_move_out_of_board", f"SGF 分支第 {number} 手坐标超出棋盘。")
            if board[y][x] is not None:
                raise SgfError("sgf_point_occupied", f"SGF 分支第 {number} 手 {coordinate(x, y)} 已有棋子。")

            next_board, captured_stones = place_stone_and_capture(board, x, y, color)
            _, own_liberties = group_and_liberties(next_board, x, y)
            if not own_liberties:
                raise SgfError("sgf_suicide_not_allowed", f"SGF 分支第 {number} 手 {coordinate(x, y)} 违反自杀禁入。")

            ko_violation = ko_violation_type(
                path_moves,
                next_board,
                captured_stones,
                setup_stones,
                game.get("handicap_count", 0),
                game.get("ko_rule") or DEFAULT_KO_RULE,
            )
            if ko_violation:
                raise SgfError("sgf_ko_not_allowed", f"SGF 分支第 {number} 手 {coordinate(x, y)} 违反劫规则。")
            coord = coordinate(x, y)

        props = node_properties(node)
        move = {
            "number": number,
            "x": x if not is_pass else None,
            "y": y if not is_pass else None,
            "coord": coord,
            "color": color,
            "is_pass": is_pass,
            "is_resign": False,
            "captured_stones": captured_stones,
            "comment": sgf_move.get("comment"),
            "time_spent_ms": None,
            "created_at": now_iso(),
            "board_snapshot": next_board,
            "ai_interaction": {
                "status": "sgf",
                "provider": "sgf-variation",
                "commentary": sgf_move.get("comment") or "SGF 变化图节点。",
                "suggestions": ["使用分支按钮切换后续变化"],
                "created_at": now_iso(),
            },
        }
        replay_node = {
            "id": "",
            "type": "move",
            "move": move,
            "name": self._sgf_first_text(props, "N"),
            "comment": sgf_move.get("comment"),
            "children": [],
        }
        return replay_node, next_board, [*path_moves, move]

    def _assign_sgf_replay_paths(self, root):
        """功能：为复盘树每个节点补充稳定 id 和 path。

        入参：
        - root：复盘树根节点。
        出参：无；原地修改 root。
        """
        root["path"] = []
        root["id"] = "root"

        def visit(node, path):
            for index, child in enumerate(node.get("children") or []):
                child_path = [*path, index]
                child["path"] = child_path
                child["id"] = "n-" + "-".join(str(item) for item in child_path)
                if child.get("move"):
                    child["move"]["sgf_path"] = child_path
                visit(child, child_path)

        visit(root, [])

    def _sgf_first_child_path(self, node):
        """功能：取得复盘树第一子分支一路向前的默认主线路径。

        入参：
        - node：复盘树根或节点。
        出参：路径数组，例如 [0, 0, 0]。
        """
        path = []
        current = node
        while current.get("children"):
            path.append(0)
            current = current["children"][0]
        return path

    def _sgf_tree_max_depth(self, node):
        """功能：计算复盘树最大落子深度。

        入参：
        - node：复盘树根或节点。
        出参：最大深度整数。
        """
        children = node.get("children") or []
        if not children:
            return len(node.get("path") or [])
        return max(self._sgf_tree_max_depth(child) for child in children)

    def _sgf_tree_move_node_count(self, node):
        """功能：统计复盘树中的落子节点数。

        入参：
        - node：复盘树根或节点。
        出参：落子节点总数。
        """
        count = 1 if node.get("type") == "move" else 0
        return count + sum(self._sgf_tree_move_node_count(child) for child in node.get("children") or [])

    def _sgf_first_text(self, props, prop_name):
        """功能：读取 SGF 属性中的第一个文本值。

        入参：
        - props：SGF 节点属性字典。
        - prop_name：属性名，例如 C 或 N。
        出参：字符串或 None。
        """
        values = props.get(prop_name)
        if not values:
            return None
        return values[0]

    def _prepare_game_metadata(self, metadata):
        """功能：规范化创建棋局时的元数据。

        入参：
        - metadata：前端传入的棋局元数据字典。
        出参：新的元数据字典，包含规则集、劫规则、贴目、handicap_count 和 setup_stones。

        主要流程：
        1. 读取并校验 rule_set 与 ko_rule，非法配置直接返回 400。
        2. 根据规则集补默认贴目，前端或 SGF 显式传入贴目时尊重传入值。
        3. 校验用户执棋颜色，保存给后续 AI 对弈接入使用。
        4. 读取并校验 handicap_count，让子棋只支持 2-9 子，分先为 0。
        5. SGF 已带初始摆子时保留；否则根据让子数生成标准星位黑子。
        6. 规范化 time_control，并生成双方初始 time_state。
        7. 如果让子棋未指定 komi，使用 0.5 贴目，避免白棋贴 7.5 后让子测试明显失真。
        """
        prepared = dict(metadata or {})
        rule_set = prepared.get("rule_set") or DEFAULT_RULE_SET
        if rule_set not in SUPPORTED_RULE_SETS:
            raise ApplicationError(
                "invalid_rule_set",
                status=400,
                message="规则集必须是 chinese、japanese、korean、aga 或 ing。",
            )

        ko_rule = prepared.get("ko_rule") or DEFAULT_KO_RULE
        if ko_rule not in SUPPORTED_KO_RULES:
            raise ApplicationError(
                "invalid_ko_rule",
                status=400,
                message="劫规则必须是 simple_ko、positional_superko 或 situational_superko。",
            )

        komi_was_given = "komi" in prepared and prepared.get("komi") is not None
        if komi_was_given:
            try:
                prepared["komi"] = float(prepared["komi"])
            except (TypeError, ValueError) as exc:
                raise ApplicationError(
                    "invalid_komi",
                    status=400,
                    message="贴目必须是数字。",
                ) from exc
        else:
            prepared["komi"] = SUPPORTED_RULE_SETS[rule_set]["default_komi"]

        prepared["rule_set"] = rule_set
        prepared["ko_rule"] = ko_rule
        player_color = prepared.get("player_color") or "black"
        if player_color not in {"black", "white"}:
            raise ApplicationError(
                "invalid_player_color",
                status=400,
                message="执棋颜色必须是 black 或 white。",
            )
        prepared["player_color"] = player_color
        game_mode = prepared.get("game_mode") or "classroom"
        if game_mode not in {"classroom", "ai_game", "ai_tutor", "joseki_learning"}:
            raise ApplicationError(
                "invalid_game_mode",
                status=400,
                message="对局类型必须是 classroom、ai_game、ai_tutor 或 joseki_learning。",
            )
        prepared["game_mode"] = game_mode
        handicap_count = prepared.get("handicap_count", 0)
        if isinstance(handicap_count, bool) or not isinstance(handicap_count, int):
            raise ApplicationError(
                "invalid_handicap_count",
                status=400,
                message="让子数必须为 0 或 2-9 的整数。",
            )
        if handicap_count not in {0, 2, 3, 4, 5, 6, 7, 8, 9}:
            raise ApplicationError(
                "invalid_handicap_count",
                status=400,
                message="让子数必须为 0 或 2-9。",
            )

        prepared["handicap_count"] = handicap_count
        prepared["setup_stones"] = prepared.get("setup_stones") or handicap_setup_stones(handicap_count)
        try:
            prepared["time_control"] = normalize_time_control(prepared.get("time_control"))
            prepared["time_state"] = initial_time_state(prepared["time_control"])
        except TimeControlError as exc:
            raise ApplicationError(exc.error, status=400, message=exc.message) from exc
        if handicap_count >= 2 and not komi_was_given:
            prepared["komi"] = 0.5
        return prepared

    def _legal_candidates(self, game):
        """功能：枚举当前棋局中所有合法落点。

        入参：
        - game：棋局响应字典。
        出参：候选点列表，每项包含 x、y、coord、color。

        主要流程：
        1. 从手顺和初始摆子恢复棋盘。
        2. 遍历全部空点，模拟落子、提子、自杀禁入和劫规则。
        3. 把合法点加入候选列表后返回。
        """
        setup_stones = game.get("setup_stones") or []
        board = board_from_moves(game["moves"], setup_stones)
        color = next_color_for_game(game["moves"], game.get("handicap_count", 0))
        candidates = []

        for y in range(BOARD_SIZE):
            for x in range(BOARD_SIZE):
                if board[y][x] is not None:
                    continue

                next_board, captured_stones = place_stone_and_capture(board, x, y, color)
                _, own_liberties = group_and_liberties(next_board, x, y)
                if not own_liberties:
                    continue

                if ko_violation_type(
                    game["moves"],
                    next_board,
                    captured_stones,
                    setup_stones,
                    game.get("handicap_count", 0),
                    game.get("ko_rule") or DEFAULT_KO_RULE,
                ):
                    continue

                candidates.append(
                    {
                        "x": x,
                        "y": y,
                        "coord": coordinate(x, y),
                        "color": color,
                    }
                )

        return candidates

    def _normalize_analysis_turns(self, turns, move_count):
        """功能：校验并规范化 KataGo 分析手数。

        入参：
        - turns：外部传入的手数列表。
        - move_count：当前棋局总手数。
        出参：去重且保持原顺序的手数列表，只包含 0 到 move_count。
        """
        normalized = []
        for turn in turns or []:
            if isinstance(turn, bool):
                continue
            try:
                parsed = int(turn)
            except (TypeError, ValueError):
                continue
            if 0 <= parsed <= move_count and parsed not in normalized:
                normalized.append(parsed)
        return normalized

    def _normalize_analysis_moves(self, moves):
        """功能：规范化前端传入的 KataGo 分析手顺。

        入参：
        - moves：前端当前棋盘可见手顺，每项至少包含 color、coord 或 is_pass。
        出参：可供 KataGo 重放的手顺列表。

        主要流程：
        1. 校验 moves 必须是列表。
        2. 逐手保留颜色、坐标、pass/resign 和手数信息。
        3. 对落子坐标做基础格式校验，避免把无效 GTP 点传给 KataGo。
        """
        if not isinstance(moves, list):
            raise ApplicationError(
                "analysis_moves_must_be_list",
                status=400,
                message="分析手顺必须是数组。",
            )
        normalized = []
        for index, move in enumerate(moves, start=1):
            if not isinstance(move, dict):
                raise ApplicationError(
                    "analysis_move_must_be_object",
                    status=400,
                    message="分析手顺中的每一手必须是对象。",
                )
            color = move.get("color")
            if color not in {"black", "white"}:
                raise ApplicationError(
                    "analysis_move_color_invalid",
                    status=400,
                    message="分析手顺颜色必须是 black 或 white。",
                )
            is_pass = bool(move.get("is_pass"))
            is_resign = bool(move.get("is_resign"))
            coord = None if is_pass or is_resign else str(move.get("coord") or "").upper()
            if coord and not self._is_human_coord(coord):
                raise ApplicationError(
                    "analysis_move_coord_invalid",
                    status=400,
                    message="分析手顺坐标不合法。",
                )
            normalized.append(
                {
                    "number": move.get("number") or index,
                    "color": color,
                    "coord": coord,
                    "is_pass": is_pass,
                    "is_resign": is_resign,
                }
            )
        return normalized

    def _normalize_review_moves(self, moves):
        """功能：规范化前端传入的单手复盘分支手顺。

        入参：
        - moves：前端当前可见手顺，每项可包含 id、number、x、y、coord、captured_stones、comment。
        出参：可用于复盘、棋盘重建和 LLM 提示词的手顺列表。

        主要流程：
        1. 校验 moves 必须是数组，且每手颜色合法。
        2. 普通落子同时支持 x/y 和人类坐标 coord，缺一方时自动补齐。
        3. 规范化提子列表，保证棋盘可从当前分支精确重建。
        """
        if not isinstance(moves, list):
            raise ApplicationError(
                "review_moves_must_be_list",
                status=400,
                message="复盘手顺必须是数组。",
            )

        normalized = []
        for index, move in enumerate(moves, start=1):
            if not isinstance(move, dict):
                raise ApplicationError(
                    "review_move_must_be_object",
                    status=400,
                    message="复盘手顺中的每一手必须是对象。",
                )
            color = move.get("color")
            if color not in {"black", "white"}:
                raise ApplicationError(
                    "review_move_color_invalid",
                    status=400,
                    message="复盘手顺颜色必须是 black 或 white。",
                )
            is_pass = bool(move.get("is_pass"))
            is_resign = bool(move.get("is_resign"))
            x = move.get("x")
            y = move.get("y")
            coord = None
            if not is_pass and not is_resign:
                coord = str(move.get("coord") or "").upper()
                if isinstance(x, bool) or isinstance(y, bool):
                    x = None
                    y = None
                if not isinstance(x, int) or not isinstance(y, int):
                    point = self._point_from_human_coord(coord)
                    if not point:
                        raise ApplicationError(
                            "review_move_coord_invalid",
                            status=400,
                            message="复盘手顺坐标不合法。",
                        )
                    x, y = point
                if not is_on_board(x, y):
                    raise ApplicationError(
                        "review_move_coord_invalid",
                        status=400,
                        message="复盘手顺坐标不在棋盘内。",
                    )
                coord = coordinate(x, y)

            normalized.append(
                {
                    "id": move.get("id"),
                    "parent_move_id": move.get("parent_move_id"),
                    "number": move.get("number") or index,
                    "x": x if not is_pass and not is_resign else None,
                    "y": y if not is_pass and not is_resign else None,
                    "coord": coord,
                    "color": color,
                    "is_pass": is_pass,
                    "is_resign": is_resign,
                    "captured_stones": self._normalize_captured_stones(move.get("captured_stones")),
                    "comment": move.get("comment") if isinstance(move.get("comment"), str) else None,
                    "time_spent_ms": move.get("time_spent_ms"),
                    "created_at": move.get("created_at") or now_iso(),
                }
            )
        return normalized

    def _katago_review_analysis_moves(self, moves):
        """功能：提取 KataGo 可以分析的复盘手顺，同时保留原始展示手数。

        入参：
        - moves：已经规范化的当前复盘分支手顺。
        出参：认输前的手顺列表；每手仍保留原 moves.number，供前端跳转和展示。

        主要流程：
        1. KataGo analysis JSON 接受普通落子和 pass，但不把 resign 作为局面手数。
        2. 遇到认输手即停止，避免请求 KataGo 分析一个不存在的 turn。
        3. 不重新编号，确保问题手 move_number 与前端棋谱显示完全一致。
        """
        analysis_moves = []
        for move in moves or []:
            if move.get("is_resign"):
                break
            analysis_moves.append(move)
        return analysis_moves

    def _normalize_captured_stones(self, captured_stones):
        """功能：规范化提子列表，供单手复盘棋盘重建使用。

        入参：
        - captured_stones：前端传入的提子数组。
        出参：合法提子列表；非法项会被忽略。
        """
        normalized = []
        for stone in captured_stones or []:
            if not isinstance(stone, dict):
                continue
            x = stone.get("x")
            y = stone.get("y")
            if isinstance(x, bool) or isinstance(y, bool) or not is_on_board(x, y):
                continue
            color = stone.get("color")
            normalized.append(
                {
                    "x": x,
                    "y": y,
                    "coord": coordinate(x, y),
                    "color": color if color in {"black", "white"} else None,
                }
            )
        return normalized

    def _point_from_human_coord(self, coord):
        """功能：把 D16 这类人类坐标转换为内部 0 基坐标。

        入参：
        - coord：坐标文本。
        出参：(x, y) 元组；无效时返回 None。
        """
        match = re.fullmatch(r"([A-HJ-T])([1-9]|1[0-9])", str(coord or "").upper())
        if not match:
            return None
        letter, row_text = match.groups()
        if letter not in LETTERS:
            return None
        x = LETTERS.index(letter)
        y = BOARD_SIZE - int(row_text)
        if not is_on_board(x, y):
            return None
        return x, y

    def _single_move_katago_reference(self, game, review_moves, target_index):
        """功能：为单手复盘准备目标手前后的 KataGo 参考。

        入参：
        - game：棋局响应字典。
        - review_moves：当前分支完整可见手顺。
        - target_index：目标手 0 基索引。
        出参：KataGo 参考字典；不可用时返回 status=unavailable。

        主要流程：
        1. 检查分析引擎是否支持 analyze_game。
        2. 分析目标手前和目标手后的两个局面，最多返回 5 个推荐点。
        3. 任意异常都会被压成 unavailable，不影响 LLM 讲解主流程。
        """
        analysis_engine = self.analysis_engine or self.ai_engine
        if not analysis_engine or not hasattr(analysis_engine, "analyze_game"):
            return {"status": "unavailable", "reason": "当前未配置 KataGo analysis 引擎。"}

        try:
            analysis_game = {
                **game,
                "moves": review_moves,
            }
            result = analysis_engine.analyze_game(
                analysis_game,
                turns=[target_index, target_index + 1],
                top_n=5,
                max_visits=80,
            )
            analyses = {
                item.get("turn"): item
                for item in result.get("analyses") or []
                if isinstance(item, dict)
            }
            before_analysis = analyses.get(target_index) or {}
            after_analysis = analyses.get(target_index + 1) or {}
            target_move = review_moves[target_index]
            problem_reference = None
            if (
                target_move.get("coord")
                and not target_move.get("is_pass")
                and not target_move.get("is_resign")
                and before_analysis.get("recommendations")
            ):
                problem_reference = self._problem_from_move_analysis(
                    target_index,
                    target_move,
                    before_analysis,
                    after_analysis,
                    review_moves,
                )
            return {
                "status": result.get("status", "ok"),
                "provider": result.get("provider"),
                "model": result.get("model"),
                "target": self._review_move_summary(target_move),
                "analysis_turns": [target_index, target_index + 1],
                "before": before_analysis,
                "after": after_analysis,
                "problem_reference": problem_reference,
                "created_at": result.get("created_at") or now_iso(),
            }
        except Exception as exc:
            return {
                "status": "unavailable",
                "reason": f"KataGo 参考不可用：{exc}",
            }

    def _review_move_summary(self, move):
        """功能：生成单手复盘响应中的目标手摘要。

        入参：
        - move：目标落子记录。
        出参：只包含前端需要字段的字典。
        """
        return {
            "id": move.get("id"),
            "number": move.get("number"),
            "color": move.get("color"),
            "coord": move.get("coord"),
            "is_pass": bool(move.get("is_pass")),
            "is_resign": bool(move.get("is_resign")),
            "comment": move.get("comment"),
        }

    def _build_whole_game_problem_list(self, moves, analysis_result, max_problem_count, handicap_count=0):
        """功能：根据逐手 KataGo 分析生成整盘问题手列表。

        入参：
        - moves：当前复盘分支手顺。
        - analysis_result：KataGo analyze_game 返回结果，包含第 0 手到最后的局面分析。
        - max_problem_count：最多返回的问题手数量。
        - handicap_count：让子数，用于在缺少 next_color 时推断手番。
        出参：字典，包含截断后的 problems、实际问题手总数、检查手数和摘要。

        主要流程：
        1. 按 turn 建立局面分析索引。
        2. 对每一手取落子前局面作为比较基准。
        3. 结合落子后局面估算实战手表现，避免实战点不在 TopN 时完全无法评价。
        4. 按严重程度和损失排序，只返回最值得复盘的若干手。
        """
        analyses = {
            item.get("turn"): item
            for item in analysis_result.get("analyses") or []
            if isinstance(item, dict)
        }
        problems = []
        curve = self._build_winrate_curve(moves, analyses, handicap_count)
        curve_moments = self._build_winrate_curve_moments(moves, analyses, curve)
        checked_count = 0
        for index, move in enumerate(moves):
            if move.get("is_pass") or move.get("is_resign"):
                continue
            before = analyses.get(index) or {}
            after = analyses.get(index + 1) or {}
            problem = self._problem_from_move_analysis(index, move, before, after, moves)
            if problem:
                checked_count += 1
                if problem["severity"] != "ok":
                    problems.append(problem)

        problems.sort(key=lambda item: (-item.get("sort_score", 0), item["move_number"]))
        total_problem_count = len(problems)
        returned = [
            {key: value for key, value in problem.items() if key != "sort_score"}
            for problem in problems[:max_problem_count]
        ]
        return {
            "problems": returned,
            "winrate_curve": {
                "points": curve,
                "drops": curve_moments["drops"],
                "hidden_tesujis": curve_moments["hidden_tesujis"],
                "missed_tesujis": curve_moments["missed_tesujis"],
                "endgame_losses": curve_moments["endgame_losses"],
                "labels": curve_moments["labels"],
                "summary": self._winrate_curve_summary(curve, curve_moments),
            },
            "total_problem_count": total_problem_count,
            "checked_count": checked_count,
            "summary": self._whole_game_review_summary(checked_count, total_problem_count, returned),
        }

    def _build_winrate_curve(self, moves, analyses, handicap_count=0):
        """功能：把 KataGo 每手 root 胜率统一换算为黑棋视角曲线。

        入参：
        - moves：当前复盘分支手顺。
        - analyses：以 turn 为 key 的 KataGo 分析字典。
        - handicap_count：让子数，用于推断手番。
        出参：曲线点列表；每个点包含 turn、黑白胜率、手番和上一手摘要。

        主要流程：
        1. 遍历第 0 手到最后一手后的所有局面。
        2. KataGo root winrate 是当前手番方视角，因此当 next_color 为白棋时换算为 100-winrate。
        3. score_lead 同理统一为黑棋目差视角。
        """
        points = []
        for turn in range(0, len(moves) + 1):
            analysis = analyses.get(turn) or {}
            root = analysis.get("root") or {}
            raw_winrate = self._number_or_none(root.get("winrate_percent"))
            raw_score = self._number_or_none(root.get("score_lead"))
            next_color = analysis.get("next_color") or next_color_for_game(moves[:turn], handicap_count)
            black_winrate = None
            white_winrate = None
            if raw_winrate is not None:
                black_winrate = round(raw_winrate if next_color == "black" else 100 - raw_winrate, 2)
                white_winrate = round(100 - black_winrate, 2)
            black_score_lead = None
            if raw_score is not None:
                black_score_lead = round(raw_score if next_color == "black" else -raw_score, 2)
            previous_move = moves[turn - 1] if turn > 0 and turn - 1 < len(moves) else None
            points.append({
                "turn": turn,
                "move_number": turn,
                "next_color": next_color,
                "black_winrate": black_winrate,
                "white_winrate": white_winrate,
                "black_score_lead": black_score_lead,
                "previous_move": self._review_move_summary(previous_move) if previous_move else None,
            })
        return points

    def _build_winrate_curve_moments(self, moves, analyses, curve):
        """功能：从胜率曲线中识别暴跌点和隐藏妙手。

        入参：
        - moves：当前复盘分支手顺。
        - analyses：以 turn 为 key 的 KataGo 分析字典。
        - curve：黑棋视角胜率曲线。
        出参：字典，包含 drops 和 hidden_tesujis 两组高亮点。

        主要流程：
        1. 对每一手比较落子前后“落子方视角胜率”的变化。
        2. 下降超过阈值记为胜率暴跌点。
        3. 上升超过阈值、或实战点接近 KataGo 首选且效果明显，记为隐藏妙手。
        """
        drops = []
        tesujis = []
        missed_tesujis = []
        endgame_losses = []
        for index, move in enumerate(moves):
            if move.get("is_pass") or move.get("is_resign"):
                continue
            before_point = curve[index] if index < len(curve) else None
            after_point = curve[index + 1] if index + 1 < len(curve) else None
            before_winrate = self._mover_winrate(before_point, move.get("color"))
            after_winrate = self._mover_winrate(after_point, move.get("color"))
            if before_winrate is None or after_winrate is None:
                continue

            delta = round(after_winrate - before_winrate, 2)
            before_analysis = analyses.get(index) or {}
            after_analysis = analyses.get(index + 1) or {}
            problem = self._problem_from_move_analysis(index, move, before_analysis, after_analysis, moves)
            base = {
                "move_number": move.get("number") or index + 1,
                "color": move.get("color"),
                "coord": str(move.get("coord") or "").upper(),
                "black_winrate_before": before_point.get("black_winrate"),
                "black_winrate_after": after_point.get("black_winrate"),
                "mover_winrate_before": before_winrate,
                "mover_winrate_after": after_winrate,
                "winrate_delta": delta,
                "best_move": (problem or {}).get("best_move"),
                "score_loss": (problem or {}).get("score_loss"),
                "winrate_loss": (problem or {}).get("winrate_loss"),
            }
            if delta <= -7:
                drops.append({
                    **base,
                    "kind": "drop",
                    "severity": "crash" if delta <= -15 else "drop",
                    "label": "胜率暴跌点" if delta <= -15 else "胜率下滑点",
                    "reason": f"{color_name(move.get('color'))} {base['coord']} 后，落子方胜率下降 {abs(delta):.1f}%。",
                })
            if self._is_hidden_tesuji_candidate(delta, problem):
                tesujis.append({
                    **base,
                    "kind": "hidden_tesuji",
                    "severity": "tesuji",
                    "label": "隐藏妙手",
                    "reason": f"{color_name(move.get('color'))} {base['coord']} 后，落子方胜率提升 {delta:.1f}%。",
                })
            if problem and problem.get("severity") != "ok":
                tag_base = {
                    **base,
                    "problem_severity": problem.get("severity"),
                    "problem_severity_label": problem.get("severity_label"),
                    "mistake_type": problem.get("mistake_type"),
                    "mistake_type_label": problem.get("mistake_type_label"),
                    "reason": problem.get("reason"),
                }
                if problem.get("mistake_type") == "endgame_loss":
                    endgame_losses.append({
                        **tag_base,
                        "kind": "endgame_loss",
                        "severity": "endgame",
                        "label": "官子损失",
                        "reason": problem.get("reason") or f"{color_name(move.get('color'))} {base['coord']} 官子价值判断有损失。",
                    })
                elif self._is_missed_tesuji_candidate(problem):
                    missed_tesujis.append({
                        **tag_base,
                        "kind": "missed_tesuji",
                        "severity": "missed",
                        "label": "错过妙手",
                        "reason": problem.get("reason") or f"{color_name(move.get('color'))} {base['coord']} 错过 KataGo 首选 {base.get('best_move') or '要点'}。",
                    })

        drops.sort(key=lambda item: (item["winrate_delta"], item["move_number"]))
        tesujis.sort(key=lambda item: (-item["winrate_delta"], item["move_number"]))
        missed_tesujis.sort(key=lambda item: (-(item.get("winrate_loss") or 0), -(item.get("score_loss") or 0), item["move_number"]))
        endgame_losses.sort(key=lambda item: (-(item.get("score_loss") or 0), item["move_number"]))
        labels = self._winrate_curve_labels(drops, missed_tesujis, endgame_losses, tesujis)
        return {
            "drops": drops[:10],
            "hidden_tesujis": tesujis[:10],
            "missed_tesujis": missed_tesujis[:10],
            "endgame_losses": endgame_losses[:10],
            "labels": labels,
        }

    def _mover_winrate(self, point, color):
        """功能：从曲线点中读取指定颜色视角的胜率。

        入参：
        - point：曲线点。
        - color：black 或 white。
        出参：该颜色胜率；缺失时返回 None。
        """
        if not point:
            return None
        if color == "black":
            return self._number_or_none(point.get("black_winrate"))
        if color == "white":
            return self._number_or_none(point.get("white_winrate"))
        return None

    def _is_hidden_tesuji_candidate(self, delta, problem):
        """功能：判断一手棋是否可作为隐藏妙手展示。

        入参：
        - delta：落子方视角胜率变化。
        - problem：同一手的 KataGo 候选比较结果。
        出参：布尔值。
        """
        if delta < 7:
            return False
        if not problem:
            return delta >= 10
        if problem.get("severity") == "ok":
            return True
        winrate_loss = problem.get("winrate_loss")
        score_loss = problem.get("score_loss")
        return (
            isinstance(winrate_loss, (int, float))
            and isinstance(score_loss, (int, float))
            and winrate_loss <= 2
            and score_loss <= 1
        )

    def _is_missed_tesuji_candidate(self, problem):
        """功能：判断问题手是否适合作为“错过妙手”标签展示。

        入参：
        - problem：_problem_from_move_analysis 生成的问题手字典。
        出参：布尔值。
        """
        if not problem or not problem.get("best_move"):
            return False
        winrate_loss = problem.get("winrate_loss")
        score_loss = problem.get("score_loss")
        if isinstance(winrate_loss, (int, float)) and winrate_loss >= 5:
            return True
        if isinstance(score_loss, (int, float)) and score_loss >= 2:
            return True
        return not bool(problem.get("actual_in_recommendations"))

    def _winrate_curve_labels(self, drops, missed_tesujis, endgame_losses, tesujis):
        """功能：生成可直接贴到胜率曲线上的问题标签。

        入参：
        - drops：胜率暴跌点列表。
        - missed_tesujis：错过妙手列表。
        - endgame_losses：官子损失列表。
        - tesujis：隐藏妙手列表。
        出参：最多 12 个曲线标签，按手数排序并避免同一手重复标注。

        主要流程：
        1. 优先保留胜率暴跌和官子损失这类复盘优先级最高的标签。
        2. 再补充错过妙手和隐藏妙手。
        3. 同一手如果命中多个类型，只保留优先级更高的标签，减少曲线拥挤。
        """
        ordered_groups = [
            ("drop", drops[:6]),
            ("endgame_loss", endgame_losses[:4]),
            ("missed_tesuji", missed_tesujis[:6]),
            ("hidden_tesuji", tesujis[:4]),
        ]
        labels_by_move = {}
        for _, items in ordered_groups:
            for item in items:
                move_number = item.get("move_number")
                if not move_number or move_number in labels_by_move:
                    continue
                labels_by_move[move_number] = {
                    "kind": item.get("kind"),
                    "label": item.get("label"),
                    "move_number": move_number,
                    "color": item.get("color"),
                    "coord": item.get("coord"),
                    "winrate_delta": item.get("winrate_delta"),
                    "winrate_loss": item.get("winrate_loss"),
                    "score_loss": item.get("score_loss"),
                    "best_move": item.get("best_move"),
                    "reason": item.get("reason"),
                    "mistake_type": item.get("mistake_type"),
                    "mistake_type_label": item.get("mistake_type_label"),
                }
        return [
            labels_by_move[move_number]
            for move_number in sorted(labels_by_move)
        ][:12]

    def _winrate_curve_summary(self, curve, moments):
        """功能：生成胜率曲线摘要。

        入参：
        - curve：黑棋视角胜率曲线点。
        - moments：高亮点集合。
        出参：摘要字典。
        """
        start = curve[0].get("black_winrate") if curve else None
        end = curve[-1].get("black_winrate") if curve else None
        return {
            "perspective": "black",
            "text": "曲线为黑棋胜率视角；红点为暴跌，绿点为隐藏妙手。",
            "start_black_winrate": start,
            "end_black_winrate": end,
            "drop_count": len(moments.get("drops") or []),
            "hidden_tesuji_count": len(moments.get("hidden_tesujis") or []),
            "missed_tesuji_count": len(moments.get("missed_tesujis") or []),
            "endgame_loss_count": len(moments.get("endgame_losses") or []),
            "label_count": len(moments.get("labels") or []),
        }

    def _log_whole_game_review_completed(self, game, result, analysis_result, duration_ms):
        """功能：写入整盘复盘完成审计日志。

        入参：
        - game：棋局响应字典。
        - result：整盘复盘返回结果。
        - analysis_result：底层分析引擎返回结果。
        - duration_ms：整盘复盘总耗时毫秒。
        出参：无；日志失败不影响接口返回。

        主要流程：
        1. 记录 KataGo 整盘筛选的问题手数量、耗时和模型信息。
        2. 整盘复盘本身不调用 LLM，因此 token 记录为 0。
        3. 写入 backend/log/ai_calls-YYYYMMDD.jsonl，event 用于后续 grep。
        """
        if not self.ai_call_logger:
            return
        token_summary = self._llm_token_summary([])
        record = {
            "event": "whole_game_review_completed",
            "intent": "whole_game_review",
            "status": result.get("status"),
            "duration_ms": duration_ms,
            "game_id": game.get("id"),
            "move_count": result.get("move_count"),
            "analyzed_move_count": result.get("analyzed_move_count"),
            "problem_count": result.get("problem_count"),
            "returned_problem_count": result.get("returned_problem_count"),
            "llm_review_count": result.get("llm_review_count"),
            "provider": result.get("provider"),
            "model": result.get("model"),
            "top_n": result.get("top_n"),
            "max_visits": result.get("max_visits"),
            "llm_call_count": token_summary["call_count"],
            "llm_total_tokens": token_summary["total_tokens"],
            "llm_input_tokens": token_summary["input_tokens"],
            "llm_output_tokens": token_summary["output_tokens"],
            "token_usage": token_summary,
            "note": "整盘复盘完成。KataGo 负责全盘筛选问题手；LLM 仅在用户点击单手 AI讲解时调用。",
        }
        try:
            self.ai_call_logger(record)
        except Exception:
            pass

    def _llm_token_summary(self, payload):
        """功能：从分析结果中汇总 LLM token 用量。

        入参：
        - payload：可能包含 token_usage 或 usage_metadata 的任意嵌套结构。
        出参：字典，包含 call_count、total_tokens、input_tokens、output_tokens。
        """
        summary = {
            "call_count": 0,
            "total_tokens": 0,
            "input_tokens": 0,
            "output_tokens": 0,
        }

        def visit(value):
            if isinstance(value, dict):
                preferred_usage = None
                for usage_key in ("token_usage", "usage_metadata"):
                    candidate = value.get(usage_key)
                    if isinstance(candidate, dict) and self._looks_like_token_usage(candidate):
                        preferred_usage = candidate
                        break
                if preferred_usage is not None:
                    visit(preferred_usage)
                    for key, item in value.items():
                        if key not in {"token_usage", "usage_metadata"}:
                            visit(item)
                    return
                if self._looks_like_token_usage(value):
                    summary["call_count"] += 1
                    summary["total_tokens"] += self._token_int(
                        value,
                        "total_tokens",
                        "total",
                    )
                    summary["input_tokens"] += self._token_int(
                        value,
                        "input_tokens",
                        "prompt_tokens",
                        "prompt",
                    )
                    summary["output_tokens"] += self._token_int(
                        value,
                        "output_tokens",
                        "completion_tokens",
                        "completion",
                    )
                    return
                for item in value.values():
                    visit(item)
                return
            if isinstance(value, list):
                for item in value:
                    visit(item)

        visit(payload)
        return summary

    def _looks_like_token_usage(self, value):
        """功能：判断字典是否像模型 token 用量对象。

        入参：
        - value：任意字典。
        出参：布尔值。
        """
        token_keys = {
            "total_tokens",
            "input_tokens",
            "output_tokens",
            "prompt_tokens",
            "completion_tokens",
        }
        return any(key in value for key in token_keys)

    def _token_int(self, value, *keys):
        """功能：从 token 用量字典中读取整数值。

        入参：
        - value：token 用量字典。
        - keys：候选字段名。
        出参：整数；缺失或非法时返回 0。
        """
        for key in keys:
            raw_value = value.get(key)
            if isinstance(raw_value, bool) or raw_value is None:
                continue
            try:
                return int(raw_value)
            except (TypeError, ValueError):
                continue
        return 0

    def _problem_from_move_analysis(self, index, move, before_analysis, after_analysis, moves=None):
        """功能：判断单手是否属于整盘复盘中的问题手。

        入参：
        - index：0 基手数索引；第 index+1 手是当前实战手。
        - move：当前实战落子。
        - before_analysis：落子前的 KataGo 分析。
        - after_analysis：落子后的 KataGo 分析，用于估算实战手结果。
        - moves：当前复盘分支完整手顺，用于识别阶段、劫争和局部形状。
        出参：问题手字典；无法分析时返回 None；正常手 severity 为 ok。
        """
        moves = moves or []
        recommendations = before_analysis.get("recommendations") or []
        if not recommendations:
            return None
        actual_move = str(move.get("coord") or "").upper()
        best = recommendations[0]
        best_move = str(best.get("move") or best.get("coord") or "").upper()
        actual_info = self._find_recommendation(recommendations, actual_move)
        actual_estimate = self._actual_move_estimate_from_after(after_analysis)
        actual_source = "recommendation" if actual_info else "after_root"
        actual_winrate = self._number_or_none((actual_info or {}).get("winrate_percent"))
        actual_score = self._number_or_none((actual_info or {}).get("score_lead"))
        if actual_winrate is None:
            actual_winrate = actual_estimate.get("winrate_percent")
        if actual_score is None:
            actual_score = actual_estimate.get("score_lead")

        best_winrate = self._number_or_none(best.get("winrate_percent"))
        best_score = self._number_or_none(best.get("score_lead"))
        winrate_loss = self._positive_loss(best_winrate, actual_winrate)
        score_loss = self._positive_loss(best_score, actual_score)
        severity, severity_label, severity_rank = self._classify_problem_move(
            score_loss,
            winrate_loss,
            bool(actual_info),
            actual_move == best_move,
        )
        problem_type = self._classify_problem_type(
            index,
            move,
            moves,
            actual_move,
            best_move,
            score_loss,
            winrate_loss,
            bool(actual_info),
        )
        return {
            "move_number": move.get("number") or index + 1,
            "color": move.get("color"),
            "coord": actual_move,
            "actual_move": actual_move,
            "best_move": best_move,
            "mistake_type": problem_type["type"],
            "mistake_type_label": problem_type["label"],
            "mistake_type_reason": problem_type["reason"],
            "severity": severity,
            "severity_label": severity_label,
            "actual_in_recommendations": bool(actual_info),
            "actual_source": actual_source,
            "best_winrate": best_winrate,
            "actual_winrate": actual_winrate,
            "winrate_loss": winrate_loss,
            "best_score_lead": best_score,
            "actual_score_lead": actual_score,
            "score_loss": score_loss,
            "best_visits": best.get("visits"),
            "actual_visits": (actual_info or {}).get("visits"),
            "best_pv": best.get("pv") or [],
            "actual_pv": (actual_info or {}).get("pv") or [],
            "reason": self._problem_reason(best_move, actual_move, score_loss, winrate_loss, bool(actual_info)),
            "sort_score": self._problem_sort_score(severity_rank, score_loss, winrate_loss),
        }

    def _classify_problem_type(
        self,
        index,
        move,
        moves,
        actual_move,
        best_move,
        score_loss,
        winrate_loss,
        actual_in_recommendations,
    ):
        """功能：把问题手归类为具体复盘学习类型。

        入参：
        - index：0 基手数索引。
        - move：当前实战落子。
        - moves：当前复盘分支完整手顺。
        - actual_move：实战坐标。
        - best_move：KataGo 首选坐标。
        - score_loss：目差损失。
        - winrate_loss：胜率损失。
        - actual_in_recommendations：实战点是否在 KataGo TopN 候选中。
        出参：字典，包含 type、label、reason。

        主要流程：
        1. 优先识别劫争和死活这类战术性错误。
        2. 再按对局阶段区分布局、定式和官子。
        3. 其余中盘问题归为攻防急所遗漏。
        """
        move_number = move.get("number") or index + 1
        total_moves = max(len(moves), move_number)
        actual_point = self._point_from_coord(actual_move)
        best_point = self._point_from_coord(best_move)
        before_board = board_from_moves(moves[:index]) if moves else [[None for _ in range(BOARD_SIZE)] for _ in range(BOARD_SIZE)]

        if self._looks_like_ko_problem(index, move, moves):
            return self._problem_type_result(
                "ko_fight",
                "本手或相邻手出现单子提子，且当前为明显损失手，优先按劫争判断复核。",
            )

        if self._looks_like_life_and_death_problem(before_board, actual_point, best_point, score_loss, winrate_loss):
            return self._problem_type_result(
                "life_and_death",
                "局部棋串气紧或损失巨大，重点检查死活、攻杀和连接断点。",
            )

        if self._looks_like_endgame_problem(move_number, total_moves, score_loss, winrate_loss):
            return self._problem_type_result(
                "endgame_loss",
                "已进入后半盘，主要损失体现为目差，适合按官子价值复盘。",
            )

        if self._looks_like_joseki_problem(move_number, before_board, actual_point, best_point, actual_in_recommendations):
            return self._problem_type_result(
                "joseki_choice",
                "开局角部附近已有接触，实战点偏离推荐变化，按定式选择复核。",
            )

        if move_number <= 40:
            return self._problem_type_result(
                "opening_direction",
                "处于布局阶段，问题更可能来自大场选择、方向和全局配置。",
            )

        return self._problem_type_result(
            "attack_defense_urgent",
            "中盘阶段未命中 KataGo 急所，重点检查攻防轻重、先手价值和弱棋方向。",
        )

    def _problem_type_result(self, problem_type, reason):
        """功能：生成问题手类型结果。

        入参：
        - problem_type：问题手类型枚举。
        - reason：分类原因。
        出参：包含 type、label、reason 的字典。
        """
        return {
            "type": problem_type,
            "label": PROBLEM_TYPE_LABELS.get(problem_type, problem_type),
            "reason": reason,
        }

    def _point_from_coord(self, coord):
        """功能：把围棋坐标转换为 x/y 点。

        入参：
        - coord：例如 D16、Q4。
        出参：包含 x、y 的字典；无效坐标返回 None。
        """
        text = str(coord or "").upper()
        match = re.match(r"^([A-HJ-T])([1-9]|1[0-9])$", text)
        if not match:
            return None
        x = LETTERS.find(match.group(1))
        row = int(match.group(2))
        if x < 0 or row < 1 or row > BOARD_SIZE:
            return None
        return {"x": x, "y": BOARD_SIZE - row}

    def _looks_like_ko_problem(self, index, move, moves):
        """功能：判断问题手是否像劫争判断错误。

        入参：
        - index：当前手索引。
        - move：当前落子。
        - moves：完整手顺。
        出参：布尔值。
        """
        nearby_moves = moves[max(0, index - 2): min(len(moves), index + 3)]
        for item in [move, *nearby_moves]:
            captured = item.get("captured_stones") if isinstance(item, dict) else None
            if isinstance(captured, list) and len(captured) == 1:
                return True
        return False

    def _looks_like_life_and_death_problem(self, board, actual_point, best_point, score_loss, winrate_loss):
        """功能：判断问题手是否像死活误判。

        入参：
        - board：落子前棋盘。
        - actual_point：实战点。
        - best_point：KataGo 首选点。
        - score_loss：目差损失。
        - winrate_loss：胜率损失。
        出参：布尔值。
        """
        tactical_loss = (
            (isinstance(score_loss, (int, float)) and score_loss >= 6)
            or (isinstance(winrate_loss, (int, float)) and winrate_loss >= 12)
        )
        if not tactical_loss:
            return False
        return (
            self._has_low_liberty_neighbor(board, actual_point)
            or self._has_low_liberty_neighbor(board, best_point)
            or self._near_existing_stones(board, actual_point, radius=1) >= 3
        )

    def _looks_like_endgame_problem(self, move_number, total_moves, score_loss, winrate_loss):
        """功能：判断问题手是否像官子损失。

        入参：
        - move_number：手数。
        - total_moves：当前复盘分支总手数。
        - score_loss：目差损失。
        - winrate_loss：胜率损失。
        出参：布尔值。
        """
        late_by_count = move_number >= 140
        late_by_ratio = total_moves >= 80 and move_number >= int(total_moves * 0.72)
        score_driven = isinstance(score_loss, (int, float)) and score_loss >= 0.8
        not_huge_swing = not isinstance(winrate_loss, (int, float)) or winrate_loss < 10
        return (late_by_count or late_by_ratio) and score_driven and not_huge_swing

    def _looks_like_joseki_problem(self, move_number, board, actual_point, best_point, actual_in_recommendations):
        """功能：判断问题手是否像定式选择错误。

        入参：
        - move_number：手数。
        - board：落子前棋盘。
        - actual_point：实战点。
        - best_point：KataGo 首选点。
        - actual_in_recommendations：实战点是否在候选内。
        出参：布尔值。
        """
        if move_number > 80 or actual_in_recommendations:
            return False
        if not self._in_corner_area(actual_point) and not self._in_corner_area(best_point):
            return False
        return (
            self._near_existing_stones(board, actual_point, radius=3) >= 2
            or self._near_existing_stones(board, best_point, radius=3) >= 2
        )

    def _in_corner_area(self, point):
        """功能：判断坐标是否位于角部定式常见区域。

        入参：
        - point：x/y 坐标字典。
        出参：布尔值。
        """
        if not point:
            return False
        return (
            (point["x"] <= 5 or point["x"] >= BOARD_SIZE - 6)
            and (point["y"] <= 5 or point["y"] >= BOARD_SIZE - 6)
        )

    def _near_existing_stones(self, board, point, radius=2):
        """功能：统计某点附近已有棋子数量。

        入参：
        - board：棋盘。
        - point：x/y 坐标。
        - radius：曼哈顿近似半径。
        出参：附近棋子数量。
        """
        if not point:
            return 0
        count = 0
        for y in range(max(0, point["y"] - radius), min(BOARD_SIZE, point["y"] + radius + 1)):
            for x in range(max(0, point["x"] - radius), min(BOARD_SIZE, point["x"] + radius + 1)):
                if abs(x - point["x"]) + abs(y - point["y"]) > radius:
                    continue
                if board[y][x]:
                    count += 1
        return count

    def _has_low_liberty_neighbor(self, board, point):
        """功能：判断某点相邻棋串是否气紧。

        入参：
        - board：棋盘。
        - point：x/y 坐标。
        出参：相邻任一棋串气数小于等于 2 时返回 True。
        """
        if not point:
            return False
        seen = set()
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            x = point["x"] + dx
            y = point["y"] + dy
            if not is_on_board(x, y) or not board[y][x] or (x, y) in seen:
                continue
            group, liberties = group_and_liberties(board, x, y)
            seen.update(group)
            if len(liberties) <= 2:
                return True
        return False

    def _find_recommendation(self, recommendations, coord):
        """功能：在 KataGo 候选点中查找实战落点。

        入参：
        - recommendations：KataGo 返回的候选点列表。
        - coord：实战坐标。
        出参：匹配的候选点字典；不存在时返回 None。
        """
        target = str(coord or "").upper()
        for item in recommendations:
            move = str(item.get("move") or item.get("coord") or "").upper()
            if move == target:
                return item
        return None

    def _actual_move_estimate_from_after(self, after_analysis):
        """功能：从落子后局面估算实战手对落子方的胜率和目差。

        入参：
        - after_analysis：第 N 手后的 KataGo 分析；此时轮到对手。
        出参：字典，包含从刚落子一方视角换算后的 winrate_percent 和 score_lead。
        """
        root = after_analysis.get("root") or {}
        winrate = self._number_or_none(root.get("winrate_percent"))
        score = self._number_or_none(root.get("score_lead"))
        return {
            "winrate_percent": round(100 - winrate, 2) if winrate is not None else None,
            "score_lead": round(-score, 2) if score is not None else None,
        }

    def _classify_problem_move(self, score_loss, winrate_loss, actual_in_recommendations, is_best_move):
        """功能：按目差损失和胜率损失划分问题手严重程度。

        入参：
        - score_loss：相对首选点的目差损失。
        - winrate_loss：相对首选点的胜率损失。
        - actual_in_recommendations：实战手是否在 KataGo TopN 候选中。
        - is_best_move：实战手是否就是首选点。
        出参：三元组，包含机器枚举、中文标签和排序等级。
        """
        if is_best_move:
            return "ok", "正常", 0
        score = score_loss if isinstance(score_loss, (int, float)) else None
        winrate = winrate_loss if isinstance(winrate_loss, (int, float)) else None
        if (score is not None and score >= 5) or (winrate is not None and winrate >= 12):
            return "blunder", "严重问题", 4
        if (score is not None and score >= 2.5) or (winrate is not None and winrate >= 7):
            return "mistake", "问题手", 3
        if (score is not None and score >= 1) or (winrate is not None and winrate >= 3):
            return "inaccuracy", "缓手", 2
        if not actual_in_recommendations:
            return "question", "疑问手", 1
        return "ok", "正常", 0

    def _problem_reason(self, best_move, actual_move, score_loss, winrate_loss, actual_in_recommendations):
        """功能：生成人类可读的问题手原因。

        入参：
        - best_move：KataGo 首选点。
        - actual_move：实战点。
        - score_loss：目差损失。
        - winrate_loss：胜率损失。
        - actual_in_recommendations：实战点是否在候选点中。
        出参：中文说明文本。
        """
        parts = [f"KataGo 首选 {best_move}，实战为 {actual_move}。"]
        if score_loss is not None:
            parts.append(f"目差约损失 {score_loss:.1f} 目。")
        if winrate_loss is not None:
            parts.append(f"胜率约下降 {winrate_loss:.1f}%。")
        if not actual_in_recommendations:
            parts.append("实战点未进入当前 TopN 候选，需要重点复核。")
        return "".join(parts)

    def _problem_sort_score(self, severity_rank, score_loss, winrate_loss):
        """功能：计算问题手排序分值。

        入参：
        - severity_rank：严重程度等级。
        - score_loss：目差损失。
        - winrate_loss：胜率损失。
        出参：数值越大越靠前。
        """
        score_part = score_loss if isinstance(score_loss, (int, float)) else 0
        winrate_part = winrate_loss if isinstance(winrate_loss, (int, float)) else 0
        return severity_rank * 1000 + score_part * 20 + winrate_part

    def _whole_game_review_summary(self, checked_count, total_problem_count, problems):
        """功能：生成整盘复盘摘要。

        入参：
        - checked_count：成功检查的普通落子手数。
        - total_problem_count：识别出的问题手总数。
        - problems：实际返回给前端的问题手列表。
        出参：摘要字典，包含一句话文本和最大问题手。
        """
        largest = problems[0] if problems else None
        if checked_count == 0:
            text = "KataGo 未返回可用候选点，暂时无法生成问题手列表。"
        elif total_problem_count == 0:
            text = f"共分析 {checked_count} 手，未发现明显问题手。"
        else:
            text = f"共分析 {checked_count} 手，发现 {total_problem_count} 个值得复盘的问题手。"
        return {
            "text": text,
            "largest_problem": largest,
        }

    def _positive_loss(self, best_value, actual_value):
        """功能：计算首选点与实战点之间的非负损失。

        入参：
        - best_value：首选点评估值。
        - actual_value：实战点评估值。
        出参：非负差值；任一值缺失时返回 None。
        """
        best = self._number_or_none(best_value)
        actual = self._number_or_none(actual_value)
        if best is None or actual is None:
            return None
        return round(max(0, best - actual), 2)

    def _number_or_none(self, value):
        """功能：把外部数值转换为 float。

        入参：
        - value：可能是 int、float 或数字字符串。
        出参：float；无法转换时返回 None。
        """
        if isinstance(value, bool) or value is None:
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    def _bounded_int(self, value, default, minimum, maximum):
        """功能：把外部整数参数限制在指定范围内。

        入参：
        - value：外部传入值。
        - default：转换失败时使用的默认值。
        - minimum：最小值。
        - maximum：最大值。
        出参：位于区间内的整数。
        """
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            parsed = default
        return max(minimum, min(maximum, parsed))

    def _is_human_coord(self, coord):
        """功能：判断坐标是否为 19 路人类棋盘坐标。

        入参：
        - coord：坐标文本，例如 D16。
        出参：布尔值。
        """
        match = re.fullmatch(r"([A-HJ-T])([1-9]|1[0-9])", str(coord or "").upper())
        if not match:
            return False
        letter, row_text = match.groups()
        return letter in LETTERS and 1 <= int(row_text) <= BOARD_SIZE

    def _random_legal_candidate(self, game):
        """功能：从当前棋局中随机选择一个合法落点。

        入参：
        - game：棋局响应字典。
        出参：候选点字典，包含 x、y、coord、color；没有合法点时返回 None。
        """
        candidates = self._legal_candidates(game)
        return random.choice(candidates) if candidates else None

    def _ai_decision(self, game, board, legal_candidates, intent):
        """功能：通过注入的 AI 引擎生成落子或支招决策。

        入参：
        - game：棋局响应字典。
        - board：当前棋盘二维数组。
        - legal_candidates：合法候选点列表。
        - intent：play 表示 AI 真正落子，hint 表示 AI 支招。
        出参：AI 决策字典，至少包含 move、reason、status、provider。

        主要流程：
        1. 如果应用启动时注入了真实 AI 引擎，则调用对应 choose_move/suggest_move。
        2. 如果没有注入或引擎抛错，则回退到随机合法点，保证对局不中断。
        """
        try:
            if self.ai_engine and intent == "hint":
                return self.ai_engine.suggest_move(game, board, legal_candidates)
            if self.ai_engine:
                return self.ai_engine.choose_move(game, board, legal_candidates)
        except Exception as exc:
            return self._fallback_ai_decision(legal_candidates, f"AI 引擎异常：{exc}")
        return self._fallback_ai_decision(legal_candidates, "未配置 AI 引擎。")

    def _fallback_ai_decision(self, legal_candidates, reason):
        """功能：生成随机合法点兜底决策。

        入参：
        - legal_candidates：合法候选点列表。
        - reason：进入兜底的原因。
        出参：AI 决策字典。
        """
        if not legal_candidates:
            return {
                "move": "PASS",
                "reason": "没有找到合法落点，选择停一手。",
                "status": "mock",
                "provider": "application-random-fallback",
                "fallback_reason": reason,
            }

        candidate = random.choice(legal_candidates)
        return {
            "move": candidate["coord"],
            "reason": f"兜底随机选择 {candidate['coord']}。{reason}",
            "status": "mock",
            "provider": "application-random-fallback",
            "fallback_reason": reason,
        }

    def _candidate_from_ai_decision(self, decision, legal_candidates):
        """功能：把 AI 返回的坐标决策转换为已校验的候选点。

        入参：
        - decision：AI 引擎返回的决策字典。
        - legal_candidates：当前局面合法候选点列表。
        出参：合法候选点字典；PASS 或非法坐标时返回 None。
        """
        move_text = str(decision.get("move") or decision.get("coord") or "").strip().upper()
        if move_text in {"PASS", "停一手"}:
            decision["is_pass"] = True
            return None

        legal_by_coord = {candidate["coord"].upper(): candidate for candidate in legal_candidates}
        candidate = legal_by_coord.get(move_text)
        if candidate:
            return candidate

        if legal_candidates:
            fallback_candidate = random.choice(legal_candidates)
            decision["move"] = fallback_candidate["coord"]
            decision["status"] = "fallback"
            decision["fallback_reason"] = f"AI 返回了非法坐标 {move_text or '空'}，已随机选择合法点。"
            decision["reason"] = (
                f"{decision.get('reason') or 'AI 返回坐标不可用。'} "
                f"系统改为合法点 {fallback_candidate['coord']}。"
            )
            return fallback_candidate

        decision["is_pass"] = True
        return None

    def _normalize_dead_stones(self, board, stones):
        """功能：校验并规范化死子坐标列表。

        入参：
        - board：当前终局棋盘。
        - stones：待标记死子的坐标列表。
        出参：去重后的死子列表，每项包含 x、y、coord、color，并保留 AI 来源、理由和置信度。

        主要流程：
        1. 逐项读取 x/y 并检查坐标范围。
        2. 检查该点当前必须有棋子，空点不能标为死子。
        3. 用集合去重，避免重复点击造成重复记录。
        4. 补齐人类坐标和棋子颜色，并保留 source、reason、confidence 等复盘信息后返回。
        """
        normalized = []
        seen = set()
        for stone in stones or []:
            x = stone.get("x") if isinstance(stone, dict) else None
            y = stone.get("y") if isinstance(stone, dict) else None
            if not is_on_board(x, y):
                raise ApplicationError(
                    "dead_stone_out_of_board",
                    status=400,
                    message="死子坐标超出棋盘。",
                )

            if (x, y) in seen:
                continue

            color = board[y][x]
            if color is None:
                raise ApplicationError(
                    "dead_stone_must_be_existing_stone",
                    status=400,
                    message=f"{coordinate(x, y)} 没有棋子，不能标记为死子。",
                )

            seen.add((x, y))
            normalized_stone = {
                "x": x,
                "y": y,
                "coord": coordinate(x, y),
                "color": color,
            }
            for metadata_key in ("source", "reason", "confidence"):
                if metadata_key in stone:
                    normalized_stone[metadata_key] = stone[metadata_key]
            normalized.append(normalized_stone)
        return normalized

    def undo_move(self, game_id):
        """功能：撤销当前棋局最后一手。

        入参：
        - game_id：棋局 ID。
        出参：字典，包含更新后的 game 和被撤销的 removed 手。

        主要流程：
        1. 校验棋局存在且至少有一手。
        2. 删除最后一手。
        3. 如果撤销前棋局已结束或处于死子确认，则同步清除终局/确认信息。
        4. 根据剩余手顺重算 time_state，保证撤销后棋钟也回退。
        """
        game = self.get_game(game_id)
        if not game["moves"]:
            raise ApplicationError("no_moves_to_undo")

        removed = game["moves"][-1]
        clear_end = bool(game["ended_at"] or game.get("scoring_status") == "confirming")
        updated_game = self.repository.undo_move(game_id, removed, clear_end)
        updated_game = self.repository.update_game(
            game_id,
            {
                "time_state": time_state_after_moves(
                    updated_game.get("time_control"),
                    updated_game["moves"],
                ),
                "updated_at": now_iso(),
            },
        )
        return {"game": updated_game, "removed": removed}

    def undo_turn(self, game_id):
        """功能：悔一步，撤销最近一轮黑白落子。

        入参：
        - game_id：棋局 ID。
        出参：字典，包含更新后的 game 和 removed 被撤销手列表。

        主要流程：
        1. 校验棋局存在且至少有一手。
        2. 从尾部最多取 2 手删除；如果只有 1 手，则只删除 1 手。
        3. 如果撤销前棋局已结束或处于死子确认，则同步清除终局/确认信息。
        4. 根据剩余手顺重算 time_state，保证多次悔棋后棋钟也持续回退。
        """
        game = self.get_game(game_id)
        if not game["moves"]:
            raise ApplicationError("no_moves_to_undo")

        removed = game["moves"][-2:]
        clear_end = bool(game["ended_at"] or game.get("scoring_status") == "confirming")
        updated_game = self.repository.undo_moves(game_id, removed, clear_end)
        updated_game = self.repository.update_game(
            game_id,
            {
                "time_state": time_state_after_moves(
                    updated_game.get("time_control"),
                    updated_game["moves"],
                ),
                "updated_at": now_iso(),
            },
        )
        return {"game": updated_game, "removed": removed}

    def clear_moves(self, game_id):
        """功能：清空当前棋局所有手顺和初始摆子。

        入参：
        - game_id：棋局 ID。
        出参：字典，包含清空后的 game，棋盘恢复为空棋盘。

        主要流程：
        1. 校验棋局存在。
        2. 删除全部手顺并清空终局信息。
        3. 按当前 time_control 重置双方棋钟。
        """
        self.get_game(game_id)
        game = self.repository.clear_moves(game_id)
        game = self.repository.update_game(
            game_id,
            {
                "time_state": initial_time_state(game.get("time_control")),
                "updated_at": now_iso(),
            },
        )
        return {"game": game}
