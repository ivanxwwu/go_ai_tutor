import unittest

from go_tutor.application.game_service import ApplicationError, GameApplicationService
from go_tutor.domain.rules import (
    empty_board,
    ko_violation_type,
    place_stone_and_capture,
)
from go_tutor.infrastructure.advisor import MockLangChainAdvisor


def move(number, color, snapshot):
    """功能：构造用于超级劫测试的最小手顺记录。

    入参：
    - number：手数。
    - color：本手颜色。
    - snapshot：该手之后的棋盘快照。
    出参：符合应用服务读取格式的 move 字典。
    """
    return {
        "id": number,
        "game_id": "superko-demo",
        "parent_move_id": number - 1 if number > 1 else None,
        "number": number,
        "x": None,
        "y": None,
        "coord": None,
        "color": color,
        "is_pass": False,
        "is_resign": False,
        "captured_stones": [],
        "board_snapshot": snapshot,
        "comment": None,
        "time_spent_ms": None,
        "created_at": "2026-05-16T00:00:00+00:00",
        "ai_interaction": {},
    }


class FakeRepository:
    """功能：为应用服务测试提供只读假仓储。"""

    def __init__(self, game):
        """功能：保存待测试棋局。

        入参：
        - game：待返回给应用服务的棋局字典。
        出参：无；初始化假仓储。
        """
        self.game = game

    def get_game(self, game_id):
        """功能：按 ID 返回测试棋局。

        入参：
        - game_id：棋局 ID。
        出参：匹配时返回棋局，否则返回 None。
        """
        return self.game if game_id == self.game["id"] else None

    def add_move(self, game_id, next_move, updates):
        """功能：如果超级劫未拦截则让测试失败。

        入参：
        - game_id：棋局 ID。
        - next_move：应用服务准备写入的新手。
        - updates：准备写入 games 的字段。
        出参：无；本方法不应被调用。
        """
        raise AssertionError("superko should block before persistence")


class SuperkoRuleTest(unittest.TestCase):
    """功能：验证超级劫/全局同形禁入规则。"""

    def make_non_immediate_repetition_game(self, ko_rule="positional_superko"):
        """功能：构造一个非立即回提的历史局面重复测试棋局。

        入参：
        - ko_rule：棋局使用的劫规则配置。
        出参：棋局字典，黑棋下一手 B2 会回到更早历史局面。
        """
        historical = empty_board()
        historical[1][0] = "black"
        historical[1][1] = "black"
        historical[0][1] = "black"

        other_one = empty_board()
        other_one[10][10] = "white"

        other_two = empty_board()
        other_two[10][10] = "white"
        other_two[10][11] = "black"

        current = empty_board()
        current[1][0] = "black"
        current[1][1] = "black"
        current[0][0] = "white"

        return {
            "id": "superko-demo",
            "moves": [
                move(1, "black", historical),
                move(2, "white", other_one),
                move(3, "black", other_two),
                move(4, "white", current),
            ],
            "ended_at": None,
            "scoring_status": None,
            "komi": 7.5,
            "ko_rule": ko_rule,
        }

    def test_non_immediate_global_repetition_is_blocked(self):
        """功能：验证重现更早历史局面时返回 superko_not_allowed。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。

        主要流程：
        1. 构造一个历史局面 A。
        2. 构造当前局面，使黑棋下一手提子后会回到 A。
        3. 中间插入两手不同快照，避免被简单劫规则先命中。
        4. 调用应用服务落子，断言被超级劫拦截。
        """
        game = self.make_non_immediate_repetition_game()

        service = GameApplicationService(FakeRepository(game), MockLangChainAdvisor())
        with self.assertRaises(ApplicationError) as raised:
            service.play_move("superko-demo", 1, 0)

        self.assertEqual("superko_not_allowed", raised.exception.error)

    def test_simple_ko_variant_does_not_block_non_immediate_repetition(self):
        """功能：验证 simple_ko 只禁止立即回提，不禁止更早历史局面重复。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        game = self.make_non_immediate_repetition_game(ko_rule="simple_ko")
        current_board = game["moves"][-1]["board_snapshot"]
        next_board, captured_stones = place_stone_and_capture(current_board, 1, 0, "black")

        self.assertIsNone(
            ko_violation_type(
                game["moves"],
                next_board,
                captured_stones,
                ko_rule=game["ko_rule"],
            )
        )

    def test_situational_superko_checks_repeated_board_with_same_next_player(self):
        """功能：验证局面超级劫会比较历史棋盘和下一手方。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        game = self.make_non_immediate_repetition_game(ko_rule="situational_superko")
        current_board = game["moves"][-1]["board_snapshot"]
        next_board, captured_stones = place_stone_and_capture(current_board, 1, 0, "black")

        self.assertEqual(
            "situational_superko",
            ko_violation_type(
                game["moves"],
                next_board,
                captured_stones,
                ko_rule=game["ko_rule"],
            ),
        )


if __name__ == "__main__":
    unittest.main()
