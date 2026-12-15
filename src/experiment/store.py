import json
import os
from pathlib import Path
from typing import TextIO

from .spec import parse_spec


def read_log(path: Path) -> tuple[dict, list[dict], int]:
    """<名前>.jsonl を読み、(ヘッダ, ゲームの行, 改行で終わる部分のバイト数) を返す。

    書き込みの途中で止まった最後の行（改行で終わっていない行）は読まない。
    """
    data = path.read_bytes()
    end = data.rfind(b"\n") + 1
    header, *games = (json.loads(line) for line in data[:end].decode("utf-8").splitlines())
    return header, games, end


def read_any(path: Path) -> tuple[dict, list[dict]]:
    """.jsonl でも完了版・暫定版の .json でも、(name と spec を持つ辞書, ゲームの一覧) を返す。"""
    if path.suffix == ".jsonl":
        header, games, _ = read_log(path)
        return header, games
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)
    return doc, doc["games"]


def append(log: TextIO, record: dict) -> None:
    log.write(json.dumps(record, ensure_ascii=False) + "\n")
    log.flush()
    os.fsync(log.fileno())


def write_new_log(path: Path, header: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        append(f, header)
    os.replace(tmp, path)


def write_json(path: Path, doc: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(doc, f, ensure_ascii=False)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def document(header: dict, games: list[dict], provisional: bool) -> dict:
    """ヘッダとゲームの行から、完了版・暫定版の JSON の中身を作る。"""
    conditions = header["spec"]["conditions"]
    by_key = {(g["condition_index"], g["game_index"]): g for g in games}
    out = []
    for key in sorted(by_key):
        condition = {k: v for k, v in conditions[key[0]].items() if k != "games"}
        out.append({"condition": condition, **{k: v for k, v in by_key[key].items() if k != "type"}})
    return {
        "format": header["format"],
        "name": header["name"],
        "created": header["created"],
        "seed_base": header["seed_base"],
        "spec": header["spec"],
        "provisional": provisional,
        "completed_games": len(out),
        "total_games": sum(c["games"] for c in conditions),
        "games": out,
    }


def summary(header: dict, games: list[dict]) -> str:
    """終わったゲーム数と、条件ごとの C_max の値ごとのゲーム数。"""
    entries = parse_spec(header["spec"])
    counts: list[dict[int | str, int]] = [{} for _ in entries]
    for g in games:
        value = g["result"]["c_max"] if "result" in g else "error"
        c = counts[g["condition_index"]]
        c[value] = c.get(value, 0) + 1
    total = sum(n for _, n in entries)
    lines = [f"{header['name']}: {len(games)}/{total} ゲーム終了{'（暫定版）' if header.get('provisional') else ''}"]
    for j, ((cond, n), c) in enumerate(zip(entries, counts)):
        values = [f"{v}:{c[v]}" for v in sorted(c, key=_value_order)]
        lines.append("  ".join([f"  [{j}] {cond.label()}: {sum(c.values())}/{n}", *values]))
    return "\n".join(lines)


def _value_order(v: int | str) -> tuple[int, int]:
    return (0, v) if isinstance(v, int) else (1, ["over_T", "infinite", "error"].index(v))
