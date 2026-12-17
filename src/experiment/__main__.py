import argparse
import sys
from pathlib import Path

from .runner import run, snapshot
from .spec import SpecError
from .store import read_any, summary


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m experiment", description="ソルバーを繰り返し実行し、結果を保存する")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("run", help="実験を始める。途中まで進んだ実験なら続きから再開する")
    p.add_argument("spec", type=Path, help="実験の指定ファイル。拡張子を除いた名前が実験の名前になる")
    p.add_argument("--dir", type=Path, required=True, help="結果を置くフォルダ")
    p.add_argument("--workers", type=_positive_int, default=None, help="並列に解くプロセスの数（既定は CPU の数）")
    p.add_argument("--prior", type=Path, action="append", default=[],
                   help="bench/bench.py run の結果。同じ条件のゲームの時間を残り時間の見積もりに使う。何度でも指定できる")
    p = sub.add_parser("status", help="進捗と、条件ごとの C_max の値ごとのゲーム数を表示する")
    p.add_argument("path", type=Path, help="<名前>.jsonl か <名前>.json")
    p = sub.add_parser("snapshot", help="実行中・中断中の実験から暫定版 <名前>.provisional.json を書く")
    p.add_argument("path", type=Path, help="<名前>.jsonl")
    args = parser.parse_args(argv)

    if args.command == "run":
        try:
            run(args.spec, args.dir, args.workers, args.prior)
        except SpecError as e:
            sys.exit(f"エラー: {e}")
    elif args.command == "status":
        print(summary(*read_any(args.path)))
    else:
        out = snapshot(args.path)
        print(summary(*read_any(out)))
        print(f"{out} を書いた")


def _positive_int(text: str) -> int:
    n = int(text)
    if n < 1:
        raise argparse.ArgumentTypeError("1 以上の整数にする")
    return n


if __name__ == "__main__":
    main()
