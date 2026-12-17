"""python -m experiment run --prior で渡す、bench/bench.py run の結果のファイルを読む。
同じ条件のゲームの時間を、残り時間の見積もりの標本として最初から使うため。"""

import json
import platform
from pathlib import Path

from .spec import Condition, SpecError

BENCH_FORMAT = 1  # bench/bench.py の FORMAT


def read_prior(path: Path, conditions: list[Condition], version: dict) -> tuple[list[tuple[int, float]], str]:
    """path の bench の結果から、conditions と同じ条件のゲームの (条件の番号, 秒数) の列と、それを伝える1行を返す。

    版と互換番号が version と同じで、計測機の platform と processor がこの PC と同じ結果だけを使う。時間は版と計測機で大きく変わるため。
    解けたゲームはその秒数を使う。打ち切りのゲームは少なくともその秒数かかったので、最悪時間の下限としてその秒数を使う。
    エラーと飛ばしのゲームは使わない。"""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise SpecError(f"{path} を JSON として読めない: {e}") from e
    if not isinstance(data, dict) or data.get("format") != BENCH_FORMAT:
        return [], f"{path} は bench.py run の format {BENCH_FORMAT} の出力ではないので使わない"
    bench = data["solver_version"]
    if bench["version"] != version["version"]:
        return [], f"{path} は版 {bench['version']} の結果なので使わない"
    if bench["compat"] != version["compat"]:
        return [], f"{path} は互換番号 {bench['compat']} の結果なので使わない"
    machine = data["machine"]
    here = (platform.platform(), platform.processor())
    if (machine["platform"], machine["processor"]) != here:
        return [], f"{path} は別の計測機（{machine['platform']}、{machine['processor']}）の結果なので使わない"

    samples = []
    for spec, summary in zip(data["suite"]["configs"], data["summaries"]):
        key = (spec["d"], spec["L"], spec["periodic"], spec["rho"], spec["T"])
        for j, c in enumerate(conditions):
            if key == (c.d, c.L, c.periodic, c.rho, c.T):
                for g in data["games"][summary["config"]]:
                    seconds = g.get("seconds", g.get("timeout"))
                    if seconds is not None:
                        samples.append((j, seconds))
    if not samples:
        return [], f"{path} に同じ条件の使える記録がない"
    return samples, f"{path} から {len({j for j, _ in samples})} 条件 {len(samples)} ゲームを使う"
