# 開発の決まり

ソルバー、実験プログラム、分析プログラムを変えるときの決まり。環境構築と使い方は [README.md](README.md) にある。以下のコマンドは、仮想環境を有効にした PowerShell で、リポジトリのフォルダで実行する。

## PR を出す前の確認

1. `python -m pytest` がすべて通る（「テスト」の節）。
2. ソルバーの出力が変わる変更なら、`COMPAT` を 1 増やし、`python tests/record_compat.py` で記録し直す（「互換番号」の節）。
3. `__version__` を上げ、`python -m solver.version --check` が OK になる（「版番号」の節）。
4. 速度を変える変更なら、変更前と変更後で quick スイートを続けて測り、`compare` の出力を PR の本文に貼る（「速度の測定」の節）。

## テスト

```powershell
python -m pytest
```

ソルバーのテストは、小さい盤面で、地雷配置の全列挙や制約の部分集合の総当たりと答えを突き合わせる。`tests/test_compat.py` は、固定した入力とシードに対する出力が `tests/compat_outputs.json` の記録と一致することを確かめる。分析のテストは、手で決めた小さな結果データで S(c) と信頼区間を手計算と比べる。全部で約1分半かかる。

## 互換番号

`src/solver/__init__.py` の `COMPAT` は、同じ入力とシードに対するソルバーの出力が変わる変更で 1 増やす。分析プログラムは、互換番号が同じ結果だけを合算する。出力が変わる変更を意図して入れたときは、`COMPAT` を 1 増やしてから次のコマンドで `tests/compat_outputs.json` を記録し直す。速度だけを変える変更では `COMPAT` を変えない。

```powershell
python tests/record_compat.py
```

## 版番号

版番号は `src/solver/__init__.py` の `__version__` に書く。git のタグは使わず、PR ごとに版番号を上げる。出力が変わる（`COMPAT` が上がる）PR と機能を足す PR では MINOR を 1 上げて PATCH を 0 に戻し、それ以外の PR（高速化、修正、文書）では PATCH を 1 上げる。実験と速度の測定の記録には、この版番号とコミットと互換番号が残る。

今の版は次のコマンドで表示する。

```powershell
python -m solver.version
```

PR を出す前に、次のコマンドで origin/main より版番号が上がっていることを確かめる。上がっていないときと、`COMPAT` が上がったのに MINOR が上がっていないときは、エラーを表示して終了コード 1 で終わる。

```powershell
python -m solver.version --check
```

## 速度の測定

速度の確認は、版のあいだで結果を比べられるように、すべて `bench/bench.py` で決まった設定の組（スイート）を測って行う。`quick` は 2D（各設定 100 ゲーム）、3D（20 ゲーム）、4D 端あり（10 ゲーム）で、開発 PC の5並行で約20秒かかる。`full` はそれに 4D 周期境界を足したもので、1ゲームの打ち切りを 1800 秒にしてある。結果は `bench\out\<版番号>+<コミット>-<スイート名>.json` に書かれる。

```powershell
python bench\bench.py run --suite quick
```

2つの版の結果は、同じ seed どうしで時間を比べる。互換番号、計測機、スイートが違うときと、互換番号が同じなのに C_max が違う seed があるときは警告が出る。

```powershell
python bench\bench.py compare bench\out\0.2.0+18eac0e-quick.json bench\out\0.2.1+1234567-quick.json
```

比べる2つの測定は、同じ PC で続けて行う。開発 PC で同じコードの quick を4回続けて測ったとき、2回目から4回目どうしの全体の B/A は 0.98 と 1.03 だったが、しばらく何もしていなかった後の1回目は2回目より約3割遅かった。測る前に一度 quick を流して結果を捨てると、この差が入りにくい。

ほかの使い方は `bench/bench.py` の先頭に書いてある。過去の測定結果は [bench/RESULTS.md](bench/RESULTS.md) にある。
