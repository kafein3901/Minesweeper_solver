from .board import Board, SafetyViolation, generate_board, mine_count
from .core import core_size
from .driver import CMax, Result, make_board, play, reach, solve
from .geometry import Geometry, geometry
from .knowledge import Constraint

# 同じ入力とシードに対する出力が変わる変更で 1 増やす。速度だけの変更では変えない（docs/requirements.md ソルバー要件 10）
COMPAT = 1

__all__ = [
    "COMPAT",
    "Board",
    "CMax",
    "Constraint",
    "Geometry",
    "Result",
    "SafetyViolation",
    "core_size",
    "generate_board",
    "geometry",
    "make_board",
    "mine_count",
    "play",
    "reach",
    "solve",
]
