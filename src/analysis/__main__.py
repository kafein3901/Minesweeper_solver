"""python -m analysis FILE.json [FILE.json ...] --out OUTDIR"""

import argparse
import sys
from pathlib import Path

from .load import ResultFileError, load_results
from .plot import plot_figures
from .report import format_summary, write_tables
from .stats import summarize


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m analysis", description="結果ファイルから C_max の分布の表と図を作る")
    parser.add_argument("files", nargs="+", help="実験プログラムが書いた <名前>.json か <名前>.provisional.json")
    parser.add_argument("--out", required=True, help="表と図を書き出すディレクトリ（なければ作る）")
    args = parser.parse_args(argv)

    out = Path(args.out)
    # 出力のファイル名（sources.json など）が結果ファイルの名前と重なると、結果ファイルを上書きしてしまう
    if any(Path(f).resolve().parent == out.resolve() for f in args.files):
        print(f"error: --out に結果ファイルと同じディレクトリは指定できない: {out}", file=sys.stderr)
        return 2
    try:
        sources, games = load_results(args.files)
    except (OSError, ResultFileError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    groups = summarize(games)
    out.mkdir(parents=True, exist_ok=True)
    write_tables(groups, sources, out)
    for path in plot_figures(groups, out):
        print(f"wrote {path}")
    print(format_summary(groups))
    return 0


if __name__ == "__main__":
    sys.exit(main())
