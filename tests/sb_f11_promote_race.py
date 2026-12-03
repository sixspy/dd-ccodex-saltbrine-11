"""saltbrine-11 争用失败测：升正互斥卡下双升正不得皆成。

同一封存快照并发双发升正请求，升正互斥卡须只放一路；
双升正皆成即事故，本测必须红。另验收并发双请求脚本
scripts/race_sb_f11_promote_zero.py 闩落时退出码为 0。
"""
from __future__ import annotations

import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from conftest import login_writer

ROOT = Path(__file__).resolve().parent.parent
RACE_SCRIPT = ROOT / "scripts" / "race_sb_f11_promote_zero.py"


def _seal_via_api(c) -> int:
    evap = c.post(
        "/api/evap/readings/manual",
        json={"pool_code": "ZF-RACE", "brix_value": 20.5, "surface_temp_c": 31.0},
    )
    assert evap.status_code == 200
    evap_id = evap.json()["item"]["id"]
    seal = c.post("/api/seal/create", json={"evap_reading_id": evap_id, "witness": "争用测"})
    assert seal.status_code == 200
    return seal.json()["item"]["id"]


def test_promote_mutex_card_double_promote_not_both_win(client, tmp_path):
    c, store = client
    login_writer(c)
    seal_id = _seal_via_api(c)

    barrier = threading.Barrier(2)

    def fire(grade_class: str):
        barrier.wait(timeout=10)
        return c.post(
            "/api/crystal/issue",
            json={
                "brine_seal_id": seal_id,
                "grade_class": grade_class,
                "net_ton": 12,
                "moisture_pct": 0.2,
            },
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_a = pool.submit(fire, "优级")
        fut_b = pool.submit(fire, "一级")
        results = [fut_a.result(), fut_b.result()]

    ok = [r for r in results if r.status_code == 200]
    rows = store.fetch_all(
        "SELECT id FROM sb_crystal_grade WHERE brine_seal_id=? AND voided=0",
        (seal_id,),
    )
    assert len(ok) == 1, (
        f"升正互斥卡失守：双升正皆成（{len(ok)} 笔成功，正式栏 {len(rows)} 行）"
    )
    assert len(rows) == 1, "正式栏须恰增一行"
    loser = [r for r in results if r.status_code != 200][0]
    assert loser.status_code == 409
    assert loser.json()["detail"]["code"] in {"PROMOTE_LOCKED", "GRADE_DUP"}

    # 并发双请求脚本：闩已落时验收通过，退出码须为 0
    proc = subprocess.run(
        [sys.executable, str(RACE_SCRIPT), "--db", str(tmp_path / "race.db")],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, (
        f"race 脚本退出码 {proc.returncode}\n{proc.stdout}\n{proc.stderr}"
    )
