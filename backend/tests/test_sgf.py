import tempfile
import unittest
from pathlib import Path

from go_tutor.application.game_service import ApplicationError, GameApplicationService
from go_tutor.infrastructure.advisor import MockLangChainAdvisor
from go_tutor.infrastructure.sqlite_repository import SQLiteGameRepository


class SgfImportExportTest(unittest.TestCase):
    """功能：验证 SGF 导入导出能力。"""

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

    def test_export_handicap_game_to_sgf(self):
        """功能：验证让子棋可导出为包含 HA、AB 和手顺的 SGF。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            game = service.create_game({"handicap_count": 4, "ko_rule": "situational_superko"})
            service.play_move(game["id"], 9, 9)

            sgf = service.export_sgf(game["id"])["sgf"]

            self.assertIn("RU[Chinese]", sgf)
            self.assertIn("KO[situational_superko]", sgf)
            self.assertIn("HA[4]", sgf)
            self.assertIn("AB[dp][pd][pp][dd]", sgf)
            self.assertIn(";W[jj]", sgf)
        finally:
            temp_dir.cleanup()

    def test_import_sgf_creates_game_with_setup_and_moves(self):
        """功能：验证 SGF 导入后会创建新棋局、初始摆子和主线手顺。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            sgf = "(;GM[1]FF[4]SZ[19]RU[Japanese]KO[simple_ko]KM[0.5]HA[4]AB[dp][pd][pp][dd];W[jj];B[qq];W[])"

            result = service.import_sgf(sgf)
            game = result["game"]

            self.assertEqual(3, result["imported_moves"])
            self.assertEqual("japanese", game["rule_set"])
            self.assertEqual("simple_ko", game["ko_rule"])
            self.assertEqual(4, game["handicap_count"])
            self.assertEqual(["D4", "Q16", "Q4", "D16"], [stone["coord"] for stone in game["setup_stones"]])
            self.assertEqual(["white", "black", "white"], [move["color"] for move in game["moves"]])
            self.assertEqual("K10", game["moves"][0]["coord"])
            self.assertTrue(game["moves"][2]["is_pass"])
            self.assertEqual("black", game["next_color"])
        finally:
            temp_dir.cleanup()

    def test_import_rejects_unsupported_board_size(self):
        """功能：验证非 19 路 SGF 会被拒绝。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            with self.assertRaises(ApplicationError) as raised:
                service.import_sgf("(;GM[1]FF[4]SZ[9];B[dd])")

            self.assertEqual("unsupported_board_size", raised.exception.error)
            self.assertEqual(400, raised.exception.status)
        finally:
            temp_dir.cleanup()

    def test_ko_trigger_sgf_files_import_then_manual_move_raises_expected_rule_errors(self):
        """功能：验证提供给前端手工测试的 SGF 可导入，并在手动落子时触发对应劫规则。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        fixtures_dir = Path(__file__).resolve().parents[1] / "data" / "sgf_tests"
        expected_errors = {
            "ko_simple_ko.sgf": "ko_not_allowed",
            "ko_positional_superko.sgf": "superko_not_allowed",
            "ko_situational_superko.sgf": "superko_not_allowed",
        }

        for filename, expected_error in expected_errors.items():
            with self.subTest(filename=filename):
                temp_dir, service = self.make_service()
                try:
                    sgf = (fixtures_dir / filename).read_text(encoding="utf-8")
                    result = service.import_sgf(sgf)
                    game = result["game"]

                    self.assertEqual("white", game["next_color"])
                    with self.assertRaises(ApplicationError) as raised:
                        service.play_move(game["id"], 1, 0)
                    self.assertEqual(expected_error, raised.exception.error)
                finally:
                    temp_dir.cleanup()

    def test_clear_imported_setup_stones_restores_empty_board(self):
        """功能：验证清空导入 SGF 后会移除 AB/AW 初始摆子。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            sgf = "(;GM[1]FF[4]SZ[19]AB[ca][bb]AW[ba][ab];B[];W[])"
            game = service.import_sgf(sgf)["game"]

            self.assertEqual(4, len(game["setup_stones"]))
            self.assertEqual(2, len(game["moves"]))

            cleared = service.clear_moves(game["id"])["game"]

            self.assertEqual([], cleared["setup_stones"])
            self.assertEqual([], cleared["moves"])
            self.assertEqual(0, cleared["handicap_count"])
            self.assertEqual("black", cleared["next_color"])
        finally:
            temp_dir.cleanup()

    def test_import_export_preserves_sgf_variations_and_unknown_properties(self):
        """功能：验证完整 SGF 语法树会保留变化图、标记和未知属性。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            sgf = (
                "(;GM[1]FF[4]CA[UTF-8]SZ[19]RU[Chinese]KM[7.5]"
                "AB[aa:bb]C[root]"
                ";B[cc]N[main]"
                "(;W[dd]TR[aa]C[first branch])"
                "(;W[ee]LB[aa:A]XX[custom]C[second branch]))"
            )

            result = service.import_sgf(sgf)
            game = result["game"]
            exported = service.export_sgf(game["id"])

            self.assertEqual(2, result["imported_moves"])
            self.assertEqual(4, len(game["setup_stones"]))
            self.assertEqual("preserved_sgf", exported["source"])
            self.assertEqual(2, game["sgf_import_summary"]["variation_count"])
            self.assertIn("AB[aa:bb]", exported["sgf"])
            self.assertIn(";W[dd]TR[aa]C[first branch]", exported["sgf"])
            self.assertIn(";W[ee]LB[aa:A]XX[custom]C[second branch]", exported["sgf"])
        finally:
            temp_dir.cleanup()

    def test_imported_sgf_manual_comment_exports_to_preserved_sgf(self):
        """功能：验证导入 SGF 后编辑人工讲解会写回保留语法树的 C 属性。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            sgf = (
                "(;GM[1]FF[4]CA[UTF-8]SZ[19]RU[Chinese]KM[7.5]"
                ";AB[aa][bb]"
                ";B[dd]"
                "(;W[pp]C[原变化])"
                "(;W[qq]TR[aa]))"
            )

            game = service.import_sgf(sgf)["game"]
            service.update_move_comment(game["id"], game["moves"][0]["id"], "人工讲解：这手强调外势。")
            exported = service.export_sgf(game["id"])
            roundtrip = service.import_sgf(exported["sgf"])["game"]

            self.assertEqual("preserved_sgf", exported["source"])
            self.assertIn(";AB[aa][bb]", exported["sgf"])
            self.assertIn(";B[dd]C[人工讲解：这手强调外势。]", exported["sgf"])
            self.assertIn(";W[pp]C[原变化]", exported["sgf"])
            self.assertIn(";W[qq]TR[aa]", exported["sgf"])
            self.assertEqual("人工讲解：这手强调外势。", roundtrip["moves"][0]["comment"])
        finally:
            temp_dir.cleanup()

    def test_update_imported_sgf_branch_comment_by_replay_path(self):
        """功能：验证导入 SGF 的变化分支可按复盘 path 编辑讲解并导出。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            sgf = (
                "(;GM[1]FF[4]CA[UTF-8]SZ[19]RU[Chinese]KM[7.5]"
                ";B[dd]"
                "(;W[pp]C[原变化])"
                "(;W[qq]))"
            )

            game = service.import_sgf(sgf)["game"]
            result = service.update_sgf_node_comment(game["id"], [0, 1], "人工讲解：第二变化也可以保存。")
            exported = service.export_sgf(game["id"])
            roundtrip = service.import_sgf(exported["sgf"])["game"]
            tree = service.sgf_tree(roundtrip["id"])

            self.assertEqual([0, 1], result["move_comment"]["path"])
            self.assertIn(";W[qq]C[人工讲解：第二变化也可以保存。]", exported["sgf"])
            self.assertEqual(
                "人工讲解：第二变化也可以保存。",
                tree["root"]["children"][0]["children"][1]["move"]["comment"],
            )
        finally:
            temp_dir.cleanup()

    def test_sgf_tree_contains_replayable_variation_branches(self):
        """功能：验证导入多分支 SGF 后可生成带快照的复盘树。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            sgf = "(;GM[1]FF[4]SZ[19]C[root];B[dd]C[first](;W[pp]C[A])(;W[qq]C[B]))"
            game = service.import_sgf(sgf)["game"]

            tree = service.sgf_tree(game["id"])

            self.assertTrue(tree["available"])
            self.assertEqual([0, 0], tree["mainline_path"])
            self.assertEqual(2, tree["summary"]["max_depth"])
            first = tree["root"]["children"][0]
            self.assertEqual("D16", first["move"]["coord"])
            self.assertEqual(2, len(first["children"]))
            self.assertEqual("Q4", first["children"][0]["move"]["coord"])
            self.assertEqual("R3", first["children"][1]["move"]["coord"])
            self.assertEqual("white", first["children"][1]["move"]["board_snapshot"][16][16])
        finally:
            temp_dir.cleanup()

    def test_classroom_historical_move_creates_exportable_sgf_variation(self):
        """功能：验证多媒体教室从历史手落子会保存为 SGF 变化分支。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            game = service.create_game({"game_mode": "classroom"})
            first = service.play_move(game["id"], 3, 3)["move"]
            service.play_move(game["id"], 15, 15)

            branch = service.play_move(game["id"], 3, 15, parent_move_id=first["id"])
            branched_game = branch["game"]
            exported = service.export_sgf(game["id"])
            tree = service.sgf_tree(game["id"])

            self.assertEqual(["D16", "D4"], [move["coord"] for move in branched_game["moves"]])
            self.assertEqual("generated_tree", exported["source"])
            self.assertIn(";B[dd]", exported["sgf"])
            self.assertIn("(;W[pp])", exported["sgf"])
            self.assertIn("(;W[dp])", exported["sgf"])
            self.assertTrue(tree["available"])
            self.assertEqual([0, 1], tree["current_path"])
            self.assertEqual(2, len(tree["root"]["children"][0]["children"]))
        finally:
            temp_dir.cleanup()

    def test_update_move_comment_exports_to_sgf_comment(self):
        """功能：验证人工讲解会保存到落子并导出为 SGF C 属性。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            game = service.create_game({"game_mode": "classroom"})
            move = service.play_move(game["id"], 3, 3)["move"]

            result = service.update_move_comment(game["id"], move["id"], "小目开局讲解")
            exported = service.export_sgf(game["id"])["sgf"]

            self.assertEqual("小目开局讲解", result["move_comment"]["comment"])
            self.assertEqual("小目开局讲解", result["game"]["moves"][0]["comment"])
            self.assertIn(";B[dd]C[小目开局讲解]", exported)
        finally:
            temp_dir.cleanup()

    def test_variation_creation_is_only_allowed_in_classroom_mode(self):
        """功能：验证非多媒体教室模式不能从历史手创建变化。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            game = service.create_game({"game_mode": "ai_game"})
            first = service.play_move(game["id"], 3, 3)["move"]
            service.play_move(game["id"], 15, 15)

            with self.assertRaises(ApplicationError) as raised:
                service.play_move(game["id"], 3, 15, parent_move_id=first["id"])

            self.assertEqual("variation_only_in_classroom", raised.exception.error)
        finally:
            temp_dir.cleanup()

    def test_import_applies_setup_node_before_first_move_to_initial_position(self):
        """功能：验证根节点之后、第一手之前的 setup 节点会成为初始棋盘。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            sgf = "(;GM[1]FF[4]SZ[19];AB[aa][bb]AW[cc];W[dd])"

            game = service.import_sgf(sgf)["game"]

            self.assertEqual(3, len(game["setup_stones"]))
            self.assertEqual("white", game["moves"][0]["color"])
            self.assertEqual("D16", game["moves"][0]["coord"])
            self.assertEqual("black", game["moves"][0]["board_snapshot"][0][0])
            self.assertEqual("black", game["moves"][0]["board_snapshot"][1][1])
            self.assertEqual("white", game["moves"][0]["board_snapshot"][2][2])
        finally:
            temp_dir.cleanup()

    def test_import_applies_midgame_setup_node_to_later_snapshots(self):
        """功能：验证中盘 SGF setup 节点会影响后续主线快照。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            sgf = "(;GM[1]FF[4]SZ[19];B[cc];AW[dd];W[ee])"

            game = service.import_sgf(sgf)["game"]

            self.assertEqual(2, len(game["moves"]))
            self.assertEqual("black", game["moves"][0]["board_snapshot"][2][2])
            self.assertEqual("white", game["moves"][1]["board_snapshot"][3][3])
            self.assertEqual("white", game["moves"][1]["board_snapshot"][4][4])
        finally:
            temp_dir.cleanup()

    def test_import_rejects_non_go_sgf(self):
        """功能：验证非围棋 SGF 会被拒绝。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            with self.assertRaises(ApplicationError) as raised:
                service.import_sgf("(;GM[3]FF[4]SZ[19];B[dd])")

            self.assertEqual("unsupported_sgf_game", raised.exception.error)
        finally:
            temp_dir.cleanup()

    def test_export_generates_linear_sgf_after_imported_game_changes(self):
        """功能：验证导入棋局被继续落子后导出当前主线，而不是旧变化图。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            sgf = "(;GM[1]FF[4]SZ[19];B[dd](;W[pp])(;W[qq]))"
            game = service.import_sgf(sgf)["game"]

            service.play_move(game["id"], 3, 15)
            exported = service.export_sgf(game["id"])

            self.assertEqual("generated", exported["source"])
            self.assertIn(";B[dd]", exported["sgf"])
            self.assertIn(";B[dp]", exported["sgf"])
            self.assertNotIn("(;W[qq])", exported["sgf"])
        finally:
            temp_dir.cleanup()


if __name__ == "__main__":
    unittest.main()
