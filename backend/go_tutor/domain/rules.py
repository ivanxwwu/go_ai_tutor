from go_tutor.config import (
    BOARD_SIZE,
    DEFAULT_KOMI,
    DEFAULT_KO_RULE,
    DEFAULT_RULE_SET,
    LETTERS,
    SUPPORTED_RULE_SETS,
)


def coordinate(x, y):
    """功能：把内部 0 基坐标转换为围棋棋盘坐标。

    入参：
    - x：横坐标，范围 0-18，从左到右。
    - y：纵坐标，范围 0-18，从上到下。
    出参：字符串坐标，例如 D16。
    """
    return f"{LETTERS[x]}{BOARD_SIZE - y}"


def next_color_for(moves):
    """功能：根据已有手数判断下一手颜色。

    入参：
    - moves：当前棋局的主线手顺列表。
    出参：下一手颜色，black 或 white。
    """
    return "black" if len(moves) % 2 == 0 else "white"


def next_color_for_move_count(move_count, handicap_count=0):
    """功能：根据有效手数和让子数判断下一手颜色。

    入参：
    - move_count：当前已经记录的主线手数，不包含初始让子。
    - handicap_count：让子数；0 表示分先，2-9 表示黑方初始让子数。
    出参：下一手颜色，black 或 white。

    主要流程：
    1. 分先棋局偶数手后黑棋下，奇数手后白棋下。
    2. 让子棋初始黑子不计入主线手数，因此偶数手后白棋下。
    """
    if int(handicap_count or 0) >= 2:
        return "white" if int(move_count or 0) % 2 == 0 else "black"
    return "black" if int(move_count or 0) % 2 == 0 else "white"


def next_color_for_game(moves, handicap_count=0):
    """功能：根据已有手数和让子数判断下一手颜色。

    入参：
    - moves：当前棋局的主线手顺列表，不包含初始让子。
    - handicap_count：让子数；0 表示分先，2-9 表示黑方初始让子数。
    出参：下一手颜色，black 或 white。

    主要流程：
    1. 分先棋局按正常黑白交替，黑棋先行。
    2. 让子棋中初始让子不算正常手数，因此第一手由白棋开始。
    3. 后续按正常手顺在白棋和黑棋之间交替。
    """
    return next_color_for_move_count(len(moves), handicap_count)


def color_name(color):
    """功能：把内部颜色枚举转换为中文显示名。

    入参：
    - color：内部颜色值，black 或 white。
    出参：中文颜色名，黑棋或白棋。
    """
    return "黑棋" if color == "black" else "白棋"


def empty_board():
    """功能：创建一个空的 19 路棋盘。

    入参：无。
    出参：二维数组棋盘，空点为 None。
    """
    return [[None for _ in range(BOARD_SIZE)] for _ in range(BOARD_SIZE)]


HANDICAP_POINT_SETS = {
    2: [(3, 15), (15, 3)],
    3: [(3, 15), (15, 3), (15, 15)],
    4: [(3, 15), (15, 3), (15, 15), (3, 3)],
    5: [(3, 15), (15, 3), (15, 15), (3, 3), (9, 9)],
    6: [(3, 15), (15, 3), (15, 15), (3, 3), (3, 9), (15, 9)],
    7: [(3, 15), (15, 3), (15, 15), (3, 3), (3, 9), (15, 9), (9, 9)],
    8: [(3, 15), (15, 3), (15, 15), (3, 3), (3, 9), (15, 9), (9, 15), (9, 3)],
    9: [(3, 15), (15, 3), (15, 15), (3, 3), (3, 9), (15, 9), (9, 15), (9, 3), (9, 9)],
}


def handicap_setup_stones(handicap_count):
    """功能：生成让子棋的标准初始黑子列表。

    入参：
    - handicap_count：让子数；0 表示无让子，2-9 表示标准星位让子。
    出参：setup_stones 列表，每项包含 x、y、coord、color 和 source。

    主要流程：
    1. 0 子直接返回空列表。
    2. 2-9 子按 19 路棋盘常见标准星位顺序摆放黑子。
    3. 返回结构化坐标，便于数据库保存和前端复盘。
    """
    count = int(handicap_count or 0)
    return [
        {
            "x": x,
            "y": y,
            "coord": coordinate(x, y),
            "color": "black",
            "source": "handicap",
        }
        for x, y in HANDICAP_POINT_SETS.get(count, [])
    ]


def is_valid_board(board):
    """功能：校验对象是否为合法棋盘快照。

    入参：
    - board：待校验的二维数组。
    出参：布尔值，True 表示满足 19x19 结构。
    """
    return (
        isinstance(board, list)
        and len(board) == BOARD_SIZE
        and all(isinstance(row, list) and len(row) == BOARD_SIZE for row in board)
    )


def clone_board(board):
    """功能：复制棋盘，避免后续规则计算修改原对象。

    入参：
    - board：二维数组棋盘。
    出参：新的二维数组棋盘，行对象已复制。
    """
    return [row[:] for row in board]


def is_on_board(x, y):
    """功能：判断坐标是否落在 19 路棋盘内。

    入参：
    - x：横坐标。
    - y：纵坐标。
    出参：布尔值，True 表示坐标在棋盘内。
    """
    return isinstance(x, int) and isinstance(y, int) and 0 <= x < BOARD_SIZE and 0 <= y < BOARD_SIZE


def neighbors(x, y):
    """功能：遍历某个交叉点上下左右四个相邻点。

    入参：
    - x：横坐标。
    - y：纵坐标。
    出参：生成器，逐个返回棋盘内的相邻坐标元组。
    """
    for next_x, next_y in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
        if is_on_board(next_x, next_y):
            yield next_x, next_y


def apply_setup_stones(board, setup_stones):
    """功能：把初始摆子写入棋盘。

    入参：
    - board：待写入的二维数组棋盘。
    - setup_stones：初始摆子列表，例如让子棋的黑方星位。
    出参：写入初始摆子后的新棋盘。
    """
    next_board = clone_board(board)
    for stone in setup_stones or []:
        x = stone.get("x") if isinstance(stone, dict) else None
        y = stone.get("y") if isinstance(stone, dict) else None
        color = stone.get("color") if isinstance(stone, dict) else None
        if is_on_board(x, y) and color in {"black", "white"}:
            next_board[y][x] = color
    return next_board


def build_board_snapshot(moves, setup_stones=None):
    """功能：根据完整手顺重建棋盘快照。

    入参：
    - moves：棋局手顺列表，每手可包含落子、提子、pass/resign 信息。
    - setup_stones：可选初始摆子列表，让子棋会先把黑方让子放到棋盘上。
    出参：二维数组棋盘。

    主要流程：
    1. 从空棋盘开始，先写入初始摆子。
    2. pass/resign 不改变棋盘。
    3. 普通落子写入棋子颜色。
    4. 根据 captured_stones 把被提棋子从棋盘移除。
    """
    board = apply_setup_stones(empty_board(), setup_stones)
    for move in moves:
        if move.get("is_pass") or move.get("is_resign"):
            continue

        x = move.get("x")
        y = move.get("y")
        if x is None or y is None:
            continue

        board[y][x] = move["color"]
        for stone in move.get("captured_stones", []):
            captured_x = stone.get("x")
            captured_y = stone.get("y")
            if is_on_board(captured_x, captured_y):
                board[captured_y][captured_x] = None

    return board


def board_from_moves(moves, setup_stones=None):
    """功能：取得当前棋盘，优先使用最后一手保存的快照。

    入参：
    - moves：棋局手顺列表。
    - setup_stones：可选初始摆子列表，用于没有手顺或缺少快照时恢复让子棋盘。
    出参：二维数组棋盘。

    主要流程：
    1. 如果最后一手有合法 board_snapshot，直接复制返回。
    2. 否则从初始摆子开始回放所有手顺重建棋盘。
    """
    if moves:
        latest_snapshot = moves[-1].get("board_snapshot")
        if is_valid_board(latest_snapshot):
            return clone_board(latest_snapshot)
    return build_board_snapshot(moves, setup_stones)


def board_without_dead_stones(board, dead_stones):
    """功能：按死子确认结果从棋盘上移除指定棋子。

    入参：
    - board：终局前的二维数组棋盘。
    - dead_stones：死子列表，每项至少包含 x、y 坐标。
    出参：新的二维数组棋盘，指定死子点已置为空。

    主要流程：
    1. 复制原棋盘，避免修改手顺快照。
    2. 遍历双方确认的死子坐标。
    3. 坐标合法时把该点清空，供后续中国规则面积计分使用。
    """
    scoring_board = clone_board(board)
    for stone in dead_stones or []:
        x = stone.get("x")
        y = stone.get("y")
        if is_on_board(x, y):
            scoring_board[y][x] = None
    return scoring_board


def group_and_liberties(board, start_x, start_y):
    """功能：查找某个棋串及其所有气。

    入参：
    - board：二维数组棋盘。
    - start_x：棋串起点横坐标。
    - start_y：棋串起点纵坐标。
    出参：二元组，第一项为棋串坐标集合，第二项为气的坐标集合。

    主要流程：
    1. 从起点棋子出发做深度优先搜索。
    2. 同色相邻棋子加入棋串。
    3. 空相邻点加入 liberties。
    """
    color = board[start_y][start_x]
    group = set()
    liberties = set()
    stack = [(start_x, start_y)]

    while stack:
        x, y = stack.pop()
        if (x, y) in group:
            continue
        group.add((x, y))

        for next_x, next_y in neighbors(x, y):
            value = board[next_y][next_x]
            if value is None:
                liberties.add((next_x, next_y))
            elif value == color and (next_x, next_y) not in group:
                stack.append((next_x, next_y))

    return group, liberties


def place_stone_and_capture(board, x, y, color):
    """功能：模拟落子并执行提子规则。

    入参：
    - board：落子前棋盘。
    - x：落子横坐标。
    - y：落子纵坐标。
    - color：落子颜色，black 或 white。
    出参：二元组，第一项为落子提子后的棋盘，第二项为被提棋子列表。

    主要流程：
    1. 复制棋盘并放入新棋子。
    2. 检查新棋子相邻的对方棋串。
    3. 若对方棋串无气，则移除整串并记录提子信息。
    4. 返回处理后的棋盘和提子列表。
    """
    next_board = clone_board(board)
    next_board[y][x] = color
    opponent = "white" if color == "black" else "black"
    captured = []
    checked = set()

    for next_x, next_y in neighbors(x, y):
        if next_board[next_y][next_x] != opponent or (next_x, next_y) in checked:
            continue

        group, liberties = group_and_liberties(next_board, next_x, next_y)
        checked.update(group)
        if liberties:
            continue

        for captured_x, captured_y in sorted(group):
            next_board[captured_y][captured_x] = None
            captured.append(
                {
                    "x": captured_x,
                    "y": captured_y,
                    "coord": coordinate(captured_x, captured_y),
                    "color": opponent,
                }
            )

    return next_board, captured


def is_simple_ko_violation(moves, next_board, captured_stones):
    """功能：判断是否违反简单打劫禁入。

    入参：
    - moves：已有手顺列表。
    - next_board：本手落子后的棋盘快照。
    - captured_stones：本手提掉的棋子列表。
    出参：布尔值，True 表示立即回提形成前前局面。

    主要流程：
    1. 简单劫只在本手刚好提一子时检查。
    2. 取两手前的棋盘快照。
    3. 如果当前棋盘等于两手前棋盘，则判为打劫禁入。
    """
    if len(captured_stones) != 1 or len(moves) < 2:
        return False

    previous_position = moves[-2].get("board_snapshot")
    return is_valid_board(previous_position) and next_board == previous_position


def board_position_key(board):
    """功能：把棋盘快照转换为可比较、可放入集合的局面键。

    入参：
    - board：二维数组棋盘。
    出参：由元组组成的不可变局面键，用于判断全局同形。
    """
    return tuple(tuple(row) for row in board)


def historical_board_position_keys(moves, setup_stones=None):
    """功能：收集历史中已经出现过的所有棋盘局面键。

    入参：
    - moves：当前棋局的主线手顺列表。
    - setup_stones：可选初始摆子列表；让子棋的初始局面也属于历史局面。
    出参：集合，包含初始棋盘和每手之后的棋盘局面键。

    主要流程：
    1. 先把初始棋盘加入历史局面集合；分先为空盘，让子棋为摆好让子的棋盘。
    2. 逐手读取 board_snapshot，缺失或损坏时回放到该手重建。
    3. pass/resign 的快照也会记录，因为它们代表该手之后的局面。
    """
    positions = {board_position_key(build_board_snapshot([], setup_stones))}
    replayed_moves = []
    for move in moves:
        replayed_moves.append(move)
        snapshot = move.get("board_snapshot")
        if not is_valid_board(snapshot):
            snapshot = build_board_snapshot(replayed_moves, setup_stones)
        positions.add(board_position_key(snapshot))
    return positions


def is_superko_violation(moves, next_board, setup_stones=None):
    """功能：判断普通落子是否违反超级劫/全局同形禁入。

    入参：
    - moves：已有手顺列表。
    - next_board：本手落子提子后的棋盘快照。
    - setup_stones：可选初始摆子列表，用于让子棋全局同形判断。
    出参：布尔值，True 表示本手会重现任意历史棋盘局面。

    主要流程：
    1. 把初始棋盘和历史每手后的棋盘转成局面键。
    2. 把本手后的棋盘也转成局面键。
    3. 如果本手局面已经在历史集合中，则判为超级劫禁入。
    """
    return board_position_key(next_board) in historical_board_position_keys(moves, setup_stones)


def historical_situational_position_keys(moves, setup_stones=None, handicap_count=0):
    """功能：收集历史中已经出现过的“棋盘局面 + 下一手方”键。

    入参：
    - moves：当前棋局的主线手顺列表。
    - setup_stones：可选初始摆子列表；让子棋会把初始摆子作为起始局面。
    - handicap_count：让子数，用于判断每个历史局面后的下一手颜色。
    出参：集合，元素为 (棋盘局面键, 下一手颜色)。

    主要流程：
    1. 记录初始局面和初始下一手方。
    2. 逐手读取或重建该手后的棋盘快照。
    3. 用该手之后的手数推导下一手方，并与棋盘一起组成比较键。
    """
    positions = {
        (
            board_position_key(build_board_snapshot([], setup_stones)),
            next_color_for_move_count(0, handicap_count),
        )
    }
    replayed_moves = []
    for move in moves:
        replayed_moves.append(move)
        snapshot = move.get("board_snapshot")
        if not is_valid_board(snapshot):
            snapshot = build_board_snapshot(replayed_moves, setup_stones)
        positions.add(
            (
                board_position_key(snapshot),
                next_color_for_move_count(len(replayed_moves), handicap_count),
            )
        )
    return positions


def is_situational_superko_violation(moves, next_board, setup_stones=None, handicap_count=0):
    """功能：判断普通落子是否违反局面超级劫禁入。

    入参：
    - moves：已有手顺列表。
    - next_board：本手落子提子后的棋盘快照。
    - setup_stones：可选初始摆子列表。
    - handicap_count：让子数，用于推导本手后的下一手颜色。
    出参：布尔值，True 表示重现历史“棋盘 + 下一手方”局面。
    """
    next_position = (
        board_position_key(next_board),
        next_color_for_move_count(len(moves) + 1, handicap_count),
    )
    return next_position in historical_situational_position_keys(
        moves,
        setup_stones,
        handicap_count,
    )


def ko_violation_type(
    moves,
    next_board,
    captured_stones,
    setup_stones=None,
    handicap_count=0,
    ko_rule=DEFAULT_KO_RULE,
):
    """功能：按棋局配置判断本手是否违反劫规则。

    入参：
    - moves：已有手顺列表。
    - next_board：本手落子提子后的棋盘快照。
    - captured_stones：本手提掉的棋子列表。
    - setup_stones：可选初始摆子列表。
    - handicap_count：让子数，用于局面超级劫判断下一手方。
    - ko_rule：劫规则配置，simple_ko、positional_superko 或 situational_superko。
    出参：字符串错误类型；无违规时返回 None。

    主要流程：
    1. 所有劫规则都先检查简单劫，确保立即回提总是被禁入。
    2. simple_ko 配置只检查简单劫。
    3. positional_superko 检查任意历史棋盘重复。
    4. situational_superko 检查历史棋盘重复且下一手方相同。
    """
    active_rule = ko_rule or DEFAULT_KO_RULE
    if is_simple_ko_violation(moves, next_board, captured_stones):
        return "simple_ko"
    if active_rule == "positional_superko" and is_superko_violation(
        moves,
        next_board,
        setup_stones,
    ):
        return "positional_superko"
    if active_rule == "situational_superko" and is_situational_superko_violation(
        moves,
        next_board,
        setup_stones,
        handicap_count,
    ):
        return "situational_superko"
    return None


def format_score_value(value):
    """功能：格式化计分数值，整数不显示小数。

    入参：
    - value：分数或子数。
    出参：字符串，例如 3 或 3.5。
    """
    rounded = round(float(value), 1)
    if rounded.is_integer():
        return str(int(rounded))
    return f"{rounded:.1f}"


def result_from_scores(black_score, white_score):
    """功能：根据黑白最终得分生成结果字符串。

    入参：
    - black_score：黑方最终得分。
    - white_score：白方最终得分，通常已包含贴目。
    出参：三元组，结果字符串、胜方颜色、胜差。
    """
    diff = round(float(black_score) - float(white_score), 1)
    if diff == 0:
        return "Jigo", None, 0.0

    winner = "black" if diff > 0 else "white"
    prefix = "B" if winner == "black" else "W"
    margin = abs(diff)
    return f"{prefix}+{format_score_value(margin)}", winner, margin


def chinese_count_lead(black_count, komi):
    """功能：按中国数子习惯计算当前领先方。

    入参：
    - black_count：黑方估算子数或正式数子结果。
    - komi：白方贴目，按两目折一子换算为黑方目标线。
    出参：字典，包含领先方、领先子数、折算目数、目标线和贴子。
    """
    compensation_stones = float(komi if komi is not None else DEFAULT_KOMI) / 2
    target = (BOARD_SIZE * BOARD_SIZE) / 2
    diff = round(float(black_count) - target - compensation_stones, 2)
    if diff == 0:
        return {
            "color": None,
            "stones": 0.0,
            "points": 0.0,
            "target": target,
            "compensation_stones": compensation_stones,
        }

    return {
        "color": "black" if diff > 0 else "white",
        "stones": abs(diff),
        "points": round(abs(diff) * 2, 1),
        "target": target,
        "compensation_stones": compensation_stones,
    }


def stone_group_index(board):
    """功能：为棋盘上每个棋串建立索引。

    入参：
    - board：二维数组棋盘。
    出参：二元组，第一项为棋串列表，第二项为坐标到棋串编号的映射。

    主要流程：
    1. 遍历棋盘上的全部棋子。
    2. 对未访问棋子调用 group_and_liberties 找出完整棋串。
    3. 记录棋串颜色、棋子坐标和气，供双活/公气分析复用。
    """
    groups = []
    point_to_group = {}
    visited = set()
    for y in range(BOARD_SIZE):
        for x in range(BOARD_SIZE):
            color = board[y][x]
            if color not in {"black", "white"} or (x, y) in visited:
                continue

            stones, liberties = group_and_liberties(board, x, y)
            group_id = len(groups)
            groups.append(
                {
                    "id": group_id,
                    "color": color,
                    "stones": stones,
                    "liberties": liberties,
                }
            )
            visited.update(stones)
            for point in stones:
                point_to_group[point] = group_id
    return groups, point_to_group


def empty_region_analysis(board):
    """功能：严格分析终局空点归属，区分实空、双活眼位、单官和公气。

    入参：
    - board：终局棋盘快照，通常已经移除双方确认的死子。
    出参：字典，包含普通实空、所有单方围空、双活眼位、中立点、公气和双活棋串。

    主要流程：
    1. 先建立所有棋串索引，便于知道空点区域邻接哪些具体棋串。
    2. 对每个空点连通区域做 flood fill，并记录邻接颜色和邻接棋串。
    3. 邻接双方颜色的空点区域视为单官/公气；相邻棋串因为拥有公气而视为双活相关棋串。
    4. 只邻接单方颜色的空点区域若贴着双活棋串，则标记为双活眼位。
    5. 返回两套归属：owned_points 包含双活眼位，territory_points 排除双活眼位。
    """
    groups, point_to_group = stone_group_index(board)
    empty_regions = []
    visited_empty = set()

    for y in range(BOARD_SIZE):
        for x in range(BOARD_SIZE):
            if board[y][x] is not None or (x, y) in visited_empty:
                continue

            region = set()
            adjacent_colors = set()
            adjacent_group_ids = set()
            direct_common_liberties = set()
            stack = [(x, y)]
            while stack:
                point_x, point_y = stack.pop()
                if (point_x, point_y) in visited_empty:
                    continue
                if board[point_y][point_x] is not None:
                    continue

                visited_empty.add((point_x, point_y))
                region.add((point_x, point_y))
                point_adjacent_colors = set()

                for next_x, next_y in neighbors(point_x, point_y):
                    next_value = board[next_y][next_x]
                    if next_value is None and (next_x, next_y) not in visited_empty:
                        stack.append((next_x, next_y))
                    elif next_value in {"black", "white"}:
                        adjacent_colors.add(next_value)
                        point_adjacent_colors.add(next_value)
                        adjacent_group_ids.add(point_to_group[(next_x, next_y)])

                if len(point_adjacent_colors) >= 2:
                    direct_common_liberties.add((point_x, point_y))

            empty_regions.append(
                {
                    "points": region,
                    "adjacent_colors": adjacent_colors,
                    "adjacent_group_ids": adjacent_group_ids,
                    "direct_common_liberties": direct_common_liberties,
                }
            )

    seki_group_ids = set()
    for region in empty_regions:
        if len(region["adjacent_colors"]) >= 2:
            seki_group_ids.update(region["adjacent_group_ids"])

    territory_points = {"black": [], "white": []}
    owned_points = {"black": [], "white": []}
    seki_eye_points = {"black": [], "white": []}
    dame_points = []
    common_liberty_points = []

    for region in empty_regions:
        adjacent_colors = region["adjacent_colors"]
        if len(adjacent_colors) == 1:
            owner = next(iter(adjacent_colors))
            region_points = [_point_payload(point_x, point_y, owner) for point_x, point_y in sorted(region["points"])]
            owned_points[owner].extend(region_points)
            if region["adjacent_group_ids"] & seki_group_ids:
                seki_eye_points[owner].extend(
                    {
                        **point,
                        "kind": "seki_eye",
                    }
                    for point in region_points
                )
            else:
                territory_points[owner].extend(
                    {
                        **point,
                        "kind": "territory",
                    }
                    for point in region_points
                )
            continue

        for point_x, point_y in sorted(region["points"]):
            point = _point_payload(point_x, point_y, None)
            point["kind"] = "dame"
            dame_points.append(point)
        for point_x, point_y in sorted(region["direct_common_liberties"]):
            point = _point_payload(point_x, point_y, None)
            point["kind"] = "common_liberty"
            common_liberty_points.append(point)

    seki_group_stones = {"black": [], "white": []}
    for group_id in sorted(seki_group_ids):
        group = groups[group_id]
        color = group["color"]
        seki_group_stones[color].extend(
            {
                **_point_payload(point_x, point_y, color),
                "kind": "seki_group",
            }
            for point_x, point_y in sorted(group["stones"])
        )

    return {
        "territory_points": territory_points,
        "owned_points": owned_points,
        "seki_eye_points": seki_eye_points,
        "neutral_points": len(dame_points),
        "dame_points": dame_points,
        "common_liberty_points": common_liberty_points,
        "seki_group_stones": seki_group_stones,
    }


def _point_payload(x, y, color):
    """功能：生成计分明细中的坐标结构。

    入参：
    - x：横坐标。
    - y：纵坐标。
    - color：归属颜色；中立点可为 None。
    出参：包含 x、y、coord 和 color 的字典。
    """
    return {
        "x": x,
        "y": y,
        "coord": coordinate(x, y),
        "color": color,
    }


def chinese_area_score(board, komi, trigger="two_consecutive_passes", rule_set=DEFAULT_RULE_SET):
    """功能：按中国规则面积法计算终局结果。

    入参：
    - board：终局棋盘快照。
    - komi：白方贴目。
    - trigger：触发计分的原因标记，例如 two_consecutive_passes。
    - rule_set：规则集名称；中国、AGA、应氏等面积法规则可共用此计算口径。
    出参：字典，包含 result、black_score、white_score 和 details 明细。

    主要流程：
    1. 遍历棋盘统计黑白棋子数。
    2. 调用空点区域分析，区分单方围空、单官/公气和双活眼位。
    3. 面积法中单方围住的空点均计入该方，包括双活中的眼位。
    4. 单官和公气属于中立点，不计入任何一方。
    5. 计算黑方面积、白方面积加贴目、胜负结果和数子领先信息。
    """
    stones = {"black": 0, "white": 0}
    for y in range(BOARD_SIZE):
        for x in range(BOARD_SIZE):
            value = board[y][x]
            if value in stones:
                stones[value] += 1

    region_analysis = empty_region_analysis(board)
    territory_points = region_analysis["owned_points"]
    territory = {
        "black": len(territory_points["black"]),
        "white": len(territory_points["white"]),
    }
    neutral_points = region_analysis["neutral_points"]

    applied_komi = float(komi if komi is not None else DEFAULT_KOMI)
    black_area = stones["black"] + territory["black"]
    white_area = stones["white"] + territory["white"]
    shared_neutral = neutral_points / 2
    chinese_count = {
        "black": round(black_area + shared_neutral, 2),
        "white": round(white_area + shared_neutral, 2),
    }
    black_score = round(float(black_area), 1)
    white_score = round(float(white_area) + applied_komi, 1)
    result, winner, margin = result_from_scores(black_score, white_score)
    count_lead = chinese_count_lead(chinese_count["black"], applied_komi)

    details = {
        "rule_set": rule_set or DEFAULT_RULE_SET,
        "method": "chinese_area" if (rule_set or DEFAULT_RULE_SET) == "chinese" else f"{rule_set}_area",
        "trigger": trigger,
        "board_size": BOARD_SIZE,
        "komi": applied_komi,
        "stones": stones,
        "territory": territory,
        "territory_points": territory_points,
        "neutral_points": neutral_points,
        "dame_points": region_analysis["dame_points"],
        "common_liberty_points": region_analysis["common_liberty_points"],
        "seki_eye_points": region_analysis["seki_eye_points"],
        "seki_group_stones": region_analysis["seki_group_stones"],
        "area": {"black": black_area, "white": white_area},
        "chinese_count": chinese_count,
        "count": chinese_count,
        "score": {"black": black_score, "white": white_score},
        "winner": winner,
        "margin": margin,
        "lead": count_lead,
        "note": "当前计分基于传入棋盘；面积法口径为棋子加围空，双活眼位计入被单方围住的空点，单官/公气作为中立点不计入任何一方。",
    }
    return {
        "result": result,
        "black_score": black_score,
        "white_score": white_score,
        "details": details,
    }


def prisoner_counts_from_moves(moves, dead_stones=None):
    """功能：根据提子记录和确认死子统计双方俘虏数。

    入参：
    - moves：棋局主线手顺列表，每手可包含 captured_stones。
    - dead_stones：终局确认后被移除的死子列表。
    出参：字典，black 表示黑方获得的俘虏数，white 表示白方获得的俘虏数。

    主要流程：
    1. 遍历历史手顺，本手颜色就是提子方。
    2. 将该手 captured_stones 数量累加给提子方。
    3. 终局死子按对方俘虏处理，用于日/韩规则目数法。
    """
    prisoners = {"black": 0, "white": 0}
    for move in moves or []:
        capturer = move.get("color")
        if capturer in prisoners:
            prisoners[capturer] += len(move.get("captured_stones") or [])

    for stone in dead_stones or []:
        color = stone.get("color")
        if color == "black":
            prisoners["white"] += 1
        elif color == "white":
            prisoners["black"] += 1
    return prisoners


def territory_score(
    board,
    komi,
    rule_set="japanese",
    moves=None,
    dead_stones=None,
    trigger="two_consecutive_passes",
):
    """功能：按日/韩常见目数法计算终局结果。

    入参：
    - board：已移除确认死子后的终局棋盘快照。
    - komi：白方贴目。
    - rule_set：规则集名称，通常为 japanese 或 korean。
    - moves：棋局主线手顺，用于统计历史提子。
    - dead_stones：终局确认的死子，用于折算俘虏。
    - trigger：触发计分的原因标记。
    出参：字典，包含 result、black_score、white_score 和 details 明细。

    主要流程：
    1. 统计棋盘上仍存活的黑白棋子，仅用于展示，不直接计分。
    2. 调用空点区域分析，区分普通实空、双活眼位、单官和公气。
    3. 日/韩目数法不把双活中的眼位算作实空。
    4. 历史提子和确认死子作为俘虏加入对应一方。
    5. 黑方得分为实空加俘虏，白方得分为实空加俘虏再加贴目。
    """
    stones = {"black": 0, "white": 0}
    for y in range(BOARD_SIZE):
        for x in range(BOARD_SIZE):
            value = board[y][x]
            if value in stones:
                stones[value] += 1

    region_analysis = empty_region_analysis(board)
    territory_points = region_analysis["territory_points"]
    territory = {
        "black": len(territory_points["black"]),
        "white": len(territory_points["white"]),
    }
    neutral_points = region_analysis["neutral_points"]

    applied_komi = float(komi if komi is not None else DEFAULT_KOMI)
    prisoners = prisoner_counts_from_moves(moves, dead_stones)
    black_score = round(float(territory["black"] + prisoners["black"]), 1)
    white_score = round(float(territory["white"] + prisoners["white"]) + applied_komi, 1)
    result, winner, margin = result_from_scores(black_score, white_score)
    count = {"black": black_score, "white": white_score}

    details = {
        "rule_set": rule_set,
        "method": "territory",
        "trigger": trigger,
        "board_size": BOARD_SIZE,
        "komi": applied_komi,
        "stones": stones,
        "territory": territory,
        "territory_points": territory_points,
        "neutral_points": neutral_points,
        "dame_points": region_analysis["dame_points"],
        "common_liberty_points": region_analysis["common_liberty_points"],
        "seki_eye_points": region_analysis["seki_eye_points"],
        "seki_group_stones": region_analysis["seki_group_stones"],
        "area": {
            "black": stones["black"] + territory["black"],
            "white": stones["white"] + territory["white"],
        },
        "prisoners": prisoners,
        "count": count,
        "score": {"black": black_score, "white": white_score},
        "winner": winner,
        "margin": margin,
        "lead": {
            "color": winner,
            "stones": margin,
            "points": margin,
            "target": None,
            "compensation_stones": applied_komi,
        },
        "note": "当前为日/韩规则目数法：普通实空加俘虏，白方再加贴目；双活眼位、单官和公气均不算实空。",
    }
    return {
        "result": result,
        "black_score": black_score,
        "white_score": white_score,
        "details": details,
    }


def score_game(
    board,
    komi,
    rule_set=DEFAULT_RULE_SET,
    moves=None,
    dead_stones=None,
    trigger="two_consecutive_passes",
):
    """功能：按棋局配置选择终局计分口径。

    入参：
    - board：用于计分的棋盘快照，通常已移除确认死子。
    - komi：白方贴目。
    - rule_set：规则集配置。
    - moves：棋局手顺，目数法需要用来统计提子。
    - dead_stones：终局确认死子列表。
    - trigger：触发计分的原因标记。
    出参：计分结果字典。
    """
    active_rule_set = rule_set or DEFAULT_RULE_SET
    scoring_method = SUPPORTED_RULE_SETS.get(active_rule_set, SUPPORTED_RULE_SETS[DEFAULT_RULE_SET])[
        "scoring_method"
    ]
    if scoring_method == "territory":
        return territory_score(
            board,
            komi,
            rule_set=active_rule_set,
            moves=moves,
            dead_stones=dead_stones,
            trigger=trigger,
        )
    return chinese_area_score(
        board,
        komi,
        trigger=trigger,
        rule_set=active_rule_set,
    )


def estimate_position_ownership(board, komi):
    """功能：生成对局中形势判断的空点归属估算。

    入参：
    - board：当前棋盘快照。
    - komi：白方贴目，用于计算领先方。
    出参：字典，包含棋子数、估算势力点、估算总子数、归属点列表和领先信息。

    主要流程：
    1. 统计棋盘上已有黑白棋子和棋子坐标。
    2. 对每个空点计算黑白双方影响力。
    3. 影响力来自所有棋子，距离越近权重越高。
    4. 空点归属给影响力较强的一方，并记录置信度。
    5. 用棋子数加估算势力点计算双方当前形势。
    """
    stones = {"black": 0, "white": 0}
    stone_points = {"black": [], "white": []}
    ownership_points = {"black": [], "white": []}
    estimated_territory = {"black": 0, "white": 0}

    for y in range(BOARD_SIZE):
        for x in range(BOARD_SIZE):
            value = board[y][x]
            if value in stones:
                stones[value] += 1
                stone_points[value].append((x, y))

    if not stone_points["black"] and not stone_points["white"]:
        return {
            "stones": stones,
            "estimated_territory": estimated_territory,
            "estimated_count": {"black": 0, "white": 0},
            "ownership_points": ownership_points,
            "lead": {
                "color": None,
                "stones": 0.0,
                "points": 0.0,
                "target": (BOARD_SIZE * BOARD_SIZE) / 2,
                "compensation_stones": float(komi if komi is not None else DEFAULT_KOMI) / 2,
            },
    }

    def influence_for(color, point_x, point_y):
        """功能：计算某一颜色对某个空点的影响力。

        入参：
        - color：颜色，black 或 white。
        - point_x：空点横坐标。
        - point_y：空点纵坐标。
        出参：浮点数影响力，越大表示该颜色越可能控制此点。
        """
        total = 0.0
        for stone_x, stone_y in stone_points[color]:
            distance = abs(point_x - stone_x) + abs(point_y - stone_y)
            total += 1 / ((distance + 1) ** 1.75)
        return total

    for y in range(BOARD_SIZE):
        for x in range(BOARD_SIZE):
            if board[y][x] is not None:
                continue

            black_influence = influence_for("black", x, y)
            white_influence = influence_for("white", x, y)
            if black_influence == 0 and white_influence == 0:
                continue

            owner = "black" if black_influence >= white_influence else "white"
            stronger = max(black_influence, white_influence)
            weaker = min(black_influence, white_influence)
            confidence = round((stronger - weaker) / stronger, 3) if stronger else 0
            estimated_territory[owner] += 1
            ownership_points[owner].append(
                {
                    "x": x,
                    "y": y,
                    "coord": coordinate(x, y),
                    "color": owner,
                    "confidence": confidence,
                }
            )

    estimated_count = {
        "black": stones["black"] + estimated_territory["black"],
        "white": stones["white"] + estimated_territory["white"],
    }
    return {
        "stones": stones,
        "estimated_territory": estimated_territory,
        "estimated_count": estimated_count,
        "ownership_points": ownership_points,
        "lead": chinese_count_lead(estimated_count["black"], komi),
    }
