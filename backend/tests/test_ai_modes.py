import json
import re
import tempfile
import time
import unittest
from pathlib import Path

from go_tutor.config import BOARD_SIZE
from go_tutor.application.game_service import ApplicationError, GameApplicationService
from go_tutor.infrastructure.advisor import MockLangChainAdvisor
from go_tutor.infrastructure import go_ai_engines
from go_tutor.infrastructure.ai_call_logger import append_ai_call_log
from go_tutor.infrastructure.go_ai_engines import (
    DeepSeekLangChainGoAiEngine,
    InternLangChainGoAiEngine,
    KataGoAnalysisJsonEngine,
    KataGoGtpEngine,
    resolve_ai_provider,
    resolve_move_review_provider,
)
from go_tutor.infrastructure.sqlite_repository import SQLiteGameRepository


class AiModeTest(unittest.TestCase):
    """功能：验证不同对局类型下的 mock AI 行为。"""

    def make_service(self, ai_engine=None, analysis_engine=None, move_reviewer=None, ai_call_logger=None):
        """功能：创建使用临时 SQLite 的应用服务。

        入参：
        - ai_engine：可选 AI 对弈引擎测试替身。
        - analysis_engine：可选 KataGo analysis 测试替身。
        - move_reviewer：可选单手复盘 LLM 测试替身。
        - ai_call_logger：可选 AI 审计日志测试替身。
        出参：二元组，包含临时目录对象和已初始化应用服务。
        """
        temp_dir = tempfile.TemporaryDirectory()
        repository = SQLiteGameRepository(
            db_file=Path(temp_dir.name) / "go_tutor.sqlite",
            legacy_data_file=Path(temp_dir.name) / "sessions.json",
        )
        service = GameApplicationService(
            repository,
            MockLangChainAdvisor(),
            ai_engine=ai_engine,
            analysis_engine=analysis_engine,
            move_reviewer=move_reviewer,
            ai_call_logger=ai_call_logger,
        )
        service.bootstrap()
        return temp_dir, service

    def test_ai_game_can_play_mock_move_when_it_is_ai_turn(self):
        """功能：验证与 AI 对弈模式下，玩家执白时 AI 会作为黑棋先落子。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            game = service.create_game({
                "game_mode": "ai_game",
                "player_color": "white",
            })

            result = service.play_mock_ai_move(game["id"])

            self.assertEqual("black", result["move"]["color"])
            self.assertEqual(1, len(result["game"]["moves"]))
            self.assertEqual("white", result["game"]["next_color"])
        finally:
            temp_dir.cleanup()

    def test_ai_tutor_returns_mock_hint(self):
        """功能：验证 AI 辅导模式可以返回 mock 支招候选点。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            game = service.create_game({
                "game_mode": "ai_tutor",
                "player_color": "black",
            })

            hint = service.ai_hint(game["id"])

            self.assertEqual("mock", hint["status"])
            self.assertIn("candidate", hint)
            self.assertIn("兜底随机选择", hint["commentary"])
        finally:
            temp_dir.cleanup()

    def test_classroom_does_not_allow_mock_ai_move(self):
        """功能：验证多媒体教室模式不会启用 AI 自动落子。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir, service = self.make_service()
        try:
            game = service.create_game({"game_mode": "classroom"})

            with self.assertRaises(ApplicationError) as raised:
                service.play_mock_ai_move(game["id"])

            self.assertEqual("ai_move_not_enabled", raised.exception.error)
        finally:
            temp_dir.cleanup()

    def test_ai_game_uses_injected_engine_decision(self):
        """功能：验证应用层通过抽象 AI 引擎获取落子，而不绑定具体 LangChain 实现。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """

        class FixedAiEngine:
            """功能：测试用固定落子 AI 引擎。"""

            def choose_move(self, game, board, legal_candidates):
                """功能：返回固定合法坐标 D16。"""
                return {
                    "move": "D16",
                    "reason": "测试引擎固定选择星位。",
                    "status": "ok",
                    "provider": "fixed-test-engine",
                }

            def suggest_move(self, game, board, legal_candidates):
                """功能：返回固定支招坐标 D16。"""
                return self.choose_move(game, board, legal_candidates)

        temp_dir, service = self.make_service(ai_engine=FixedAiEngine())
        try:
            game = service.create_game({
                "game_mode": "ai_game",
                "player_color": "white",
            })

            result = service.play_mock_ai_move(game["id"])

            self.assertEqual("D16", result["move"]["coord"])
            self.assertIn("测试引擎固定选择星位", result["move"]["ai_interaction"]["commentary"])
        finally:
            temp_dir.cleanup()

    def test_position_judgment_uses_local_estimator_even_with_ai_engine(self):
        """功能：验证形势判断使用本地估算，不调用注入的 AI 引擎。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """

        class FailingPositionEngine:
            """功能：如果被调用就让测试失败的 AI 引擎替身。"""

            def judge_position(self, game, board, formal_score, heuristic_estimate):
                """功能：如果形势判断错误调用 AI，则抛出异常。"""
                raise AssertionError("position_judgment should not call ai_engine")

        temp_dir, service = self.make_service(ai_engine=FailingPositionEngine())
        try:
            game = service.create_game({"game_mode": "classroom"})
            service.play_move(game["id"], 3, 3)

            judgment = service.position_judgment(game["id"])

            self.assertEqual("local", judgment["source"])
            self.assertEqual("local-position-estimator", judgment["local_judgment"]["provider"])
            self.assertIn("本地", judgment["local_judgment"]["commentary"])
            self.assertIn(judgment["lead_color"], {"black", "white", None})
            self.assertIn("black", judgment["ownership_points"])
        finally:
            temp_dir.cleanup()

    def test_position_judgment_marks_katago_opponent_owned_stones(self):
        """功能：验证 KataGo ownership 会把被对方归属覆盖的棋子标成疑似死子。"""

        class FixedAnalysisEngine:
            """功能：测试用固定 KataGo ownership 引擎。"""

            def __init__(self):
                """功能：记录调用参数。"""
                self.include_ownership = None

            def analyze_game(self, game, turns=None, top_n=5, max_visits=None, include_ownership=False):
                """功能：返回包含空点归属和棋子死活归属的固定分析结果。"""
                self.include_ownership = include_ownership
                ownership = [0.0 for _ in range(BOARD_SIZE * BOARD_SIZE)]
                ownership[3 * BOARD_SIZE + 15] = 0.91
                ownership[3 * BOARD_SIZE + 3] = -0.82
                ownership[15 * BOARD_SIZE + 3] = 0.6
                ownership[15 * BOARD_SIZE + 15] = -0.6
                return {
                    "status": "ok",
                    "provider": "fixed-katago",
                    "model": "fixed-model",
                    "analyses": [
                        {
                            "status": "ok",
                            "turn": turns[0],
                            "root": {
                                "black_winrate": 0.57,
                                "black_score_lead": 1.4,
                                "visits": 10,
                            },
                            "ownership": ownership,
                            "recommendations": [],
                        }
                    ],
                }

        engine = FixedAnalysisEngine()
        temp_dir, service = self.make_service(analysis_engine=engine)
        try:
            game = service.create_game({"game_mode": "classroom"})
            service.play_move(game["id"], 3, 3)
            service.play_move(game["id"], 15, 3)

            judgment = service.position_judgment(game["id"])

            self.assertTrue(engine.include_ownership)
            self.assertEqual("katago", judgment["source"])
            self.assertEqual(1, judgment["estimated_territory"]["black"])
            self.assertEqual(1, judgment["estimated_territory"]["white"])
            black_markers = {point["coord"]: point for point in judgment["ownership_points"]["black"]}
            white_markers = {point["coord"]: point for point in judgment["ownership_points"]["white"]}
            self.assertEqual("territory", black_markers["D4"]["kind"])
            self.assertEqual("territory", white_markers["Q4"]["kind"])
            self.assertEqual("dead_stone", black_markers["Q16"]["kind"])
            self.assertEqual("white", black_markers["Q16"]["dead_color"])
            self.assertEqual("dead_stone", white_markers["D16"]["kind"])
            self.assertEqual("black", white_markers["D16"]["dead_color"])
            self.assertEqual("Q16", judgment["dead_stone_points"]["black"][0]["coord"])
            self.assertEqual("D16", judgment["dead_stone_points"]["white"][0]["coord"])
        finally:
            temp_dir.cleanup()

    def test_position_judgment_expands_dead_marker_to_connected_group(self):
        """功能：验证同一棋串中有强死子信号时会整串标记。"""

        class FixedAnalysisEngine:
            """功能：测试用固定 ownership 引擎。"""

            def analyze_game(self, game, turns=None, top_n=5, max_visits=None, include_ownership=False):
                """功能：只让黑棋右边三子中的一子超过死子阈值。"""
                ownership = [0.0 for _ in range(BOARD_SIZE * BOARD_SIZE)]
                for coord in [(18, 8, -0.56), (18, 9, -0.58), (18, 10, -0.67)]:
                    x, y, value = coord
                    ownership[y * BOARD_SIZE + x] = value
                ownership[7 * BOARD_SIZE + 18] = -0.56
                ownership[11 * BOARD_SIZE + 18] = -0.9
                return {
                    "status": "ok",
                    "provider": "fixed-katago",
                    "model": "fixed-model",
                    "analyses": [
                        {
                            "status": "ok",
                            "turn": turns[0],
                            "root": {"black_winrate": 0.1, "black_score_lead": -8},
                            "ownership": ownership,
                            "recommendations": [],
                        }
                    ],
                }

        temp_dir, service = self.make_service(analysis_engine=FixedAnalysisEngine())
        try:
            game = service.create_game({"game_mode": "classroom"})
            service.play_move(game["id"], 18, 8)
            service.play_move(game["id"], 17, 8)
            service.play_move(game["id"], 18, 9)
            service.play_move(game["id"], 17, 9)
            service.play_move(game["id"], 18, 10)

            judgment = service.position_judgment(game["id"])

            white_dead_coords = {
                point["coord"]
                for point in judgment["dead_stone_points"]["white"]
            }
            self.assertEqual({"T11", "T10", "T9"}, white_dead_coords)
        finally:
            temp_dir.cleanup()

    def test_intern_engine_records_ai_call_log(self):
        """功能：验证真实 AI 引擎会记录模型、提示词、返回值、token 和耗时。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """

        class FakeResponse:
            """功能：模拟 LangChain AIMessage 响应。"""

            content = '{"move":"D16","reason":"测试模型选择星位"}'
            usage_metadata = {
                "input_tokens": 10,
                "output_tokens": 8,
                "total_tokens": 18,
            }
            response_metadata = {
                "token_usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 8,
                    "total_tokens": 18,
                },
                "model_name": "intern-test",
                "finish_reason": "stop",
            }

        class FakeClient:
            """功能：模拟 LangChain ChatOpenAI 客户端。"""

            def invoke(self, messages):
                """功能：返回固定模型响应。"""
                self.messages = messages
                return FakeResponse()

        class TestInternEngine(InternLangChainGoAiEngine):
            """功能：注入 fake client 的书生 AI 引擎测试替身。"""

            def _chat_client(self):
                """功能：返回 fake client，避免测试访问外网。"""
                return FakeClient()

        records = []
        original_append = go_ai_engines.append_ai_call_log
        go_ai_engines.append_ai_call_log = lambda record: records.append(record)
        try:
            engine = TestInternEngine(
                api_key="test-api-key",
                base_url="https://example.test/api/v1/",
                model="intern-test",
            )
            game = {
                "id": "game-for-log",
                "moves": [],
                "next_color": "white",
                "player_color": "black",
                "komi": 7.5,
            }
            board = [[None for _ in range(BOARD_SIZE)] for _ in range(BOARD_SIZE)]
            legal_candidates = [{"coord": "D16", "x": 3, "y": 3}]

            decision = engine.choose_move(game, board, legal_candidates)

            self.assertEqual("ok", decision["status"])
            self.assertEqual("D16", decision["move"])
            self.assertEqual(1, len(records))
            record = records[0]
            self.assertEqual("intern-test", record["model"])
            self.assertEqual("ok", record["status"])
            self.assertEqual("play", record["intent"])
            self.assertEqual("game-for-log", record["game_id"])
            self.assertGreaterEqual(record["duration_ms"], 0)
            self.assertIn("prompt_messages", record)
            self.assertIn("D16", record["raw_response"])
            self.assertEqual(18, record["token_usage"]["usage_metadata"]["total_tokens"])
            self.assertNotIn("test-api-key", str(record))
        finally:
            go_ai_engines.append_ai_call_log = original_append

    def test_katago_engine_uses_gtp_commands_and_parses_move(self):
        """功能：验证 KataGo 引擎通过 GTP 回放棋局并解析 genmove 落点。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir = tempfile.TemporaryDirectory()
        try:
            base = Path(temp_dir.name)
            katago_path = base / "katago"
            model_path = base / "model.bin.gz"
            config_path = base / "gtp.cfg"
            for file_path in (katago_path, model_path, config_path):
                file_path.write_text("fake", encoding="utf-8")

            captured = {}

            def fake_runner(commands, timeout_seconds):
                """功能：模拟 KataGo GTP 输出。"""
                captured["commands"] = commands
                captured["timeout_seconds"] = timeout_seconds
                return (
                    "KataGo v-test\n"
                    "= \n\n"
                    "= \n\n"
                    "Changed rules to Chinese\n"
                    "= \n\n"
                    "= \n\n"
                    "= \n\n"
                    "= \n\n"
                    "= D16\n\n"
                    "= \n\n"
                )

            engine = KataGoGtpEngine(
                katago_path=str(katago_path),
                model_path=str(model_path),
                config_path=str(config_path),
                max_visits=5,
                timeout_seconds=12,
                log_dir=base / "gtp_logs",
                runtime_config_dir=base / "runtime_config",
                command_runner=fake_runner,
            )
            game = {
                "id": "katago-test",
                "moves": [{"number": 1, "color": "black", "coord": "Q4"}],
                "next_color": "white",
                "player_color": "black",
                "rule_set": "chinese",
                "komi": 7.5,
            }
            legal_candidates = [{"coord": "D16", "x": 3, "y": 3, "color": "white"}]

            decision = engine.choose_move(game, None, legal_candidates)

            self.assertEqual("ok", decision["status"])
            self.assertEqual("D16", decision["move"])
            self.assertEqual("katago-gtp", decision["provider"])
            self.assertIn("kata-set-param maxVisits 5", captured["commands"])
            self.assertIn("play B Q4", captured["commands"])
            self.assertIn("genmove W", captured["commands"])
            self.assertEqual(12, captured["timeout_seconds"])
        finally:
            temp_dir.cleanup()

    def test_katago_runtime_config_uses_daily_log_file(self):
        """功能：验证 KataGo 运行时配置会把每手独立 logDir 改为按天汇总 logFile。"""
        temp_dir = tempfile.TemporaryDirectory()
        try:
            base = Path(temp_dir.name)
            config_path = base / "gtp_example.cfg"
            config_path.write_text(
                "logDir = gtp_logs\n"
                "logAllGTPCommunication = true\n"
                "logSearchInfo = true\n",
                encoding="utf-8",
            )
            engine = KataGoGtpEngine(
                katago_path=str(base / "katago"),
                model_path=str(base / "model.bin.gz"),
                config_path=str(config_path),
                log_dir=base / "gtp_logs",
                runtime_config_dir=base / "runtime_config",
            )

            runtime_config_path = Path(engine._effective_config_path())
            runtime_config_text = runtime_config_path.read_text(encoding="utf-8")

            self.assertIn("# logDir = gtp_logs", runtime_config_text)
            self.assertIn("logFile = ", runtime_config_text)
            self.assertIn("katago-", runtime_config_text)
            self.assertIn(".log", runtime_config_text)
            self.assertTrue((base / "runtime_config").exists())
        finally:
            temp_dir.cleanup()

    def test_katago_analysis_parses_winrate_score_and_recommendations(self):
        """功能：验证 KataGo analysis 输出可解析为胜率、目差和推荐点。"""
        temp_dir = tempfile.TemporaryDirectory()
        try:
            base = Path(temp_dir.name)
            katago_path = base / "katago"
            model_path = base / "model.bin.gz"
            config_path = base / "gtp.cfg"
            for file_path in (katago_path, model_path, config_path):
                file_path.write_text("fake", encoding="utf-8")

            captured = {"calls": []}

            def fake_runner(commands, timeout_seconds):
                """功能：模拟 kata-genmove_analyze 输出。"""
                captured["calls"].append(commands)
                return (
                    "KataGo v-test\n"
                    "info move D16 visits 10 edgeVisits 10 utility 0.12 winrate 0.5501 "
                    "scoreMean 1.25 scoreStdev 20.5 scoreLead 1.25 prior 0.33 "
                    "lcb 0.51 order 0 pv D16 Q4 C16 "
                    "info move Q16 visits 4 edgeVisits 4 utility 0.08 winrate 0.5302 "
                    "scoreMean 0.80 scoreLead 0.80 prior 0.22 lcb 0.50 order 1 pv Q16 D4 "
                    "rootInfo visits 14 winrate 0.548 scoreLead 1.10 scoreMean 1.10 utility 0.11\n"
                    "= D16\n\n"
                    "= \n\n"
                )

            engine = KataGoGtpEngine(
                katago_path=str(katago_path),
                model_path=str(model_path),
                config_path=str(config_path),
                max_visits=5,
                timeout_seconds=12,
                log_dir=base / "gtp_logs",
                runtime_config_dir=base / "runtime_config",
                command_runner=fake_runner,
            )
            game = {
                "id": "katago-analysis-test",
                "moves": [{"number": 1, "color": "black", "coord": "Q4"}],
                "next_color": "white",
                "player_color": "black",
                "rule_set": "chinese",
                "komi": 7.5,
            }

            result = engine.analyze_game(game, turns=[1], top_n=2, max_visits=9)

            self.assertEqual("ok", result["status"])
            self.assertEqual([1], result["turns"])
            self.assertEqual(1, len(result["analyses"]))
            analysis = result["analyses"][0]
            self.assertEqual("white", analysis["next_color"])
            self.assertEqual(54.8, analysis["root"]["winrate_percent"])
            self.assertEqual(1.1, analysis["root"]["score_lead"])
            self.assertEqual("D16", analysis["recommendations"][0]["move"])
            self.assertEqual(55.01, analysis["recommendations"][0]["winrate_percent"])
            self.assertEqual(1.25, analysis["recommendations"][0]["score_lead"])
            self.assertEqual(["D16", "Q4", "C16"], analysis["recommendations"][0]["pv"])
            self.assertIn("kata-genmove_analyze W", "\n".join(captured["calls"][0]))
            self.assertIn("kata-set-param maxVisits 9", captured["calls"][0])
        finally:
            temp_dir.cleanup()

    def test_katago_analysis_json_batches_turns_and_normalizes_perspective(self):
        """功能：验证 KataGo analysis JSON 会批量请求多个局面并转换为下一手方视角。"""
        temp_dir = tempfile.TemporaryDirectory()
        try:
            base = Path(temp_dir.name)
            katago_path = base / "katago"
            model_path = base / "model.bin.gz"
            config_path = base / "analysis.cfg"
            for file_path in (katago_path, model_path, config_path):
                file_path.write_text("fake", encoding="utf-8")

            captured = {"requests": []}

            def fake_analysis_runner(request_payload, timeout_seconds):
                """功能：模拟 KataGo analysis JSON 常驻进程返回。"""
                captured["requests"].append(request_payload)
                captured["timeout_seconds"] = timeout_seconds
                if not request_payload.get("analyzeTurns"):
                    return [
                        {
                            "id": request_payload["id"],
                            "rootInfo": {"visits": 30, "winrate": 0.6, "scoreLead": 1.5},
                            "moveInfos": [
                                {"move": "D4", "visits": 12, "winrate": 0.61, "scoreLead": 1.7, "pv": ["D4", "Q16"]}
                            ],
                        }
                    ]
                return [
                    {
                        "id": request_payload["id"],
                        "turnNumber": 1,
                        "rootInfo": {"visits": 30, "winrate": 0.43, "scoreLead": -2.5},
                        "moveInfos": [
                            {"move": "D16", "visits": 10, "winrate": 0.42, "scoreLead": -2.2, "pv": ["D16", "Q4"]},
                            {"move": "Q16", "visits": 8, "winrate": 0.4, "scoreLead": -1.8, "pv": ["Q16", "D4"]},
                        ],
                    },
                ]

            engine = KataGoAnalysisJsonEngine(
                katago_path=str(katago_path),
                model_path=str(model_path),
                analysis_config_path=str(config_path),
                max_visits=30,
                timeout_seconds=13,
                log_dir=base / "analysis_logs",
                runtime_config_dir=base / "runtime_config",
                analysis_runner=fake_analysis_runner,
            )
            game = {
                "id": "katago-json-test",
                "moves": [{"number": 1, "color": "black", "coord": "Q4"}],
                "next_color": "white",
                "player_color": "black",
                "rule_set": "chinese",
                "komi": 7.5,
            }

            result = engine.analyze_game(game, turns=[0, 1], top_n=1, max_visits=30)

            self.assertEqual("ok", result["status"])
            self.assertEqual("katago-analysis-json", result["provider"])
            self.assertEqual(2, len(captured["requests"]))
            self.assertNotIn("analyzeTurns", captured["requests"][0])
            self.assertEqual([], captured["requests"][0]["moves"])
            self.assertEqual([1], captured["requests"][1]["analyzeTurns"])
            self.assertEqual(30, captured["requests"][1]["maxVisits"])
            self.assertNotIn("maxMoves", captured["requests"][1])
            self.assertEqual([["B", "Q4"]], captured["requests"][1]["moves"])
            self.assertEqual(13, captured["timeout_seconds"])
            self.assertEqual(60.0, result["analyses"][0]["root"]["winrate_percent"])
            self.assertEqual(1.5, result["analyses"][0]["root"]["score_lead"])
            self.assertEqual("white", result["analyses"][1]["next_color"])
            self.assertEqual(57.0, result["analyses"][1]["root"]["winrate_percent"])
            self.assertEqual(2.5, result["analyses"][1]["root"]["score_lead"])
            self.assertEqual("D16", result["analyses"][1]["recommendations"][0]["move"])
            self.assertEqual(58.0, result["analyses"][1]["recommendations"][0]["winrate_percent"])
            self.assertEqual(2.2, result["analyses"][1]["recommendations"][0]["score_lead"])
            self.assertEqual(["D16", "Q4"], result["analyses"][1]["recommendations"][0]["pv"])
        finally:
            temp_dir.cleanup()

    def test_katago_analysis_json_ignores_resign_turn(self):
        """功能：验证 analysis JSON 不会把认输手作为 KataGo 可分析 turn。"""
        temp_dir = tempfile.TemporaryDirectory()
        try:
            base = Path(temp_dir.name)
            katago_path = base / "katago"
            model_path = base / "model.bin.gz"
            config_path = base / "analysis.cfg"
            for file_path in (katago_path, model_path, config_path):
                file_path.write_text("fake", encoding="utf-8")

            captured = {"requests": []}

            def fake_analysis_runner(request_payload, timeout_seconds):
                """功能：模拟 KataGo 对有效 turn 返回分析。"""
                captured["requests"].append(request_payload)
                turns = request_payload.get("analyzeTurns")
                if not turns:
                    return [
                        {
                            "id": request_payload["id"],
                            "rootInfo": {"visits": 30, "winrate": 0.5, "scoreLead": 0.0},
                            "moveInfos": [{"move": "D4", "visits": 10, "winrate": 0.51, "scoreLead": 0.2}],
                        }
                    ]
                return [
                    {
                        "id": request_payload["id"],
                        "turnNumber": turn,
                        "rootInfo": {"visits": 30, "winrate": 0.52, "scoreLead": 0.5},
                        "moveInfos": [{"move": "Q16", "visits": 8, "winrate": 0.53, "scoreLead": 0.8}],
                    }
                    for turn in turns
                ]

            engine = KataGoAnalysisJsonEngine(
                katago_path=str(katago_path),
                model_path=str(model_path),
                analysis_config_path=str(config_path),
                max_visits=30,
                timeout_seconds=13,
                log_dir=base / "analysis_logs",
                runtime_config_dir=base / "runtime_config",
                analysis_runner=fake_analysis_runner,
            )
            game = {
                "id": "katago-json-resign-test",
                "moves": [
                    {"number": 1, "color": "black", "coord": "Q4"},
                    {"number": 2, "color": "white", "coord": "D4"},
                    {"number": 3, "color": "black", "coord": None, "is_resign": True},
                ],
                "next_color": "white",
                "player_color": "black",
                "rule_set": "chinese",
                "komi": 7.5,
            }

            result = engine.analyze_game(game, turns=[0, 1, 2, 3], top_n=1, max_visits=30)

            self.assertEqual([0, 1, 2], result["turns"])
            self.assertEqual(2, len(captured["requests"]))
            self.assertEqual([1, 2], captured["requests"][1]["analyzeTurns"])
            self.assertEqual([["B", "Q4"], ["W", "D4"]], captured["requests"][1]["moves"])
            self.assertEqual([0, 1, 2], [item["turn"] for item in result["analyses"]])
        finally:
            temp_dir.cleanup()

    def test_service_katago_analysis_uses_injected_engine(self):
        """功能：验证应用服务会通过注入的 AI 引擎执行 KataGo 分析。"""

        class FixedAnalysisEngine:
            """功能：测试用固定 KataGo 分析引擎。"""

            def analyze_game(self, game, turns=None, top_n=5, max_visits=None):
                """功能：返回固定分析结果。"""
                return {
                    "status": "ok",
                    "provider": "fixed-analysis",
                    "game_id": game["id"],
                    "turns": turns,
                    "top_n": top_n,
                    "max_visits": max_visits,
                    "analyses": [
                        {
                            "turn": turns[0],
                            "root": {"winrate_percent": 51.2, "score_lead": 0.8},
                            "recommendations": [{"move": "D16"}],
                        }
                    ],
                }

        temp_dir, service = self.make_service(ai_engine=FixedAnalysisEngine())
        try:
            game = service.create_game({"game_mode": "classroom"})
            service.play_move(game["id"], 3, 3)

            result = service.katago_analysis(game["id"], turns=[1], top_n=3, max_visits=7)

            self.assertEqual("ok", result["status"])
            self.assertEqual([1], result["turns"])
            self.assertEqual(3, result["top_n"])
            self.assertEqual(7, result["max_visits"])
            self.assertEqual("D16", result["analyses"][0]["recommendations"][0]["move"])
        finally:
            temp_dir.cleanup()

    def test_service_single_move_review_uses_reviewer_and_current_branch(self):
        """功能：验证应用服务只对当前选中一手生成单手复盘讲解。"""

        class FixedAnalysisEngine:
            """功能：测试用固定 KataGo 分析引擎。"""

            def __init__(self):
                """功能：记录分析调用参数。"""
                self.calls = []

            def analyze_game(self, game, turns=None, top_n=5, max_visits=None):
                """功能：返回目标手前后的固定分析结果。"""
                self.calls.append({
                    "moves": game["moves"],
                    "turns": turns,
                    "top_n": top_n,
                    "max_visits": max_visits,
                })
                return {
                    "status": "ok",
                    "provider": "fixed-katago",
                    "model": "fixed-model",
                    "analyses": [
                        {
                            "turn": turns[0],
                            "root": {"winrate_percent": 52.0, "score_lead": 0.8},
                            "recommendations": [{"move": "Q16", "visits": 10}],
                        },
                        {
                            "turn": turns[1],
                            "root": {"winrate_percent": 51.0, "score_lead": 0.4},
                            "recommendations": [{"move": "D4", "visits": 8}],
                        },
                    ],
                }

        class FixedMoveReviewer:
            """功能：测试用固定单手复盘 LLM。"""

            def __init__(self):
                """功能：记录被讲解的目标手。"""
                self.target_move = None
                self.katago_reference = None

            def review_move(self, game, before_board, after_board, target_move, context_moves, katago_reference):
                """功能：返回固定讲解并断言只收到目标手之前的上下文。"""
                self.target_move = target_move
                self.katago_reference = katago_reference
                self.assert_context_length = len(context_moves)
                return {
                    "status": "ok",
                    "provider": "fixed-reviewer",
                    "model": "fixed-llm",
                    "commentary": f"单手复盘：{target_move['coord']} 这手重视角部。",
                    "summary": "角部要点。",
                    "quality": "normal",
                    "teaching_points": ["重视角部"],
                    "next_focus": "观察后续夹攻。",
                }

        analysis_engine = FixedAnalysisEngine()
        reviewer = FixedMoveReviewer()
        temp_dir, service = self.make_service(
            analysis_engine=analysis_engine,
            move_reviewer=reviewer,
        )
        try:
            game = service.create_game({"game_mode": "classroom"})
            first = service.play_move(game["id"], 3, 3)["game"]
            second = service.play_move(game["id"], 15, 3)["game"]

            result = service.review_single_move(second["id"], second["moves"], 1)

            self.assertEqual("ok", result["status"])
            self.assertEqual("Q16", result["target_move"]["coord"])
            self.assertIn("单手复盘", result["review"]["commentary"])
            self.assertEqual("Q16", reviewer.target_move["coord"])
            self.assertEqual(2, reviewer.assert_context_length)
            self.assertEqual([1, 2], analysis_engine.calls[0]["turns"])
            self.assertEqual("fixed-katago", result["katago_reference"]["provider"])
        finally:
            temp_dir.cleanup()

    def test_service_whole_game_review_generates_problem_moves(self):
        """功能：验证整盘复盘会逐手比较实战手和 KataGo 候选并返回问题手。"""

        class FixedAnalysisEngine:
            """功能：测试用固定整盘分析引擎。"""

            def __init__(self):
                """功能：记录分析调用参数。"""
                self.calls = []

            def analyze_game(self, game, turns=None, top_n=5, max_visits=None):
                """功能：返回三段局面分析，第二手故意形成问题手。"""
                self.calls.append({
                    "moves": game["moves"],
                    "turns": turns,
                    "top_n": top_n,
                    "max_visits": max_visits,
                })
                analyses = []
                for turn in turns:
                    if turn == 0:
                        analyses.append({
                            "turn": 0,
                            "root": {"winrate_percent": 50.0, "score_lead": 0.0},
                            "recommendations": [
                                {"move": "D4", "winrate_percent": 55.0, "score_lead": 1.2, "visits": 20},
                                {"move": "Q16", "winrate_percent": 53.0, "score_lead": 0.7, "visits": 8},
                            ],
                        })
                    elif turn == 1:
                        analyses.append({
                            "turn": 1,
                            "root": {"winrate_percent": 51.0, "score_lead": 0.4},
                            "recommendations": [
                                {"move": "C16", "winrate_percent": 56.0, "score_lead": 2.2, "visits": 18, "pv": ["C16", "Q4"]},
                                {"move": "Q16", "winrate_percent": 47.0, "score_lead": -1.1, "visits": 6, "pv": ["Q16", "D16"]},
                            ],
                        })
                    else:
                        analyses.append({
                            "turn": turn,
                            "root": {"winrate_percent": 53.0, "score_lead": 0.8},
                            "recommendations": [{"move": "D16", "winrate_percent": 52.0, "score_lead": 0.6}],
                        })
                return {
                    "status": "ok",
                    "provider": "fixed-katago",
                    "model": "fixed-model",
                    "turns": turns,
                    "analyses": analyses,
                }

        class FixedMoveReviewer:
            """功能：测试用固定 LLM 讲解器。"""

            def __init__(self):
                """功能：记录讲解调用次数。"""
                self.calls = []

            def review_move(self, game, before_board, after_board, target_move, context_moves, katago_reference):
                """功能：返回带 token_usage 的固定讲解。"""
                self.calls.append(target_move)
                return {
                    "status": "ok",
                    "provider": "fixed-llm",
                    "model": "fixed-model",
                    "commentary": f"第 {target_move['number']} 手需要复盘。",
                    "summary": "方向有疑问。",
                    "quality": "questionable",
                    "teaching_points": ["比较首选点和实战点。"],
                    "next_focus": "观察后续应手。",
                    "token_usage": {
                        "total_tokens": 123,
                        "input_tokens": 100,
                        "output_tokens": 23,
                    },
                }

        analysis_engine = FixedAnalysisEngine()
        reviewer = FixedMoveReviewer()
        log_records = []
        temp_dir, service = self.make_service(
            analysis_engine=analysis_engine,
            move_reviewer=reviewer,
            ai_call_logger=log_records.append,
        )
        try:
            game = service.create_game({"game_mode": "classroom"})
            first = service.play_move(game["id"], 3, 15)["game"]
            second = service.play_move(game["id"], 15, 3)["game"]

            result = service.review_whole_game(
                second["id"],
                moves=second["moves"],
                max_problem_count=5,
                top_n=4,
                max_visits=11,
            )

            self.assertEqual("ok", result["status"])
            self.assertEqual([0, 1, 2], analysis_engine.calls[0]["turns"])
            self.assertEqual(4, analysis_engine.calls[0]["top_n"])
            self.assertEqual(11, analysis_engine.calls[0]["max_visits"])
            self.assertEqual(2, result["analyzed_move_count"])
            self.assertEqual(1, result["problem_count"])
            problem = result["problems"][0]
            self.assertEqual(2, problem["move_number"])
            self.assertEqual("white", problem["color"])
            self.assertEqual("Q16", problem["coord"])
            self.assertEqual("C16", problem["best_move"])
            self.assertEqual(3.3, problem["score_loss"])
            self.assertEqual(9.0, problem["winrate_loss"])
            self.assertEqual("mistake", problem["severity"])
            self.assertEqual("opening_direction", problem["mistake_type"])
            self.assertEqual("布局方向错误", problem["mistake_type_label"])
            self.assertIn("布局阶段", problem["mistake_type_reason"])
            self.assertIn("winrate_curve", result)
            self.assertEqual(3, len(result["winrate_curve"]["points"]))
            self.assertEqual("black", result["winrate_curve"]["summary"]["perspective"])
            self.assertIn("drops", result["winrate_curve"])
            self.assertIn("hidden_tesujis", result["winrate_curve"])
            self.assertIn("missed_tesujis", result["winrate_curve"])
            self.assertIn("endgame_losses", result["winrate_curve"])
            self.assertIn("labels", result["winrate_curve"])
            self.assertEqual("错过妙手", result["winrate_curve"]["labels"][0]["label"])
            self.assertEqual(0, len(reviewer.calls))
            self.assertNotIn("ai_review", problem)
            self.assertEqual(0, result["llm_review_count"])
            self.assertEqual(1, len(log_records))
            self.assertEqual("whole_game_review_completed", log_records[0]["event"])
            self.assertEqual("whole_game_review", log_records[0]["intent"])
            self.assertEqual(0, log_records[0]["llm_total_tokens"])
            self.assertEqual(0, log_records[0]["llm_call_count"])
        finally:
            temp_dir.cleanup()

    def test_service_whole_game_review_excludes_resign_but_preserves_display_numbers(self):
        """功能：验证整盘复盘不分析认输手，同时问题手编号保持前端展示手数。"""

        class FixedAnalysisEngine:
            """功能：测试用固定整盘分析引擎。"""

            def __init__(self):
                """功能：记录整盘复盘调用。"""
                self.calls = []

            def analyze_game(self, game, turns=None, top_n=5, max_visits=None):
                """功能：返回两手落子对应的局面分析。"""
                self.calls.append({
                    "moves": game["moves"],
                    "turns": turns,
                    "top_n": top_n,
                    "max_visits": max_visits,
                })
                analyses = []
                for turn in turns:
                    if turn == 0:
                        analyses.append({
                            "turn": 0,
                            "root": {"winrate_percent": 50.0, "score_lead": 0.0},
                            "recommendations": [
                                {"move": "D4", "winrate_percent": 55.0, "score_lead": 1.2, "visits": 20},
                            ],
                        })
                    elif turn == 1:
                        analyses.append({
                            "turn": 1,
                            "root": {"winrate_percent": 51.0, "score_lead": 0.4},
                            "recommendations": [
                                {"move": "C16", "winrate_percent": 56.0, "score_lead": 2.2, "visits": 18, "pv": ["C16", "Q4"]},
                                {"move": "Q16", "winrate_percent": 47.0, "score_lead": -1.1, "visits": 6, "pv": ["Q16", "D16"]},
                            ],
                        })
                    else:
                        analyses.append({
                            "turn": turn,
                            "root": {"winrate_percent": 53.0, "score_lead": 0.8},
                            "recommendations": [{"move": "D16", "winrate_percent": 52.0, "score_lead": 0.6}],
                        })
                return {
                    "status": "ok",
                    "provider": "fixed-katago",
                    "model": "fixed-model",
                    "turns": turns,
                    "analyses": analyses,
                }

        analysis_engine = FixedAnalysisEngine()
        temp_dir, service = self.make_service(analysis_engine=analysis_engine)
        try:
            game = service.create_game({"game_mode": "classroom"})
            first = service.play_move(game["id"], 3, 15)["game"]
            second = service.play_move(game["id"], 15, 3)["game"]
            resigned = service.resign_game(second["id"])["game"]

            result = service.review_whole_game(
                resigned["id"],
                moves=resigned["moves"],
                max_problem_count=5,
                top_n=4,
                max_visits=11,
            )

            self.assertEqual(3, result["move_count"])
            self.assertEqual(2, result["analyzed_move_count"])
            self.assertEqual([0, 1, 2], analysis_engine.calls[0]["turns"])
            self.assertEqual(2, len(analysis_engine.calls[0]["moves"]))
            self.assertFalse(any(move.get("is_resign") for move in analysis_engine.calls[0]["moves"]))
            self.assertEqual(1, result["problem_count"])
            self.assertEqual(2, result["problems"][0]["move_number"])
            self.assertEqual("Q16", result["problems"][0]["coord"])
            self.assertEqual([0, 1, 2], [point["turn"] for point in result["winrate_curve"]["points"]])
        finally:
            temp_dir.cleanup()

    def test_resolve_ai_provider_supports_katago_config(self):
        """功能：验证模型配置 3 会解析为 KataGo 引擎。"""
        self.assertEqual("katago", resolve_ai_provider({"active_model": 3}))
        self.assertEqual("katago", resolve_ai_provider({"active_model": "katago"}))

    def test_intern_engine_judges_position_with_model_response(self):
        """功能：验证真实 AI 引擎可解析模型形势判断并记录 position 调用。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """

        class FakeResponse:
            """功能：模拟 LangChain AIMessage 形势判断响应。"""

            content = json.dumps(
                {
                    "commentary": "白方右上角实地较稳，黑方外势仍有潜力。",
                    "black_ownership": ["D16"],
                    "white_ownership": ["Q4"],
                    "estimated_territory": {"black": 1, "white": 1},
                    "estimated_count": {"black": 2, "white": 1},
                    "lead": {"color": "black", "stones": 1.0, "points": 2.0},
                },
                ensure_ascii=False,
            )
            usage_metadata = {"total_tokens": 32}
            response_metadata = {"model_name": "intern-test"}

        class FakeClient:
            """功能：模拟 LangChain ChatOpenAI 客户端。"""

            def invoke(self, messages):
                """功能：返回固定形势判断响应。"""
                self.messages = messages
                return FakeResponse()

        class TestInternEngine(InternLangChainGoAiEngine):
            """功能：注入 fake client 的书生 AI 引擎测试替身。"""

            def _chat_client(self):
                """功能：返回 fake client，避免测试访问外网。"""
                return FakeClient()

        records = []
        original_append = go_ai_engines.append_ai_call_log
        go_ai_engines.append_ai_call_log = lambda record: records.append(record)
        try:
            engine = TestInternEngine(
                api_key="test-api-key",
                base_url="https://example.test/api/v1/",
                model="intern-test",
            )
            game = {"id": "position-game", "moves": [], "komi": 7.5, "rule_set": "chinese"}
            board = [[None for _ in range(BOARD_SIZE)] for _ in range(BOARD_SIZE)]
            formal_score = {
                "details": {
                    "score": {"black": 0, "white": 7.5},
                    "count": {"black": 0, "white": 0},
                }
            }
            heuristic = {
                "stones": {"black": 1, "white": 0},
                "ownership_points": {"black": [], "white": []},
                "estimated_territory": {"black": 0, "white": 0},
                "estimated_count": {"black": 1, "white": 0},
                "lead": {"color": None, "stones": 0, "points": 0},
            }

            judgment = engine.judge_position(game, board, formal_score, heuristic)

            self.assertEqual("ok", judgment["status"])
            self.assertEqual("intern-langchain", judgment["provider"])
            self.assertIn("右上角", judgment["commentary"])
            self.assertEqual("D16", judgment["ownership_points"]["black"][0]["coord"])
            self.assertEqual("Q4", judgment["ownership_points"]["white"][0]["coord"])
            self.assertEqual("position", records[0]["intent"])
            self.assertEqual("ok", records[0]["status"])
            self.assertIn("形势判断", str(records[0]["prompt_messages"]))
        finally:
            go_ai_engines.append_ai_call_log = original_append

    def test_intern_engine_reviews_single_move_with_model_response(self):
        """功能：验证 LangChain 引擎可解析单手复盘响应并记录日志。"""

        class FakeResponse:
            """功能：模拟 LangChain AIMessage 单手复盘响应。"""

            content = json.dumps(
                {
                    "commentary": "这手 D16 先占星位，兼顾角部实地和右边展开。",
                    "summary": "星位布局正常。",
                    "quality": "normal",
                    "teaching_points": ["先占角", "保留两边发展"],
                    "next_focus": "下一步关注对方挂角方向。",
                },
                ensure_ascii=False,
            )
            usage_metadata = {"total_tokens": 45}
            response_metadata = {"model_name": "intern-test"}

        class FakeClient:
            """功能：模拟 LangChain ChatOpenAI 客户端。"""

            def invoke(self, messages):
                """功能：返回固定单手复盘响应。"""
                self.messages = messages
                return FakeResponse()

        class TestInternEngine(InternLangChainGoAiEngine):
            """功能：注入 fake client 的书生 AI 引擎测试替身。"""

            def _chat_client(self):
                """功能：返回 fake client，避免测试访问外网。"""
                return FakeClient()

        records = []
        original_append = go_ai_engines.append_ai_call_log
        go_ai_engines.append_ai_call_log = lambda record: records.append(record)
        try:
            engine = TestInternEngine(
                api_key="test-api-key",
                base_url="https://example.test/api/v1/",
                model="intern-test",
            )
            game = {
                "id": "single-review-game",
                "moves": [{"number": 1, "color": "black", "coord": "D16"}],
                "komi": 7.5,
                "rule_set": "chinese",
                "next_color": "white",
            }
            before_board = [[None for _ in range(BOARD_SIZE)] for _ in range(BOARD_SIZE)]
            after_board = [[None for _ in range(BOARD_SIZE)] for _ in range(BOARD_SIZE)]
            after_board[3][3] = "black"
            target_move = {
                "number": 1,
                "color": "black",
                "coord": "D16",
                "is_pass": False,
                "is_resign": False,
            }

            review = engine.review_move(
                game,
                before_board,
                after_board,
                target_move,
                game["moves"],
                {"status": "ok", "before": {"recommendations": [{"move": "D16"}]}, "after": {}},
            )

            self.assertEqual("ok", review["status"])
            self.assertIn("星位", review["commentary"])
            self.assertEqual("single_move_review", records[0]["intent"])
            self.assertEqual("ok", records[0]["status"])
            self.assertIn("D16", str(records[0]["prompt_messages"]))
            self.assertNotIn("test-api-key", str(records[0]))
        finally:
            go_ai_engines.append_ai_call_log = original_append

    def test_single_move_review_converts_after_root_to_target_color_perspective(self):
        """功能：验证单手复盘提示词不会把落子后下一手方胜率误当成本手收益。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        engine = InternLangChainGoAiEngine(api_key="test-api-key")
        target_move = {"number": 27, "color": "black", "coord": "Q18"}
        katago_reference = {
            "status": "ok",
            "before": {
                "root": {"winrate_percent": 17.91, "score_lead": -4.41},
                "recommendations": [
                    {"move": "P16", "winrate_percent": 17.85, "score_lead": -4.43, "visits": 76},
                    {"move": "N3", "winrate_percent": 2.96, "score_lead": -15.98, "visits": 1},
                ],
            },
            "after": {
                "root": {"winrate_percent": 99.64, "score_lead": 26.35},
            },
        }

        compact = engine._compact_katago_reference(katago_reference, target_move)

        self.assertEqual(0.36, compact["actual_result_from_target_color_perspective"]["winrate_percent"])
        self.assertEqual(-26.35, compact["actual_result_from_target_color_perspective"]["score_lead"])
        self.assertEqual(17.49, compact["comparison_to_best"]["winrate_loss_percent"])
        self.assertEqual(21.92, compact["comparison_to_best"]["score_loss"])
        self.assertEqual("bad", compact["comparison_to_best"]["suggested_quality"])
        self.assertIn("下一手方视角", compact["note"])

        board = [[None for _ in range(BOARD_SIZE)] for _ in range(BOARD_SIZE)]
        messages = engine._move_review_messages(
            {"rule_set": "chinese", "komi": 7.5},
            board,
            board,
            target_move,
            [target_move],
            katago_reference,
        )

        self.assertIn("actual_result_from_target_color_perspective", messages[0][1])
        self.assertIn("不能直接当成目标落子方收益", messages[0][1])
        self.assertIn("suggested_quality", messages[1][1])

    def test_single_move_review_prefers_actual_recommendation_metrics(self):
        """功能：验证实战点进入候选列表时优先使用该候选的 KataGo 数据。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        engine = InternLangChainGoAiEngine(api_key="test-api-key")
        target_move = {"number": 12, "color": "white", "coord": "Q16"}
        katago_reference = {
            "status": "ok",
            "before": {
                "root": {"winrate_percent": 52.0, "score_lead": 0.3},
                "recommendations": [
                    {
                        "move": "D4",
                        "winrate_percent": 55.0,
                        "score_lead": 1.2,
                        "visits": 80,
                        "pv": ["D4", "Q4", "C16"],
                    },
                    {
                        "move": "Q16",
                        "winrate_percent": 53.0,
                        "score_lead": 0.7,
                        "visits": 24,
                        "pv": ["Q16", "D4"],
                    },
                ],
            },
            "after": {
                "root": {"winrate_percent": 80.0, "score_lead": 5.0},
            },
        }

        compact = engine._compact_katago_reference(katago_reference, target_move)

        self.assertEqual(2, compact["target_rank_before_move"])
        self.assertEqual("before_top_recommendations", compact["actual_result_from_target_color_perspective"]["source"])
        self.assertEqual(53.0, compact["comparison_to_best"]["actual_winrate_percent"])
        self.assertEqual(0.7, compact["comparison_to_best"]["actual_score_lead"])
        self.assertEqual(2.0, compact["comparison_to_best"]["winrate_loss_percent"])
        self.assertEqual(0.5, compact["comparison_to_best"]["score_loss"])
        self.assertEqual(["Q16", "D4"], compact["comparison_to_best"]["actual_pv"])

    def test_single_move_review_fallback_uses_katago_reference(self):
        """功能：验证 LLM 不可用时兜底讲解也结合 KataGo 首选和损失数据。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        engine = InternLangChainGoAiEngine(api_key="")
        board = [[None for _ in range(BOARD_SIZE)] for _ in range(BOARD_SIZE)]
        target_move = {"number": 12, "color": "white", "coord": "Q16"}
        katago_reference = {
            "status": "ok",
            "before": {
                "recommendations": [
                    {
                        "move": "D4",
                        "winrate_percent": 55.0,
                        "score_lead": 1.2,
                        "visits": 80,
                        "pv": ["D4", "Q4", "C16"],
                    },
                    {"move": "Q16", "winrate_percent": 53.0, "score_lead": 0.7, "visits": 24},
                ],
            },
            "after": {"root": {"winrate_percent": 80.0, "score_lead": 5.0}},
        }

        review = engine.review_move(
            {"id": "fallback-review", "moves": [target_move], "komi": 7.5, "rule_set": "chinese"},
            board,
            board,
            target_move,
            [target_move],
            katago_reference,
        )

        self.assertEqual("fallback", review["status"])
        self.assertIn("KataGo 首选 D4", review["commentary"])
        self.assertIn("实战为 Q16", review["commentary"])
        self.assertIn("胜率差约 2.0%", review["commentary"])
        self.assertIn("目差约 0.5 目", review["commentary"])
        self.assertIn("D4 -> Q4 -> C16", review["commentary"])

    def test_position_prompt_uses_compact_formal_score_summary(self):
        """功能：验证 AI 形势判断提示词不会塞入超大的计分内部明细。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        engine = InternLangChainGoAiEngine(api_key="test-api-key")
        board = [[None for _ in range(BOARD_SIZE)] for _ in range(BOARD_SIZE)]
        game = {"id": "position-game", "moves": [], "komi": 7.5, "rule_set": "chinese"}
        verbose_points = [{"x": index % BOARD_SIZE, "y": index // BOARD_SIZE, "coord": "A19", "kind": "dame"} for index in range(120)]
        formal_score = {
            "details": {
                "rule_set": "chinese",
                "method": "chinese_area",
                "board_size": BOARD_SIZE,
                "komi": 7.5,
                "stones": {"black": 88, "white": 87},
                "territory": {"black": 1, "white": 1},
                "territory_points": {
                    "black": [{"x": 3, "y": 3, "coord": "D16"}],
                    "white": [{"x": 15, "y": 15, "coord": "Q4"}],
                },
                "neutral_points": 120,
                "dame_points": verbose_points,
                "common_liberty_points": verbose_points,
                "seki_group_stones": {"black": verbose_points, "white": verbose_points},
                "area": {"black": 89, "white": 88},
                "count": {"black": 181, "white": 180},
                "score": {"black": 89, "white": 95.5},
                "winner": "white",
                "margin": 6.5,
                "lead": {"color": "white", "stones": 3.25, "points": 6.5},
            }
        }
        heuristic = {
            "ownership_points": {
                "black": [{"coord": "D16"}],
                "white": [{"coord": "Q4"}],
            }
        }

        messages = engine._position_messages(game, board, formal_score, heuristic)
        prompt = messages[1][1]

        self.assertIn("正式规则计分摘要", prompt)
        self.assertIn("D16", prompt)
        self.assertIn("Q4", prompt)
        self.assertNotIn("dame_points", prompt)
        self.assertNotIn("common_liberty_points", prompt)
        self.assertNotIn("seki_group_stones", prompt)
        self.assertLess(len(prompt), 3500)

    def test_position_model_call_has_hard_deadline(self):
        """功能：验证形势判断模型调用会被后端硬超时保护截断。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """

        class SlowClient:
            """功能：模拟长时间不返回的模型客户端。"""

            def invoke(self, messages):
                """功能：睡眠后才返回，用于触发硬超时。"""
                time.sleep(0.2)
                return object()

        engine = InternLangChainGoAiEngine(api_key="test-api-key")
        started_at = time.perf_counter()

        with self.assertRaises(TimeoutError):
            engine._invoke_model_with_deadline(SlowClient(), [], 0.01)

        self.assertLess(time.perf_counter() - started_at, 0.15)

    def test_llm_default_timeout_is_120_seconds(self):
        """功能：验证 LLM 单手复盘默认超时时间为 120 秒。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        intern_engine = InternLangChainGoAiEngine(api_key="test-api-key")
        deepseek_engine = DeepSeekLangChainGoAiEngine(api_key="test-api-key")

        self.assertEqual(120, intern_engine.timeout_seconds)
        self.assertEqual(120, deepseek_engine.timeout_seconds)

    def test_sparse_ai_position_ownership_falls_back_to_heuristic(self):
        """功能：验证模型只返回少量归属点时使用后端候选点渲染形势。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        engine = InternLangChainGoAiEngine(api_key="test-api-key")
        parsed_points = {
            "black": [{"coord": "E14", "color": "black"}],
            "white": [{"coord": "M11", "color": "white"}],
        }
        heuristic_points = {
            "black": [{"coord": f"B{index}", "color": "black"} for index in range(20)],
            "white": [{"coord": f"W{index}", "color": "white"} for index in range(18)],
        }

        result = engine._ownership_points_or_heuristic(
            parsed_points,
            {"ownership_points": heuristic_points},
        )

        self.assertEqual(20, len(result["black"]))
        self.assertEqual(18, len(result["white"]))
        self.assertEqual("B0", result["black"][0]["coord"])

    def test_ai_call_log_line_starts_with_readable_time(self):
        """功能：验证 AI 日志每行以可读时间和竖线开头。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        temp_dir = tempfile.TemporaryDirectory()
        try:
            log_file = append_ai_call_log(
                {
                    "provider": "test-provider",
                    "model": "test-model",
                    "status": "ok",
                },
                log_dir=Path(temp_dir.name),
            )

            line = Path(log_file).read_text(encoding="utf-8").strip()
            prefix, payload_text = line.split("|", 1)
            self.assertRegex(prefix, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
            payload = json.loads(payload_text)
            self.assertEqual("test-model", payload["model"])
            self.assertNotRegex(line, r"^\{")
        finally:
            temp_dir.cleanup()

    def test_ai_model_config_resolves_provider_choices(self):
        """功能：验证后端配置文件中的 1/2 可以切换书生和 DeepSeek。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        self.assertEqual("intern", go_ai_engines.resolve_ai_provider({"active_model": 1}))
        self.assertEqual("deepseek", go_ai_engines.resolve_ai_provider({"active_model": 2}))
        self.assertEqual("mock", go_ai_engines.resolve_ai_provider({"active_model": "mock"}))

    def test_move_review_provider_defaults_to_deepseek_independent_of_active_model(self):
        """功能：验证单手复盘默认使用 DeepSeek，不受 KataGo 对弈引擎配置影响。"""
        self.assertEqual("deepseek", resolve_move_review_provider({"active_model": 3}))
        self.assertEqual("intern", resolve_move_review_provider({"move_review_model": 1}))
        self.assertEqual("mock", resolve_move_review_provider({"move_review_provider": "mock"}))

    def test_deepseek_engine_uses_deepseek_provider_name(self):
        """功能：验证 DeepSeek 引擎会使用独立 provider 名称和密钥变量名。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        engine = DeepSeekLangChainGoAiEngine(
            api_key="test-deepseek-key",
            base_url="https://example.test/deepseek",
            model="deepseek-v4-flash",
        )

        self.assertEqual("deepseek-langchain", engine.provider)
        self.assertEqual("DEEPSEEK_AI_API_KEY", engine.api_key_name)
        self.assertEqual("deepseek-v4-flash", engine.model)


if __name__ == "__main__":
    unittest.main()
