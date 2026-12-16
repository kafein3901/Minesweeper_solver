"""拡張モジュール（Cython）の定義。ほかの設定は pyproject.toml にある。

    python -m pip install -e ".[dev,analysis]"   # 拡張モジュールもビルドする。.pyx を変えたあとも同じコマンドで入れ直す
"""

from Cython.Build import cythonize
from setuptools import setup

setup(ext_modules=cythonize(["src/solver/_cdcl.pyx", "src/solver/_core.pyx"]))
