"""結果ファイル（完了版と暫定版）を読み、ゲームの記録に直す。形式は docs/results-format.md に従う。"""

import hashlib
import json
from dataclasses import dataclass
from enum import Enum


class CMax(Enum):
    OVER_T = "over_T"
    INFINITE = "infinite"


@dataclass(frozen=True)
class Condition:
    d: int
    L: int
    boundary: str
    rho: float
    T: int | None


@dataclass(frozen=True)
class SolverVersion:
    version: str
    commit: str | None
    dirty: bool | None
    compat: int


@dataclass(frozen=True)
class Source:
    path: str
    sha256: str
    name: str
    seed_base: int
    provisional: bool


@dataclass(frozen=True)
class Game:
    condition: Condition
    solver_version: SolverVersion
    c_max: int | CMax | None  # None はソルバーがエラーを出したゲーム
    source: Source


class ResultFileError(Exception):
    pass


def load_results(paths: list[str]) -> tuple[list[Source], list[Game]]:
    """結果ファイルを読む。同じ実験（name と seed_base が同じ）のファイルを2つ渡したらエラーにする。"""
    sources: list[Source] = []
    games: list[Game] = []
    seen: dict[tuple[str, int], str] = {}
    for path in paths:
        source, file_games = _load_file(path)
        key = (source.name, source.seed_base)
        if key in seen:
            raise ResultFileError(f"同じ実験のファイルが2つある（二重に数えてしまう）: {seen[key]} と {path}")
        seen[key] = path
        sources.append(source)
        games.extend(file_games)
    return sources, games


def _load_file(path: str) -> tuple[Source, list[Game]]:
    with open(path, "rb") as f:
        data = f.read()
    try:
        doc = json.loads(data.decode("utf-8"))
        if doc["format"] not in (2, 3):
            raise ResultFileError(f"{path}: format が 2 か 3 でない: {doc['format']!r}。古い形式のファイルは読めないので、実験をやり直して作り直す")
        source = Source(
            path=path,
            sha256=hashlib.sha256(data).hexdigest(),
            name=_typed(doc["name"], str),
            seed_base=_typed(doc["seed_base"], int),
            provisional=_typed(doc["provisional"], bool),
        )
        games = [_parse_game(g, source) for g in doc["games"]]
    except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError) as e:
        raise ResultFileError(f"{path}: 結果ファイルとして読めない: {e!r}") from e
    return source, games


def _parse_game(g: dict, source: Source) -> Game:
    c = g["condition"]
    if c["boundary"] not in ("open", "periodic"):
        raise ValueError(f"boundary が open でも periodic でもない: {c['boundary']!r}")
    T = c["T"]
    if T is not None and (_typed(T, int) < 1):
        raise ValueError(f"T は 1 以上の整数か null: {T!r}")
    condition = Condition(d=_typed(c["d"], int), L=_typed(c["L"], int), boundary=c["boundary"], rho=float(c["rho"]), T=T)
    v = g["solver_version"]
    if _typed(v["compat"], int) < 1:
        raise ValueError(f"compat は 1 以上の整数: {v['compat']!r}")
    version = SolverVersion(
        version=_typed(v["version"], str),
        commit=None if v["commit"] is None else _typed(v["commit"], str),
        dirty=None if v["dirty"] is None else _typed(v["dirty"], bool),
        compat=v["compat"],
    )
    c_max = None if "error" in g else _parse_c_max(g["result"]["c_max"])
    return Game(condition, version, c_max, source)


def _parse_c_max(value) -> int | CMax:
    if isinstance(value, str):
        return CMax(value)
    if _typed(value, int) < 1:
        raise ValueError(f"c_max は 1 以上の整数か over_T か infinite: {value!r}")
    return value


def _typed(value, kind: type):
    # bool は int の部分型なので、int を求めるときに true/false を通さない
    if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
        raise TypeError(f"{kind.__name__} であるべき値: {value!r}")
    return value
