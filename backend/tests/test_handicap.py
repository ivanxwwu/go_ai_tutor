import tempfile
import unittest
from pathlib import Path

from go_tutor.application.game_service import ApplicationError, GameApplicationService
from go_tutor.infrastructure.advisor import MockLangChainAdvisor
from go_tutor.infrastructure.sqlite_repository import SQLiteGameRepository


class HandicapRuleTest(unittest.TestCase):
    """功能：验证让子棋的新棋局、初始摆子和手番规则。"""

    def make_service(self):
        """功能：创建使用临时 SQLite 的应用服务。

        入参：无。
        出参：二元组，包含临时目录对象和已初始化的应用服务。
        """
        temp_dir = tempfile.TemporaryDirectory()
        repository = SQLiteGameRepository(
            db_file=Path(temp_dir.name) / "go_tutor.sqlite",
            legacy_data_file=Path(temp_dir.name) / "sessions.json",
        )
        service = GameApplicationService(repository, MockLangChainAdvisor())
        service.bootstrap()
        return temp_dir, service

    def test_create_handicap_game_starts_with_white_to_play(self):
        """功能：验证 4 子让子棋会摆好初始黑子并由白棋开局。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。

        主要流程：
        1. 创建 4 子让子棋。
        2. 断言 setup_stones 保存 D4、Q16、Q4、D16 四个标准星位。
        3. 断言正常手顺为空、下一手是白棋、默认让子贴目为 0.5。
        """
        temp_dir, service = self.make_service()
        try:
            game = service.create_game({"handicap_count": 4})

            self.assertEqual(4, game["handicap_count"])
            self.assertEqual(0.5, game["komi"])
            self.assertEqual([], game["moves"])
            self.assertEqual("white", game["next_color"])
            self.assertEqual(["D4", "Q16", "Q4", "D16"], [stone["coord"] for stone in game["setup_stones"]])
        finally:
            temp_dir.cleanup()

    def test_first_move_after_handicap_is_white_and_snapshot_keeps_setup(self):
        """功能：验证让子棋第一手白棋落子后，棋盘快照仍保留初始让子。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            game = service.create_game({"handicap_count": 4})
            result = service.play_move(game["id"], 9, 9)
            move = result["move"]
            board = move["board_snapshot"]

            self.assertEqual(1, move["number"])
            self.assertEqual("white", move["color"])
            self.assertEqual("white", board[9][9])
            self.assertEqual("black", board[15][3])
            self.assertEqual("black", board[3][15])
            self.assertEqual("black", result["game"]["next_color"])
        finally:
            temp_dir.cleanup()

    def test_invalid_handicap_count_is_rejected(self):
        """功能：验证非法让子数会被应用层拒绝。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            with self.assertRaises(ApplicationError) as raised:
                service.create_game({"handicap_count": 1})
            self.assertEqual("invalid_handicap_count", raised.exception.error)
            self.assertEqual(400, raised.exception.status)
        finally:
            temp_dir.cleanup()


if __name__ == "__main__":
    unittest.main()
