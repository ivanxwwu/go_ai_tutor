from datetime import datetime, timezone

from go_tutor.config import BOARD_SIZE
from go_tutor.domain.rules import color_name
from go_tutor.domain.rules import coordinate, group_and_liberties


def now_iso():
    """功能：生成当前 UTC 时间的 ISO 8601 字符串。

    入参：无。
    出参：当前时间字符串，用于 AI mock 记录创建时间。
    """
    return datetime.now(timezone.utc).isoformat()


class MockLangChainAdvisor:
    """LangChain 接入点：后续把这里替换成真实 chain.invoke(...) 即可。"""

    def review(self, game, move):
        """功能：生成一条模拟 AI 点评。

        入参：
        - game：当前棋局响应字典，用于后续真实 AI 构造上下文。
        - move：本手记录字典，包含颜色、坐标、pass/resign 等信息。
        出参：AI 交互字典，包含 provider、prompt、commentary、suggestions 等。

        主要流程：
        1. 根据本手类型生成自然语言动作描述。
        2. 拼出 mock prompt。
        3. 返回固定文案，保留未来 LangChain 接入的响应结构。
        """
        if move.get("is_pass"):
            action = f"{color_name(move['color'])}停一手。"
        elif move.get("is_resign"):
            action = f"{color_name(move['color'])}认输。"
        else:
            action = f"{color_name(move['color'])}落在 {move['coord']}。"

        prompt = f"请点评 19 路围棋第 {move['number']} 手：{action}"
        move_comment = move.get("comment") or ""
        if move_comment.startswith("AI教练："):
            provider = "katago-gtp" if "KataGo" in move_comment else "ai-move-engine"
            return {
                "status": "ok",
                "provider": provider,
                "prompt": prompt,
                "commentary": move_comment,
                "suggestions": [
                    "本手理由由对弈 AI 返回",
                    "候选点和变化图后续可继续增强",
                    "形势判断可点击按钮查看",
                ],
                "created_at": now_iso(),
            }

        response = (
            "AI点评功能即将上线。当前 demo 已由后端记录本手棋和一次模拟 AI 交互；"
            "后续会接入 LangChain 调用大模型，返回局面判断、候选点和变化图。"
        )
        if move.get("comment"):
            response = f"{move['comment']} {response}"
        return {
            "status": "mock",
            "provider": "langchain-placeholder",
            "prompt": prompt,
            "commentary": response,
            "suggestions": [
                "候选点推荐即将上线",
                "形势判断可点击按钮查看",
                "局部变化分析即将上线",
            ],
            "created_at": now_iso(),
        }

    def judge_position(self, game, board, formal_score, heuristic_estimate):
        """功能：生成一条本地形势判断。

        入参：
        - game：当前棋局响应字典，用于读取手数和贴目。
        - board：当前棋盘二维数组，当前实现不直接修改。
        - formal_score：当前规则集正式计分口径的参考结果。
        - heuristic_estimate：领域层影响力估算结果，作为本地输出来源。
        出参：本地形势判断字典，包含 provider、commentary、ownership_points 等。

        主要流程：
        1. 读取手数、贴目和估算领先信息。
        2. 用领域层估算结果生成所有权图。
        3. 返回稳定结构，供前端绘制黑白小方块。
        """
        move_count = len(game.get("moves", []))
        lead = heuristic_estimate["lead"]
        if lead["color"] is None:
            lead_text = "当前形势双方接近。"
        else:
            color = color_name(lead["color"])
            lead_text = f"本地判断：{color}领先约 {lead['stones']} 子。"

        prompt = (
            "本地判断当前 19 路围棋形势，返回每个空点的所有权估算、"
            f"双方估算子数和领先方。当前手数：{move_count}，贴目：{game.get('komi')}。"
        )
        commentary = (
            f"{lead_text} 当前使用后端规则计分和影响力算法生成所有权图，"
            "用于快速复盘和本地形势参考。"
        )
        return {
            "status": "local",
            "provider": "local-position-estimator",
            "prompt": prompt,
            "commentary": commentary,
            "ownership_points": heuristic_estimate["ownership_points"],
            "estimated_territory": heuristic_estimate["estimated_territory"],
            "estimated_count": heuristic_estimate["estimated_count"],
            "lead": lead,
            "formal_score": formal_score["details"]["score"],
            "formal_count": formal_score["details"].get("count", formal_score["details"].get("chinese_count")),
            "created_at": now_iso(),
        }

    def mark_dead_stones(self, game, board):
        """功能：生成一条模拟 AI 死子识别结果。

        入参：
        - game：当前棋局响应字典，用于构造 AI 上下文。
        - board：双方连续停一手后的棋盘二维数组。
        出参：AI 死子识别字典，包含 provider、prompt、commentary、dead_stones 等。

        主要流程：
        1. 遍历棋盘上的所有棋串，避免重复分析同一串。
        2. mock 阶段只把“只剩 1 气的小棋串”标为候选死子。
        3. 为每颗候选死子补充坐标、颜色、置信度和原因。
        4. 返回稳定结构，后续可替换为 LangChain 或围棋专用引擎输出。
        """
        dead_stones = []
        visited = set()

        for y in range(BOARD_SIZE):
            for x in range(BOARD_SIZE):
                color = board[y][x]
                if color not in {"black", "white"} or (x, y) in visited:
                    continue

                group, liberties = group_and_liberties(board, x, y)
                visited.update(group)
                if not self._looks_dead_by_mock(group, liberties):
                    continue

                for stone_x, stone_y in sorted(group):
                    dead_stones.append(
                        {
                            "x": stone_x,
                            "y": stone_y,
                            "coord": coordinate(stone_x, stone_y),
                            "color": color,
                            "source": "ai_mock",
                            "confidence": 0.72,
                            "reason": f"mock 判断该棋串只剩 {len(liberties)} 气，终局时高度可疑。",
                        }
                    )

        prompt = (
            "请识别双方连续停一手后的围棋终局死子，返回候选死子坐标、颜色、"
            f"判断理由和置信度。当前手数：{len(game.get('moves', []))}。"
        )
        commentary = (
            f"AI mock 已自动标记 {len(dead_stones)} 颗候选死子。"
            "当前 demo 只识别低气小棋串；后续会接入真实围棋 AI 做死活判断。"
        )
        return {
            "status": "mock",
            "provider": "langchain-dead-stone-placeholder",
            "prompt": prompt,
            "commentary": commentary,
            "dead_stones": dead_stones,
            "created_at": now_iso(),
        }

    def _looks_dead_by_mock(self, group, liberties):
        """功能：用保守启发式判断棋串是否应被 mock 标记为候选死子。

        入参：
        - group：棋串坐标集合。
        - liberties：棋串气的坐标集合。
        出参：布尔值，True 表示 mock 建议标记为死子。
        """
        return len(group) <= 6 and len(liberties) <= 1
