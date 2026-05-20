import unittest

from go_tutor.domain.rules import empty_board, score_game


class ScoringRegionDetailsTest(unittest.TestCase):
    """功能：验证双活、单官和公气在不同规则集下的计分差异。"""

    def make_seki_like_board(self):
        """功能：构造一个包含双活眼位和公气的终局棋盘。

        入参：无。
        出参：二维棋盘；黑白各有一个单方围住的眼位，中间存在一个邻接双方的公气。
        """
        board = empty_board()
        for x, y in ((4, 8), (3, 9), (5, 9), (4, 10)):
            board[y][x] = "black"
        for x, y in ((8, 8), (7, 9), (9, 9), (8, 10)):
            board[y][x] = "white"
        return board

    def test_japanese_scoring_excludes_seki_eye_points(self):
        """功能：验证日式目数法不把双活眼位算作实空。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        score = score_game(self.make_seki_like_board(), 0, rule_set="japanese")
        details = score["details"]

        self.assertEqual(0, details["territory"]["black"])
        self.assertEqual(0, details["territory"]["white"])
        self.assertEqual(1, len(details["seki_eye_points"]["black"]))
        self.assertEqual(1, len(details["seki_eye_points"]["white"]))
        self.assertEqual("E10", details["seki_eye_points"]["black"][0]["coord"])
        self.assertEqual("J10", details["seki_eye_points"]["white"][0]["coord"])
        self.assertIn("G10", [point["coord"] for point in details["common_liberty_points"]])

    def test_area_scoring_counts_seki_eye_points_but_not_common_liberties(self):
        """功能：验证面积法计入双活眼位，但不把单官/公气归给任何一方。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        score = score_game(self.make_seki_like_board(), 0, rule_set="chinese")
        details = score["details"]

        self.assertEqual(1, details["territory"]["black"])
        self.assertEqual(1, details["territory"]["white"])
        self.assertEqual(5, score["black_score"])
        self.assertEqual(5, score["white_score"])
        self.assertEqual(1, len(details["seki_eye_points"]["black"]))
        self.assertEqual(1, len(details["seki_eye_points"]["white"]))
        self.assertIn("G10", [point["coord"] for point in details["common_liberty_points"]])


if __name__ == "__main__":
    unittest.main()
