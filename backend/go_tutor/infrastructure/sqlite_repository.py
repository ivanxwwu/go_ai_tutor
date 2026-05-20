import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from go_tutor.config import (
    BOARD_SIZE,
    DB_FILE,
    DEFAULT_KOMI,
    DEFAULT_KO_RULE,
    DEFAULT_RULE_SET,
    LEGACY_DATA_FILE,
)
from go_tutor.domain.rules import build_board_snapshot, coordinate, next_color_for_game
from go_tutor.domain.time_control import (
    DEFAULT_TIME_CONTROL,
    TimeControlError,
    initial_time_state,
    normalize_time_control,
)


SCHEMA_COMMENTS = [
    ("games", "", "一盘围棋棋局的主记录，保存对局元信息。"),
    ("games", "id", "棋局唯一 ID，前端和 API 使用它定位一盘棋。"),
    ("games", "board_size", "棋盘路数，当前 demo 固定为 19。"),
    ("games", "black_player", "黑棋选手名称，未知时为空。"),
    ("games", "white_player", "白棋选手名称，未知时为空。"),
    ("games", "komi", "贴目，例如中国规则常见 7.5，用于终局胜负计算。"),
    ("games", "handicap_count", "让子数；0 表示分先，2-9 表示黑棋开局前按标准星位预先摆放的让子数量。"),
    ("games", "setup_stones", "初始摆子列表，JSON 数组；让子棋中记录黑方初始让子坐标，便于完整复盘和恢复初始棋盘。"),
    ("games", "player_color", "用户选择执棋颜色，black 表示先手黑子，white 表示后手白子；为后续 AI 对弈接入保留。"),
    ("games", "game_mode", "对局类型；classroom 表示多媒体教室，ai_game 表示与 AI 对弈，ai_tutor 表示 AI 辅导，joseki_learning 表示定式学习。"),
    ("games", "rule_set", "规则集，例如 chinese、japanese、korean、aga、ing；决定终局计分口径和默认贴目。"),
    ("games", "ko_rule", "劫规则变体；simple_ko 表示只禁立即回提，positional_superko 表示位置超级劫，situational_superko 表示局面超级劫。"),
    ("games", "time_control", "棋局时间规则配置，JSON 对象；system 可为 none、absolute、byoyomi。"),
    ("games", "time_state", "棋局双方当前棋钟状态，JSON 对象；保存剩余主时间、读秒次数、累计耗时和是否超时。"),
    ("games", "sgf_collection", "导入 SGF 的完整 collection 语法树，JSON 对象；用于保留变化图、标记、注释和未知属性。"),
    ("games", "sgf_import_summary", "导入 SGF 摘要，JSON 对象；包含格式、game tree 数、节点数、变化数和主线手数。"),
    ("games", "current_move_id", "当前正在查看或继续落子的分支末端 moves.id；为空表示初始局面。"),
    ("games", "result", "最终结果，例如 B+R、W+2.5；未结束时为空。"),
    ("games", "end_reason", "终局原因，例如 two_passes 表示双方连续停一手，resign 表示认输，timeout 表示超时。"),
    ("games", "black_score", "终局计分后的黑方总分；中国规则下为黑方子数加黑方空。"),
    ("games", "white_score", "终局计分后的白方总分；中国规则下为白方子数加白方空再加贴目。"),
    ("games", "scoring_details", "终局计分明细，JSON 对象，包含规则、贴目、子数、空、单官和胜差。"),
    ("games", "scoring_status", "终局计分状态；confirming 表示双方连续停一手后正在确认死子，confirmed 表示已确认并完成计分。"),
    ("games", "dead_stones", "AI/mock 自动标记并等待确认的死子列表，JSON 数组；每项包含 x、y、coord、color、source、reason、confidence，用于复盘和终局计分。"),
    ("games", "scoring_confirmations", "终局双方确认记录，JSON 数组；黑白双方各确认一次后才会正式计分。"),
    ("games", "scoring_disputes", "死子确认异议记录，JSON 数组；每项保存异议时间、当时 AI/mock 死子列表、原因和恢复后手番。"),
    ("games", "scoring_started_at", "进入死子确认阶段的时间，ISO 8601 字符串。"),
    ("games", "started_at", "棋局开始时间，ISO 8601 字符串。"),
    ("games", "ended_at", "棋局结束时间，未结束时为空。"),
    ("games", "created_at", "后端创建这条棋局记录的时间。"),
    ("games", "updated_at", "棋局最后一次更新的时间。"),
    ("moves", "", "棋局中的每一步，包含落子、停一手、认输、AI 点评和复盘辅助数据。"),
    ("moves", "id", "落子记录自增主键，用于分支和内部引用。"),
    ("moves", "game_id", "所属棋局 ID，关联 games.id。"),
    ("moves", "parent_move_id", "上一手或变化图父节点的 moves.id；主线第一手为空。"),
    ("moves", "number", "落子记录序号，从 1 开始；同一棋局内唯一。多分支棋局中它表示记录顺序，不等同于分支内手数。"),
    ("moves", "x", "程序内部横坐标，从左到右 0-18；pass/resign 时为空。"),
    ("moves", "y", "程序内部纵坐标，从上到下 0-18；pass/resign 时为空。"),
    ("moves", "coord", "人类可读坐标，例如 D16；可由 x/y 推导，pass/resign 时为空。"),
    ("moves", "color", "本手颜色，black 或 white。"),
    ("moves", "is_pass", "是否停一手，0 表示否，1 表示是。"),
    ("moves", "is_resign", "是否认输，0 表示否，1 表示是。"),
    ("moves", "captured_stones", "本手提掉的棋子列表，JSON 数组。"),
    ("moves", "board_snapshot", "本手之后的棋盘快照，JSON 形式的 19x19 数组。"),
    ("moves", "comment", "人工或系统对本手的复盘备注。"),
    ("moves", "time_spent_ms", "本手思考耗时，单位毫秒。"),
    ("moves", "created_at", "这手棋被后端记录的时间。"),
    ("moves", "ai_interaction", "AI 交互内容，JSON 对象，包含 prompt、点评和候选建议。"),
    ("schema_comments", "", "SQLite 字段注释元数据表，用来替代 MySQL COMMENT 语法。"),
    ("schema_comments", "table_name", "被注释的表名。"),
    ("schema_comments", "column_name", "被注释的字段名；空字符串表示表级注释。"),
    ("schema_comments", "comment", "表或字段的中文说明。"),
    ("schema_comments", "created_at", "注释记录创建时间。"),
    ("schema_comments", "updated_at", "注释记录最后更新时间。"),
]

GAME_UPDATE_FIELDS = {
    "result",
    "end_reason",
    "black_score",
    "white_score",
    "scoring_details",
    "scoring_status",
    "dead_stones",
    "scoring_confirmations",
    "scoring_disputes",
    "scoring_started_at",
    "started_at",
    "ended_at",
    "updated_at",
    "ko_rule",
    "handicap_count",
    "setup_stones",
    "player_color",
    "game_mode",
    "time_control",
    "time_state",
    "sgf_collection",
    "sgf_import_summary",
    "current_move_id",
}


def now_iso():
    """功能：生成当前 UTC 时间的 ISO 8601 字符串。

    入参：无。
    出参：当前时间字符串，用于数据库时间字段。
    """
    return datetime.now(timezone.utc).isoformat()


def safe_json_loads(value, default):
    """功能：安全解析数据库中的 JSON 字符串。

    入参：
    - value：待解析的 JSON 字符串。
    - default：解析失败或值为空时返回的默认值。
    出参：解析后的 Python 对象，或 default。
    """
    if value is None:
        return default
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


def value_from_row(row, key, default=None):
    """功能：从 sqlite3.Row 中安全读取字段。

    入参：
    - row：SQLite 查询返回的行对象。
    - key：字段名。
    - default：字段不存在或值为 None 时返回的默认值。
    出参：字段值或默认值。
    """
    return row[key] if key in row.keys() and row[key] is not None else default


class SQLiteGameRepository:
    """功能：SQLite 棋局仓储，封装所有数据库读写和 schema 维护。"""

    def __init__(self, db_file=DB_FILE, legacy_data_file=LEGACY_DATA_FILE):
        """功能：初始化 SQLite 仓储。

        入参：
        - db_file：SQLite 数据库文件路径。
        - legacy_data_file：旧版 JSON 数据文件路径。
        出参：无；初始化仓储实例。
        """
        self.db_file = db_file
        self.legacy_data_file = legacy_data_file

    def connect(self):
        """功能：创建 SQLite 连接。

        入参：无。
        出参：sqlite3.Connection，已开启外键约束并使用 Row 行工厂。
        """
        self.db_file.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_file)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    @contextmanager
    def db_cursor(self):
        """功能：提供自动关闭的数据库连接上下文。

        入参：无。
        出参：上下文管理器，yield SQLite 连接。
        """
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()

    def initialize(self):
        """功能：初始化数据库结构和索引。

        入参：无。
        出参：无。

        主要流程：
        1. 确保 games 表结构和新增字段存在。
        2. 检查 moves 表是否需要从旧 schema 重建。
        3. 写入 schema_comments 字段注释。
        4. 创建常用查询索引。
        """
        with self.db_cursor() as conn:
            with conn:
                self._ensure_games_schema(conn)
                self._rebuild_moves_schema(conn)
                self._upsert_schema_comments(conn)
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_moves_game_number
                        ON moves(game_id, number)
                    """
                )
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_moves_parent_move_id
                        ON moves(parent_move_id)
                    """
                )

    def migrate_legacy_json(self):
        """功能：把旧版 sessions.json 数据迁移到 SQLite。

        入参：无。
        出参：无。

        主要流程：
        1. 如果旧 JSON 文件不存在则跳过。
        2. 遍历旧棋局并创建 games 记录。
        3. 逐手重放旧 moves，补齐 AI mock 和 board_snapshot。
        4. 忽略已存在或格式不完整的旧记录。
        """
        if not self.legacy_data_file.exists():
            return

        try:
            with self.legacy_data_file.open("r", encoding="utf-8") as file:
                legacy_store = json.load(file)
        except (OSError, json.JSONDecodeError):
            return

        with self.db_cursor() as conn:
            with conn:
                for game in legacy_store.get("games", {}).values():
                    game_id = game.get("id")
                    if not game_id:
                        continue

                    self._insert_game(
                        conn,
                        game_id,
                        game.get("created_at") or now_iso(),
                        game.get("updated_at") or game.get("created_at") or now_iso(),
                    )
                    current_moves = self._load_moves(conn, game_id)
                    for move in game.get("moves", []):
                        if not all(key in move for key in ("number", "x", "y", "coord", "color")):
                            continue

                        ai_interaction = move.get("ai_interaction") or {
                            "status": "mock",
                            "provider": "langchain-placeholder",
                            "prompt": "",
                            "commentary": "AI点评功能即将上线。",
                            "suggestions": ["候选点推荐即将上线"],
                            "created_at": move.get("created_at") or now_iso(),
                        }
                        replay_move = {
                            "parent_move_id": current_moves[-1]["id"] if current_moves else None,
                            "number": move["number"],
                            "x": move["x"],
                            "y": move["y"],
                            "coord": move["coord"],
                            "color": move["color"],
                            "is_pass": False,
                            "is_resign": False,
                            "captured_stones": move.get("captured_stones", []),
                            "comment": move.get("comment"),
                            "time_spent_ms": move.get("time_spent_ms"),
                            "created_at": move.get("created_at") or now_iso(),
                            "ai_interaction": ai_interaction,
                        }
                        replay_move["board_snapshot"] = build_board_snapshot(
                            current_moves + [replay_move]
                        )
                        try:
                            self._insert_move(conn, game_id, replay_move)
                            current_moves.append(replay_move)
                        except sqlite3.IntegrityError:
                            continue

    def create_game(self, game_id, metadata=None):
        """功能：创建棋局并返回完整棋局响应。

        入参：
        - game_id：应用层生成的棋局 ID。
        - metadata：可选棋局元数据。
        出参：棋局响应字典。
        """
        created_at = now_iso()
        with self.db_cursor() as conn:
            with conn:
                self._insert_game(conn, game_id, created_at, created_at, metadata or {})
            return self._get_game_response(conn, game_id)

    def create_game_with_moves(self, game_id, metadata, moves, game_updates=None):
        """功能：创建棋局并一次性写入完整手顺。

        入参：
        - game_id：应用层生成的棋局 ID。
        - metadata：棋局元数据，包含棋手、贴目、初始摆子等。
        - moves：已按规则回放生成的手顺列表。
        - game_updates：写完手顺后需要同步更新的 games 字段，例如 SGF 结果。
        出参：棋局响应字典。

        主要流程：
        1. 插入 games 主记录。
        2. 顺序写入每一手，并用上一手数据库 ID 回填 parent_move_id。
        3. 按需更新 result、ended_at 等终局字段。
        4. 返回完整棋局响应。
        """
        created_at = now_iso()
        updated_at = moves[-1]["created_at"] if moves else created_at
        with self.db_cursor() as conn:
            with conn:
                self._insert_game(conn, game_id, created_at, updated_at, metadata or {})
                previous_move_id = None
                for move in moves:
                    move["parent_move_id"] = previous_move_id
                    self._insert_move(conn, game_id, move)
                    previous_move_id = move["id"]
                if previous_move_id is not None:
                    game_updates = {
                        "current_move_id": previous_move_id,
                        **(game_updates or {}),
                    }
                self._update_game_fields(
                    conn,
                    game_id,
                    {"updated_at": updated_at, **(game_updates or {})},
                )
            return self._get_game_response(conn, game_id)

    def get_game(self, game_id):
        """功能：查询指定棋局。

        入参：
        - game_id：棋局 ID。
        出参：棋局响应字典；不存在时返回 None。
        """
        with self.db_cursor() as conn:
            return self._get_game_response(conn, game_id)

    def get_sgf_collection(self, game_id):
        """功能：读取导入棋局保存的完整 SGF collection 语法树。

        入参：
        - game_id：棋局 ID。
        出参：SGF collection 字典；不存在或未从 SGF 导入时返回 None。
        """
        with self.db_cursor() as conn:
            row = conn.execute(
                "SELECT sgf_collection FROM games WHERE id = ?",
                (game_id,),
            ).fetchone()
        if not row:
            return None
        return safe_json_loads(value_from_row(row, "sgf_collection"), None)

    def get_all_moves(self, game_id):
        """功能：读取一盘棋的全部落子节点，包括主线和所有变化分支。

        入参：
        - game_id：棋局 ID。
        出参：按记录序号排序的 move 字典列表。
        """
        with self.db_cursor() as conn:
            return self._load_moves(conn, game_id)

    def next_move_number(self, game_id):
        """功能：计算下一条 moves 记录的全局序号。

        入参：
        - game_id：棋局 ID。
        出参：整数，等于当前最大 number + 1；无手顺时返回 1。
        """
        with self.db_cursor() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(number), 0) + 1 AS next_number FROM moves WHERE game_id = ?",
                (game_id,),
            ).fetchone()
        return int(row["next_number"]) if row else 1

    def schema_comments(self):
        """功能：查询 SQLite 表和字段注释。

        入参：无。
        出参：注释列表，每项包含 table_name、column_name、comment。
        """
        with self.db_cursor() as conn:
            rows = conn.execute(
                """
                SELECT table_name, column_name, comment
                FROM schema_comments
                ORDER BY table_name, column_name
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def add_move(self, game_id, move, game_updates):
        """功能：写入一手棋并同步更新 games 字段。

        入参：
        - game_id：棋局 ID。
        - move：待写入的手顺字典。
        - game_updates：需要写回 games 的字段和值。
        出参：更新后的棋局响应字典。
        """
        with self.db_cursor() as conn:
            with conn:
                self._insert_move(conn, game_id, move)
                game_updates = {
                    **(game_updates or {}),
                    "current_move_id": move["id"],
                }
                self._update_game_fields(conn, game_id, game_updates)
            return self._get_game_response(conn, game_id)

    def update_move_comment(self, game_id, move_id, comment):
        """功能：更新某一手棋的人工讲解。

        入参：
        - game_id：棋局 ID。
        - move_id：moves.id，定位要编辑的落子节点。
        - comment：新的讲解文本；空字符串会清空讲解。
        出参：更新后的棋局响应字典；如果落子不存在则返回 None。

        主要流程：
        1. 按 game_id 和 move_id 更新 moves.comment。
        2. 同步更新 games.updated_at，表示棋谱内容已变更。
        3. 返回当前棋局响应，供前端刷新右侧讲解和 SGF 复盘树。
        """
        timestamp = now_iso()
        with self.db_cursor() as conn:
            with conn:
                cursor = conn.execute(
                    """
                    UPDATE moves
                    SET comment = ?
                    WHERE game_id = ? AND id = ?
                    """,
                    (comment, game_id, move_id),
                )
                if cursor.rowcount == 0:
                    return None
                self._update_game_fields(conn, game_id, {"updated_at": timestamp})
            return self._get_game_response(conn, game_id)

    def update_game(self, game_id, game_updates):
        """功能：只更新 games 主记录并返回最新棋局。

        入参：
        - game_id：棋局 ID。
        - game_updates：需要写回 games 的字段和值。
        出参：更新后的棋局响应字典。
        """
        with self.db_cursor() as conn:
            with conn:
                self._update_game_fields(conn, game_id, game_updates)
            return self._get_game_response(conn, game_id)

    def undo_move(self, game_id, removed, clear_end):
        """功能：删除最后一手并按需清除终局信息。

        入参：
        - game_id：棋局 ID。
        - removed：应用层已判定要删除的最后一手。
        - clear_end：是否同时清空 result、ended_at 和计分字段。
        出参：更新后的棋局响应字典。
        """
        return self.undo_moves(game_id, [removed], clear_end)

    def undo_moves(self, game_id, removed_moves, clear_end):
        """功能：删除指定棋局尾部的一组手顺并按需清除终局信息。

        入参：
        - game_id：棋局 ID。
        - removed_moves：应用层已判定要删除的尾部手顺列表。
        - clear_end：是否同时清空 result、ended_at 和计分字段。
        出参：更新后的棋局响应字典。
        """
        removed_by_number = sorted(removed_moves, key=lambda move: move["number"])
        removed_ids = [move["id"] for move in removed_by_number if move.get("id") is not None]
        current_move_id = removed_by_number[0].get("parent_move_id") if removed_by_number else None
        with self.db_cursor() as conn:
            with conn:
                for move_id in reversed(removed_ids):
                    conn.execute(
                        "DELETE FROM moves WHERE game_id = ? AND id = ?",
                        (game_id, move_id),
                    )
                updates = {"updated_at": now_iso(), "current_move_id": current_move_id}
                if clear_end:
                    updates.update(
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
                            "scoring_started_at": None,
                        }
                    )
                self._update_game_fields(conn, game_id, updates)
            return self._get_game_response(conn, game_id)

    def clear_moves(self, game_id):
        """功能：清空指定棋局全部手顺、初始摆子并重置终局字段。

        入参：
        - game_id：棋局 ID。
        出参：清空后的棋局响应字典，棋盘上不再保留 SGF AB/AW 或让子初始摆子。
        """
        with self.db_cursor() as conn:
            with conn:
                conn.execute("DELETE FROM moves WHERE game_id = ?", (game_id,))
                self._update_game_fields(
                    conn,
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
                        "scoring_disputes": [],
                        "scoring_started_at": None,
                        "handicap_count": 0,
                        "setup_stones": [],
                        "sgf_collection": None,
                        "sgf_import_summary": None,
                        "current_move_id": None,
                        "updated_at": now_iso(),
                    },
                )
            return self._get_game_response(conn, game_id)

    def _table_exists(self, conn, table_name):
        """功能：判断数据库中是否存在指定表。

        入参：
        - conn：SQLite 连接。
        - table_name：表名。
        出参：布尔值，True 表示表存在。
        """
        row = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone()
        return row is not None

    def _table_columns(self, conn, table_name):
        """功能：查询指定表的字段元信息。

        入参：
        - conn：SQLite 连接。
        - table_name：表名。
        出参：字典，key 为字段名，value 为 PRAGMA table_info 行对象。
        """
        rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
        return {row["name"]: row for row in rows}

    def _ensure_column(self, conn, table_name, column_name, definition):
        """功能：确保某个字段存在，不存在时执行 ALTER TABLE。

        入参：
        - conn：SQLite 连接。
        - table_name：表名。
        - column_name：字段名。
        - definition：字段定义片段，例如 TEXT、REAL。
        出参：无。
        """
        if column_name not in self._table_columns(conn, table_name):
            conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {definition}")

    def _create_games_table(self, conn):
        """功能：创建 games 表。

        入参：
        - conn：SQLite 连接。
        出参：无。
        """
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS games (
                id TEXT PRIMARY KEY,
                board_size INTEGER NOT NULL,
                black_player TEXT,
                white_player TEXT,
                komi REAL,
                handicap_count INTEGER NOT NULL DEFAULT 0,
                setup_stones TEXT NOT NULL DEFAULT '[]',
                player_color TEXT NOT NULL DEFAULT 'black',
                game_mode TEXT NOT NULL DEFAULT 'classroom',
                rule_set TEXT,
                ko_rule TEXT NOT NULL DEFAULT 'positional_superko',
                time_control TEXT NOT NULL DEFAULT '{"system":"none","main_time_ms":0,"byoyomi_period_ms":0,"byoyomi_periods":0}',
                time_state TEXT NOT NULL DEFAULT '{}',
                sgf_collection TEXT,
                sgf_import_summary TEXT,
                current_move_id INTEGER,
                result TEXT,
                end_reason TEXT,
                black_score REAL,
                white_score REAL,
                scoring_details TEXT,
                scoring_status TEXT,
                dead_stones TEXT NOT NULL DEFAULT '[]',
                scoring_confirmations TEXT NOT NULL DEFAULT '[]',
                scoring_disputes TEXT NOT NULL DEFAULT '[]',
                scoring_started_at TEXT,
                started_at TEXT,
                ended_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )

    def _create_moves_table(self, conn):
        """功能：创建 moves 表。

        入参：
        - conn：SQLite 连接。
        出参：无。
        """
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS moves (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                game_id TEXT NOT NULL,
                parent_move_id INTEGER,
                number INTEGER NOT NULL,
                x INTEGER,
                y INTEGER,
                coord TEXT,
                color TEXT NOT NULL CHECK (color IN ('black', 'white')),
                is_pass INTEGER NOT NULL DEFAULT 0 CHECK (is_pass IN (0, 1)),
                is_resign INTEGER NOT NULL DEFAULT 0 CHECK (is_resign IN (0, 1)),
                captured_stones TEXT NOT NULL DEFAULT '[]',
                board_snapshot TEXT NOT NULL DEFAULT '[]',
                comment TEXT,
                time_spent_ms INTEGER,
                created_at TEXT NOT NULL,
                ai_interaction TEXT NOT NULL,
                FOREIGN KEY (game_id) REFERENCES games(id) ON DELETE CASCADE,
                FOREIGN KEY (parent_move_id) REFERENCES moves(id),
                UNIQUE (game_id, number),
                CHECK (
                    is_pass = 1
                    OR is_resign = 1
                    OR (x IS NOT NULL AND y IS NOT NULL AND coord IS NOT NULL)
                )
            )
            """
        )

    def _create_schema_comments_table(self, conn):
        """功能：创建 schema_comments 字段注释表。

        入参：
        - conn：SQLite 连接。
        出参：无。
        """
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_comments (
                table_name TEXT NOT NULL,
                column_name TEXT NOT NULL DEFAULT '',
                comment TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (table_name, column_name)
            )
            """
        )

    def _ensure_games_schema(self, conn):
        """功能：确保 games 表满足当前版本字段要求。

        入参：
        - conn：SQLite 连接。
        出参：无。

        主要流程：
        1. 创建 games 表。
        2. 对历史数据库逐个补齐新增字段。
        3. 为旧数据补默认贴目、规则集和开始时间。
        """
        self._create_games_table(conn)
        self._ensure_column(conn, "games", "black_player", "TEXT")
        self._ensure_column(conn, "games", "white_player", "TEXT")
        self._ensure_column(conn, "games", "komi", "REAL")
        self._ensure_column(conn, "games", "handicap_count", "INTEGER NOT NULL DEFAULT 0")
        self._ensure_column(conn, "games", "setup_stones", "TEXT NOT NULL DEFAULT '[]'")
        self._ensure_column(conn, "games", "player_color", "TEXT NOT NULL DEFAULT 'black'")
        self._ensure_column(conn, "games", "game_mode", "TEXT NOT NULL DEFAULT 'classroom'")
        self._ensure_column(conn, "games", "rule_set", "TEXT")
        self._ensure_column(conn, "games", "ko_rule", f"TEXT NOT NULL DEFAULT '{DEFAULT_KO_RULE}'")
        self._ensure_column(
            conn,
            "games",
            "time_control",
            "TEXT NOT NULL DEFAULT '{\"system\":\"none\",\"main_time_ms\":0,\"byoyomi_period_ms\":0,\"byoyomi_periods\":0}'",
        )
        self._ensure_column(conn, "games", "time_state", "TEXT NOT NULL DEFAULT '{}'")
        self._ensure_column(conn, "games", "sgf_collection", "TEXT")
        self._ensure_column(conn, "games", "sgf_import_summary", "TEXT")
        self._ensure_column(conn, "games", "current_move_id", "INTEGER")
        self._ensure_column(conn, "games", "result", "TEXT")
        self._ensure_column(conn, "games", "end_reason", "TEXT")
        self._ensure_column(conn, "games", "black_score", "REAL")
        self._ensure_column(conn, "games", "white_score", "REAL")
        self._ensure_column(conn, "games", "scoring_details", "TEXT")
        self._ensure_column(conn, "games", "scoring_status", "TEXT")
        self._ensure_column(conn, "games", "dead_stones", "TEXT NOT NULL DEFAULT '[]'")
        self._ensure_column(conn, "games", "scoring_confirmations", "TEXT NOT NULL DEFAULT '[]'")
        self._ensure_column(conn, "games", "scoring_disputes", "TEXT NOT NULL DEFAULT '[]'")
        self._ensure_column(conn, "games", "scoring_started_at", "TEXT")
        self._ensure_column(conn, "games", "started_at", "TEXT")
        self._ensure_column(conn, "games", "ended_at", "TEXT")
        conn.execute("UPDATE games SET komi = ? WHERE komi IS NULL", (DEFAULT_KOMI,))
        conn.execute("UPDATE games SET handicap_count = 0 WHERE handicap_count IS NULL")
        conn.execute("UPDATE games SET setup_stones = '[]' WHERE setup_stones IS NULL")
        conn.execute("UPDATE games SET player_color = 'black' WHERE player_color IS NULL")
        conn.execute("UPDATE games SET game_mode = 'classroom' WHERE game_mode IS NULL")
        conn.execute("UPDATE games SET rule_set = ? WHERE rule_set IS NULL", (DEFAULT_RULE_SET,))
        conn.execute("UPDATE games SET ko_rule = ? WHERE ko_rule IS NULL", (DEFAULT_KO_RULE,))
        conn.execute(
            "UPDATE games SET time_control = ? WHERE time_control IS NULL",
            (json.dumps(DEFAULT_TIME_CONTROL, ensure_ascii=False),),
        )
        conn.execute("UPDATE games SET time_state = '{}' WHERE time_state IS NULL")
        conn.execute("UPDATE games SET dead_stones = '[]' WHERE dead_stones IS NULL")
        conn.execute("UPDATE games SET scoring_confirmations = '[]' WHERE scoring_confirmations IS NULL")
        conn.execute("UPDATE games SET scoring_disputes = '[]' WHERE scoring_disputes IS NULL")
        conn.execute("UPDATE games SET started_at = created_at WHERE started_at IS NULL")

    def _moves_schema_needs_rebuild(self, conn):
        """功能：判断 moves 表是否需要重建。

        入参：
        - conn：SQLite 连接。
        出参：布尔值，True 表示需要重建 moves 表。

        主要流程：
        1. 检查 moves 表是否存在。
        2. 检查当前代码需要的字段是否齐全。
        3. 检查旧 schema 中 x/y/coord 是否被错误设置为 NOT NULL。
        """
        if not self._table_exists(conn, "moves"):
            return False

        columns = self._table_columns(conn, "moves")
        required_columns = {
            "id",
            "game_id",
            "parent_move_id",
            "number",
            "x",
            "y",
            "coord",
            "color",
            "is_pass",
            "is_resign",
            "captured_stones",
            "board_snapshot",
            "comment",
            "time_spent_ms",
            "created_at",
            "ai_interaction",
        }
        if not required_columns.issubset(columns):
            return True

        return bool(columns["x"]["notnull"] or columns["y"]["notnull"] or columns["coord"]["notnull"])

    def _rebuild_moves_schema(self, conn):
        """功能：在保留数据的前提下重建 moves 表。

        入参：
        - conn：SQLite 连接。
        出参：无。

        主要流程：
        1. 如果 moves 表不存在，直接创建新表。
        2. 如果 schema 已满足要求，直接返回。
        3. 把旧表重命名为备份表。
        4. 创建新 moves 表。
        5. 将旧数据逐行迁移并补齐 pass/resign 兼容字段。
        6. 删除备份表。
        """
        if not self._table_exists(conn, "moves"):
            self._create_moves_table(conn)
            return

        if not self._moves_schema_needs_rebuild(conn):
            return

        backup_table = "moves_before_replay_schema"
        conn.execute(f"DROP TABLE IF EXISTS {backup_table}")
        conn.execute(f"ALTER TABLE moves RENAME TO {backup_table}")
        self._create_moves_table(conn)

        rows = conn.execute(
            f"""
            SELECT *
            FROM {backup_table}
            ORDER BY game_id ASC, number ASC
            """
        ).fetchall()
        for row in rows:
            is_pass = int(value_from_row(row, "is_pass", 0))
            is_resign = int(value_from_row(row, "is_resign", 0))
            x = value_from_row(row, "x")
            y = value_from_row(row, "y")
            coord = value_from_row(row, "coord")
            if not is_pass and not is_resign and coord is None and x is not None and y is not None:
                coord = coordinate(x, y)

            conn.execute(
                """
                INSERT INTO moves (
                    id, game_id, parent_move_id, number, x, y, coord, color,
                    is_pass, is_resign, captured_stones, board_snapshot, comment,
                    time_spent_ms, created_at, ai_interaction
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    value_from_row(row, "id"),
                    row["game_id"],
                    value_from_row(row, "parent_move_id"),
                    row["number"],
                    x,
                    y,
                    coord,
                    row["color"],
                    is_pass,
                    is_resign,
                    value_from_row(row, "captured_stones", "[]"),
                    value_from_row(row, "board_snapshot", "[]"),
                    value_from_row(row, "comment"),
                    value_from_row(row, "time_spent_ms"),
                    row["created_at"],
                    value_from_row(row, "ai_interaction", "{}"),
                ),
            )

        conn.execute(f"DROP TABLE {backup_table}")

    def _upsert_schema_comments(self, conn):
        """功能：写入或更新表和字段中文注释。

        入参：
        - conn：SQLite 连接。
        出参：无。
        """
        self._create_schema_comments_table(conn)
        timestamp = now_iso()
        for table_name, column_name, comment in SCHEMA_COMMENTS:
            conn.execute(
                """
                INSERT INTO schema_comments (
                    table_name, column_name, comment, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(table_name, column_name)
                DO UPDATE SET
                    comment = excluded.comment,
                    updated_at = excluded.updated_at
                """,
                (table_name, column_name, comment, timestamp, timestamp),
            )

    def _row_to_move(self, row):
        """功能：把 moves 表的一行转换为前端使用的 move 字典。

        入参：
        - row：SQLite 查询返回的 moves 行对象。
        出参：move 字典，JSON 字段已解析，布尔字段已转换。
        """
        return {
            "id": row["id"],
            "game_id": row["game_id"],
            "parent_move_id": row["parent_move_id"],
            "number": row["number"],
            "x": row["x"],
            "y": row["y"],
            "coord": row["coord"],
            "color": row["color"],
            "is_pass": bool(row["is_pass"]),
            "is_resign": bool(row["is_resign"]),
            "captured_stones": safe_json_loads(row["captured_stones"], []),
            "board_snapshot": safe_json_loads(row["board_snapshot"], []),
            "comment": row["comment"],
            "time_spent_ms": row["time_spent_ms"],
            "created_at": row["created_at"],
            "ai_interaction": safe_json_loads(row["ai_interaction"], {}),
        }

    def _load_moves(self, conn, game_id):
        """功能：加载某盘棋的全部手顺。

        入参：
        - conn：SQLite 连接。
        - game_id：棋局 ID。
        出参：按 number 升序排列的 move 字典列表。
        """
        rows = conn.execute(
            """
            SELECT
                id, game_id, parent_move_id, number, x, y, coord, color,
                is_pass, is_resign, captured_stones, board_snapshot, comment,
                time_spent_ms, created_at, ai_interaction
            FROM moves
            WHERE game_id = ?
            ORDER BY number ASC
            """,
            (game_id,),
        ).fetchall()
        return [self._row_to_move(row) for row in rows]

    def _path_moves_from_all(self, all_moves, current_move_id):
        """功能：根据当前分支末端 ID 从全部节点中还原当前分支手顺。

        入参：
        - all_moves：某棋局全部 moves 节点。
        - current_move_id：当前分支末端 moves.id。
        出参：从根到 current_move_id 的路径手顺；无当前节点时回退到全局最后一手。
        """
        if not all_moves:
            return []

        move_by_id = {move["id"]: move for move in all_moves if move.get("id") is not None}
        cursor_id = current_move_id if current_move_id in move_by_id else all_moves[-1]["id"]
        path = []
        seen = set()
        while cursor_id is not None and cursor_id in move_by_id and cursor_id not in seen:
            seen.add(cursor_id)
            move = move_by_id[cursor_id]
            path.append(move)
            cursor_id = move.get("parent_move_id")
        return list(reversed(path))

    def _move_tree_stats(self, all_moves):
        """功能：统计当前 moves 树的变化分支数量。

        入参：
        - all_moves：某棋局全部 moves 节点。
        出参：字典，包含 branch_node_count、variation_count 和 has_variations。
        """
        children_by_parent = {}
        for move in all_moves:
            children_by_parent.setdefault(move.get("parent_move_id"), []).append(move)

        variation_count = sum(
            max(0, len(children) - 1)
            for children in children_by_parent.values()
        )
        return {
            "branch_node_count": len(all_moves),
            "variation_count": variation_count,
            "has_variations": variation_count > 0,
        }

    def _build_game_response(self, conn, game_row):
        """功能：组装完整棋局响应。

        入参：
        - conn：SQLite 连接。
        - game_row：games 表行对象。
        出参：game 字典，包含元信息、手顺、最新 AI 点评和下一手颜色。
        """
        all_moves = self._load_moves(conn, game_row["id"])
        current_move_id = value_from_row(game_row, "current_move_id")
        moves = self._path_moves_from_all(all_moves, current_move_id)
        move_tree_stats = self._move_tree_stats(all_moves)
        handicap_count = value_from_row(game_row, "handicap_count", 0)
        setup_stones = safe_json_loads(value_from_row(game_row, "setup_stones", "[]"), [])
        time_control = self._time_control_from_row(game_row)
        time_state = safe_json_loads(
            value_from_row(game_row, "time_state", "{}"),
            initial_time_state(time_control),
        )
        if not isinstance(time_state, dict) or "black" not in time_state or "white" not in time_state:
            time_state = initial_time_state(time_control)
        return {
            "id": game_row["id"],
            "board_size": game_row["board_size"],
            "black_player": game_row["black_player"],
            "white_player": game_row["white_player"],
            "komi": game_row["komi"],
            "handicap_count": handicap_count,
            "setup_stones": setup_stones,
            "player_color": value_from_row(game_row, "player_color", "black"),
            "game_mode": value_from_row(game_row, "game_mode", "classroom"),
            "rule_set": value_from_row(game_row, "rule_set", DEFAULT_RULE_SET),
            "ko_rule": value_from_row(game_row, "ko_rule", DEFAULT_KO_RULE),
            "time_control": time_control,
            "time_state": time_state,
            "result": game_row["result"],
            "end_reason": game_row["end_reason"],
            "black_score": game_row["black_score"],
            "white_score": game_row["white_score"],
            "scoring_details": safe_json_loads(game_row["scoring_details"], None),
            "scoring_status": game_row["scoring_status"],
            "dead_stones": safe_json_loads(game_row["dead_stones"], []),
            "scoring_confirmations": safe_json_loads(
                value_from_row(game_row, "scoring_confirmations", "[]"),
                [],
            ),
            "scoring_confirmation_next": self._next_scoring_confirmation_color(
                game_row["scoring_status"],
                safe_json_loads(value_from_row(game_row, "scoring_confirmations", "[]"), []),
            ),
            "scoring_disputes": safe_json_loads(game_row["scoring_disputes"], []),
            "scoring_started_at": game_row["scoring_started_at"],
            "sgf_import_summary": safe_json_loads(
                value_from_row(game_row, "sgf_import_summary"),
                None,
            ),
            "current_move_id": moves[-1]["id"] if moves else None,
            "move_tree": move_tree_stats,
            "started_at": game_row["started_at"],
            "ended_at": game_row["ended_at"],
            "created_at": game_row["created_at"],
            "updated_at": game_row["updated_at"],
            "moves": moves,
            "latest_ai_review": moves[-1]["ai_interaction"] if moves else None,
            "next_color": next_color_for_game(moves, handicap_count),
        }

    def _next_scoring_confirmation_color(self, scoring_status, scoring_confirmations):
        """功能：根据已有确认记录推导下一位需要确认死子的颜色。

        入参：
        - scoring_status：当前终局计分状态。
        - scoring_confirmations：已保存的确认记录列表。
        出参：black、white 或 None；只有 confirming 状态下才会返回待确认方。

        主要流程：
        1. 非 confirming 状态不需要继续确认。
        2. 黑棋先确认，若黑棋已确认则轮到白棋。
        3. 黑白都确认后返回 None，由应用层正式计分。
        """
        if scoring_status != "confirming":
            return None

        confirmed_colors = {
            confirmation.get("color")
            for confirmation in scoring_confirmations or []
            if isinstance(confirmation, dict)
        }
        if "black" not in confirmed_colors:
            return "black"
        if "white" not in confirmed_colors:
            return "white"
        return None

    def _get_game_response(self, conn, game_id):
        """功能：从数据库读取并组装指定棋局。

        入参：
        - conn：SQLite 连接。
        - game_id：棋局 ID。
        出参：game 字典；不存在时返回 None。
        """
        game_row = conn.execute(
            """
            SELECT
                id, board_size, black_player, white_player, komi,
                handicap_count, setup_stones, player_color, game_mode, rule_set, ko_rule, time_control,
                time_state, sgf_import_summary, current_move_id, result, end_reason,
                black_score, white_score, scoring_details, scoring_status,
                dead_stones, scoring_confirmations, scoring_disputes,
                scoring_started_at, started_at, ended_at, created_at, updated_at
            FROM games
            WHERE id = ?
            """,
            (game_id,),
        ).fetchone()
        if not game_row:
            return None
        return self._build_game_response(conn, game_row)

    def _insert_game(self, conn, game_id, created_at, updated_at, metadata=None):
        """功能：插入 games 记录。

        入参：
        - conn：SQLite 连接。
        - game_id：棋局 ID。
        - created_at：创建时间。
        - updated_at：更新时间。
        - metadata：可选棋局元数据。
        出参：无。
        """
        metadata = metadata or {}
        scoring_details = metadata.get("scoring_details")
        dead_stones = metadata.get("dead_stones", [])
        scoring_confirmations = metadata.get("scoring_confirmations", [])
        scoring_disputes = metadata.get("scoring_disputes", [])
        setup_stones = metadata.get("setup_stones", [])
        time_control = metadata.get("time_control") or DEFAULT_TIME_CONTROL
        time_state = metadata.get("time_state") or initial_time_state(time_control)
        sgf_collection = metadata.get("sgf_collection")
        sgf_import_summary = metadata.get("sgf_import_summary")
        current_move_id = metadata.get("current_move_id")
        conn.execute(
            """
            INSERT OR IGNORE INTO games (
                id, board_size, black_player, white_player, komi, handicap_count,
                setup_stones, player_color, game_mode, rule_set, ko_rule, time_control, time_state,
                sgf_collection, sgf_import_summary, current_move_id,
                result, end_reason, black_score, white_score, scoring_details,
                scoring_status, dead_stones,
                scoring_confirmations, scoring_disputes, scoring_started_at,
                started_at, ended_at, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                game_id,
                BOARD_SIZE,
                metadata.get("black_player"),
                metadata.get("white_player"),
                metadata.get("komi", DEFAULT_KOMI),
                metadata.get("handicap_count", 0),
                json.dumps(setup_stones, ensure_ascii=False),
                metadata.get("player_color", "black"),
                metadata.get("game_mode", "classroom"),
                metadata.get("rule_set", DEFAULT_RULE_SET),
                metadata.get("ko_rule", DEFAULT_KO_RULE),
                json.dumps(time_control, ensure_ascii=False),
                json.dumps(time_state, ensure_ascii=False),
                json.dumps(sgf_collection, ensure_ascii=False) if sgf_collection is not None else None,
                json.dumps(sgf_import_summary, ensure_ascii=False) if sgf_import_summary is not None else None,
                current_move_id,
                metadata.get("result"),
                metadata.get("end_reason"),
                metadata.get("black_score"),
                metadata.get("white_score"),
                json.dumps(scoring_details, ensure_ascii=False) if scoring_details is not None else None,
                metadata.get("scoring_status"),
                json.dumps(dead_stones, ensure_ascii=False),
                json.dumps(scoring_confirmations, ensure_ascii=False),
                json.dumps(scoring_disputes, ensure_ascii=False),
                metadata.get("scoring_started_at"),
                metadata.get("started_at") or created_at,
                metadata.get("ended_at"),
                created_at,
                updated_at,
            ),
        )

    def _insert_move(self, conn, game_id, move):
        """功能：插入 moves 记录并回填自增 ID。

        入参：
        - conn：SQLite 连接。
        - game_id：棋局 ID。
        - move：手顺字典。
        出参：无；会把数据库生成的 id 写回 move。
        """
        cursor = conn.execute(
            """
            INSERT INTO moves (
                game_id, parent_move_id, number, x, y, coord, color,
                is_pass, is_resign, captured_stones, board_snapshot, comment,
                time_spent_ms, created_at, ai_interaction
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                game_id,
                move.get("parent_move_id"),
                move["number"],
                move.get("x"),
                move.get("y"),
                move.get("coord"),
                move["color"],
                int(bool(move.get("is_pass", False))),
                int(bool(move.get("is_resign", False))),
                json.dumps(move.get("captured_stones", []), ensure_ascii=False),
                json.dumps(move.get("board_snapshot", []), ensure_ascii=False),
                move.get("comment"),
                move.get("time_spent_ms"),
                move["created_at"],
                json.dumps(move["ai_interaction"], ensure_ascii=False),
            ),
        )
        move["id"] = cursor.lastrowid

    def _update_game_fields(self, conn, game_id, updates):
        """功能：按白名单动态更新 games 字段。

        入参：
        - conn：SQLite 连接。
        - game_id：棋局 ID。
        - updates：待更新字段和值的字典。
        出参：无。

        主要流程：
        1. 空更新直接返回。
        2. 校验每个字段是否在允许更新白名单中。
        3. JSON 类型字段若为对象则序列化为 JSON 文本。
        4. 拼接参数化 SQL 并执行更新。
        """
        if not updates:
            return

        assignments = []
        values = []
        for key, value in updates.items():
            if key not in GAME_UPDATE_FIELDS:
                raise ValueError(f"Unsupported game update field: {key}")
            if key in {
                "scoring_details",
                "dead_stones",
                "scoring_confirmations",
                "scoring_disputes",
                "setup_stones",
                "time_control",
                "time_state",
                "sgf_collection",
                "sgf_import_summary",
            } and value is not None and not isinstance(value, str):
                value = json.dumps(value, ensure_ascii=False)
            assignments.append(f"{key} = ?")
            values.append(value)

        values.append(game_id)
        conn.execute(
            f"""
            UPDATE games
            SET {", ".join(assignments)}
            WHERE id = ?
            """,
            values,
        )

    def _time_control_from_row(self, game_row):
        """功能：从 games 行中读取并规范化时间规则。

        入参：
        - game_row：games 表行对象。
        出参：标准 time_control 字典；历史脏数据无法解析时返回不计时。
        """
        raw_value = value_from_row(
            game_row,
            "time_control",
            json.dumps(DEFAULT_TIME_CONTROL, ensure_ascii=False),
        )
        try:
            return normalize_time_control(safe_json_loads(raw_value, DEFAULT_TIME_CONTROL))
        except TimeControlError:
            return dict(DEFAULT_TIME_CONTROL)
