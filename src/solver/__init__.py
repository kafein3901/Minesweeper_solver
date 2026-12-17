from .board import Board, SafetyViolation, generate_board, mine_count
from .core import core_size
from .driver import CMax, Result, Snapshot, make_board, play, reach, solve
from .geometry import Geometry, geometry
from .knowledge import Constraint

# 同じ入力とシードに対する出力が変わる変更で 1 増やす。速度だけの変更では変えない（docs/requirements.md ソルバー要件 10）
COMPAT = 1

# PR ごとに上げる。出力が変わる（COMPAT が上がる）か機能を足す PR では MINOR を 1 上げて PATCH を 0 に戻し、
# それ以外（高速化、修正、文書）では PATCH を 1 上げる。PR を出す前に python -m solver.version --check で確かめる
__version__ = "0.3.0"

__all__ = [
    "COMPAT",
    "__version__",
    "Board",
    "CMax",
    "Constraint",
    "Geometry",
    "Result",
    "SafetyViolation",
    "Snapshot",
    "core_size",
    "generate_board",
    "geometry",
    "make_board",
    "mine_count",
    "play",
    "reach",
    "solve",
]
