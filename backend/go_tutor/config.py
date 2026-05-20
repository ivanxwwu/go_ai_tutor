import os
from pathlib import Path


BOARD_SIZE = 19
DEFAULT_KOMI = 7.5
DEFAULT_RULE_SET = "chinese"
DEFAULT_KO_RULE = "positional_superko"
LETTERS = "ABCDEFGHJKLMNOPQRST"

SUPPORTED_RULE_SETS = {
    "chinese": {
        "label": "中国规则",
        "default_komi": 7.5,
        "scoring_method": "area",
    },
    "japanese": {
        "label": "日本规则",
        "default_komi": 6.5,
        "scoring_method": "territory",
    },
    "korean": {
        "label": "韩国规则",
        "default_komi": 6.5,
        "scoring_method": "territory",
    },
    "aga": {
        "label": "AGA 规则",
        "default_komi": 7.5,
        "scoring_method": "area",
    },
    "ing": {
        "label": "应氏规则",
        "default_komi": 8.0,
        "scoring_method": "area",
    },
}

SUPPORTED_KO_RULES = {
    "simple_ko": "简单劫：只禁止立即回提。",
    "positional_superko": "位置超级劫：禁止重复任意历史棋盘局面。",
    "situational_superko": "局面超级劫：禁止重复历史棋盘局面且下一手方相同。",
}

BACKEND_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = BACKEND_DIR / "data"
DB_FILE = Path(os.environ.get("GO_TUTOR_DB", DATA_DIR / "go_tutor.sqlite"))
LEGACY_DATA_FILE = DATA_DIR / "sessions.json"
