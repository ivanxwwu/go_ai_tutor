# coding: utf-8
import copy

from go_tutor.config import (
    BOARD_SIZE,
    DEFAULT_KOMI,
    DEFAULT_KO_RULE,
    DEFAULT_RULE_SET,
    SUPPORTED_KO_RULES,
)
from go_tutor.domain.rules import coordinate, empty_board, handicap_setup_stones, is_on_board


SGF_COORD_BASE = ord("a")
RULE_SET_TO_SGF = {
    "chinese": "Chinese",
    "japanese": "Japanese",
    "korean": "Korean",
    "aga": "AGA",
    "ing": "Ing",
}


class SgfError(ValueError):
    """功能：表示 SGF 解析或生成过程中的可预期错误。"""

    def __init__(self, error, message):
        """功能：创建 SGF 错误。

        入参：
        - error：机器可读错误码。
        - message：用户可读中文提示。
        出参：无；初始化异常实例。
        """
        super().__init__(error)
        self.error = error
        self.message = message


def escape_sgf_value(value):
    """功能：转义 SGF 属性值中的特殊字符。

    入参：
    - value：待写入 SGF 的原始值。
    出参：转义后的字符串，可安全放入方括号属性值。
    """
    text = "" if value is None else str(value)
    return text.replace("\\", "\\\\").replace("]", "\\]")


def sgf_prop(name, value):
    """功能：生成单值 SGF 属性文本。

    入参：
    - name：SGF 属性名，例如 KM。
    - value：属性值。
    出参：属性文本，例如 KM[7.5]；值为空时返回空字符串。
    """
    if value is None or value == "":
        return ""
    return f"{name}[{escape_sgf_value(value)}]"


def sgf_prop_values(name, values):
    """功能：生成多值 SGF 属性文本。

    入参：
    - name：SGF 属性名，例如 AB。
    - values：属性值列表。
    出参：属性文本，例如 AB[dd][pp]；列表为空时返回空字符串。
    """
    cleaned_values = [value for value in values if value is not None]
    if not cleaned_values:
        return ""
    return f"{name}{''.join(f'[{escape_sgf_value(value)}]' for value in cleaned_values)}"


def point_to_sgf_coord(x, y):
    """功能：把内部棋盘坐标转换为 SGF 坐标。

    入参：
    - x：内部横坐标，0-18。
    - y：内部纵坐标，0-18。
    出参：SGF 坐标，例如 dd。
    """
    return f"{chr(SGF_COORD_BASE + x)}{chr(SGF_COORD_BASE + y)}"


def sgf_coord_to_point(value, allow_pass=False, board_size=BOARD_SIZE):
    """功能：把 SGF 坐标转换为内部棋盘坐标。

    入参：
    - value：SGF 坐标值，例如 dd；空值或棋盘外坐标可表示 pass。
    - allow_pass：是否允许空值或棋盘外坐标返回 None。
    - board_size：棋盘路数；当前应用层只允许 19，但解析函数保留参数。
    出参：二元组 (x, y)，如果是 pass 则返回 None。

    主要流程：
    1. 空坐标在 allow_pass=True 时表示停一手。
    2. 读取前两个小写字母并换算为 0 基坐标。
    3. 坐标超出棋盘时，pass 场景返回 None，摆子场景抛错。
    """
    text = "" if value is None else str(value).strip().lower()
    if text == "":
        if allow_pass:
            return None
        raise SgfError("invalid_sgf_coordinate", "SGF 初始摆子坐标不能为空。")

    if len(text) < 2 or not text[0].isalpha() or not text[1].isalpha():
        raise SgfError("invalid_sgf_coordinate", f"SGF 坐标 {value} 格式不正确。")

    x = ord(text[0]) - SGF_COORD_BASE
    y = ord(text[1]) - SGF_COORD_BASE
    if 0 <= x < board_size and 0 <= y < board_size:
        return x, y

    if allow_pass:
        return None
    raise SgfError("invalid_sgf_coordinate", f"SGF 坐标 {value} 超出 {board_size} 路棋盘。")


def parse_sgf(text):
    """功能：解析 SGF 文本为完整语法树、棋局元数据和第一变化主线手顺。

    入参：
    - text：SGF 原始文本。
    出参：字典，包含 metadata、moves、result、collection、mainline_nodes、node_count。

    主要流程：
    1. 按 FF[4] collection / game tree / node 结构解析完整语法树。
    2. 保留所有已知和未知属性、全部分支变化图、属性值列表和原始属性顺序。
    3. 当前 demo 只把第一棵棋谱的第一变化主线回放成线性棋局。
    4. 支持 AB/AW/AE 压缩点列表和主线中的 setup 节点；导出时仍能保留完整语法树。
    """
    if not isinstance(text, str) or not text.strip():
        raise SgfError("empty_sgf", "SGF 内容不能为空。")

    collection, position = _parse_collection(text, _skip_whitespace(text, 0))
    position = _skip_whitespace(text, position)
    if position < len(text):
        remaining = text[position:].strip()
        if remaining:
            raise SgfError("invalid_sgf", "SGF 主棋谱后存在无法识别的内容。")

    game_trees = collection["game_trees"]
    if not game_trees:
        raise SgfError("invalid_sgf", "SGF 未包含有效 game tree。")

    root = game_trees[0]["nodes"][0]
    board_size = _parse_board_size(_first_value(root, "SZ", str(BOARD_SIZE)))
    if board_size != (BOARD_SIZE, BOARD_SIZE):
        raise SgfError("unsupported_board_size", "当前 demo 只支持导入 19 路 SGF。")

    game_id = _int_value(root, "GM", 1)
    if game_id != 1:
        raise SgfError("unsupported_sgf_game", "当前 demo 只支持导入围棋 SGF：GM[1]。")

    setup_stones = _setup_stones_from_root(root)
    handicap_count = _handicap_count_from_root(root, setup_stones)
    if handicap_count >= 2 and not setup_stones:
        setup_stones = handicap_setup_stones(handicap_count)

    metadata = {
        "black_player": _first_value(root, "PB"),
        "white_player": _first_value(root, "PW"),
        "komi": _float_value(root, "KM", None),
        "rule_set": _rule_set_from_root(root),
        "ko_rule": _ko_rule_from_root(root),
        "handicap_count": handicap_count,
        "setup_stones": setup_stones,
        "sgf_collection": collection,
        "sgf_import_summary": {
            "format": "FF[4]",
            "game_tree_count": len(game_trees),
            "node_count": count_sgf_nodes(collection),
            "variation_count": count_sgf_variations(collection),
            "mainline_move_count": 0,
        },
    }
    result = _first_value(root, "RE")
    mainline_nodes = mainline_nodes_for_tree(game_trees[0])
    moves = []
    for node in mainline_nodes[1:]:
        move = _move_from_node(node)
        if move:
            moves.append(move)
    metadata["sgf_import_summary"]["mainline_move_count"] = len(moves)

    return {
        "metadata": metadata,
        "moves": moves,
        "result": result,
        "collection": collection,
        "mainline_nodes": mainline_nodes,
        "node_count": count_sgf_nodes(collection),
    }


def game_to_sgf(game):
    """功能：把当前棋局响应转换为 SGF 文本。

    入参：
    - game：后端棋局响应字典，包含元信息、setup_stones 和 moves。
    出参：SGF 字符串。

    主要流程：
    1. 写入标准根属性 GM、FF、CA、AP、SZ、RU、KM、PB、PW、RE。
    2. 将让子/初始摆子写为 AB/AW。
    3. 将每手落子写成 B/W 节点，pass 或认输节点写成空坐标并用注释保留语义。
    """
    root_parts = [
        "GM[1]",
        "FF[4]",
        "CA[UTF-8]",
        "AP[GoAITutorDemo:0.1]",
        f"SZ[{BOARD_SIZE}]",
        sgf_prop("RU", RULE_SET_TO_SGF.get(game.get("rule_set") or DEFAULT_RULE_SET, "Chinese")),
        sgf_prop("KO", game.get("ko_rule") or DEFAULT_KO_RULE),
        sgf_prop("KM", _format_number(game.get("komi", DEFAULT_KOMI))),
        sgf_prop("PB", game.get("black_player")),
        sgf_prop("PW", game.get("white_player")),
        sgf_prop("RE", game.get("result")),
    ]

    handicap_count = int(game.get("handicap_count") or 0)
    if handicap_count >= 2:
        root_parts.append(sgf_prop("HA", handicap_count))

    black_setup = []
    white_setup = []
    for stone in game.get("setup_stones") or []:
        if not isinstance(stone, dict):
            continue
        x = stone.get("x")
        y = stone.get("y")
        if not isinstance(x, int) or not isinstance(y, int):
            continue
        if stone.get("color") == "white":
            white_setup.append(point_to_sgf_coord(x, y))
        else:
            black_setup.append(point_to_sgf_coord(x, y))

    root_parts.append(sgf_prop_values("AB", black_setup))
    root_parts.append(sgf_prop_values("AW", white_setup))
    sgf_text = f"(;{''.join(part for part in root_parts if part)}"

    for move in game.get("moves") or []:
        color_prop = "B" if move.get("color") == "black" else "W"
        if move.get("is_pass") or move.get("is_resign"):
            sgf_text += f"\n;{color_prop}[]"
        else:
            sgf_text += f"\n;{color_prop}[{point_to_sgf_coord(move['x'], move['y'])}]"

        comments = []
        if move.get("is_resign"):
            comments.append("resign")
        if move.get("comment"):
            comments.append(move["comment"])
        if comments:
            sgf_text += sgf_prop("C", " / ".join(comments))

    return f"{sgf_text}\n)"


def game_to_sgf_tree(game):
    """功能：把包含 parent_move_id 的棋局树导出为多分支 SGF。

    入参：
    - game：后端棋局响应字典；moves 应包含同一棋局全部节点，而不是仅当前分支。
    出参：SGF 字符串，按 parent_move_id 递归生成 variation。

    主要流程：
    1. 写入根节点元信息和初始摆子。
    2. 按 parent_move_id 把全部 move 分组为树。
    3. 单子节点直接顺序写出；多个子节点写成多个 SGF variation。
    4. 每个节点保留 pass、resign 和 comment。
    """
    root_text = _game_root_sgf_text(game)
    moves = [move for move in game.get("moves") or [] if isinstance(move, dict)]
    children_by_parent = {}
    for move in sorted(moves, key=lambda item: item.get("number") or 0):
        children_by_parent.setdefault(move.get("parent_move_id"), []).append(move)

    def serialize_children(parent_id):
        children = children_by_parent.get(parent_id) or []
        if not children:
            return ""
        if len(children) == 1:
            child = children[0]
            return _move_to_sgf_node(child) + serialize_children(child.get("id"))
        return "".join(
            f"({_move_to_sgf_node(child)}{serialize_children(child.get('id'))})"
            for child in children
        )

    return f"(;{root_text}{serialize_children(None)}\n)"


def _game_root_sgf_text(game):
    """功能：生成 SGF 根节点属性文本。

    入参：
    - game：棋局响应字典。
    出参：不含开头分号的根节点属性文本。
    """
    root_parts = [
        "GM[1]",
        "FF[4]",
        "CA[UTF-8]",
        "AP[GoAITutorDemo:0.1]",
        f"SZ[{BOARD_SIZE}]",
        sgf_prop("RU", RULE_SET_TO_SGF.get(game.get("rule_set") or DEFAULT_RULE_SET, "Chinese")),
        sgf_prop("KO", game.get("ko_rule") or DEFAULT_KO_RULE),
        sgf_prop("KM", _format_number(game.get("komi", DEFAULT_KOMI))),
        sgf_prop("PB", game.get("black_player")),
        sgf_prop("PW", game.get("white_player")),
        sgf_prop("RE", game.get("result")),
    ]

    handicap_count = int(game.get("handicap_count") or 0)
    if handicap_count >= 2:
        root_parts.append(sgf_prop("HA", handicap_count))

    black_setup = []
    white_setup = []
    for stone in game.get("setup_stones") or []:
        if not isinstance(stone, dict):
            continue
        x = stone.get("x")
        y = stone.get("y")
        if not isinstance(x, int) or not isinstance(y, int):
            continue
        if stone.get("color") == "white":
            white_setup.append(point_to_sgf_coord(x, y))
        else:
            black_setup.append(point_to_sgf_coord(x, y))

    root_parts.append(sgf_prop_values("AB", black_setup))
    root_parts.append(sgf_prop_values("AW", white_setup))
    return "".join(part for part in root_parts if part)


def _move_to_sgf_node(move):
    """功能：把单个 move 字典转换为 SGF 节点文本。

    入参：
    - move：落子字典。
    出参：以分号开头的 SGF 节点文本。
    """
    color_prop = "B" if move.get("color") == "black" else "W"
    if move.get("is_pass") or move.get("is_resign"):
        node_text = f";{color_prop}[]"
    else:
        node_text = f";{color_prop}[{point_to_sgf_coord(move['x'], move['y'])}]"

    comments = []
    if move.get("is_resign"):
        comments.append("resign")
    if move.get("comment"):
        comments.append(move["comment"])
    if comments:
        node_text += sgf_prop("C", " / ".join(comments))
    return node_text


def sgf_collection_to_text(collection):
    """功能：把解析后的完整 SGF collection 序列化回文本。

    入参：
    - collection：parse_sgf 返回的 collection 语法树。
    出参：SGF 文本，保留所有 game tree、变化图和未知属性。
    """
    return "\n".join(_game_tree_to_text(game_tree) for game_tree in collection.get("game_trees", []))


def sgf_collection_with_mainline_comments(collection, moves):
    """功能：把数据库主线落子讲解覆盖回导入 SGF 的主线 C 属性。

    入参：
    - collection：parse_sgf 返回的完整 SGF collection。
    - moves：数据库中的当前主线落子列表，每手可包含 comment。
    出参：新的 collection 副本；原 collection 不会被修改。

    主要流程：
    1. 深拷贝原始 collection，保留变化图、标记、未知属性和属性顺序。
    2. 沿第一棵棋谱的第一变化主线查找真正的落子节点，跳过根节点和 setup 节点。
    3. 将 moves.comment 写入对应节点 C[]；空讲解则移除 C 属性。
    """
    cloned = copy.deepcopy(collection)
    game_trees = cloned.get("game_trees") or []
    if not game_trees:
        return cloned

    move_index = 0
    move_list = moves or []
    for node in mainline_nodes_for_tree(game_trees[0]):
        if not _move_from_node(node):
            continue
        if move_index >= len(move_list):
            break
        _set_node_comment(node, move_list[move_index].get("comment"))
        move_index += 1
    return cloned


def sgf_collection_with_comment_at_path(collection, path, comment):
    """功能：按前端复盘 path 修改某个 SGF 落子节点的 C 注释。

    入参：
    - collection：parse_sgf 返回的完整 SGF collection。
    - path：前端复盘树节点路径，例如 [0, 1]。
    - comment：讲解文本；空值表示删除 C 属性。
    出参：新的 collection 副本；原 collection 不会被修改。

    主要流程：
    1. 深拷贝原始 collection，避免调用方的缓存被原地污染。
    2. 生成一个只包含落子节点引用的轻量树，结构与前端复盘树 path 对齐。
    3. 按 path 找到目标 SGF 原始节点，并写入或删除 C[]。
    """
    if not isinstance(path, list) or any(isinstance(item, bool) or not isinstance(item, int) or item < 0 for item in path):
        raise SgfError("invalid_sgf_path", "SGF 复盘节点路径不正确。")

    cloned = copy.deepcopy(collection)
    game_trees = cloned.get("game_trees") or []
    if not game_trees:
        raise SgfError("invalid_sgf", "SGF 未包含有效 game tree。")

    root_tree = game_trees[0]
    root_nodes = root_tree.get("nodes") or []
    root_ref = {
        "children": _sgf_reference_children(
            root_nodes[1:],
            root_tree.get("children") or [],
        )
    }
    target = _sgf_reference_node_at_path(root_ref, path)
    if not target or not target.get("node"):
        raise SgfError("sgf_replay_node_not_found", "未找到要编辑讲解的 SGF 复盘节点。")

    _set_node_comment(target["node"], comment)
    return cloned


def count_sgf_nodes(collection):
    """功能：统计完整 SGF collection 中的节点数。

    入参：
    - collection：SGF collection 语法树。
    出参：节点总数。
    """
    return sum(_count_tree_nodes(tree) for tree in collection.get("game_trees", []))


def count_sgf_variations(collection):
    """功能：统计完整 SGF collection 中的变化分支数量。

    入参：
    - collection：SGF collection 语法树。
    出参：变化分支数量；每个子 game tree 算一个变化。
    """
    return sum(_count_tree_variations(tree) for tree in collection.get("game_trees", []))


def mainline_nodes_for_tree(game_tree):
    """功能：取得一棵 SGF game tree 的第一变化主线节点。

    入参：
    - game_tree：完整 SGF game tree。
    出参：主线节点列表。
    """
    nodes = list(game_tree.get("nodes", []))
    children = game_tree.get("children", [])
    if children:
        nodes.extend(mainline_nodes_for_tree(children[0]))
    return nodes


def expand_point_values(values, board_size=BOARD_SIZE):
    """功能：展开 SGF 点列表，支持 FF[4] 压缩点列表 aa:cc。

    入参：
    - values：SGF 属性值列表。
    - board_size：棋盘路数。
    出参：点坐标列表，按输入顺序展开。
    """
    points = []
    for value in values or []:
        text = str(value)
        if ":" not in text:
            points.append(sgf_coord_to_point(text, board_size=board_size))
            continue

        raw_start, raw_end = text.split(":", 1)
        start = sgf_coord_to_point(raw_start, board_size=board_size)
        end = sgf_coord_to_point(raw_end, board_size=board_size)
        min_x, max_x = sorted((start[0], end[0]))
        min_y, max_y = sorted((start[1], end[1]))
        for y in range(min_y, max_y + 1):
            for x in range(min_x, max_x + 1):
                points.append((x, y))
    return points


def apply_setup_properties_to_board(board, node):
    """功能：把 SGF setup 节点的 AB/AW/AE 应用到棋盘。

    入参：
    - board：二维数组棋盘。
    - node：SGF 节点，可能包含 AB、AW、AE。
    出参：应用 setup 后的新棋盘。

    主要流程：
    1. AE 清空指定点。
    2. AB 放入黑子，AW 放入白子。
    3. 支持压缩点列表，例如 AB[aa:cc]。
    """
    props = node_properties(node)
    next_board = [row[:] for row in board]
    for x, y in expand_point_values(props.get("AE", [])):
        next_board[y][x] = None
    for prop_name, color in (("AB", "black"), ("AW", "white")):
        for x, y in expand_point_values(props.get(prop_name, [])):
            next_board[y][x] = color
    return next_board


def board_to_setup_stones(board):
    """功能：把当前棋盘转换为 setup_stones 列表。

    入参：
    - board：二维数组棋盘。
    出参：setup_stones 列表，每项包含 x、y、coord、color 和 source。
    """
    setup_stones = []
    for y in range(BOARD_SIZE):
        for x in range(BOARD_SIZE):
            color = board[y][x]
            if color in {"black", "white"}:
                setup_stones.append(
                    {
                        "x": x,
                        "y": y,
                        "coord": coordinate(x, y),
                        "color": color,
                        "source": "sgf_setup",
                    }
                )
    return setup_stones


def node_properties(node):
    """功能：兼容读取新旧格式 SGF 节点的属性字典。

    入参：
    - node：新格式节点或旧格式属性字典。
    出参：属性字典。
    """
    return node.get("properties", node) if isinstance(node, dict) else {}


def _set_node_comment(node, comment):
    """功能：设置或清除 SGF 节点的 C 注释属性。

    入参：
    - node：SGF 节点。
    - comment：讲解文本；空值表示删除 C 属性。
    出参：无；原地修改传入节点。
    """
    props = node_properties(node)
    order = list(node.get("property_order", []))
    normalized_comment = str(comment).strip() if comment is not None else ""
    if normalized_comment:
        props["C"] = [normalized_comment]
        if "C" not in order:
            order.append("C")
    else:
        props.pop("C", None)
        order = [prop_name for prop_name in order if prop_name != "C"]
    if isinstance(node, dict) and "property_order" in node:
        node["property_order"] = order


def _sgf_reference_children(nodes, child_trees):
    """功能：生成与前端复盘树 path 对齐的 SGF 落子节点引用树。

    入参：
    - nodes：当前 game tree 片段中的顺序节点。
    - child_trees：当前片段后的变化分支。
    出参：引用树子节点列表，每个节点包含 node 和 children。
    """
    children = []
    append_target = children

    for node in nodes or []:
        if not _move_from_node(node):
            continue
        replay_ref = {"node": node, "children": []}
        append_target.append(replay_ref)
        append_target = replay_ref["children"]

    for child_tree in child_trees or []:
        append_target.extend(
            _sgf_reference_children(
                child_tree.get("nodes") or [],
                child_tree.get("children") or [],
            )
        )
    return children


def _sgf_reference_node_at_path(root, path):
    """功能：从 SGF 引用树中按前端 path 查找目标节点。

    入参：
    - root：引用树根节点。
    - path：前端复盘节点路径。
    出参：目标引用节点；不存在时返回 None。
    """
    current = root
    for index in path or []:
        children = current.get("children") or []
        if index >= len(children):
            return None
        current = children[index]
    return current


def move_from_node(node):
    """功能：把 SGF 节点中的 B/W 属性转换为应用层可回放的手顺项。

    入参：
    - node：完整 SGF 节点，可能包含 B、W、C 等属性。
    出参：move 字典；如果节点不是落子节点则返回 None。
    """
    return _move_from_node(node)


def _parse_collection(text, position):
    """功能：解析完整 SGF collection。

    入参：
    - text：SGF 原文。
    - position：当前读取位置。
    出参：二元组，第一项为 collection 语法树，第二项为读取结束位置。
    """
    game_trees = []
    position = _skip_whitespace(text, position)
    while position < len(text) and text[position] == "(":
        game_tree, position = _parse_tree(text, position)
        game_trees.append(game_tree)
        position = _skip_whitespace(text, position)

    if not game_trees:
        raise SgfError("invalid_sgf", "SGF 必须至少包含一棵 game tree。")
    return {"game_trees": game_trees}, position


def _parse_tree(text, position):
    """功能：解析一棵 SGF game tree，保留完整子变化。

    入参：
    - text：SGF 原文。
    - position：当前读取位置，必须指向左括号。
    出参：二元组，第一项为 game tree，第二项为树结束后的读取位置。
    """
    if position >= len(text) or text[position] != "(":
        raise SgfError("invalid_sgf", "SGF game tree 必须以左括号开始。")

    position += 1
    nodes = []
    children = []

    position = _skip_whitespace(text, position)
    while position < len(text) and text[position] == ";":
        node, position = _parse_node(text, position)
        nodes.append(node)
        position = _skip_whitespace(text, position)

    if not nodes:
        raise SgfError("invalid_sgf", "SGF game tree 必须包含至少一个节点。")

    while position < len(text):
        position = _skip_whitespace(text, position)
        if position >= len(text):
            break

        char = text[position]
        if char == "(":
            child, position = _parse_tree(text, position)
            children.append(child)
            continue
        if char == ")":
            return {"nodes": nodes, "children": children}, position + 1
        raise SgfError("invalid_sgf", f"SGF 在位置 {position} 附近存在非法字符。")

    raise SgfError("invalid_sgf", "SGF game tree 缺少右括号。")


def _parse_node(text, position):
    """功能：解析一个 SGF 节点。

    入参：
    - text：SGF 原文。
    - position：当前读取位置，必须指向分号。
    出参：二元组，第一项为节点结构，第二项为节点结束后的读取位置。
    """
    position += 1
    properties = {}
    property_order = []
    while position < len(text):
        position = _skip_whitespace(text, position)
        if position >= len(text) or text[position] in ";()":
            break

        start = position
        while position < len(text) and text[position].isalpha():
            position += 1
        prop_name = text[start:position].upper()
        if not prop_name:
            raise SgfError("invalid_sgf_property", f"SGF 在位置 {position} 附近缺少属性名。")

        position = _skip_whitespace(text, position)
        values = []
        while position < len(text) and text[position] == "[":
            value, position = _parse_property_value(text, position)
            values.append(value)
            position = _skip_whitespace(text, position)

        if not values:
            raise SgfError("invalid_sgf_property", f"SGF 属性 {prop_name} 缺少属性值。")
        if prop_name not in properties:
            property_order.append(prop_name)
            properties[prop_name] = []
        properties[prop_name].extend(values)

    return {"properties": properties, "property_order": property_order}, position


def _parse_property_value(text, position):
    """功能：解析 SGF 方括号属性值。

    入参：
    - text：SGF 原文。
    - position：当前读取位置，必须指向左方括号。
    出参：二元组，第一项为反转义后的属性值，第二项为右方括号之后的位置。
    """
    position += 1
    value = []
    escaped = False
    while position < len(text):
        char = text[position]
        position += 1
        if escaped:
            if char == "\r":
                if position < len(text) and text[position] == "\n":
                    position += 1
            elif char == "\n":
                if position < len(text) and text[position] == "\r":
                    position += 1
            else:
                value.append(char)
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == "]":
            return "".join(value), position
        else:
            value.append(char)

    raise SgfError("invalid_sgf_property", "SGF 属性值缺少右方括号。")


def _skip_whitespace(text, position):
    """功能：跳过 SGF 属性外的空白字符。

    入参：
    - text：SGF 原文。
    - position：当前读取位置。
    出参：跳过空白后的读取位置。
    """
    while position < len(text) and text[position].isspace():
        position += 1
    return position


def _first_value(node, prop_name, default=None):
    """功能：读取节点中某个属性的第一个值。

    入参：
    - node：SGF 节点或属性字典。
    - prop_name：属性名。
    - default：属性不存在时返回的默认值。
    出参：属性第一个值或默认值。
    """
    values = node_properties(node).get(prop_name)
    if not values:
        return default
    return values[0]


def _parse_board_size(value):
    """功能：解析 SGF SZ 棋盘路数字段。

    入参：
    - value：SGF SZ 属性值，例如 19 或 19:19。
    出参：二元组 (宽, 高)。
    """
    text = str(value or BOARD_SIZE).strip()
    if ":" in text:
        raw_width, raw_height = text.split(":", 1)
        try:
            return int(raw_width), int(raw_height)
        except ValueError as exc:
            raise SgfError("invalid_board_size", "SGF SZ 棋盘路数字段不正确。") from exc
    try:
        size = int(text)
    except ValueError as exc:
        raise SgfError("invalid_board_size", "SGF SZ 棋盘路数字段不正确。") from exc
    return size, size


def _float_value(node, prop_name, default):
    """功能：读取 SGF 浮点属性。

    入参：
    - node：SGF 节点或属性字典。
    - prop_name：属性名。
    - default：无法读取时返回的默认值。
    出参：浮点数属性值。
    """
    raw_value = _first_value(node, prop_name)
    if raw_value in (None, ""):
        return default
    try:
        return float(raw_value)
    except ValueError as exc:
        raise SgfError("invalid_sgf_number", f"SGF 属性 {prop_name} 不是有效数字。") from exc


def _int_value(node, prop_name, default):
    """功能：读取 SGF 整数属性。

    入参：
    - node：SGF 节点或属性字典。
    - prop_name：属性名。
    - default：无法读取时返回的默认值。
    出参：整数属性值。
    """
    raw_value = _first_value(node, prop_name)
    if raw_value in (None, ""):
        return default
    try:
        return int(raw_value)
    except ValueError as exc:
        raise SgfError("invalid_sgf_number", f"SGF 属性 {prop_name} 不是有效整数。") from exc


def _rule_set_from_root(root):
    """功能：从 SGF RU 属性解析系统支持的规则集。

    入参：
    - root：SGF 根节点。
    出参：内部规则集名称，例如 chinese 或 japanese。
    """
    raw_value = (_first_value(root, "RU") or "").strip().lower()
    if not raw_value:
        return DEFAULT_RULE_SET

    if "japanese" in raw_value:
        return "japanese"
    if "korean" in raw_value:
        return "korean"
    if "aga" in raw_value or "american" in raw_value:
        return "aga"
    if "ing" in raw_value or "ing's" in raw_value or "ing rules" in raw_value:
        return "ing"
    if "chinese" in raw_value or "china" in raw_value:
        return "chinese"
    return DEFAULT_RULE_SET


def _ko_rule_from_root(root):
    """功能：从 SGF 自定义 KO 属性解析劫规则变体。

    入参：
    - root：SGF 根节点。
    出参：内部劫规则名称，例如 positional_superko。
    """
    raw_value = _first_value(root, "KO")
    if raw_value in (None, ""):
        return DEFAULT_KO_RULE

    normalized = str(raw_value).strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "simple": "simple_ko",
        "simple_ko": "simple_ko",
        "positional": "positional_superko",
        "positional_superko": "positional_superko",
        "psk": "positional_superko",
        "situational": "situational_superko",
        "situational_superko": "situational_superko",
        "ssk": "situational_superko",
    }
    ko_rule = aliases.get(normalized, normalized)
    if ko_rule not in SUPPORTED_KO_RULES:
        raise SgfError(
            "unsupported_ko_rule",
            "SGF KO 劫规则只支持 simple_ko、positional_superko、situational_superko。",
        )
    return ko_rule


def _setup_stones_from_root(root):
    """功能：从 SGF 根节点读取初始摆子。

    入参：
    - root：SGF 根节点。
    出参：setup_stones 列表，每项包含 x、y、coord、color 和 source。
    """
    props = node_properties(root)
    setup_stones = []
    seen = set()
    for prop_name, color in (("AB", "black"), ("AW", "white")):
        for point in expand_point_values(props.get(prop_name, [])):
            if point in seen:
                raise SgfError("duplicate_setup_stone", f"SGF 初始摆子 {point} 重复。")
            seen.add(point)
            x, y = point
            setup_stones.append(
                {
                    "x": x,
                    "y": y,
                    "coord": coordinate(x, y),
                    "color": color,
                    "source": "sgf_setup",
                }
            )
    return setup_stones


def _handicap_count_from_root(root, setup_stones):
    """功能：根据 SGF HA 和 AB 推断让子数。

    入参：
    - root：SGF 根节点。
    - setup_stones：已解析的初始摆子列表。
    出参：让子数；只有 2-9 子时用于 demo 的让子手番规则。
    """
    raw_handicap = _first_value(root, "HA")
    if raw_handicap not in (None, ""):
        try:
            handicap_count = int(raw_handicap)
        except ValueError as exc:
            raise SgfError("invalid_sgf_number", "SGF HA 让子数字段不正确。") from exc
        return handicap_count if 2 <= handicap_count <= 9 else 0

    black_setup_count = sum(1 for stone in setup_stones if stone.get("color") == "black")
    white_setup_count = sum(1 for stone in setup_stones if stone.get("color") == "white")
    if white_setup_count == 0 and 2 <= black_setup_count <= 9:
        return black_setup_count
    return 0


def _move_from_node(node):
    """功能：把 SGF 节点转换为普通手顺项。

    入参：
    - node：SGF 节点。
    出参：move 字典；无 B/W 属性时返回 None。
    """
    props = node_properties(node)
    if "B" in props:
        color = "black"
        raw_coord = _first_value(node, "B", "")
    elif "W" in props:
        color = "white"
        raw_coord = _first_value(node, "W", "")
    else:
        return None

    point = sgf_coord_to_point(raw_coord, allow_pass=True)
    return {
        "color": color,
        "x": point[0] if point else None,
        "y": point[1] if point else None,
        "is_pass": point is None,
        "comment": _first_value(node, "C"),
        "sgf_node": node,
    }


def _game_tree_to_text(game_tree):
    """功能：把一棵 game tree 序列化为 SGF 文本。

    入参：
    - game_tree：SGF game tree。
    出参：SGF game tree 文本。
    """
    node_text = "".join(_node_to_text(node) for node in game_tree.get("nodes", []))
    child_text = "".join(_game_tree_to_text(child) for child in game_tree.get("children", []))
    return f"({node_text}{child_text})"


def _node_to_text(node):
    """功能：把一个 SGF 节点序列化为文本。

    入参：
    - node：SGF 节点。
    出参：以分号开头的节点文本。
    """
    props = node_properties(node)
    order = list(node.get("property_order", []))
    order.extend(prop_name for prop_name in props if prop_name not in order)
    return ";" + "".join(sgf_prop_values(prop_name, props[prop_name]) for prop_name in order)


def _count_tree_nodes(game_tree):
    """功能：统计一棵 game tree 的节点数量。

    入参：
    - game_tree：SGF game tree。
    出参：节点数量。
    """
    return len(game_tree.get("nodes", [])) + sum(
        _count_tree_nodes(child) for child in game_tree.get("children", [])
    )


def _count_tree_variations(game_tree):
    """功能：统计一棵 game tree 的子变化数量。

    入参：
    - game_tree：SGF game tree。
    出参：子变化数量。
    """
    children = game_tree.get("children", [])
    return len(children) + sum(_count_tree_variations(child) for child in children)


def _format_number(value):
    """功能：把数字格式化为 SGF 文本。

    入参：
    - value：整数或浮点数。
    出参：不带多余小数位的字符串。
    """
    number = float(value)
    if number.is_integer():
        return str(int(number))
    return str(number)
