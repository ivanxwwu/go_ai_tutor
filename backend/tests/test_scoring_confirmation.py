import tempfile
import unittest
from pathlib import Path

from go_tutor.application.game_service import ApplicationError, GameApplicationService
from go_tutor.infrastructure.advisor import MockLangChainAdvisor
from go_tutor.infrastructure.sqlite_repository import SQLiteGameRepository


class ScoringConfirmationTest(unittest.TestCase):
    """功能：验证终局死子双方确认流程。"""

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

    def enter_scoring_confirmation(self, service):
        """功能：通过双方连续停一手进入死子确认阶段。

        入参：
        - service：应用服务实例。
        出参：进入 confirming 状态后的 game 字典。
        """
        game = service.create_game()
        service.pass_move(game["id"])
        return service.pass_move(game["id"])["game"]

    def test_both_players_must_confirm_before_scoring(self):
        """功能：验证黑白双方都确认后才正式计分。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            game = self.enter_scoring_confirmation(service)
            self.assertEqual("confirming", game["scoring_status"])
            self.assertEqual("black", game["scoring_confirmation_next"])

            first = service.confirm_score(game["id"], "black")
            self.assertFalse(first["scoring_ready"])
            self.assertIsNone(first["score"])
            self.assertEqual("confirming", first["game"]["scoring_status"])
            self.assertEqual("white", first["game"]["scoring_confirmation_next"])
            self.assertEqual(["black"], [item["color"] for item in first["game"]["scoring_confirmations"]])

            second = service.confirm_score(game["id"], "white")
            self.assertTrue(second["scoring_ready"])
            self.assertIsNotNone(second["score"])
            self.assertEqual("confirmed", second["game"]["scoring_status"])
            self.assertIsNotNone(second["game"]["ended_at"])
            self.assertEqual(
                ["black", "white"],
                [item["color"] for item in second["game"]["scoring_confirmations"]],
            )
        finally:
            temp_dir.cleanup()

    def test_confirmation_order_is_enforced(self):
        """功能：验证死子确认必须先黑后白。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            game = self.enter_scoring_confirmation(service)
            with self.assertRaises(ApplicationError) as raised:
                service.confirm_score(game["id"], "white")

            self.assertEqual("scoring_confirmation_wrong_turn", raised.exception.error)
        finally:
            temp_dir.cleanup()

    def test_dispute_resets_saved_confirmations(self):
        """功能：验证一方确认后提出异议会清空本轮确认并恢复对局。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            game = self.enter_scoring_confirmation(service)
            service.confirm_score(game["id"], "black")

            disputed = service.dispute_scoring(game["id"])["game"]

            self.assertIsNone(disputed["scoring_status"])
            self.assertEqual([], disputed["scoring_confirmations"])
            self.assertEqual(1, len(disputed["scoring_disputes"]))
            self.assertEqual("black", disputed["scoring_disputes"][0]["scoring_confirmations"][0]["color"])
        finally:
            temp_dir.cleanup()


if __name__ == "__main__":
    unittest.main()
