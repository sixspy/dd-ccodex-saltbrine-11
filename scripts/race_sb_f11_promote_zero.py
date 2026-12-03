#!/usr/bin/env python3
"""saltbrine-11 并发双请求脚本（升正互斥卡验收）。

规则：
- 铁闩传感器回执未确认闩落（含回执缺失/未到）→ 视作闩未落、灰布未揭，
  严禁预处理落笔，退出码非零。
- 闩已落 → 并发双发升正请求；恰好一成且正式栏恰增一行 → 退出码 0；
  双升正皆成（事故复现）或皆败 → 退出码非零。
"""
from __future__ import annotations

import argparse
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(description="saltbrine-11 升正互斥卡并发双请求验收")
    parser.add_argument("--db", default=None, help="SQLite 库路径（默认临时目录）")
    args = parser.parse_args()
    db_path = args.db or str(Path(tempfile.mkdtemp(prefix="sb-f11-race-")) / "race.db")

    from fastapi.testclient import TestClient

    import app as app_module
    from backend.store import SaltbrineStore, set_store

    store = SaltbrineStore(db_path)
    store.load_seed_file(ROOT / "fixtures" / "seed.json")
    set_store(store)

    with TestClient(app_module.app) as client:
        login = client.post(
            "/api/auth/login", json={"username": "salter", "password": "brine-demo"}
        )
        if login.status_code != 200:
            print("登录失败，无法验收")
            return 2
        client.headers.update({"X-Saltbrine-Token": login.json()["token"]})

        evap = client.post(
            "/api/evap/readings/manual",
            json={"pool_code": "ZF-RACE-S11", "brix_value": 20.8, "surface_temp_c": 31.0},
        )
        evap_id = evap.json()["item"]["id"]
        seal = client.post(
            "/api/seal/create", json={"evap_reading_id": evap_id, "witness": "race脚本"}
        )
        seal_id = seal.json()["item"]["id"]

        # 铁闩传感器回执：闩未落（含回执缺失）严禁预处理落笔
        receipt = client.get(f"/api/crystal/promote-receipt/{seal_id}")
        if receipt.status_code != 200 or not receipt.json().get("latch_fallen"):
            print(f"铁闩未落（回执 {receipt.status_code}），灰布未揭，严禁预处理落笔")
            return 3

        before = store.fetch_one(
            "SELECT COUNT(*) AS c FROM sb_crystal_grade WHERE brine_seal_id=? AND voided=0",
            (seal_id,),
        )["c"]

        barrier = threading.Barrier(2)

        def fire(grade_class: str):
            barrier.wait(timeout=10)
            return client.post(
                "/api/crystal/issue",
                json={
                    "brine_seal_id": seal_id,
                    "grade_class": grade_class,
                    "net_ton": 12,
                    "moisture_pct": 0.2,
                },
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = (pool.submit(fire, "优级"), pool.submit(fire, "一级"))
            results = [f.result() for f in futures]

        after = store.fetch_one(
            "SELECT COUNT(*) AS c FROM sb_crystal_grade WHERE brine_seal_id=? AND voided=0",
            (seal_id,),
        )["c"]
        ok = [r for r in results if r.status_code == 200]
        if len(ok) == 1 and after - before == 1:
            print("升正互斥卡生效：双请求仅一成正，正式区零滥写")
            return 0
        print(f"事故复现：双升正成功 {len(ok)} 笔，正式栏净增 {after - before} 行")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
