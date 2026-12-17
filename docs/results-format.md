# 実験の指定と結果ファイルの形式

要件は [requirements.md](requirements.md) の「実験プログラム要件」と「分析プログラム要件」にある。この文書は、実験プログラム（`src/experiment`）が読む指定ファイルと書く結果ファイルの形を決める。分析プログラム（`src/analysis`）はこの形だけを前提にする。

ファイルはすべて BOM なしの UTF-8 で読み書きする。

結果ファイルの形式の番号は `format` に書く。今の形式は 3 で、ファイルの形は形式 2 と同じ。形式 3 の `.jsonl` は、複数の実行が下の「実行中に使うほかのファイル」のロックを使って書く。形式 2 しか再開しない古い版の実行がロックを使わずに加わらないよう、番号を分けた。実験プログラムは形式 2 の `.jsonl` を再開するとき、ヘッダの `format` を 3 に書き換える。分析プログラムは形式 2 と 3 を読む。形式 1 は互換番号 `compat` を記録しない。分析プログラムは形式 1 のファイルを読まず、実験プログラムは形式 1 の `.jsonl` を再開しないので、別の名前の実験として始め直す。

## 実験の指定ファイル

実験1つ分の指定。ファイル名から拡張子を除いた部分を実験の名前にする（`exp01.json` なら `exp01`）。

```json
{
  "conditions": [
    {"d": 2, "L": 64, "boundary": "open", "rho": 0.16, "T": 4, "games": 1000},
    {"d": 4, "L": 8, "boundary": "periodic", "rho": 0.06, "T": null, "games": 200}
  ]
}
```

- `boundary` は `"open"`（端あり）か `"periodic"`（周期境界）。
- `T` は 1 以上の整数か、∞ を表す `null`。
- `games` は 1 以上の整数。
- 同じ条件（`d, L, boundary, rho, T` の組）を2回書いたら、実験を始める前にエラーにする。

## 条件とゲームの番号

- 条件番号 `j` は `conditions` の中の位置（0 から）。
- ゲーム番号 `i` は条件の中の通し番号（0 から `games − 1`）。
- 実験の中での通し番号 `g` は、条件番号の小さい順、ゲーム番号の小さい順に数えた位置（0 から）。

## 乱数シード

実験を始めるとき、64 ビットの乱数 `seed_base` を `secrets.randbits(64)` で1回だけ作る。ゲーム `g` のシードは `seed_base * 2**32 + g` とする。同じ実験の中ではシードは必ず異なり、別の実験とは `seed_base` が一致したときだけ重なる（2つの実験で確率 2⁻⁶⁴）。

ゲームの再現は、保存した条件とシードを `solver.solve(d, L, boundary == "periodic", rho, seed, T)` に渡せばよい。

## 実行中のファイル：`<名前>.jsonl`（正本）

1行に1つの JSON オブジェクトを書く。1行目はヘッダ、2行目以降はゲーム1つずつで、ゲームの行は終わった順に追記する。

ヘッダ：

```json
{"type": "experiment", "format": 3, "name": "exp01", "created": "2026-12-16T10:00:00+09:00", "seed_base": 1234567890123456789, "spec": {"conditions": [...]}}
```

ゲーム（正常に解けた場合）：

```json
{"type": "game", "condition_index": 0, "game_index": 5, "seed": 5302428712241725445, "solver_version": {"version": "0.1.0", "commit": "737c296...", "dirty": false, "compat": 1}, "result": {"c_max": 3, "hardest": [12, 40], "alpha": 1.0, "seconds": 0.031}}
```

ゲーム（ソルバーがエラーを出した場合）：

```json
{"type": "game", "condition_index": 0, "game_index": 6, "seed": 5302428712241725446, "solver_version": {...}, "error": {"type": "SafetyViolation", "message": "...", "traceback": "..."}}
```

- `c_max` は 1 以上の整数、`"over_T"`（T超）、`"infinite"`（∞）のどれか。
- `hardest` は最難所のマスの番号を小さい順に並べたもの。マスの番号と座標の対応は `solver.geometry(d, L, periodic).coords(cell)` で求める。
- `solver_version` はゲームごとに記録する。`version` は `solver.__version__` の版番号、`commit` はソルバーのリポジトリの HEAD のコミット（取れなければ `null`）、`dirty` は作業ツリーに未コミットの変更があったか（取れなければ `null`）、`compat` はソルバーの互換番号 `solver.COMPAT`（1 以上の整数）。
- ゲームの行に条件そのものは書かない。条件はヘッダの `spec` の `condition_index` 番目にある。
- `solver_version` は、そのゲームを解いたワーカーのプロセスで求める。実行の途中でリポジトリのファイルが置き換わると、同じ実行の中でもゲームによって版が違うことがある。

## 実行中に使うほかのファイル

同じ実験は、複数の実行（ターミナル）が同時に進められる。そのために、`<名前>.jsonl` と同じフォルダに次のファイルを置く。どれも実験が終わると消える。

- `<名前>.lock` は空のファイル。その先頭1バイトの排他ロック（Windows では `msvcrt.locking`、ほかでは `fcntl.flock`）を実験のロックとする。`.jsonl` への追記、書きかけの最後の行の切り捨て、下の2つのファイルの読み書きは、すべてこのロックを持って行う。
- `<名前>.claims/<j>-<i>` は、条件 `j` のゲーム `i` を解いている実行の印。中身は空で、解いている実行がファイルを開いて排他ロックを持ち続ける。実行が解き終えると、ゲームの行を追記してから印を消す。実行のプロセスが死ぬと OS がロックを外すので、ロックを取れる印は死んだ実行の跡で、ゲームが終わっていなければ別の実行が引き継いで解き直し、終わっていれば消す。
- `<名前>.workers` は、すべての実行を合わせて並列に解くゲームの数を、10進の整数1つで書いたテキスト。ないときは CPU の数とする。`python -m experiment run --workers` と `python -m experiment workers` が書き、各実行が1秒ごとに読む。

`.jsonl` への追記はすべてロックの中で行うので、改行で終わらない最後の行は、書いている途中で死んだ実行が残したもの。次にロックを取った実行がそれを切り捨てる。

## 完了版と暫定版：`<名前>.json`、`<名前>.provisional.json`

全ゲームが終わったら `<名前>.json` を書き、`<名前>.jsonl` を消す。中断中の実験からは、`<名前>.jsonl` を残したまま暫定版 `<名前>.provisional.json` を書ける。どちらも同じ形をしている。

```json
{
  "format": 3,
  "name": "exp01",
  "created": "...",
  "seed_base": 1234567890123456789,
  "spec": {"conditions": [...]},
  "provisional": false,
  "completed_games": 1200,
  "total_games": 1200,
  "games": [
    {"condition": {"d": 2, "L": 64, "boundary": "open", "rho": 0.16, "T": 4}, "condition_index": 0, "game_index": 0, "seed": ..., "solver_version": {...}, "result": {...}}
  ]
}
```

- `games` は `(condition_index, game_index)` の順に並べる。同じ `.jsonl` からは同じ JSON ができる。
- 各ゲームには、ヘッダの `spec` から引いた条件 `condition`（`games` を除いたもの）を付ける。
- `completed_games` は `games` の要素数で、エラーのゲームも含む。
