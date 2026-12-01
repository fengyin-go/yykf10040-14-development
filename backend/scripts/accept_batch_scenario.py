#!/usr/bin/env python3
"""批次派单验收脚本：按任务规定的操作顺序驱动 HTTP API 并校验全部业务不变量。

用法：python3 scripts/accept_batch_scenario.py [BASE_URL]
默认 http://127.0.0.1:8000 （需先在 backend 目录启动 ./run.sh）。仅使用标准库。
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
failures: list[str] = []
checks = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global checks
    checks += 1
    mark = "PASS" if condition else "FAIL"
    print(f"[{mark}] {name}" + (f" -- {detail}" if detail and not condition else ""))
    if not condition:
        failures.append(f"{name}: {detail}")


def call(method: str, path: str, body: dict | None = None):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        f"{BASE}{path}", data=data, method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def must_ok(name: str, status: int, payload: dict) -> dict:
    ok = status == 200 and payload.get("ok") is True
    check(name, ok, f"http={status} payload={json.dumps(payload, ensure_ascii=False)[:400]}")
    return payload


BATCH_NO = "PC-20261201-LDX01-01"
ROUND_REF = "SAFE-20261201-LDX01"

print("== 0. 基线数据：一轮检查两项隐患、同一挂牌、他箱合格记录 ==")
_, rounds = call("GET", "/api/dispatch/rounds")
round_view = next((r for r in rounds["rounds"] if r["round_ref"] == ROUND_REF), None)
check("存在 S21/S22 所属轮次", round_view is not None)
codes = [h["hazard"]["隐患编号"] for h in round_view["hazards"]] if round_view else []
check("轮次含 S21、S22 两项", codes == ["S21", "S22"], str(codes))
groups = {h["hazard"].get("挂牌组") for h in round_view["hazards"]} if round_view else set()
check("两项共用同一断电挂牌 TAG-LDX-01", groups == {"TAG-LDX-01"}, str(groups))
check("基线闸门不可摘牌", round_view["gate"]["all_passed"] is False)
_, decoy = call("GET", "/api/test_report/4")
check("他箱 LDX-02 同日合格接地记录存在",
      decoy.get("登记编号") == "TEST-20261201-GND02" and "合格" in str(decoy.get("检测结果", "")),
      json.dumps(decoy, ensure_ascii=False)[:200])
_, tag1 = call("GET", "/api/power_tag/1")
check("TAG-LDX-01 基线为挂牌中", tag1.get("status") == "挂牌中", tag1.get("status"))

print("\n== 1. 批量派发 S21+S22，生成整改派单批次 ==")
status, resp = call("POST", "/api/dispatch/batches", {
    "batch_no": BATCH_NO,
    "safety_ref": ROUND_REF,
    "hazard_codes": ["S21", "S22"],
    "dispatcher": "王安全员",
    "due_date": "2026-12-02",
    "remark": "临电箱两项由同一断电挂牌保护，批量派发",
})
must_ok("批量派发成功", status, resp)
check("返回批次编号", resp.get("batch_no") == BATCH_NO, resp.get("batch_no"))
outcomes = {r["hazard_code"]: r for r in resp.get("results", [])}
check("S21/S22 均为新派发",
      outcomes.get("S21", {}).get("outcome") == "issued" and outcomes.get("S22", {}).get("outcome") == "issued",
      json.dumps(outcomes, ensure_ascii=False))
s21_id = outcomes["S21"]["order_id"]
s22_id = outcomes["S22"]["order_id"]
s21_no = outcomes["S21"]["order_no"]
s22_no = outcomes["S22"]["order_no"]
check("整改单编号按序生成 RECT-0004/RECT-0005",
      s21_no == "RECT-0004" and s22_no == "RECT-0005", f"{s21_no}/{s22_no}")

print("\n== 2. 只让 S21 办成：甲班接单并完成整改（送复核前） ==")
r = must_ok("甲班接走 S21", *call("POST", f"/api/dispatch/orders/{s21_id}/accept", {
    "team": "甲班", "operator": "甲班班长", "shift": "白班", "at": "2026-12-01 10:05:00"}))
check("S21 责任班组=甲班", r["order"].get("责任班组") == "甲班", r["order"].get("责任班组"))
check("S21 状态=整改中", r["order"].get("status") == "整改中", r["order"].get("status"))
r = must_ok("甲班完成 S21 整改送复核", *call("POST", f"/api/dispatch/orders/{s21_id}/complete", {
    "note": "更换进线破皮段电缆并做绝缘包扎，绝缘电阻复测合格",
    "operator": "甲班班长", "at": "2026-12-01 16:30:00"}))
check("S21 状态=待复核", r["order"].get("status") == "待复核", r["order"].get("status"))

print("\n== 3. 重复提交原整改派单批次（重送原批） ==")
status, resp2 = call("POST", "/api/dispatch/batches", {
    "batch_no": BATCH_NO,
    "safety_ref": ROUND_REF,
    "hazard_codes": ["S21", "S22"],
    "dispatcher": "王安全员",
    "due_date": "2026-12-02",
    "remark": "临电箱两项由同一断电挂牌保护，批量派发",
})
must_ok("重送原批成功", status, resp2)
check("识别为重复提交", resp2.get("resubmitted") is True)
kept = {r["hazard_code"]: r for r in resp2.get("results", [])}
check("S21 作为成功项保留原编号",
      kept.get("S21", {}).get("outcome") == "kept" and kept["S21"]["order_no"] == s21_no,
      json.dumps(kept.get("S21"), ensure_ascii=False))
check("S21 实际班组仍是甲班", kept["S21"].get("team") == "甲班", kept["S21"].get("team"))
check("S22 原单仍在且未被换号",
      kept.get("S22", {}).get("order_no") == s22_no and kept["S22"].get("team") == "",
      json.dumps(kept.get("S22"), ensure_ascii=False))
check("重送提示保留/补发语义", "保留成功项" in resp2.get("message", "") and "补发" in resp2.get("message", ""),
      resp2.get("message"))

print("\n== 4. 把还未领取的 S22 改派给乙班；甲班不能再领 S22 ==")
r = must_ok("安全员改派 S22 给乙班", *call("POST", f"/api/dispatch/orders/{s22_id}/reassign", {
    "team": "乙班", "operator": "王安全员", "at": "2026-12-01 17:00:00",
    "note": "乙班下个班次接续 S22 箱门接地"}))
check("S22 指定/责任班组=乙班",
      r["order"].get("指定班组") == "乙班" and r["order"].get("责任班组") == "乙班",
      f"{r['order'].get('指定班组')}/{r['order'].get('责任班组')}")
check("S22 改派后仍未接单（无接单时间）", not r["order"].get("接单时间"), r["order"].get("接单时间"))
status, claim = call("POST", f"/api/dispatch/orders/{s22_id}/accept", {"team": "甲班"})
check("改派生效后甲班领取 S22 被拒",
      status == 200 and claim.get("ok") is False and "乙班" in claim.get("message", ""),
      json.dumps(claim, ensure_ascii=False)[:300])
_, s22_row = call("GET", f"/api/rectify/{s22_id}")
check("被拒后 S22 仍无接单时间、班组为乙班",
      not s22_row.get("接单时间") and s22_row.get("责任班组") == "乙班",
      json.dumps({k: s22_row.get(k) for k in ("接单时间", "责任班组", "指定班组", "status")}, ensure_ascii=False))
_, s21_row_before = call("GET", f"/api/rectify/{s21_id}")
check("原来的 S21 未被重开（仍待复核、编号不变）",
      s21_row_before.get("登记编号") == s21_no and s21_row_before.get("status") == "待复核"
      and s21_row_before.get("责任班组") == "甲班",
      json.dumps({k: s21_row_before.get(k) for k in ("登记编号", "status", "责任班组")}, ensure_ascii=False))

print("\n== 5. 先确认 S21 的真实复核结论 ==")
r = must_ok("安全员记录 S21 复核通过", *call("POST", f"/api/dispatch/orders/{s21_id}/review", {
    "result": "通过", "reviewer": "王安全员", "at": "2026-12-01 18:10:00",
    "note": "进线处理规范，绝缘复测合格，同意通过"}))
check("S21 状态=复核通过", r["order"].get("status") == "复核通过", r["order"].get("status"))
s21_passed_at = r["order"].get("复核通过时间")
check("S21 通过时点已记录", s21_passed_at == "2026-12-01 18:10:00", str(s21_passed_at))
check("复核闸门已通过 1/2", r.get("gate", {}).get("passed_count") == 1
      and r.get("gate", {}).get("all_passed") is False)
_, s21_verified = call("GET", f"/api/rectify/{s21_id}")
check("甲班可按原号查到 S21 真实结论",
      s21_verified.get("登记编号") == s21_no and s21_verified.get("复核结果") == "通过"
      and s21_verified.get("复核人") == "王安全员",
      json.dumps({k: s21_verified.get(k) for k in ("登记编号", "复核结果", "复核人", "复核通过时间")}, ensure_ascii=False))

print("\n== 6. 隔一班从原批次提出摘牌：S21 可结清，本箱仍不能恢复用电 ==")
status, treq = call("POST", f"/api/dispatch/batches/{BATCH_NO}/tag-request", {
    "operator": "王安全员", "shift": "次日早班（隔一班）", "at": "2026-12-02 08:20:00",
    "note": "甲班追问 S21 结论，安全员申请摘除 LDX-01 挂牌"})
check("摘牌申请被暂缓（ok=False）", status == 200 and treq.get("ok") is False,
      json.dumps(treq, ensure_ascii=False)[:400])
gate = treq.get("gate", {})
check("阻塞原因指向 S22 未复核",
      any("S22" in b for b in gate.get("blockers", [])), str(gate.get("blockers")))
check("S21 可单独结清（can_settle）",
      gate.get("settlement", {}).get("S21", {}).get("can_settle") is True,
      json.dumps(gate.get("settlement"), ensure_ascii=False))
check("S22 不可结清", gate.get("settlement", {}).get("S22", {}).get("can_settle") is False)
check("闸门判定不可摘牌", gate.get("can_release_tag") is False and gate.get("releasable_codes") == [])
check("他箱合格记录被列为范围外、不能替 S22 放行",
      any(r.get("report_no") == "TEST-20261201-GND02" for r in gate.get("out_of_scope_records", [])),
      json.dumps(gate.get("out_of_scope_records"), ensure_ascii=False)[:300])
status, rel_blocked = call("POST", f"/api/dispatch/batches/{BATCH_NO}/tag-release",
                          {"operator": "王安全员", "at": "2026-12-02 08:25:00"})
check("直接发摘牌许可同样被硬闸门拒绝", rel_blocked.get("ok") is False and "S22" in rel_blocked.get("message", ""),
      rel_blocked.get("message"))
_, batch_view = call("GET", f"/api/dispatch/batches/{BATCH_NO}")
sync = batch_view.get("safety_sync") or {}
check("逐项结论已同步到安全检查",
      any(i["隐患编号"] == "S21" and i["复核结论"] == "通过" for i in sync.get("逐项结论", [])),
      json.dumps(sync, ensure_ascii=False)[:400])
check("同步的当前可摘牌范围为空、不可恢复用电",
      sync.get("可摘牌范围") == [] and sync.get("可恢复用电") is False,
      json.dumps({k: sync.get(k) for k in ("可摘牌范围", "可恢复用电")}, ensure_ascii=False))
_, safety4 = call("GET", f"/api/safety/{4}")
check("安全检查记录携带批次派单同步快照", bool(safety4.get("派单同步")), "派单同步缺失")

r = must_ok("甲班逐条结清 S21（不等待 S22）", *call("POST", f"/api/dispatch/orders/{s21_id}/settle", {
    "operator": "甲班班长", "at": "2026-12-02 08:30:00"}))
check("S21 已结清", r["order"].get("status") == "已结清", r["order"].get("status"))
_, batch_view2 = call("GET", f"/api/dispatch/batches/{BATCH_NO}")
check("批次整体仍未闭环（须等本箱两项）",
      batch_view2["batch"].get("批次状态") != "已闭环", batch_view2["batch"].get("批次状态"))

print("\n== 7. 乙班按原 S22 办完：接单、整改、复核通过 ==")
r = must_ok("乙班按原单接 S22", *call("POST", f"/api/dispatch/orders/{s22_id}/accept", {
    "team": "乙班", "operator": "乙班班长", "shift": "次日班", "at": "2026-12-02 09:00:00"}))
check("S22 接单班组=乙班且沿用原编号",
      r["order"].get("责任班组") == "乙班" and r["order"].get("登记编号") == s22_no,
      f"{r['order'].get('责任班组')} {r['order'].get('登记编号')}")
r = must_ok("乙班完成 S22 整改", *call("POST", f"/api/dispatch/orders/{s22_id}/complete", {
    "note": "恢复箱门保护接地跨接线，实测接地电阻 2.1Ω",
    "operator": "乙班班长", "at": "2026-12-02 15:40:00"}))
check("S22 状态=待复核", r["order"].get("status") == "待复核")
r = must_ok("安全员记录 S22 复核通过", *call("POST", f"/api/dispatch/orders/{s22_id}/review", {
    "result": "通过", "reviewer": "王安全员", "at": "2026-12-02 16:20:00",
    "note": "接地连接可靠，电阻合格，同意通过"}))
check("S22 状态=复核通过", r["order"].get("status") == "复核通过")
check("两项全部通过、闸门开放",
      r.get("gate", {}).get("all_passed") is True and r.get("gate", {}).get("releasable_codes") == ["S21", "S22"],
      json.dumps(r.get("gate", {}).get("releasable_codes"), ensure_ascii=False))

print("\n== 8. 安全员可以摘牌、恢复用电 ==")
r = must_ok("安全员发出摘牌恢复用电许可", *call("POST", f"/api/dispatch/batches/{BATCH_NO}/tag-release", {
    "operator": "王安全员", "at": "2026-12-02 16:30:00"}))
check("许可编号返回", bool(r.get("permit", {}).get("许可编号")), json.dumps(r.get("permit"), ensure_ascii=False))
_, tag_after = call("GET", "/api/power_tag/1")
check("TAG-LDX-01 状态=已摘牌", tag_after.get("status") == "已摘牌", tag_after.get("status"))
check("摘牌许可人=王安全员", tag_after.get("许可人") == "王安全员", tag_after.get("许可人"))
check("摘牌时间已记录", tag_after.get("摘牌时间") == "2026-12-02 16:30:00", tag_after.get("摘牌时间"))
_, safety_final = call("GET", f"/api/safety/{4}")
fsync = safety_final.get("派单同步") or {}
check("安全检查同步：可恢复用电=True、可摘牌范围=[S21,S22]",
      fsync.get("可恢复用电") is True and fsync.get("可摘牌范围") == ["S21", "S22"],
      json.dumps({k: fsync.get(k) for k in ("可恢复用电", "可摘牌范围")}, ensure_ascii=False))
_, batches = call("GET", "/api/dispatch_batch?size=200")
check("派单批次台账含原批次且状态已闭环",
      any(b.get("批次编号") == BATCH_NO and b.get("status") == "已闭环" for b in batches["items"]),
      json.dumps([(b.get("批次编号"), b.get("status")) for b in batches["items"]], ensure_ascii=False))

print("\n== 9. 终态追查：S21 原编号、班组、通过时点仍在；无重复有效单 ==")
_, s21_final = call("GET", f"/api/rectify/{s21_id}")
check("S21 原编号不变", s21_final.get("登记编号") == s21_no, f"{s21_final.get('登记编号')} != {s21_no}")
check("S21 班组仍是甲班", s21_final.get("责任班组") == "甲班", s21_final.get("责任班组"))
check("S21 通过时点仍是 2026-12-01 18:10:00",
      s21_final.get("复核通过时间") == s21_passed_at == "2026-12-01 18:10:00",
      f"{s21_final.get('复核通过时间')} vs {s21_passed_at}")
check("S21 终态=已结清", s21_final.get("status") == "已结清", s21_final.get("status"))
_, rects = call("GET", "/api/rectify?size=200")
valid_s21 = [o for o in rects["items"] if o.get("隐患编号") == "S21" and o.get("status") != "已撤回"]
valid_s22 = [o for o in rects["items"] if o.get("隐患编号") == "S22" and o.get("status") != "已撤回"]
check("S21 本轮只有一张有效整改单", len(valid_s21) == 1, f"count={len(valid_s21)}")
check("S22 本轮只有一张有效整改单", len(valid_s22) == 1, f"count={len(valid_s22)}")
_, final_batch = call("GET", f"/api/dispatch/batches/{BATCH_NO}")
s21_item = next(i for i in final_batch["items"] if i["hazard_code"] == "S21")
check("批次视图中 S21 原号/甲班/通过时点一致",
      s21_item["order_no"] == s21_no and s21_item["team"] == "甲班"
      and s21_item["passed_at"] == "2026-12-01 18:10:00",
      json.dumps(s21_item, ensure_ascii=False)[:400])

print(f"\n==== 验收结果：{checks - len(failures)}/{checks} 项通过 ====")
if failures:
    print("失败项：")
    for f in failures:
        print(" -", f)
    sys.exit(1)
print("全部业务不变量校验通过。")
