"""saltbrine-11 失败测甲（甲路径：升正前预写正式栏须同事务整段失败，正式行零增）。

夹具「蜡封未熔预写正式栏」复现事故：封存行越过了编年（蜡封熔滴未入编年，
即蜡封未熔），此时结晶分级服务预写正式分级栏必须整段失败、正式行零增。
"""
from __future__ import annotations

from conftest import login_writer


def test_prewrite_formal_column_fails_wholesale_when_wax_unmelted(client, wax_seal_unmelted_prewrite):
    c, store = client
    login_writer(c)
    seal_id = wax_seal_unmelted_prewrite
    before = store.fetch_one("SELECT COUNT(*) AS c FROM sb_crystal_grade")["c"]
    resp = c.post(
        "/api/crystal/issue",
        json={"brine_seal_id": seal_id, "grade_class": "一级", "net_ton": 10, "moisture_pct": 0.2},
    )
    assert resp.status_code == 409, (
        f"事故复现：蜡封未熔（编年无熔滴记录），"
        f"结晶分级服务预写正式分级栏成功（HTTP {resp.status_code}）"
    )
    assert resp.json()["detail"]["code"] == "WAX_DROP_MISSING"
    after = store.fetch_one("SELECT COUNT(*) AS c FROM sb_crystal_grade")["c"]
    assert after == before, "正式行零增被破坏：预处理落笔写进了正式分级栏"
