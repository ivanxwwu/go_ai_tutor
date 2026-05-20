import tempfile
import unittest
from pathlib import Path

from go_tutor.application.game_service import ApplicationError, GameApplicationService
from go_tutor.infrastructure.advisor import MockLangChainAdvisor
from go_tutor.infrastructure.sqlite_repository import SQLiteGameRepository


class TimeControlTest(unittest.TestCase):
    """功能：验证棋局时间规则、扣时和超时终局。"""

    def make_service(self):
        """功能：创建使用临时 SQLite 的应用服务。

        入参：无。
        出参：二元组，包含临时目录对象和已初始化应用服务。
        """
        temp_dir = tempfile.TemporaryDirectory()
        repository = SQLiteGameRepository(
            db_file=Path(temp_dir.name) / "go_tutor.sqlite",
            legacy_data_file=Path(temp_dir.name) / "sessions.json",
        )
        service = GameApplicationService(repository, MockLangChainAdvisor())
        service.bootstrap()
        return temp_dir, service

    def test_absolute_time_timeout_ends_game(self):
        """功能：验证包干时间超时会直接判负。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            game = service.create_game(
                {
                    "time_control": {
                        "system": "absolute",
                        "main_time_ms": 1000,
                    }
                }
            )

            result = service.play_move(game["id"], 3, 3, time_spent_ms=1500)

            self.assertEqual("timeout", result["game"]["end_reason"])
            self.assertEqual("W+T", result["game"]["result"])
            self.assertTrue(result["game"]["time_state"]["black"]["timed_out"])
            self.assertEqual(0, result["game"]["time_state"]["black"]["main_time_ms"])
            with self.assertRaises(ApplicationError) as raised:
                service.play_move(game["id"], 15, 15)
            self.assertEqual("game_already_ended", raised.exception.error)
        finally:
            temp_dir.cleanup()

    def test_byoyomi_consumes_periods_before_timeout(self):
        """功能：验证读秒规则会先扣主时间，再按单手耗时扣读秒次数。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            game = service.create_game(
                {
                    "time_control": {
                        "system": "byoyomi",
                        "main_time_ms": 1000,
                        "byoyomi_period_ms": 1000,
                        "byoyomi_periods": 3,
                    }
                }
            )

            first = service.play_move(game["id"], 3, 3, time_spent_ms=1500)["game"]
            self.assertIsNone(first["ended_at"])
            self.assertEqual(3, first["time_state"]["black"]["byoyomi_periods"])

            service.play_move(game["id"], 15, 3, time_spent_ms=0)
            second = service.play_move(game["id"], 3, 15, time_spent_ms=2500)["game"]
            self.assertIsNone(second["ended_at"])
            self.assertEqual(1, second["time_state"]["black"]["byoyomi_periods"])

            service.play_move(game["id"], 15, 15, time_spent_ms=0)
            timeout = service.play_move(game["id"], 9, 9, time_spent_ms=2000)["game"]
            self.assertEqual("timeout", timeout["end_reason"])
            self.assertEqual("W+T", timeout["result"])
        finally:
            temp_dir.cleanup()

    def test_undo_and_clear_rebuild_time_state(self):
        """功能：验证撤销和清空会同步回退或重置棋钟。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            game = service.create_game(
                {
                    "time_control": {
                        "system": "absolute",
                        "main_time_ms": 1000,
                    }
                }
            )
            service.play_move(game["id"], 3, 3, time_spent_ms=400)
            service.play_move(game["id"], 15, 15, time_spent_ms=300)

            undone = service.undo_move(game["id"])["game"]
            self.assertEqual(600, undone["time_state"]["black"]["main_time_ms"])
            self.assertEqual(1000, undone["time_state"]["white"]["main_time_ms"])

            cleared = service.clear_moves(game["id"])["game"]
            self.assertEqual([], cleared["moves"])
            self.assertEqual(1000, cleared["time_state"]["black"]["main_time_ms"])
            self.assertEqual(1000, cleared["time_state"]["white"]["main_time_ms"])
        finally:
            temp_dir.cleanup()

    def test_undo_turn_removes_one_black_and_one_white_move_repeatedly(self):
        """功能：验证悔一步每次撤销最近一轮黑白落子且可反复执行。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            game = service.create_game(
                {
                    "time_control": {
                        "system": "absolute",
                        "main_time_ms": 1000,
                    }
                }
            )
            service.play_move(game["id"], 3, 3, time_spent_ms=100)
            service.play_move(game["id"], 15, 3, time_spent_ms=200)
            service.play_move(game["id"], 3, 15, time_spent_ms=300)
            service.play_move(game["id"], 15, 15, time_spent_ms=400)

            first_undo = service.undo_turn(game["id"])
            self.assertEqual([3, 4], [move["number"] for move in first_undo["removed"]])
            self.assertEqual(2, len(first_undo["game"]["moves"]))
            self.assertEqual(900, first_undo["game"]["time_state"]["black"]["main_time_ms"])
            self.assertEqual(800, first_undo["game"]["time_state"]["white"]["main_time_ms"])

            second_undo = service.undo_turn(game["id"])
            self.assertEqual([1, 2], [move["number"] for move in second_undo["removed"]])
            self.assertEqual([], second_undo["game"]["moves"])
            self.assertEqual(1000, second_undo["game"]["time_state"]["black"]["main_time_ms"])
            self.assertEqual(1000, second_undo["game"]["time_state"]["white"]["main_time_ms"])

            with self.assertRaises(ApplicationError) as raised:
                service.undo_turn(game["id"])
            self.assertEqual("no_moves_to_undo", raised.exception.error)
        finally:
            temp_dir.cleanup()

    def test_undo_turn_with_single_move_removes_that_move(self):
        """功能：验证只有一手棋时，悔一步会撤销这一手。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            game = service.create_game()
            service.play_move(game["id"], 3, 3)

            result = service.undo_turn(game["id"])

            self.assertEqual([1], [move["number"] for move in result["removed"]])
            self.assertEqual([], result["game"]["moves"])
            self.assertEqual("black", result["game"]["next_color"])
        finally:
            temp_dir.cleanup()

    def test_invalid_time_control_is_rejected(self):
        """功能：验证非法时间配置会返回业务错误。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            with self.assertRaises(ApplicationError) as raised:
                service.create_game({"time_control": {"system": "absolute", "main_time_ms": 0}})
            self.assertEqual("invalid_main_time", raised.exception.error)
        finally:
            temp_dir.cleanup()


if __name__ == "__main__":
    unittest.main()
