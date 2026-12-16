# Minesweeper_solver

d次元（d = 2, 3, 4）のマインスイーパー盤面を推測なしの論理推論で解き、難易度 C_max の分布を調べる研究用プログラム。

C_max は、そのゲームを最後まで解くために、一度に組み合わせる必要がある制約の数の最大値。推論で解ききれないゲームは C_max = ∞、閾値 T を超えるが解けるゲームは「T超」とする。正確な定義は [docs/requirements.md](docs/requirements.md) の「ソルバー要件」の6節にある。

プログラムは次の3つからなり、上から順に使う。

| パッケージ | 役割 |
| --- | --- |
| `src/solver` | 盤面を1つ作って解き、C_max、最難所の位置、α、計算時間を返す |
| `src/experiment` | ソルバーを条件ごとに何ゲームも並列に実行し、結果をファイルに保存する |
| `src/analysis` | 結果ファイルから、C_max の分布の表（CSV）と図（PNG）を作る |

## 環境構築

Python 3.13 以上が必要。本番の学校のPCは 3.14、開発PCは 3.13 を使っている。以下のコマンドは PowerShell で、リポジトリのフォルダで実行する。

完全推論の一部は Cython で書いてあり、入れるときに C++ でビルドする。Windows では Visual Studio Build Tools の C++ コンパイラが要る。入っていなければ、次のコマンドで入れる。

```powershell
winget install --id Microsoft.VisualStudio.2022.BuildTools --override "--quiet --wait --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"
```

```powershell
py -3.14 -m venv .venv
```

```powershell
.venv\Scripts\Activate.ps1
```

```powershell
python -m pip install -e ".[dev,analysis]"
```

`-e` を付けると、`src` の下の `.py` を書き換えたとき入れ直さずに反映される。`src/solver/_cdcl.pyx` か `src/solver/_core.pyx` を書き換えたときは、同じコマンドで入れ直すとビルドし直される。`dev` は pytest、`analysis` は matplotlib を入れる。ソルバー本体は、ビルドした拡張モジュールのほかは標準ライブラリだけで動く。ビルドは PowerShell から実行する。Git Bash からは、環境変数 `ProgramFiles(x86)` が渡らずにコンパイラが見つからないことがある。

コンパイラのない PC（学校の PC など）で使うときは、コンパイラのある PC で wheel を作って持っていく。wheel はビルド済みの拡張モジュール（`.pyd`）を含む配布用のファイルで、入れる側ではビルドしない。その代わり、`.pyd` は作った PC と同じ Python のバージョン（3.14）と OS（Windows x64）でしか動かない。持っていく先で次のコマンドを実行し、`3.14.` で始まる版と `64bit` が出ることを先に確かめる。

```powershell
python -c "import sys, platform; print(sys.version); print(platform.architecture()[0])"
```

コンパイラのある PC で、リポジトリのフォルダから次を実行すると、`dist` に wheel ができる。

```powershell
python -m pip wheel . --no-deps -w dist
```

wheel に入るのは `src` の下のパッケージ（`solver`、`experiment`、`analysis`）だけで、実験の指定ファイルやテストは入らない。持っていく先にもリポジトリを `git clone` し、wheel は USB メモリなどで別に運んで、そのリポジトリの `dist` に置く（`dist` は git の管理外）。持っていく先では、リポジトリのフォルダで仮想環境を作って有効にしてから、wheel を入れる。`pip install -e` はビルドしようとして失敗するので実行しない。

```powershell
python -m pip install dist\solver-0.1.0-cp314-cp314-win_amd64.whl
```

分析でグラフを描くなら matplotlib も入れる。

```powershell
python -m pip install matplotlib
```

ソースを変えたら、wheel を作り直して入れ直す。版番号が同じ wheel は、`--force-reinstall` を付けないと入れ直されない。実行はリポジトリのフォルダから行う。`src` に移って実行すると、`.pyd` のない `src\solver` が先に読み込まれて失敗する。

以下のコマンドは、仮想環境を有効にした状態（プロンプトの先頭に `(.venv)` が出ている状態）で実行する。

## 使い方

### 1. 実験の指定ファイルを書く

1つの実験で解く条件とゲーム数を JSON で書く。ファイル名から `.json` を除いた部分が実験の名前になる。

```json
{
  "conditions": [
    {"d": 2, "L": 64, "boundary": "open",     "rho": 0.16, "T": 4,    "games": 1000},
    {"d": 3, "L": 16, "boundary": "open",     "rho": 0.16, "T": 4,    "games": 1000},
    {"d": 4, "L": 8,  "boundary": "periodic", "rho": 0.06, "T": null, "games": 200}
  ]
}
```

| キー | 値 |
| --- | --- |
| `d` | 次元 |
| `L` | 各辺の長さ。総マス数は L^d |
| `boundary` | `"open"`（端あり）か `"periodic"`（周期境界） |
| `rho` | 地雷密度。地雷数は ⌊L^d × rho⌋ |
| `T` | C_max を厳密に求める上限。1 以上の整数か、∞ を表す `null` |
| `games` | その条件で解くゲーム数 |

同じ条件を2回書くと、実験を始める前にエラーになる。条件やゲーム数を後から足すときは、別の名前の指定ファイルを作って新しい実験として始める。

### 2. 実験を実行する

```powershell
python -m experiment run specs\exp01.json --dir results
```

`results\exp01.jsonl` に、終わったゲームから1行ずつ結果が追記される。全ゲームが終わると `results\exp01.json` ができ、`.jsonl` は消える。`--workers 8` のように並列に解くプロセスの数を指定でき、省くと CPU の数になる。`--dir` には指定ファイルと別のフォルダを渡す。

途中で止めるときは Ctrl+C を押す。終わったゲームの結果は `.jsonl` に残っている。同じコマンドをもう一度実行すると、終わったゲームを飛ばして続きから再開する。PC の電源が落ちた場合も同じように再開できる。指定ファイルを書き換えてから再開しようとするとエラーになる。

実行中の様子は、別のターミナルで次のコマンドを実行すると見られる。進捗と、条件ごとの C_max の値ごとのゲーム数が表示される。

```powershell
python -m experiment status results\exp01.jsonl
```

中断中や実行中の実験を途中まで分析したいときは、暫定版を書き出す。`results\exp01.provisional.json` ができ、`.jsonl` はそのまま残る。

```powershell
python -m experiment snapshot results\exp01.jsonl
```

### 3. 結果を分析する

```powershell
python -m analysis results\exp01.json results\exp02.json --out analysis_out
```

結果ファイルは何個でも渡せる。`--out` には結果ファイルと別のフォルダを渡す。出力は次のとおり。

| ファイル | 中身 |
| --- | --- |
| `counts.csv` | 条件ごとの、C_max の値ごとのゲーム数 |
| `survival.csv` | 条件ごとの S(c) = P(C_max > c)（c = 0, 1, …, T）と 95% 信頼区間 |
| `infeasible.csv` | 条件ごとの推論不能率 P(C_max = ∞) と 95% 信頼区間、エラーになったゲーム数 |
| `sources.json` | 分析に使った結果ファイルの一覧と、各ファイルの SHA-256 |
| `survival_*.png` | 境界条件・ρ・T・ソルバーの互換番号が同じ条件について、d ごとの S(c) を重ねた図 |

集計は次の決まりで行う。

- 条件（d, L, 境界条件, ρ, T の組）が1つでも違うゲームは、同じ集計に入れない。
- 別の実験やソルバーの別の版の結果でも、条件とソルバーの互換番号が同じなら合算する。CSV の `solver_compat` 列に互換番号を、`solver_versions` 列に合算した版の一覧を出す。
- 未コミットの変更がある状態で実験したゲームと、コミットを取れなかったゲームは、記録した版（版番号、コミット、未コミットの変更の有無）がすべて同じゲームとだけ合算する。本番の実験はコミットしてから始める。
- 「T超」と ∞ のゲームは集計から除かない。S(c) では、どの c に対しても C_max > c に数える。
- ソルバーがエラーを出したゲームは n から除き、その数を `errors` 列に出す。
- 暫定版を含む集計は `provisional` 列が `true` になり、図のタイトルに「(provisional)」が付く。
- 同じ実験の完了版と暫定版を一緒に渡すと、同じゲームを二重に数えることになるのでエラーにする。
- CSV では T = ∞ を `inf` と書く。

### ソルバーを直接使う

1ゲームだけ解くときや、保存した結果を再現するときは、Python からソルバーを呼ぶ。結果ファイルに保存したシードと条件を渡すと、同じゲームを解き直せる。

```python
from solver import solve

r = solve(d=2, L=64, periodic=False, rho=0.16, seed=12345, T=4)
print(r.c_max, r.alpha, r.seconds)
```

`r.c_max` は整数か、`CMax.OVER_T`（T超）か `CMax.INFINITE`（∞）。`T=None` を渡すと T = ∞ として全ての C_max を厳密に求める。

## テスト

```powershell
python -m pytest
```

ソルバーのテストは、小さい盤面で、地雷配置の全列挙や制約の部分集合の総当たりと答えを突き合わせる。`tests/test_compat.py` は、固定した入力とシードに対する出力が `tests/compat_outputs.json` の記録と一致することを確かめる。出力が変わる変更を意図して入れたときは、`src/solver/__init__.py` の `COMPAT` を 1 増やしてから `python tests/record_compat.py` で記録し直す。速度だけを変える変更では `COMPAT` を変えない。分析のテストは、手で決めた小さな結果データで S(c) と信頼区間を手計算と比べる。全部で約1分かかる。

## 文書

| ファイル | 中身 |
| --- | --- |
| [docs/requirements.md](docs/requirements.md) | ソルバー、実験プログラム、分析プログラムの要件 |
| [docs/solver-design.md](docs/solver-design.md) | ソルバーのデータの形とアルゴリズム、その理由 |
| [docs/results-format.md](docs/results-format.md) | 実験の指定ファイルと結果ファイルの形式、乱数シードの決め方 |
| [bench/RESULTS.md](bench/RESULTS.md) | 1ゲームを解く時間の測定結果と、3.5万ゲームにかかる時間の見積もり |

速度の測定は `bench/bench_speed.py` で行う。使い方はファイルの先頭に書いてある。
