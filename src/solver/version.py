"""ソルバーの版を表示し、PR で版番号を上げたかを確かめる。

    python -m solver.version                       版番号、コミット、未コミットの変更の有無、互換番号を表示する
    python -m solver.version --check               origin/main より版番号が上がっているかを確かめる
    python -m solver.version --check --base main   比べる相手を変える

--check は、版番号が上がっていないか、COMPAT が上がったのに MINOR が上がっていないとき終了コード 1 で、
base を git で読めないとき終了コード 2 で終わる。
"""

import argparse
import re
import subprocess
import sys
from pathlib import Path

from . import COMPAT, __version__

REPO = Path(__file__).parent


def info() -> dict:
    try:
        commit = _git("rev-parse", "HEAD")
        dirty = _git("status", "--porcelain", "--untracked-files=no") != ""
    except (OSError, subprocess.CalledProcessError):
        commit = dirty = None
    return {"version": __version__, "commit": commit, "dirty": dirty, "compat": COMPAT}


def _git(*args: str) -> str:
    out = subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, encoding="utf-8", check=True)
    return out.stdout.strip()


def parse(version: str) -> tuple[int, int, int]:
    major, minor, patch = (int(x) for x in version.split("."))
    return major, minor, patch


def problems(version: str, compat: int, base_version: str, base_compat: int) -> list[str]:
    """PR の版番号が比べる相手（base）に対して規則を守っていなければ、その理由を返す。守っていれば空のリスト。"""
    v, b = parse(version), parse(base_version)
    found = []
    if v <= b:
        found.append(f"版番号 {version} が base の {base_version} より大きくない。PR ごとに版番号を上げる")
    if compat > base_compat and v[:2] <= b[:2]:
        found.append(f"COMPAT が {base_compat} から {compat} に上がったのに MINOR が上がっていない。出力が変わる PR では MINOR を上げる")
    return found


def read_base(base: str) -> tuple[str, int]:
    """base のコミットの版番号と COMPAT を読む。__version__ を足す前のコミットでは pyproject.toml の version を読む。"""
    init = _git("show", f"{base}:src/solver/__init__.py")
    compat = int(re.search(r"^COMPAT = (\d+)$", init, re.M).group(1))
    m = re.search(r'^__version__ = "([^"]+)"$', init, re.M)
    if m is None:
        m = re.search(r'^version = "([^"]+)"$', _git("show", f"{base}:pyproject.toml"), re.M)
    return m.group(1), compat


def check(base: str) -> int:
    try:
        base_version, base_compat = read_base(base)
    except subprocess.CalledProcessError as e:
        print(f"エラー: {base} のファイルを git で読めない。{e.stderr.strip()}", file=sys.stderr)
        return 2
    print(f"版番号  {base} {base_version} -> 今 {__version__}")
    if COMPAT == base_compat:
        print(f"COMPAT  {COMPAT} のまま")
    else:
        print(f"COMPAT  {base_compat} -> {COMPAT}")
    found = problems(__version__, COMPAT, base_version, base_compat)
    for p in found:
        print(f"エラー: {p}", file=sys.stderr)
    if not found:
        print("OK")
    return 1 if found else 0


def main() -> int:
    ap = argparse.ArgumentParser(prog="python -m solver.version")
    ap.add_argument("--check", action="store_true", help="base より版番号が上がっているかを確かめる")
    ap.add_argument("--base", default="origin/main", help="--check で比べるコミット（既定 origin/main）")
    args = ap.parse_args()
    if args.check:
        return check(args.base)
    for key, value in info().items():
        print(f"{key}: {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
