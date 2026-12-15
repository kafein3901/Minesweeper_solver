import json
from dataclasses import dataclass
from pathlib import Path

_KEYS = ("d", "L", "boundary", "rho", "T", "games")


class SpecError(ValueError):
    pass


@dataclass(frozen=True)
class Condition:
    d: int
    L: int
    boundary: str
    rho: float
    T: int | None

    @property
    def periodic(self) -> bool:
        return self.boundary == "periodic"

    def label(self) -> str:
        return f"d={self.d} L={self.L} {self.boundary} rho={self.rho} T={'∞' if self.T is None else self.T}"


def load_spec(path: Path) -> tuple[dict, list[tuple[Condition, int]]]:
    """指定ファイルを読み、(ファイルの中身, [(条件, ゲーム数), ...]) を返す。"""
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        raise SpecError(f"{path} を JSON として読めない: {e}") from e
    return raw, parse_spec(raw)


def parse_spec(raw: object) -> list[tuple[Condition, int]]:
    if not isinstance(raw, dict) or set(raw) != {"conditions"}:
        raise SpecError('指定は {"conditions": [...]} の形にする')
    conditions = raw["conditions"]
    if not isinstance(conditions, list) or not conditions:
        raise SpecError("conditions は空でない配列にする")
    entries: list[tuple[Condition, int]] = []
    seen: dict[Condition, int] = {}
    for j, c in enumerate(conditions):
        where = f"conditions[{j}]"
        if not isinstance(c, dict):
            raise SpecError(f"{where} はオブジェクトにする")
        if set(c) != set(_KEYS):
            missing = [k for k in _KEYS if k not in c]
            extra = sorted(set(c) - set(_KEYS))
            raise SpecError(f"{where} のキーが違う: 足りないもの {missing}、余計なもの {extra}")
        for key in ("d", "L", "games"):
            if not _is_int(c[key]) or c[key] < 1:
                raise SpecError(f"{where}.{key} は 1 以上の整数にする: {c[key]!r}")
        if c["boundary"] not in ("open", "periodic"):
            raise SpecError(f'{where}.boundary は "open" か "periodic" にする: {c["boundary"]!r}')
        if isinstance(c["rho"], bool) or not isinstance(c["rho"], (int, float)):
            raise SpecError(f"{where}.rho は数にする: {c['rho']!r}")
        if c["T"] is not None and (not _is_int(c["T"]) or c["T"] < 1):
            raise SpecError(f"{where}.T は 1 以上の整数か null にする: {c['T']!r}")
        cond = Condition(c["d"], c["L"], c["boundary"], c["rho"], c["T"])
        if cond in seen:
            raise SpecError(f"{where} は conditions[{seen[cond]}] と同じ条件: {cond.label()}")
        seen[cond] = j
        entries.append((cond, c["games"]))
    return entries


def _is_int(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)
