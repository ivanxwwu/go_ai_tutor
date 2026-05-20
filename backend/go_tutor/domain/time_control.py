# coding: utf-8
from copy import deepcopy
from math import ceil


DEFAULT_TIME_CONTROL = {
    "system": "none",
    "main_time_ms": 0,
    "byoyomi_period_ms": 0,
    "byoyomi_periods": 0,
}

SUPPORTED_TIME_SYSTEMS = {"none", "absolute", "byoyomi"}


class TimeControlError(ValueError):
    """功能：表示时间规则配置或扣时过程中的业务错误。"""

    def __init__(self, error, message):
        """功能：创建时间规则错误。

        入参：
        - error：机器可读错误码。
        - message：用户可读中文提示。
        出参：无；初始化异常实例。
        """
        super().__init__(error)
        self.error = error
        self.message = message


def normalize_time_control(raw_time_control=None):
    """功能：规范化棋局时间规则配置。

    入参：
    - raw_time_control：前端或导入流程传入的时间规则字典，可为空。
    出参：标准时间规则字典，包含 system、main_time_ms、byoyomi_period_ms、byoyomi_periods。

    主要流程：
    1. 空配置默认表示不计时。
    2. 校验 system 只支持 none、absolute、byoyomi。
    3. 包干时间必须有大于 0 的 main_time_ms。
    4. 读秒必须有 byoyomi_period_ms 和 byoyomi_periods，main_time_ms 可为 0。
    """
    if raw_time_control is None:
        raw_time_control = {}
    if not isinstance(raw_time_control, dict):
        raise TimeControlError(
            "invalid_time_control",
            "时间规则必须是对象。",
        )

    system = str(raw_time_control.get("system") or "none").strip().lower()
    if system == "byo_yomi":
        system = "byoyomi"
    if system not in SUPPORTED_TIME_SYSTEMS:
        raise TimeControlError(
            "invalid_time_system",
            "时间规则只支持 none、absolute 或 byoyomi。",
        )

    main_time_ms = _non_negative_int(raw_time_control.get("main_time_ms", 0), "main_time_ms")
    byoyomi_period_ms = _non_negative_int(
        raw_time_control.get("byoyomi_period_ms", 0),
        "byoyomi_period_ms",
    )
    byoyomi_periods = _non_negative_int(
        raw_time_control.get("byoyomi_periods", 0),
        "byoyomi_periods",
    )

    if system == "none":
        return dict(DEFAULT_TIME_CONTROL)

    if system == "absolute" and main_time_ms <= 0:
        raise TimeControlError(
            "invalid_main_time",
            "包干时间必须大于 0 毫秒。",
        )

    if system == "byoyomi":
        if byoyomi_period_ms <= 0:
            raise TimeControlError(
                "invalid_byoyomi_period",
                "读秒每次时长必须大于 0 毫秒。",
            )
        if byoyomi_periods <= 0:
            raise TimeControlError(
                "invalid_byoyomi_periods",
                "读秒次数必须大于 0。",
            )

    return {
        "system": system,
        "main_time_ms": main_time_ms,
        "byoyomi_period_ms": byoyomi_period_ms if system == "byoyomi" else 0,
        "byoyomi_periods": byoyomi_periods if system == "byoyomi" else 0,
    }


def initial_time_state(time_control):
    """功能：根据时间规则生成双方初始时间状态。

    入参：
    - time_control：已规范化的时间规则配置。
    出参：包含 black、white 双方时间状态的字典。
    """
    normalized = normalize_time_control(time_control)
    return {
        "black": _initial_player_state(normalized),
        "white": _initial_player_state(normalized),
    }


def apply_time_spent(time_control, time_state, color, time_spent_ms):
    """功能：按当前手耗时扣减棋钟并判断是否超时。

    入参：
    - time_control：棋局时间规则配置。
    - time_state：扣时前双方时间状态。
    - color：本手颜色，black 或 white。
    - time_spent_ms：本手耗时，单位毫秒。
    出参：二元组，第一项为扣时后的 time_state，第二项为超时信息；未超时则为 None。

    主要流程：
    1. 不计时规则下只记录 last_move_spent_ms，不产生超时。
    2. 包干时间直接从 main_time_ms 扣减，扣到负数即超时判负。
    3. 读秒先扣主时间；主时间用完后，每手可在一个读秒周期内完成。
    4. 若单手跨越额外读秒周期，则扣减读秒次数；超过剩余次数即超时。
    """
    normalized = normalize_time_control(time_control)
    spent_ms = _non_negative_int(time_spent_ms or 0, "time_spent_ms")
    if color not in {"black", "white"}:
        raise TimeControlError(
            "invalid_time_color",
            "扣时颜色必须是 black 或 white。",
        )

    next_state = _safe_time_state(normalized, time_state)
    player_state = next_state[color]
    player_state["used_ms"] = player_state.get("used_ms", 0) + spent_ms
    player_state["last_move_spent_ms"] = spent_ms

    if normalized["system"] == "none":
        return next_state, None

    if normalized["system"] == "absolute":
        return _apply_absolute_time(normalized, next_state, color, spent_ms)

    return _apply_byoyomi_time(normalized, next_state, color, spent_ms)


def time_state_after_moves(time_control, moves):
    """功能：从手顺重新计算棋局时间状态。

    入参：
    - time_control：棋局时间规则配置。
    - moves：按手数升序排列的手顺列表，每手可包含 time_spent_ms。
    出参：根据现有手顺重放扣时后的 time_state。
    """
    state = initial_time_state(time_control)
    for move in moves or []:
        color = move.get("color")
        if color not in {"black", "white"}:
            continue
        state, timeout = apply_time_spent(
            time_control,
            state,
            color,
            move.get("time_spent_ms") or 0,
        )
        if timeout:
            break
    return state


def timeout_result(timeout_color):
    """功能：根据超时方生成围棋结果字符串。

    入参：
    - timeout_color：超时方颜色，black 或 white。
    出参：结果字符串，黑超时为 W+T，白超时为 B+T。
    """
    return "W+T" if timeout_color == "black" else "B+T"


def _initial_player_state(time_control):
    """功能：生成单方初始棋钟状态。

    入参：
    - time_control：标准时间规则配置。
    出参：单方时间状态字典。
    """
    return {
        "main_time_ms": time_control["main_time_ms"],
        "byoyomi_period_ms": time_control["byoyomi_period_ms"],
        "byoyomi_periods": time_control["byoyomi_periods"],
        "used_ms": 0,
        "last_move_spent_ms": 0,
        "timed_out": False,
    }


def _safe_time_state(time_control, time_state):
    """功能：补齐或修复数据库中的时间状态。

    入参：
    - time_control：标准时间规则配置。
    - time_state：数据库读取出的状态，可能为空或缺字段。
    出参：可安全扣时的 time_state 深拷贝。
    """
    if not isinstance(time_state, dict):
        return initial_time_state(time_control)

    safe_state = initial_time_state(time_control)
    for color in ("black", "white"):
        source = time_state.get(color)
        if not isinstance(source, dict):
            continue
        for key in (
            "main_time_ms",
            "byoyomi_period_ms",
            "byoyomi_periods",
            "used_ms",
            "last_move_spent_ms",
        ):
            safe_state[color][key] = _non_negative_int(source.get(key, safe_state[color][key]), key)
        safe_state[color]["timed_out"] = bool(source.get("timed_out", False))
    return deepcopy(safe_state)


def _apply_absolute_time(time_control, time_state, color, spent_ms):
    """功能：执行包干时间扣时。

    入参：
    - time_control：标准时间规则配置。
    - time_state：待修改的双方时间状态。
    - color：本手颜色。
    - spent_ms：本手耗时。
    出参：二元组，包含扣时后状态和可选超时信息。
    """
    player_state = time_state[color]
    remaining_before = player_state["main_time_ms"]
    remaining_after = remaining_before - spent_ms
    player_state["main_time_ms"] = max(0, remaining_after)
    if remaining_after < 0:
        return _mark_timeout(time_state, color, "absolute_time")
    return time_state, None


def _apply_byoyomi_time(time_control, time_state, color, spent_ms):
    """功能：执行主时间加读秒的扣时。

    入参：
    - time_control：标准时间规则配置。
    - time_state：待修改的双方时间状态。
    - color：本手颜色。
    - spent_ms：本手耗时。
    出参：二元组，包含扣时后状态和可选超时信息。
    """
    player_state = time_state[color]
    remaining_main = player_state["main_time_ms"]
    if spent_ms <= remaining_main:
        player_state["main_time_ms"] = remaining_main - spent_ms
        return time_state, None

    overtime_spent = spent_ms - remaining_main
    player_state["main_time_ms"] = 0
    period_ms = time_control["byoyomi_period_ms"]
    periods_left = player_state["byoyomi_periods"]
    periods_needed = max(1, ceil(overtime_spent / period_ms))
    if periods_needed > periods_left:
        return _mark_timeout(time_state, color, "byoyomi")

    player_state["byoyomi_periods"] = periods_left - max(0, periods_needed - 1)
    return time_state, None


def _mark_timeout(time_state, color, rule):
    """功能：把指定颜色标记为超时并生成超时信息。

    入参：
    - time_state：待修改的双方时间状态。
    - color：超时方颜色。
    - rule：触发超时的时间规则名称。
    出参：二元组，包含标记后的状态和超时详情。
    """
    time_state[color]["timed_out"] = True
    return time_state, {
        "color": color,
        "winner": "white" if color == "black" else "black",
        "result": timeout_result(color),
        "rule": rule,
    }


def _non_negative_int(value, field_name):
    """功能：校验并转换非负整数字段。

    入参：
    - value：待校验的值。
    - field_name：字段名，用于错误提示。
    出参：非负整数。
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise TimeControlError(
            "invalid_time_value",
            f"{field_name} 必须是非负整数毫秒或次数。",
        )
    if value < 0:
        raise TimeControlError(
            "invalid_time_value",
            f"{field_name} 不能小于 0。",
        )
    return value
