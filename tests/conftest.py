"""pytest 夹具。"""
from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.humidity_stub import get_humidity_stub
from backend.identity import IdentityService
from backend.refract_stub import get_refract_stub
from backend.store import SaltbrineStore, set_store
import app as app_module

ROOT = Path(__file__).resolve().parent.parent
SEED = ROOT / "fixtures" / "seed.json"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = tmp_path / "test.db"
    monkeypatch.setenv("SALTBRINE_DB", str(db_file))
    store = SaltbrineStore(str(db_file))
    store.load_seed_file(SEED)
    set_store(store)
    get_refract_stub().reset_for_tests()
    get_humidity_stub().reset_for_tests()
    IdentityService(store).clear_sessions_for_tests()
    with TestClient(app_module.app) as c:
        yield c, store


def login_writer(client: TestClient) -> str:
    r = client.post("/api/auth/login", json={"username": "salter", "password": "brine-demo"})
    assert r.status_code == 200
    token = r.json()["token"]
    client.headers.update({"X-Saltbrine-Token": token})
    return token


@pytest.fixture()
def wax_seal_unmelted_prewrite(client):
    """夹具「蜡封未熔预写正式栏」——复现 saltbrine-11 事故前提。

    预处理绕过卤度封存服务直接写库：封存行在册，但编年（sb_audit_trail）
    无蜡封熔滴记录，即蜡封未熔。此刻任何预写正式分级栏都必须整段失败。
    """
    _c, store = client
    evap_id = store.execute(
        """
        INSERT INTO sb_evap_reading(
            pool_code, sampled_at, brix_value, surface_temp_c,
            refract_source, operator_name, humidity_source
        ) VALUES ('ZF-F11','2025-12-03T00:00:00Z',21.0,30.0,'manual','预处理脚本','manual')
        """
    )
    seal_id = store.execute(
        """
        INSERT INTO sb_brine_seal(seal_code, evap_reading_id, sealed_at, sealed_brix, witness, status)
        VALUES ('SEAL-F11-UNMELTED', ?, '2025-12-03T01:00:00Z', 21.0, '预处理脚本', 'sealed')
        """,
        (evap_id,),
    )
    return seal_id