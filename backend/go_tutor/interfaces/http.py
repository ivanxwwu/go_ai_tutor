from flask import Flask, jsonify, request

from go_tutor.application.game_service import ApplicationError, GameApplicationService
from go_tutor.config import BOARD_SIZE
from go_tutor.infrastructure.advisor import MockLangChainAdvisor
from go_tutor.infrastructure.ai_call_logger import append_ai_call_log
from go_tutor.infrastructure.go_ai_engines import (
    KataGoAnalysisJsonEngine,
    KataGoGtpEngine,
    create_go_ai_engine,
    create_move_review_engine,
)
from go_tutor.infrastructure.sqlite_repository import SQLiteGameRepository


def create_app(service=None):
    """功能：创建 Flask 应用并注册所有 HTTP 路由。

    入参：
    - service：可选应用服务实例；为空时创建默认 SQLite 仓储和 mock AI 适配器。
    出参：Flask app 实例。

    主要流程：
    1. 构造或接收 GameApplicationService。
    2. 执行 bootstrap 初始化数据库和旧数据迁移。
    3. 注册 CORS、健康检查、棋局、落子、终局和形势判断路由。
    """
    app = Flask(__name__)
    if service:
        game_service = service
    else:
        ai_engine = create_go_ai_engine()
        gtp_analysis_fallback = ai_engine if getattr(ai_engine, "provider", None) == "katago-gtp" else KataGoGtpEngine()
        analysis_engine = KataGoAnalysisJsonEngine(gtp_fallback_engine=gtp_analysis_fallback)
        game_service = GameApplicationService(
            repository=SQLiteGameRepository(),
            advisor=MockLangChainAdvisor(),
            ai_engine=ai_engine,
            analysis_engine=analysis_engine,
            move_reviewer=create_move_review_engine(),
            ai_call_logger=append_ai_call_log,
        )
    game_service.bootstrap()

    @app.after_request
    def add_cors_headers(response):
        """功能：为所有响应附加 CORS 头。

        入参：
        - response：Flask 响应对象。
        出参：追加 CORS 头后的响应对象。
        """
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type"
        response.headers["Access-Control-Allow-Methods"] = "GET,POST,DELETE,OPTIONS"
        return response

    def service_response(callback, status=200):
        """功能：统一执行应用服务并转换为 JSON 响应。

        入参：
        - callback：无参回调，内部调用应用服务。
        - status：成功时返回的 HTTP 状态码。
        出参：Flask JSON 响应和状态码。

        主要流程：
        1. 执行应用服务回调。
        2. 成功时 jsonify 结果。
        3. 捕获 ApplicationError 并按业务状态码返回错误 JSON。
        """
        try:
            return jsonify(callback()), status
        except ApplicationError as exc:
            return jsonify(exc.to_response()), exc.status

    @app.route("/api/health", methods=["GET"])
    def health():
        """功能：健康检查接口。

        入参：HTTP GET 无请求体。
        出参：JSON，包含 ok、service、storage。
        """
        return jsonify(game_service.health())

    @app.route("/api/schema/comments", methods=["GET"])
    def get_schema_comments():
        """功能：查询 SQLite 表字段注释。

        入参：HTTP GET 无请求体。
        出参：JSON 列表，每项为一条表或字段注释。
        """
        return service_response(game_service.schema_comments)

    @app.route("/api/games", methods=["POST"])
    def create_game():
        """功能：创建新棋局。

        入参：HTTP POST JSON，可包含 black_player、white_player、komi、rule_set、ko_rule 等元数据。
        出参：JSON 棋局对象，HTTP 201。
        """
        payload = request.get_json(silent=True) or {}
        return service_response(lambda: game_service.create_game(payload), status=201)

    @app.route("/api/games/import-sgf", methods=["POST", "OPTIONS"])
    def import_sgf():
        """功能：导入 SGF 文本并创建新棋局。

        入参：
        - 请求 JSON：sgf 必填，表示 SGF 原始文本。
        出参：JSON，包含新建棋局 game 和 imported_moves 导入手数。

        主要流程：
        1. OPTIONS 请求直接返回 204。
        2. 校验 sgf 是非空字符串。
        3. 调用应用服务解析、回放并写入数据库。
        """
        if request.method == "OPTIONS":
            return "", 204

        payload = request.get_json(silent=True) or {}
        sgf_text = payload.get("sgf")
        validation_error = validate_sgf_payload(sgf_text)
        if validation_error:
            return validation_error

        return service_response(lambda: game_service.import_sgf(sgf_text), status=201)

    @app.route("/api/games/<game_id>", methods=["GET"])
    def get_game(game_id):
        """功能：获取指定棋局。

        入参：
        - game_id：URL 路径参数，棋局 ID。
        出参：JSON 棋局对象；不存在时返回 game_not_found。
        """
        return service_response(lambda: game_service.get_game(game_id))

    @app.route("/api/games/<game_id>/sgf", methods=["GET"])
    def export_sgf(game_id):
        """功能：导出指定棋局为 SGF 文本。

        入参：
        - game_id：URL 路径参数，棋局 ID。
        出参：JSON，包含 sgf 文本和 filename 建议文件名。
        """
        return service_response(lambda: game_service.export_sgf(game_id))

    @app.route("/api/games/<game_id>/sgf-tree", methods=["GET"])
    def get_sgf_tree(game_id):
        """功能：获取指定棋局的 SGF 多分支复盘树。

        入参：
        - game_id：URL 路径参数，棋局 ID。
        出参：JSON，包含可供前端分支复盘的 SGF 树。
        """
        return service_response(lambda: game_service.sgf_tree(game_id))

    @app.route("/api/games/<game_id>/sgf-node-comment", methods=["POST", "OPTIONS"])
    def update_sgf_node_comment(game_id):
        """功能：保存导入 SGF 复盘节点的人工讲解。

        入参：
        - game_id：URL 路径参数，棋局 ID。
        - 请求 JSON：path 为复盘树节点路径，comment 为讲解文本。
        出参：JSON，包含更新后的 game 和 move_comment。

        主要流程：
        1. OPTIONS 请求直接返回 204。
        2. 校验 path 为整数数组、comment 为字符串且长度不超过 5000。
        3. 调用应用服务写入 SGF collection 中对应节点的 C[]。
        """
        if request.method == "OPTIONS":
            return "", 204

        payload = request.get_json(silent=True) or {}
        path = payload.get("path")
        comment = payload.get("comment")
        if not isinstance(path, list) or any(isinstance(item, bool) or not isinstance(item, int) or item < 0 for item in path):
            return jsonify({"error": "invalid_sgf_path"}), 400
        if not isinstance(comment, str):
            return jsonify({"error": "comment_must_be_string"}), 400
        if len(comment) > 5000:
            return jsonify({"error": "comment_too_long"}), 400

        return service_response(
            lambda: game_service.update_sgf_node_comment(game_id, path, comment),
        )

    @app.route("/api/games/<game_id>/position", methods=["GET"])
    def get_position_judgment(game_id):
        """功能：获取当前棋局形势判断。

        入参：
        - game_id：URL 路径参数，棋局 ID。
        出参：JSON 形势判断对象，包含估算归属点、估算子数和领先信息。
        """
        return service_response(lambda: game_service.position_judgment(game_id))

    @app.route("/api/games/<game_id>/katago-analysis", methods=["GET", "POST", "OPTIONS"])
    def get_katago_analysis(game_id):
        """功能：获取 KataGo analysis 复盘分析。

        入参：
        - game_id：URL 路径参数，棋局 ID。
        - Query：top_n 可选推荐点数量；max_visits 可选搜索访问数；turns 可选逗号分隔手数；include_initial 可选。
        - POST JSON：可选 moves，表示前端当前可见复盘分支手顺。
        出参：JSON，包含每个局面的胜率、目差和推荐点。
        """
        if request.method == "OPTIONS":
            return "", 204

        top_n = parse_optional_positive_int_query("top_n", default=5, maximum=20)
        if isinstance(top_n, tuple):
            return top_n
        max_visits = parse_optional_positive_int_query("max_visits", default=None, maximum=5000)
        if isinstance(max_visits, tuple):
            return max_visits
        turns_or_response = parse_turns_query()
        if isinstance(turns_or_response, tuple):
            return turns_or_response
        include_initial = str(request.args.get("include_initial", "")).lower() in {"1", "true", "yes"}
        payload = (request.get_json(silent=True) or {}) if request.method == "POST" else {}
        moves_override = payload.get("moves") if request.method == "POST" else None

        return service_response(
            lambda: game_service.katago_analysis(
                game_id,
                turns=turns_or_response,
                top_n=top_n,
                max_visits=max_visits,
                include_initial=include_initial,
                moves_override=moves_override,
            )
        )

    @app.route("/api/games/<game_id>/single-move-review", methods=["POST", "OPTIONS"])
    def review_single_move(game_id):
        """功能：对当前选中的一手棋生成 AI 单手复盘讲解。

        入参：
        - game_id：URL 路径参数，棋局 ID。
        - 请求 JSON：moves 为当前可见分支手顺，target_index 为要讲解的 0 基手数索引。
        出参：JSON，包含 review 讲解、目标手和可选 KataGo 参考。
        """
        if request.method == "OPTIONS":
            return "", 204

        payload = request.get_json(silent=True) or {}
        moves = payload.get("moves")
        target_index = payload.get("target_index")
        if not isinstance(moves, list):
            return jsonify({"error": "review_moves_must_be_list"}), 400
        if isinstance(target_index, bool) or not isinstance(target_index, int):
            return jsonify({"error": "target_index_must_be_integer"}), 400

        return service_response(
            lambda: game_service.review_single_move(
                game_id,
                moves,
                target_index,
            )
        )

    @app.route("/api/games/<game_id>/whole-game-review", methods=["POST", "OPTIONS"])
    def review_whole_game(game_id):
        """功能：对当前棋局或当前复盘分支生成整盘问题手列表。

        入参：
        - game_id：URL 路径参数，棋局 ID。
        - Query：top_n 可选候选点数量；max_visits 可选访问数；max_problem_count 可选返回问题手数量。
        - 请求 JSON：moves 可选，表示前端当前可见复盘分支手顺。
        出参：JSON，包含整盘复盘摘要和问题手列表。
        """
        if request.method == "OPTIONS":
            return "", 204

        top_n = parse_optional_positive_int_query("top_n", default=8, maximum=20)
        if isinstance(top_n, tuple):
            return top_n
        max_visits = parse_optional_positive_int_query("max_visits", default=30, maximum=5000)
        if isinstance(max_visits, tuple):
            return max_visits
        max_problem_count = parse_optional_positive_int_query("max_problem_count", default=300, maximum=300)
        if isinstance(max_problem_count, tuple):
            return max_problem_count

        payload = request.get_json(silent=True) or {}
        moves = payload.get("moves")
        if moves is not None and not isinstance(moves, list):
            return jsonify({"error": "review_moves_must_be_list"}), 400

        return service_response(
            lambda: game_service.review_whole_game(
                game_id,
                moves=moves,
                max_problem_count=max_problem_count,
                top_n=top_n,
                max_visits=max_visits,
            )
        )

    @app.route("/api/games/<game_id>/ai-hint", methods=["GET"])
    def get_ai_hint(game_id):
        """功能：获取 AI 辅导模式下的 mock 支招建议。

        入参：
        - game_id：URL 路径参数，棋局 ID。
        出参：JSON AI 支招对象，包含候选点和 mock 说明。
        """
        return service_response(lambda: game_service.ai_hint(game_id))

    @app.route("/api/games/<game_id>/ai-move", methods=["POST", "OPTIONS"])
    def play_ai_move(game_id):
        """功能：让 mock AI 执行一手随机合法落子。

        入参：
        - game_id：URL 路径参数，棋局 ID。
        出参：JSON，包含更新后的 game、本手 move 和 ai_review；成功 HTTP 201。
        """
        if request.method == "OPTIONS":
            return "", 204
        return service_response(lambda: game_service.play_mock_ai_move(game_id), status=201)

    @app.route("/api/games/<game_id>/dead-stones", methods=["POST", "OPTIONS"])
    def set_dead_stones(game_id):
        """功能：保存死子确认阶段的死子标记。

        入参：
        - game_id：URL 路径参数，棋局 ID。
        - 请求 JSON：stones 数组，每项包含 x、y 整数坐标。
        出参：JSON，包含更新后的 game 和 dead_stones。

        主要流程：
        1. OPTIONS 请求直接返回 204。
        2. 校验 stones 为坐标数组且每个点在棋盘内。
        3. 调用应用服务校验该点确有棋子并写入数据库。
        """
        if request.method == "OPTIONS":
            return "", 204

        payload = request.get_json(silent=True) or {}
        stones = payload.get("stones")
        validation_error = validate_dead_stone_payload(stones)
        if validation_error:
            return validation_error

        return service_response(lambda: game_service.set_dead_stones(game_id, stones))

    @app.route("/api/games/<game_id>/confirm-score", methods=["POST", "OPTIONS"])
    def confirm_score(game_id):
        """功能：记录一方死子确认，并在双方确认后完成终局计分。

        入参：
        - game_id：URL 路径参数，棋局 ID。
        - 请求 JSON：color 可选，black 或 white；为空时按当前待确认方确认。
        出参：JSON，包含更新后的 game、confirmation 和可能的 score 计分结果。
        """
        if request.method == "OPTIONS":
            return "", 204

        payload = request.get_json(silent=True) or {}
        color = payload.get("color")
        if color is not None and color not in {"black", "white"}:
            return jsonify({"error": "invalid_scoring_confirmation_color"}), 400
        return service_response(lambda: game_service.confirm_score(game_id, color))

    @app.route("/api/games/<game_id>/scoring-dispute", methods=["POST", "OPTIONS"])
    def dispute_scoring(game_id):
        """功能：处理死子确认异议并恢复对局。

        入参：
        - game_id：URL 路径参数，棋局 ID。
        - 请求 JSON：reason 可选，表示异议说明。
        出参：JSON，包含恢复后的 game 和 dispute 异议记录。

        主要流程：
        1. OPTIONS 请求直接返回 204。
        2. 校验 reason 为空或字符串。
        3. 调用应用服务清除当前死子确认状态并保留异议记录。
        """
        if request.method == "OPTIONS":
            return "", 204

        payload = request.get_json(silent=True) or {}
        reason = payload.get("reason")
        if reason is not None and not isinstance(reason, str):
            return jsonify({"error": "reason_must_be_string"}), 400

        return service_response(lambda: game_service.dispute_scoring(game_id, reason))

    @app.route("/api/games/<game_id>/moves", methods=["POST", "OPTIONS"])
    def create_move(game_id):
        """功能：处理普通落子请求。

        入参：
        - game_id：URL 路径参数，棋局 ID。
        - 请求 JSON：x、y 必填；comment、time_spent_ms 可选。
        出参：JSON，包含更新后的 game、本手 move 和 ai_review；成功 HTTP 201。

        主要流程：
        1. OPTIONS 请求直接返回 204。
        2. 校验 x/y 类型、范围和可选字段类型。
        3. 调用应用服务执行落子规则。
        4. 业务错误由 service_response 转换为 JSON。
        """
        if request.method == "OPTIONS":
            return "", 204

        payload = request.get_json(silent=True) or {}
        x = payload.get("x")
        y = payload.get("y")
        comment = payload.get("comment")
        time_spent_ms = payload.get("time_spent_ms")
        has_parent_move_id = "parent_move_id" in payload
        parent_move_id = payload.get("parent_move_id")

        if not isinstance(x, int) or not isinstance(y, int):
            return jsonify({"error": "x_y_must_be_integer"}), 400
        if x < 0 or x >= BOARD_SIZE or y < 0 or y >= BOARD_SIZE:
            return jsonify({"error": "point_out_of_board"}), 400
        if has_parent_move_id and parent_move_id is not None:
            if isinstance(parent_move_id, bool) or not isinstance(parent_move_id, int):
                return jsonify({"error": "parent_move_id_must_be_integer_or_null"}), 400

        validation_error = validate_optional_move_payload(comment, time_spent_ms)
        if validation_error:
            return validation_error

        if has_parent_move_id:
            return service_response(
                lambda: game_service.play_move(
                    game_id,
                    x,
                    y,
                    comment,
                    time_spent_ms,
                    parent_move_id,
                ),
                status=201,
            )

        return service_response(
            lambda: game_service.play_move(game_id, x, y, comment, time_spent_ms),
            status=201,
        )

    @app.route("/api/games/<game_id>/moves/<int:move_id>/comment", methods=["POST", "OPTIONS"])
    def update_move_comment(game_id, move_id):
        """功能：保存某一手棋的人工讲解。

        入参：
        - game_id：URL 路径参数，棋局 ID。
        - move_id：URL 路径参数，moves.id。
        - 请求 JSON：comment 必填，可为空字符串表示清空讲解。
        出参：JSON，包含更新后的 game 和 move_comment。

        主要流程：
        1. OPTIONS 请求直接返回 204。
        2. 校验 comment 必须是字符串且长度不超过 5000。
        3. 调用应用服务写入 moves.comment。
        """
        if request.method == "OPTIONS":
            return "", 204

        payload = request.get_json(silent=True) or {}
        comment = payload.get("comment")
        if not isinstance(comment, str):
            return jsonify({"error": "comment_must_be_string"}), 400
        if len(comment) > 5000:
            return jsonify({"error": "comment_too_long"}), 400

        return service_response(
            lambda: game_service.update_move_comment(game_id, move_id, comment),
        )

    @app.route("/api/games/<game_id>/pass", methods=["POST", "OPTIONS"])
    def pass_move(game_id):
        """功能：处理停一手请求。

        入参：
        - game_id：URL 路径参数，棋局 ID。
        - 请求 JSON：comment、time_spent_ms 可选。
        出参：JSON，包含更新后的 game、本手 move 和 ai_review；成功 HTTP 201。
        """
        if request.method == "OPTIONS":
            return "", 204

        payload_or_response = optional_move_payload()
        if isinstance(payload_or_response, tuple):
            return payload_or_response

        return service_response(
            lambda: game_service.pass_move(game_id, **payload_or_response),
            status=201,
        )

    @app.route("/api/games/<game_id>/resign", methods=["POST", "OPTIONS"])
    def resign_game(game_id):
        """功能：处理认输请求。

        入参：
        - game_id：URL 路径参数，棋局 ID。
        - 请求 JSON：comment、time_spent_ms 可选。
        出参：JSON，包含认输后的 game、本手 move 和 ai_review；成功 HTTP 201。
        """
        if request.method == "OPTIONS":
            return "", 204

        payload_or_response = optional_move_payload()
        if isinstance(payload_or_response, tuple):
            return payload_or_response

        return service_response(
            lambda: game_service.resign_game(game_id, **payload_or_response),
            status=201,
        )

    @app.route("/api/games/<game_id>/undo", methods=["POST", "OPTIONS"])
    def undo_move(game_id):
        """功能：处理撤销最后一手请求。

        入参：
        - game_id：URL 路径参数，棋局 ID。
        出参：JSON，包含更新后的 game 和 removed 被撤销手。
        """
        if request.method == "OPTIONS":
            return "", 204
        return service_response(lambda: game_service.undo_move(game_id))

    @app.route("/api/games/<game_id>/undo-turn", methods=["POST", "OPTIONS"])
    def undo_turn(game_id):
        """功能：处理悔一步请求，撤销最近一轮黑白落子。

        入参：
        - game_id：URL 路径参数，棋局 ID。
        出参：JSON，包含更新后的 game 和 removed 被撤销手列表。
        """
        if request.method == "OPTIONS":
            return "", 204
        return service_response(lambda: game_service.undo_turn(game_id))

    @app.route("/api/games/<game_id>/moves", methods=["DELETE"])
    def clear_moves(game_id):
        """功能：处理清空棋局手顺请求。

        入参：
        - game_id：URL 路径参数，棋局 ID。
        出参：JSON，包含清空后的 game。
        """
        return service_response(lambda: game_service.clear_moves(game_id))

    return app


def validate_optional_move_payload(comment, time_spent_ms):
    """功能：校验落子类接口的可选字段。

    入参：
    - comment：可选备注，非空时必须是字符串。
    - time_spent_ms：可选耗时，非空时必须是非负整数。
    出参：校验通过返回 None；失败返回 Flask JSON 错误响应和状态码。
    """
    if comment is not None and not isinstance(comment, str):
        return jsonify({"error": "comment_must_be_string"}), 400
    if time_spent_ms is not None and (isinstance(time_spent_ms, bool) or not isinstance(time_spent_ms, int)):
        return jsonify({"error": "time_spent_ms_must_be_integer"}), 400
    if time_spent_ms is not None and time_spent_ms < 0:
        return jsonify({"error": "time_spent_ms_must_be_non_negative"}), 400
    return None


def optional_move_payload():
    """功能：读取并校验 pass/resign 请求的可选字段。

    入参：HTTP 请求上下文中的 JSON body。
    出参：校验成功返回包含 comment、time_spent_ms 的字典；失败返回 Flask 错误响应元组。
    """
    payload = request.get_json(silent=True) or {}
    comment = payload.get("comment")
    time_spent_ms = payload.get("time_spent_ms")

    validation_error = validate_optional_move_payload(comment, time_spent_ms)
    if validation_error:
        return validation_error

    return {"comment": comment, "time_spent_ms": time_spent_ms}


def parse_optional_positive_int_query(name, default=None, maximum=None):
    """功能：读取可选正整数 Query 参数。

    入参：
    - name：Query 参数名。
    - default：参数不存在时返回的默认值。
    - maximum：可选上限；超过上限时返回错误。
    出参：整数或默认值；校验失败返回 Flask 错误响应元组。
    """
    raw_value = request.args.get(name)
    if raw_value is None or raw_value == "":
        return default
    try:
        parsed = int(raw_value)
    except (TypeError, ValueError):
        return jsonify({"error": f"{name}_must_be_integer"}), 400
    if parsed <= 0:
        return jsonify({"error": f"{name}_must_be_positive"}), 400
    if maximum is not None and parsed > maximum:
        return jsonify({"error": f"{name}_too_large", "maximum": maximum}), 400
    return parsed


def parse_turns_query():
    """功能：读取 KataGo analysis 的 turns Query 参数。

    入参：HTTP Query 中的 turns，可为空或逗号分隔整数。
    出参：手数列表；未传时返回 None；校验失败返回 Flask 错误响应元组。
    """
    raw_value = request.args.get("turns")
    if raw_value is None or raw_value.strip() == "":
        return None
    turns = []
    for part in raw_value.split(","):
        text = part.strip()
        if not text:
            continue
        try:
            turn = int(text)
        except ValueError:
            return jsonify({"error": "turns_must_be_comma_separated_integers"}), 400
        if turn < 0:
            return jsonify({"error": "turn_must_be_non_negative"}), 400
        turns.append(turn)
    return turns


def validate_sgf_payload(sgf_text):
    """功能：校验 SGF 导入接口的请求字段。

    入参：
    - sgf_text：请求体中的 SGF 原始文本。
    出参：校验通过返回 None；失败返回 Flask JSON 错误响应和状态码。
    """
    if not isinstance(sgf_text, str):
        return jsonify({"error": "sgf_must_be_string"}), 400
    if not sgf_text.strip():
        return jsonify({"error": "sgf_required"}), 400
    if len(sgf_text) > 2_000_000:
        return jsonify({"error": "sgf_too_large"}), 400
    return None


def validate_dead_stone_payload(stones):
    """功能：校验死子确认接口的 stones 请求字段。

    入参：
    - stones：请求体中的死子数组，每项应为包含 x、y 的对象。
    出参：校验通过返回 None；失败返回 Flask JSON 错误响应和状态码。

    主要流程：
    1. 检查 stones 必须是数组。
    2. 逐项检查 x/y 必须是整数。
    3. 检查坐标必须落在当前 19 路棋盘范围内。
    """
    if not isinstance(stones, list):
        return jsonify({"error": "dead_stones_must_be_list"}), 400

    for stone in stones:
        if not isinstance(stone, dict):
            return jsonify({"error": "dead_stone_must_be_object"}), 400
        x = stone.get("x")
        y = stone.get("y")
        if not isinstance(x, int) or not isinstance(y, int):
            return jsonify({"error": "dead_stone_coordinates_must_be_integer"}), 400
        if x < 0 or x >= BOARD_SIZE or y < 0 or y >= BOARD_SIZE:
            return jsonify({"error": "dead_stone_out_of_board"}), 400

    return None
