"""saltbrine-11 失败测乙：结晶分级页升正条不得误显已落库假绿。

铁闩落下前分级栏须盖灰布；铁闩传感器回执与升正条同窗，回执未到写口灰；
升正条只在闩落且服务端确认后显示已落库，严禁未验闩即宣告的假绿。
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CRYSTAL_HTML = ROOT / "frontend" / "crystal.html"
APP_JS = ROOT / "frontend" / "assets" / "app.js"


def test_promote_bar_no_false_green_before_latch_receipt():
    html = CRYSTAL_HTML.read_text(encoding="utf-8")
    js = APP_JS.read_text(encoding="utf-8")

    # 升正条与铁闩传感器回执同窗
    assert 'id="sb-promote-bar"' in html, "结晶分级页缺升正条，铁闩回执无窗可同"

    # 铁闩落下前分级栏须盖灰布：升正写口默认禁用
    assert 'id="sb-grade-form"' in html
    form_tail = html.split('id="sb-grade-form"', 1)[1]
    assert "disabled" in form_tail, "灰布未盖：升正写口默认可写，预处理可趁闩未落落笔"

    # 页面须接铁闩传感器回执，并据 latch_fallen 揭布/盖布
    assert "/api/crystal/promote-receipt/" in js, "页面未接铁闩传感器回执"
    assert "latch_fallen" in js, "页面未按闩态门控写口"
    assert "setGradeWritePortEnabled" in js, "页面缺灰布盖揭开关"

    # 已落库只许真绿：旧的未验闩即宣告签发的假绿文案必须移除
    assert "已落库" in js, "升正条缺已落库真绿态"
    assert "正式分级证已签发" not in js, "升正条误显已落库假绿：未验闩即宣告签发"
