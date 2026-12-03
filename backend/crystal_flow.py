"""结晶出盐分级证。"""
from __future__ import annotations

import json
import secrets
from typing import Any, Dict, List, Optional

from backend.identity import OperatorProfile
from backend.mutex import ResourceMutex
from backend.policy import BrinePolicy, PolicyViolation
from backend.bindings import StoreBindingMixin
from backend.store import SaltbrineStore

# 升正互斥卡：同一封存快照的升正写路径只放一路
PROMOTE_MUTEX_NAME = "升正互斥卡"


def _cert_code() -> str:
    return "CERT-" + secrets.token_hex(4).upper()


class CrystalGradeFlow(StoreBindingMixin):
    def __init__(
        self,
        store: Optional[SaltbrineStore] = None,
        policy: Optional[BrinePolicy] = None,
        mutex: Optional[ResourceMutex] = None,
    ) -> None:
        super().__init__(store)
        self._policy_override = policy
        self._mutex_override = mutex

    @property
    def policy(self) -> BrinePolicy:
        if self._policy_override is not None:
            return self._policy_override
        return BrinePolicy(self.store)

    @property
    def mutex(self) -> ResourceMutex:
        if self._mutex_override is not None:
            return self._mutex_override
        return ResourceMutex(self.store)

    def list_certs(self, only_qualified: bool = False, limit: int = 60) -> List[Dict[str, Any]]:
        sql = """
            SELECT g.*, s.seal_code, s.sealed_brix
            FROM sb_crystal_grade g
            JOIN sb_brine_seal s ON s.id=g.brine_seal_id
            WHERE g.voided=0
        """
        params: List[Any] = []
        if only_qualified:
            sql += " AND g.qualified=1"
        sql += " ORDER BY g.issued_at DESC LIMIT ?"
        params.append(limit)
        return self.store.fetch_all(sql, tuple(params))

    def get_cert(self, cert_id: int) -> Optional[Dict[str, Any]]:
        return self.store.fetch_one(
            """
            SELECT g.*, s.seal_code, s.status AS seal_status
            FROM sb_crystal_grade g
            JOIN sb_brine_seal s ON s.id=g.brine_seal_id
            WHERE g.id=?
            """,
            (cert_id,),
        )

    @staticmethod
    def _chronicle_melt_drop(conn, brine_seal_id: int) -> Optional[Dict[str, Any]]:
        """编年中的蜡封熔滴记录（须含熔滴重量）；缺记即蜡封未熔。"""
        row = conn.execute(
            """
            SELECT detail_json FROM sb_audit_trail
            WHERE action='brine_seal' AND entity='brine_seal' AND entity_id=?
            ORDER BY id DESC LIMIT 1
            """,
            (brine_seal_id,),
        ).fetchone()
        if not row:
            return None
        try:
            detail = json.loads(row["detail_json"])
        except (TypeError, json.JSONDecodeError):
            return None
        if detail.get("wax_drop_weight") is None:
            return None
        return detail

    def promote_receipt(self, brine_seal_id: int) -> Dict[str, Any]:
        """铁闩传感器回执（只读）：闩是否已落，供升正条同窗展示与脚本验闩。"""
        seal = self.store.fetch_one(
            "SELECT id, seal_code, status, sealed_brix FROM sb_brine_seal WHERE id=?",
            (brine_seal_id,),
        )
        reasons: List[str] = []
        melt: Optional[Dict[str, Any]] = None
        if not seal:
            reasons.append("卤度快照不存在")
        else:
            if seal["status"] != "sealed":
                reasons.append("卤度快照未封存")
            melt = self._chronicle_melt_drop(self.store.connection(), brine_seal_id)
            if melt is None:
                reasons.append("蜡封熔滴未入编年，缺记禁升正")
        prior = self.store.fetch_one(
            "SELECT id FROM sb_crystal_grade WHERE brine_seal_id=? AND voided=0",
            (brine_seal_id,),
        )
        if prior:
            reasons.append("该封存快照已关联未作废分级证")
        return {
            "brine_seal_id": brine_seal_id,
            "mutex": PROMOTE_MUTEX_NAME,
            "seal_status": seal["status"] if seal else None,
            "melt_recorded": melt is not None,
            "wax_drop_weight": melt.get("wax_drop_weight") if melt else None,
            "latch_fallen": bool(seal) and not reasons,
            "reasons": reasons,
        }

    def issue_formal_grade(
        self,
        actor: OperatorProfile,
        brine_seal_id: int,
        grade_class: str,
        net_ton: float,
        moisture_pct: float,
    ) -> Dict[str, Any]:
        qualified = self.policy.evaluate_grade_quality(moisture_pct, net_ton, grade_class)
        if not qualified:
            raise PolicyViolation(
                "GRADE_QUALITY",
                "分级指标未达标，不能签发合格正式分级证",
            )
        # 升正互斥卡：同一快照只放一路升正；持卡者每次尝试一牌，防同人双升正
        holder = f"{actor.username}#{secrets.token_hex(3)}"
        lock_key = f"{PROMOTE_MUTEX_NAME}:{brine_seal_id}"
        if not self.mutex.acquire(lock_key, holder, ttl_seconds=15):
            raise PolicyViolation("PROMOTE_LOCKED", "升正互斥卡被占用，禁止重复升正")
        try:
            code = _cert_code()
            issued = self.store.now_iso()
            # 甲路径：闸口校验（闩落 = 已封存 + 编年熔滴含重量）与正式栏写入
            # 进入同一数据库事务；任何一环失败整段回滚，正式行零增。
            with self.store.transaction() as conn:
                seal = conn.execute(
                    "SELECT * FROM sb_brine_seal WHERE id=?",
                    (brine_seal_id,),
                ).fetchone()
                if not seal:
                    raise PolicyViolation("SEAL_MISSING", "卤度快照不存在")
                if seal["status"] != "sealed":
                    raise PolicyViolation("SEAL_NOT_SEALED", "未封存卤度快照禁止出正式分级证")
                if self._chronicle_melt_drop(conn, brine_seal_id) is None:
                    raise PolicyViolation("WAX_DROP_MISSING", "蜡封熔滴未入编年，缺记禁升正")
                prior = conn.execute(
                    """
                    SELECT id FROM sb_crystal_grade
                    WHERE brine_seal_id=? AND voided=0
                    """,
                    (brine_seal_id,),
                ).fetchone()
                if prior:
                    raise PolicyViolation("GRADE_DUP", "该封存快照已关联未作废分级证")
                cur = conn.execute(
                    """
                    INSERT INTO sb_crystal_grade(
                        cert_code, brine_seal_id, grade_class, net_ton, moisture_pct,
                        issued_at, issuer, qualified, voided
                    ) VALUES (?,?,?,?,?,?,?,1,0)
                    """,
                    (
                        code,
                        brine_seal_id,
                        grade_class,
                        net_ton,
                        moisture_pct,
                        issued,
                        actor.display_name,
                    ),
                )
                cid = int(cur.lastrowid or 0)
                self.store.audit_in(
                    conn,
                    "issue_grade",
                    "crystal_grade",
                    cid,
                    actor.username,
                    {"cert_code": code, "grade_class": grade_class, "net_ton": net_ton},
                )
            return self.get_cert(cid) or {}
        finally:
            self.mutex.release(lock_key, holder)

    def try_draft_without_seal(
        self,
        actor: OperatorProfile,
        brine_seal_id: int,
        grade_class: str,
        net_ton: float,
        moisture_pct: float,
    ) -> Dict[str, Any]:
        """仅用于前端演示被挡路径；绝不写入未封存快照的分级证。"""
        seal = self.store.fetch_one("SELECT status FROM sb_brine_seal WHERE id=?", (brine_seal_id,))
        if not seal:
            raise PolicyViolation("SEAL_MISSING", "快照不存在")
        if seal["status"] != "sealed":
            raise PolicyViolation("SEAL_NOT_SEALED", "未封存卤度快照禁止出正式分级证")
        return self.issue_formal_grade(actor, brine_seal_id, grade_class, net_ton, moisture_pct)

    def void_cert(self, actor: OperatorProfile, cert_id: int, reason: str) -> Dict[str, Any]:
        cert = self.get_cert(cert_id)
        if not cert:
            raise PolicyViolation("CERT_MISSING", "分级证不存在")
        mound = self.store.fetch_one("SELECT id FROM sb_salt_mound WHERE grade_cert_id=?", (cert_id,))
        if mound:
            raise PolicyViolation("CERT_HAS_MOUND", "已入库堆坨，禁止作废分级证")
        self.store.execute("UPDATE sb_crystal_grade SET voided=1, qualified=0 WHERE id=?", (cert_id,))
        self.store.audit("void_cert", "crystal_grade", cert_id, actor.username, {"reason": reason})
        return self.get_cert(cert_id) or {}