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

```powershell
py -3.14 -m venv .venv
```

```powershell
.venv\Scripts\Activate.ps1
```

```powershell
python -m pip install -e ".[dev,analysis]"
```

`-e` を付けると、`src` の下のコードを書き換えたとき入れ直さずに反映される。`dev` は pytest、`analysis` は matplotlib を入れる。ソルバー本体は標準ライブラリだけで動く。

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

実行中は、進み具合の行（終わったゲーム数と割合、経過時間、エラーの数）の下に、実行中のゲームを1行ずつ、経過時間の長い順に出す。条件の全ゲームが終わったときとエラーが起きたときは、その上に1行ずつ出る。

```text
exp01  120/400 (30%)  経過 0:25:13  エラー 0
  [0] ゲーム 2  経過 12:05  k=3 完全推論  開けた 57/3441  地雷 0/655  変化なし 12:04
  [0] ゲーム 9  経過 0:41  k=8 コア探索 j=7  開けた 167/3441  地雷 6/655
```

`[0] ゲーム 2` は条件 0 のゲーム番号 2 を、`k=3` は今 R_3 を作っていることを表し、その後ろが計算の段階（伝播、ペア、コア探索 j=上限、完全推論）になる。R_∞ を求めているあいだは `R_∞` とだけ出る。段階と盤面（開けたマスと見つけた地雷の数）が 10 秒以上変わらないと「変化なし」とその時間が付く。変化なしの時間が経過時間とともに伸び続けるゲームは、1つの重い計算の中にいる。ときどき 0 に戻るゲームは、少しずつ進んでいる。ANSI のカーソル移動を使えない端末では、ゲームの行は出ない。出力をファイルに送ったときは、進み具合とゲームの行を 60 秒ごとに出す。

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

### 4. 結果を読む

`survival_*.png` の横軸は c、縦軸は S(c) = P(C_max > c) で、「C_max が c より大きいゲームの割合」を表す。1枚の図には、境界条件・ρ・T が同じ条件を d ごとに重ねる。点に付いた縦の線は 95% 信頼区間（Wilson 区間）で、ゲーム数 n が少ないほど長い。

例として、T = 4 の条件で 10 ゲームを解き、C_max が 1 のゲームが3つ、2 が4つ、3 が1つ、∞ が2つだったとする。

| c | C_max > c のゲーム | S(c) |
| --- | --- | --- |
| 0 | 10 | 1.0 |
| 1 | 7（2 が4つ、3 が1つ、∞ が2つ） | 0.7 |
| 2 | 3（3 が1つ、∞ が2つ） | 0.3 |
| 3 | 2（∞ が2つ） | 0.2 |
| 4 | 2 | 0.2 |

この表から、次の読み方ができる。

- C_max は 1 以上なので、S(0) はいつも 1 になる。
- S(c−1) − S(c) は、C_max がちょうど c のゲームの割合になる。例では S(1) − S(2) = 0.4 で、C_max = 2 のゲームが4割ある。
- 右端の S(T) は、T超と ∞ のゲームの割合の和になる。そのうちの ∞ の割合は `infeasible.csv` の推論不能率で見る。
- 曲線が上にある d ほど、大きい c まで解けないゲームが残っている。つまり、その d の盤面ほど一度に組み合わせる制約が多く必要で、難しい。2つの d の差を言えるのは、おおよそ信頼区間が重ならない c に限られる。

### ソルバーを直接使う

1ゲームだけ解くときや、保存した結果を再現するときは、Python からソルバーを呼ぶ。結果ファイルに保存したシードと条件を渡すと、同じゲームを解き直せる。

```python
from solver import solve

r = solve(d=2, L=64, periodic=False, rho=0.16, seed=12345, T=4)
print(r.c_max, r.alpha, r.seconds)
```

`r.c_max` は整数か、`CMax.OVER_T`（T超）か `CMax.INFINITE`（∞）。`T=None` を渡すと T = ∞ として全ての C_max を厳密に求める。

## 本番の実験の手順

学校の PC で本番の実験をするときは、次の順に進める。各コマンドの詳しい説明は上の「使い方」にある。

1. 最新の main を取り込む。

   ```powershell
   git switch main
   ```

   ```powershell
   git pull
   ```

2. 仮想環境を有効にし、ソルバーの版を確かめる。`dirty: False` で、`commit` が GitHub の main の最新のコミットと同じであることを見る。`dirty: True` のまま実験すると、そのゲームは版がすべて同じゲームとしか合算されない。

   ```powershell
   python -m solver.version
   ```

3. quick スイートで、ソルバーがこの PC で動くことと、1ゲームのおおよその時間を確かめる。約20秒かかる。

   ```powershell
   python bench\bench.py run --suite quick
   ```

4. 実験の指定ファイルを書き、実験を始める。実行中は、実行中のゲームが1行ずつ出る。1ゲームが長く終わらないときは、その行の「変化なし」の時間で、進んでいるかどうかを見分ける（見方は「2. 実験を実行する」）。

   ```powershell
   python -m experiment run specs\exp01.json --dir results
   ```

5. 別のターミナルで進み具合を見る。止めるときは Ctrl+C を押し、再開するときは手順4と同じコマンドを実行する。

   ```powershell
   python -m experiment status results\exp01.jsonl
   ```

6. 全ゲームが終わったら、`results\exp01.json` を分析する。

   ```powershell
   python -m analysis results\exp01.json --out analysis_out
   ```

## テスト

```powershell
python -m pytest
```

全部で約1分半かかる。テストの中身、互換番号と版番号の決まり、速度の測り方、PR を出す前の確認は [CONTRIBUTING.md](CONTRIBUTING.md) にある。

## 困ったとき

| 症状 | 原因と対処 |
| --- | --- |
| `Activate.ps1` を実行すると「スクリプトの実行が無効」と出る | PowerShell の実行ポリシーがスクリプトを止めている。`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` で自分のユーザーだけ許可するか、有効にせず `.venv\Scripts\python.exe -m ...` のように仮想環境の python を直接実行する |
| `python3` が見つからない | Windows の Python には `python3` コマンドがない。`python`（仮想環境の中）か `py -3.14`（仮想環境を作るとき）を使う |
| `py -3.14` が見つからない | その版の Python が入っていない。`py -0` で入っている版を確かめ、なければ python.org から入れる |
| `No module named solver` と出る | 仮想環境が有効になっていないか、`pip install -e ".[dev,analysis]"` をしていない |
| 実験を再開するとエラーになる | 指定ファイルを書き換えたか、結果ファイルの形式が古い。別の名前の指定ファイルで新しい実験として始める |
| 4D 周期境界や T = ∞ の条件が終わらない | この2つは1ゲームが数分から数十分かかることがある。条件ごとの時間は [bench/RESULTS.md](bench/RESULTS.md) を見て、ゲーム数を決める前に quick や `run --suite full` で測る。実行中のゲームの行の「変化なし」の時間が伸び続けていれば、そのゲームは1つの重い計算の中にいる |

## 文書

| ファイル | 中身 |
| --- | --- |
| [docs/requirements.md](docs/requirements.md) | ソルバー、実験プログラム、分析プログラムの要件 |
| [docs/solver-design.md](docs/solver-design.md) | ソルバーのデータの形とアルゴリズム、その理由 |
| [docs/results-format.md](docs/results-format.md) | 実験の指定ファイルと結果ファイルの形式、乱数シードの決め方 |
| [docs/decisions.md](docs/decisions.md) | 設計と進め方について決めたことと、その日付と理由 |
| [docs/speedup-log.md](docs/speedup-log.md) | 高速化で測った数字、効かなかった案、残った律速、答え合わせの方法 |
| [CONTRIBUTING.md](CONTRIBUTING.md) | 開発の決まり（PR 前の確認、互換番号、版番号、速度の測定） |
| [bench/RESULTS.md](bench/RESULTS.md) | 1ゲームを解く時間の測定結果と、3.5万ゲームにかかる時間の見積もり |
