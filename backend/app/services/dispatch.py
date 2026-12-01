"""检查批次派单领域服务。

把一轮安全检查中的多个隐患批量派发为一张「整改派单批次」，批次下每条隐患对应一张
整改记录（rectify），班组逐条接单、逐条记录复核；同箱同挂牌组的所有隐患均复核通过后，
才允许发出摘牌、恢复用电许可。

关键不变量：
- 同一安全检查轮次、同一隐患编号只有一张有效整改单（撤回单除外）；
- 重复提交同一批次编号时，已成功项保留原整改单编号与实际班组，只补发缺失项；
- 未领取的条目才能改派；改派后指定班组外的班组不能接单，已接单的原单不重开；
- 摘牌放行范围严格限定同一挂牌组（同一临电箱）本轮隐患，其他箱的合格记录不参与判定。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

BATCH_MODULE = "dispatch_batch"
ORDER_MODULE = "rectify"
HAZARD_MODULE = "safety_hazard"
SAFETY_MODULE = "safety"
TAG_MODULE = "power_tag"
REPORT_MODULE = "test_report"

TX_MODULES = [BATCH_MODULE, ORDER_MODULE, HAZARD_MODULE, SAFETY_MODULE, TAG_MODULE]

ORDER_PENDING = "待接单"
ORDER_DOING = "整改中"
ORDER_REVIEW = "待复核"
ORDER_PASS = "复核通过"
ORDER_FAIL = "复核不通过"
ORDER_SETTLED = "已结清"
ORDER_VOID = "已撤回"
PASSED_STATUSES = {ORDER_PASS, ORDER_SETTLED}

BATCH_CREATED = "已派发"
BATCH_DOING = "整改中"
BATCH_REVIEW = "待复核"
BATCH_CLOSED = "已闭环"
BATCH_VOID = "已撤回"

REVIEW_PASS_WORDS = {"通过", "合格", "pass", "passed", "ok", "true", "1"}
REVIEW_FAIL_WORDS = {"不通过", "不合格", "未通过", "fail", "failed", "false", "0"}


def now_text(at: str | None = None) -> str:
    text = str(at).strip() if at else ""
    return text or datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def as_dict(payload: Any) -> dict[str, Any]:
    if payload is None:
        return {}
    if isinstance(payload, dict):
        return payload
    if hasattr(payload, "model_dump"):
        return payload.model_dump()
    return {k: getattr(payload, k) for k in dir(payload) if not k.startswith("_")}


def norm_review_result(raw: Any) -> str | None:
    word = str(raw or "").strip().lower()
    if word in REVIEW_PASS_WORDS:
        return "通过"
    if word in REVIEW_FAIL_WORDS:
        return "不通过"
    if "通过" in str(raw or "") and "不通过" not in str(raw or ""):
        return "通过"
    if "不通过" in str(raw or "") or "不合格" in str(raw or ""):
        return "不通过"
    return None


class DispatchService(BaseModuleService):
    MODULE = BATCH_MODULE
    ENTITY = "整改派单批次"
    LIST_FIELDS = [
        "批次编号", "来源检查", "检查日期", "检查部位", "派单人",
        "派发项数", "已接单数", "复核通过数", "批次状态", "创建时间", "负责人", "附注",
    ]
    REQUIRED_FIELDS: list[str] = []
    STATUS_ORDER = [BATCH_CREATED, BATCH_DOING, BATCH_REVIEW, BATCH_CLOSED, BATCH_VOID]
    ACTION_RULES: dict[str, str] = {}

    # ------------------------------------------------------------------ 查询视图

    def list_batch_views(self) -> list[dict[str, Any]]:
        batches = sorted(store.rows(BATCH_MODULE), key=lambda r: int(r.get("id", 0)))
        return [self.batch_view(b.get("批次编号") or b.get("id")) or b for b in batches]

    def batch_view(self, batch_ref: Any) -> dict[str, Any] | None:
        batch = self._find_batch(batch_ref)
        if batch is None:
            return None
        orders = [
            self._order_view(o)
            for o in store.rows(ORDER_MODULE)
            if o.get("批次编号") == batch.get("批次编号")
        ]
        gate = self.gate(batch=batch)
        safety = self._find_safety(batch.get("来源检查"))
        return {
            "batch": batch,
            "items": orders,
            "gate": gate,
            "safety_sync": (safety or {}).get("派单同步"),
        }

    def rounds_view(self) -> list[dict[str, Any]]:
        hazard_rows = store.rows(HAZARD_MODULE)
        rounds: list[dict[str, Any]] = []
        for safety in store.rows(SAFETY_MODULE):
            round_ref = safety.get("登记编号")
            hazards = [h for h in hazard_rows if h.get("所属检查") == round_ref]
            if not hazards and not safety.get("挂牌组"):
                continue
            group = safety.get("挂牌组") or (hazards[0].get("挂牌组") if hazards else "")
            gate = self.gate(group=group, round_ref=round_ref)
            rounds.append({
                "safety": safety,
                "round_ref": round_ref,
                "hazards": [self._hazard_view(h) for h in hazards],
                "gate": gate,
                "synced": safety.get("派单同步"),
            })
        return rounds

    def hazards_view(self) -> list[dict[str, Any]]:
        return [self._hazard_view(h) for h in store.rows(HAZARD_MODULE)]

    def gate(
        self,
        group: str | None = None,
        round_ref: str | None = None,
        batch: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if batch is not None:
            group = group or batch.get("挂牌组")
            round_ref = round_ref or batch.get("来源检查")
        hazards = store.rows(HAZARD_MODULE)
        if group:
            scoped = [h for h in hazards if h.get("挂牌组") == group]
        elif round_ref:
            scoped = [h for h in hazards if h.get("所属检查") == round_ref]
        else:
            scoped = list(hazards)

        items: list[dict[str, Any]] = []
        blockers: list[str] = []
        settlement: dict[str, Any] = {}
        passed_codes: list[str] = []
        for h in scoped:
            code = str(h.get("隐患编号"))
            order = self._find_valid_order(h.get("所属检查"), code)
            view = self._order_view(order) if order else {
                "order_id": None, "order_no": "", "team": "", "status": "未派单",
                "review_result": "", "reviewed_at": None, "accepted": False,
                "passed": False, "designated_team": "",
            }
            item = {
                "hazard_code": code,
                "hazard_desc": h.get("隐患描述", ""),
                "location": h.get("检查部位", ""),
                "box": h.get("箱号", ""),
                "tag_group": h.get("挂牌组", group or ""),
                **view,
            }
            items.append(item)
            settlement[code] = {
                "order_no": view["order_no"],
                "team": view["team"],
                "status": view["status"],
                "can_settle": view["status"] == ORDER_PASS,
                "settled": view["status"] == ORDER_SETTLED,
            }
            if view["passed"]:
                passed_codes.append(code)
                continue
            blockers.append(self._blocker_text(code, h, view))

        all_passed = bool(scoped) and len(passed_codes) == len(scoped)
        other_records = self._out_of_scope_grounding(scoped)
        return {
            "tag_group": group or (scoped[0].get("挂牌组") if scoped else ""),
            "box": (scoped[0].get("箱号") if scoped else (batch or {}).get("箱号", "")),
            "protected_object": (
                scoped[0].get("保护对象") if scoped else (batch or {}).get("保护对象", "")
            ),
            "round_ref": round_ref or (scoped[0].get("所属检查") if scoped else ""),
            "items": items,
            "total": len(scoped),
            "passed_count": len(passed_codes),
            "all_passed": all_passed,
            "can_release_tag": all_passed,
            "releasable_codes": passed_codes if all_passed else [],
            "blockers": blockers,
            "settlement": settlement,
            "out_of_scope_records": other_records,
            "rule": "同一挂牌组（同一临电箱）本轮全部隐患复核通过后才允许摘牌恢复用电；其他临电箱的合格记录不参与本箱放行。",
        }

    # ------------------------------------------------------------- 批量派发/重送

    def create_or_resubmit(self, data: dict[str, Any]) -> dict[str, Any]:
        with store.transaction(TX_MODULES):
            return self._create_or_resubmit(data or {})

    def resubmit_batch(self, batch_ref: Any, data: dict[str, Any] | None = None) -> dict[str, Any]:
        with store.transaction(TX_MODULES):
            batch = self._find_batch(batch_ref)
            if batch is None:
                return self._fail(f"整改派单批次 {batch_ref} 不存在")
            payload = dict(data or {})
            payload.setdefault("batch_no", batch.get("批次编号"))
            payload.setdefault("safety_ref", batch.get("来源检查"))
            payload.setdefault("hazard_codes", list(batch.get("hazard_codes", [])))
            return self._create_or_resubmit(payload)

    def _create_or_resubmit(self, data: dict[str, Any]) -> dict[str, Any]:
        codes = self._parse_codes(data)
        if not codes:
            return self._fail("请从一轮安全检查的隐患中至少选择一项再批量派发")
        if len(codes) != len(set(codes)):
            return self._fail("同一批次中隐患编号不能重复")

        hazard_rows = store.rows(HAZARD_MODULE)
        selected: list[dict[str, Any]] = []
        for code in codes:
            hazard = next((h for h in hazard_rows if str(h.get("隐患编号")) == code), None)
            if hazard is None:
                return self._fail(f"隐患 {code} 不存在于安全检查隐患台账，不能派单")
            selected.append(hazard)

        round_row, round_error = self._resolve_round(data, selected)
        if round_error:
            return self._fail(round_error)
        round_ref = (round_row or {}).get("登记编号") or selected[0].get("所属检查")
        if any(h.get("所属检查") != round_ref for h in selected):
            return self._fail("所选隐患不属于同一轮安全检查，不能合并为一张派单批次")

        requested_no = str(data.get("batch_no") or "").strip()
        batches = store.rows(BATCH_MODULE)
        batch = self._find_batch(requested_no) if requested_no else None
        resubmitted = batch is not None
        now = now_text(data.get("at"))
        dispatcher = str(
            data.get("dispatcher")
            or data.get("负责人")
            or (round_row or {}).get("负责人")
            or "安全员"
        ).strip()

        if batch is None:
            batch_no = requested_no or self._next_batch_no(batches, now)
            batch = {
                "id": self._next_id(batches),
                "status": BATCH_CREATED,
                "pending": True,
                "abnormal": False,
                "批次编号": batch_no,
                "来源检查": round_ref,
                "检查日期": selected[0].get("检查日期", ""),
                "检查部位": (round_row or {}).get("检查部位") or selected[0].get("检查部位", ""),
                "保护对象": selected[0].get("保护对象", ""),
                "箱号": selected[0].get("箱号", ""),
                "挂牌组": selected[0].get("挂牌组", ""),
                "派单人": dispatcher,
                "负责人": dispatcher,
                "派发项数": len(selected),
                "已接单数": 0,
                "复核通过数": 0,
                "批次状态": BATCH_CREATED,
                "创建时间": now,
                "备注": data.get("remark") or data.get("附注") or "",
                "hazard_codes": codes,
                "order_ids": [],
                "流转记录": [
                    {"at": now, "action": "批量派发", "by": dispatcher,
                     "detail": f"从安全检查 {round_ref} 多选 {len(codes)} 项隐患生成批次 {batch_no}"}
                ],
            }
            batches.append(batch)
        else:
            batch.setdefault("流转记录", []).append(
                {"at": now, "action": "重复提交原批", "by": dispatcher,
                 "detail": f"按原批次 {batch.get('批次编号')} 重送 {len(codes)} 项：成功项保留原编号与实际班组，缺失项补发"}
            )
            for code in codes:
                if code not in batch.setdefault("hazard_codes", []):
                    batch["hazard_codes"].append(code)

        results: list[dict[str, Any]] = []
        for hazard in selected:
            code = str(hazard["隐患编号"])
            order = self._find_valid_order(round_ref, code)
            if order is not None and order.get("批次编号") not in (None, "", batch.get("批次编号")):
                results.append({
                    "hazard_code": code,
                    "outcome": "conflict",
                    "ok": False,
                    "order_id": order.get("id"),
                    "order_no": order.get("登记编号"),
                    "team": order.get("责任班组", ""),
                    "message": (
                        f"隐患 {code} 在本轮已有有效整改单 {order.get('登记编号')}"
                        f"（批次 {order.get('批次编号')}），同一隐患同一轮只能有一张有效整改单"
                    ),
                })
                continue

            if order is not None:
                # 成功项：原编号、实际班组、接单与复核时点一律保留，不重开、不换号。
                order.setdefault("流转记录", []).append(
                    {"at": now, "action": "重送核对", "by": dispatcher,
                     "detail": "重复提交原批，保留原整改单编号与实际班组，不重新派单"}
                )
                results.append({
                    "hazard_code": code,
                    "outcome": "kept",
                    "ok": True,
                    "order_id": order.get("id"),
                    "order_no": order.get("登记编号"),
                    "team": order.get("责任班组", ""),
                    "status": order.get("status"),
                    "message": f"隐患 {code} 已存在有效整改单 {order.get('登记编号')}，保留原编号与班组",
                })
                continue

            order = self._build_order(hazard, batch, dispatcher, data, now)
            store.rows(ORDER_MODULE).append(order)
            batch.setdefault("order_ids", []).append(order["id"])
            hazard["status"] = "已派单"
            hazard["pending"] = True
            outcome = "reissued" if resubmitted else "issued"
            results.append({
                "hazard_code": code,
                "outcome": outcome,
                "ok": True,
                "order_id": order["id"],
                "order_no": order["登记编号"],
                "team": "",
                "status": order["status"],
                "message": (
                    f"隐患 {code} 已{'补发' if resubmitted else '派发'}整改单 {order['登记编号']}"
                    f"（批次 {batch['批次编号']}），等待班组接单"
                ),
            })

        self._sync_batch(batch)
        self._sync_safety(round_ref)
        self._sync_tag(batch.get("挂牌组"))

        succeeded = [r for r in results if r["ok"]]
        if not succeeded:
            # 全部条目冲突/失败：本次新建的空批次头一并回滚，避免留下无单批次。
            if resubmitted is False and not batch.get("order_ids"):
                batches.remove(batch)
            return self._fail("批次派发未成功：" + "；".join(r["message"] for r in results),
                              batch_no=batch.get("批次编号"), results=results)
        kept = [r for r in results if r["outcome"] == "kept"]
        issued = [r for r in results if r["outcome"] in ("issued", "reissued")]
        if resubmitted:
            message = (
                f"原批次 {batch['批次编号']} 重送完成：保留成功项 {len(kept)} 项的原编号与实际班组，"
                f"补发未成功项 {len(issued)} 项"
            )
        else:
            message = f"批次 {batch['批次编号']} 已生成，派发 {len(issued)} 项整改单，班组可逐条接单"
        return {
            "ok": True,
            "message": message,
            "resubmitted": resubmitted,
            "batch_no": batch["批次编号"],
            "batch": batch,
            "results": results,
            "view": self.batch_view(batch["批次编号"]),
        }

    # ------------------------------------------------------------- 条目生命周期

    def accept_order(self, order_id: Any, payload: dict[str, Any]) -> dict[str, Any]:
        data = as_dict(payload)
        with store.transaction(TX_MODULES):
            order = self._load_order(order_id)
            if order is None:
                return self._fail(f"整改单 {order_id} 不存在")
            if not order.get("批次编号"):
                return self._fail("该整改单不是检查批次派单条目，请在整改记录中按原有流程办理")
            code = order.get("隐患编号", "")
            if order.get("status") in (ORDER_PASS, ORDER_SETTLED):
                return self._fail(f"隐患 {code} 的整改单 {order.get('登记编号')} 已复核通过，无需再接单")
            if order.get("status") == ORDER_VOID:
                return self._fail(f"隐患 {code} 的整改单已撤回")

            team = str(data.get("team") or data.get("责任班组") or "").strip()
            if not team:
                return self._fail("班组接单必须提供班组名称（team）")
            designated = str(order.get("指定班组") or "").strip()
            if designated and team != designated:
                return self._fail(
                    f"隐患 {code} 已改派给{designated}，{team} 不能领取该单；改派生效后原接单关系不变"
                )
            if order.get("接单时间"):
                if order.get("责任班组") == team:
                    return self._ok(
                        order,
                        f"{team}此前已接走 {code}（原编号 {order.get('登记编号')}），不重复接单",
                        idempotent=True,
                    )
                return self._fail(
                    f"隐患 {code} 已由{order.get('责任班组')}接单，其他班组不能重复领取"
                )

            at = now_text(data.get("at"))
            order["责任班组"] = team
            order["接单时间"] = at
            order["接单人"] = str(data.get("operator") or data.get("accepter") or f"{team}负责人")
            if data.get("shift"):
                order["班次"] = str(data["shift"])
            order["status"] = ORDER_DOING
            order["pending"] = True
            order["abnormal"] = False
            order.setdefault("流转记录", []).append(
                {"at": at, "action": "班组接单", "by": team,
                 "detail": f"{team}按批次 {order.get('批次编号')} 接走 {code}（{order.get('登记编号')}）"}
            )
            self._after_order_change(order)
            return self._ok(order, f"{team}已接走隐患 {code}（整改单 {order['登记编号']}），可开始整改")

    def complete_order(self, order_id: Any, payload: dict[str, Any]) -> dict[str, Any]:
        data = as_dict(payload)
        with store.transaction(TX_MODULES):
            order = self._load_order(order_id)
            if order is None:
                return self._fail(f"整改单 {order_id} 不存在")
            code = order.get("隐患编号", "")
            if order.get("status") not in (ORDER_DOING, ORDER_FAIL):
                return self._fail(f"隐患 {code} 当前状态为「{order.get('status')}」，需先由责任班组接单并整改")
            at = now_text(data.get("at"))
            note = str(data.get("note") or data.get("remark") or "").strip()
            order["status"] = ORDER_REVIEW
            order["pending"] = True
            order["整改完成时间"] = at
            order["整改说明"] = note or order.get("整改说明", "")
            order.setdefault("流转记录", []).append(
                {"at": at, "action": "整改完成送复核", "by": order.get("责任班组", ""),
                 "detail": note or f"{code} 整改完成，提交安全员记录复核"}
            )
            self._after_order_change(order)
            return self._ok(order, f"隐患 {code} 整改完成，已送复核（整改单 {order['登记编号']}）")

    def review_order(self, order_id: Any, payload: dict[str, Any]) -> dict[str, Any]:
        data = as_dict(payload)
        with store.transaction(TX_MODULES):
            order = self._load_order(order_id)
            if order is None:
                return self._fail(f"整改单 {order_id} 不存在")
            code = order.get("隐患编号", "")
            result = norm_review_result(data.get("result") or data.get("复核结果"))
            if result is None:
                return self._fail("记录复核必须给出结论：result=通过 或 不通过")
            if order.get("status") not in (ORDER_REVIEW, ORDER_FAIL):
                return self._fail(f"隐患 {code} 尚未提交整改完成，不能记录复核（当前：{order.get('status')}）")

            at = now_text(data.get("at"))
            reviewer = str(data.get("reviewer") or data.get("operator") or "王安全员").strip()
            note = str(data.get("note") or data.get("remark") or "").strip()
            record = {"at": at, "reviewer": reviewer, "result": result, "note": note}
            order.setdefault("复核记录", []).append(record)
            order["复核人"] = reviewer
            order["复核结果"] = result
            order["复核备注"] = note
            order["复核时间"] = at
            if result == "通过":
                order["status"] = ORDER_PASS
                order["pending"] = False
                order["abnormal"] = False
                order["复核通过时间"] = at
                message = f"隐患 {code} 复核通过，结论已同步安全检查（整改单 {order['登记编号']}，班组 {order.get('责任班组')}）"
            else:
                order["status"] = ORDER_FAIL
                order["pending"] = True
                order["abnormal"] = True
                message = f"隐患 {code} 复核不通过，退回{order.get('责任班组')}重新整改"
            order.setdefault("流转记录", []).append(
                {"at": at, "action": "记录复核", "by": reviewer,
                 "detail": f"{code} 复核结论：{result}" + (f"（{note}）" if note else "")}
            )
            self._after_order_change(order)
            gate = self.gate(batch=self._find_batch(order.get("批次编号")))
            return self._ok(order, message, gate=gate)

    def settle_order(self, order_id: Any, payload: dict[str, Any]) -> dict[str, Any]:
        data = as_dict(payload)
        with store.transaction(TX_MODULES):
            order = self._load_order(order_id)
            if order is None:
                return self._fail(f"整改单 {order_id} 不存在")
            code = order.get("隐患编号", "")
            if order.get("status") == ORDER_SETTLED:
                return self._ok(order, f"隐患 {code} 的整改单 {order.get('登记编号')} 已结清")
            if order.get("status") != ORDER_PASS:
                return self._fail(f"隐患 {code} 复核尚未通过，不能结清（当前：{order.get('status')}）")
            at = now_text(data.get("at"))
            order["status"] = ORDER_SETTLED
            order["pending"] = False
            order["结清时间"] = at
            order.setdefault("流转记录", []).append(
                {"at": at, "action": "逐条结清", "by": data.get("operator") or order.get("责任班组", ""),
                 "detail": f"{code} 复核通过，{order.get('责任班组')} 该条整改单结清"}
            )
            self._after_order_change(order)
            return self._ok(order, f"甲班/责任班组可逐条结清：隐患 {code} 整改单 {order['登记编号']} 已结清；本箱摘牌仍以两项全部复核通过为准")

    def reassign_order(self, order_id: Any, payload: dict[str, Any]) -> dict[str, Any]:
        data = as_dict(payload)
        with store.transaction(TX_MODULES):
            order = self._load_order(order_id)
            if order is None:
                return self._fail(f"整改单 {order_id} 不存在")
            if not order.get("批次编号"):
                return self._fail("只有批次派单条目可以改派")
            code = order.get("隐患编号", "")
            team = str(data.get("team") or data.get("责任班组") or "").strip()
            if not team:
                return self._fail("改派必须指定新的责任班组（team）")
            if order.get("接单时间") or order.get("status") not in (ORDER_PENDING,):
                return self._fail(
                    f"隐患 {code} 已被{order.get('责任班组') or '班组'}领取并进入「{order.get('status')}」，"
                    "只有还没领取的条目才能改派；已接单的原单不重开、不换号"
                )
            old_team = str(order.get("指定班组") or order.get("责任班组") or "").strip()
            at = now_text(data.get("at"))
            operator = str(data.get("operator") or data.get("reviewer") or "王安全员").strip()
            reason = str(data.get("note") or data.get("remark") or "").strip()
            record = {
                "at": at, "operator": operator, "action": "改派",
                "from_team": old_team or "批次未指定", "to_team": team, "reason": reason,
            }
            order.setdefault("改派记录", []).append(record)
            order["指定班组"] = team
            order["责任班组"] = team
            order["改派时间"] = at
            order["改派人"] = operator
            order.setdefault("流转记录", []).append(
                {"at": at, "action": "改派", "by": operator,
                 "detail": f"未领取的 {code} 由{old_team or '原批次'}改派给{team}，原整改单 {order.get('登记编号')} 不变"}
            )
            self._after_order_change(order)
            return self._ok(
                order,
                f"隐患 {code} 已改派给{team}（原整改单 {order['登记编号']} 保留）；改派生效后其他班组不能领取该单",
            )

    # ------------------------------------------------------------- 摘牌 / 恢复用电

    def request_tag_release(self, batch_ref: Any, payload: dict[str, Any]) -> dict[str, Any]:
        data = as_dict(payload)
        with store.transaction(TX_MODULES):
            batch = self._find_batch(batch_ref)
            if batch is None:
                return self._fail(f"整改派单批次 {batch_ref} 不存在，无法从原批次提出摘牌")
            gate = self.gate(batch=batch)
            tag = self._find_tag(batch.get("挂牌组"))
            at = now_text(data.get("at"))
            requester = str(data.get("operator") or data.get("requester") or batch.get("派单人") or "安全员").strip()
            request_no = f"TAGREQ-{datetime.now().strftime('%Y%m%d%H%M%S')}-{batch.get('批次编号')}"
            request = {
                "申请编号": request_no,
                "批次编号": batch.get("批次编号"),
                "挂牌组": gate["tag_group"],
                "保护对象": gate["protected_object"],
                "申请时间": at,
                "申请人": requester,
                "班次": data.get("shift") or "",
                "结论": "满足摘牌条件" if gate["all_passed"] else "暂缓办理",
                "可摘牌范围": gate["releasable_codes"],
                "阻塞原因": gate["blockers"],
            }
            if tag is not None:
                tag.setdefault("摘牌申请记录", []).append(request)
                tag["最近摘牌申请"] = request
            self._sync_safety(batch.get("来源检查"))
            if not gate["all_passed"]:
                return {
                    "ok": False,
                    "message": "摘牌恢复用电申请暂缓：本箱两项均通过本轮复核前不能发出许可。阻塞："
                               + "；".join(gate["blockers"]),
                    "request": request,
                    "gate": gate,
                    "tag": tag,
                }
            return {
                "ok": True,
                "message": f"{gate['protected_object']} 同挂牌组 {gate['total']} 项隐患均已复核通过，"
                           "摘牌条件满足，请安全员发出摘牌恢复用电许可",
                "request": request,
                "gate": gate,
                "tag": tag,
            }

    def release_tag(self, batch_ref: Any, payload: dict[str, Any]) -> dict[str, Any]:
        data = as_dict(payload)
        with store.transaction(TX_MODULES):
            batch = self._find_batch(batch_ref)
            if batch is None:
                return self._fail(f"整改派单批次 {batch_ref} 不存在")
            gate = self.gate(batch=batch)
            tag = self._find_tag(batch.get("挂牌组"))
            if not gate["all_passed"]:
                return {
                    "ok": False,
                    "message": "不能发出摘牌恢复用电许可：" + "；".join(gate["blockers"]),
                    "gate": gate,
                    "tag": tag,
                }
            at = now_text(data.get("at"))
            operator = str(data.get("operator") or data.get("reviewer") or (tag or {}).get("挂牌人") or "王安全员").strip()
            box = gate["box"] or (tag or {}).get("箱号") or "LDX"
            permit_no = str(data.get("permit_no") or f"PWR-{box}-{datetime.now().strftime('%Y%m%d%H%M%S')}")
            codes = "、".join(gate["releasable_codes"])
            if tag is not None:
                tag["status"] = "已摘牌"
                tag["pending"] = False
                tag["abnormal"] = False
                tag["当前状态"] = "已摘牌，许可恢复用电"
                tag["可摘牌范围"] = f"{codes} 全部复核通过，{gate['protected_object']} 整箱可恢复用电"
                tag["许可编号"] = permit_no
                tag["摘牌时间"] = at
                tag["许可人"] = operator
                tag.setdefault("摘牌记录", []).append(
                    {"at": at, "operator": operator, "permit_no": permit_no,
                     "codes": gate["releasable_codes"], "batch_no": batch.get("批次编号")}
                )
            self._sync_batch(batch)
            self._sync_safety(batch.get("来源检查"))
            return {
                "ok": True,
                "message": f"安全员已核对 {codes} 均通过本轮复核，准予摘除 {gate['tag_group']} 挂牌，"
                           f"发出恢复用电许可 {permit_no}",
                "permit": {"许可编号": permit_no, "摘牌时间": at, "许可人": operator,
                           "挂牌组": gate["tag_group"], "可恢复用电": True,
                           "可摘牌范围": gate["releasable_codes"]},
                "gate": gate,
                "tag": tag,
            }

    # ------------------------------------------------- 通用动作接口适配（元组返回）

    def handle_order_action(self, order_id: Any, action: str, payload: Any) -> tuple[dict | None, str]:
        data = as_dict(payload)
        try:
            oid = int(order_id)
        except (TypeError, ValueError):
            return None, f"整改单 {order_id} 不存在"
        if action == "接单":
            res = self.accept_order(oid, data)
        elif action in ("完成整改", "提交整改", "整改完成"):
            res = self.complete_order(oid, data)
        elif action in ("记录复核", "复核"):
            res = self.review_order(oid, data)
        elif action == "改派":
            res = self.reassign_order(oid, data)
        elif action == "结清":
            res = self.settle_order(oid, data)
        else:
            return None, f"动作「{action}」不属于批次整改单可执行范围"
        if res.get("ok"):
            return res.get("order"), res["message"]
        return None, res["message"]

    def handle_tag_action(self, tag_id: Any, action: str, payload: Any) -> tuple[dict | None, str]:
        data = as_dict(payload)
        tag = store.find(TAG_MODULE, int(tag_id)) if str(tag_id).isdigit() else None
        if tag is None:
            tag = self._find_tag(tag_id)
        if tag is None:
            return None, f"断电挂牌记录 {tag_id} 不存在"
        batch = self._latest_batch_for_group(tag.get("挂牌组"))
        if action == "申请摘牌":
            if batch is None:
                return tag, f"{tag.get('挂牌编号')} 无关联派单批次，按挂牌台账原有流程办理"
            res = self.request_tag_release(batch["批次编号"], data)
        elif action in ("批准摘牌", "摘除挂牌", "摘牌", "许可恢复用电"):
            if batch is None:
                tag["status"] = "已摘牌"
                tag["当前状态"] = "已摘牌，许可恢复用电"
                return tag, f"{tag.get('挂牌编号')} 已摘牌并恢复用电"
            res = self.release_tag(batch["批次编号"], data)
        else:
            return None, f"动作「{action}」不属于断电挂牌可执行范围"
        if res.get("ok"):
            return res.get("tag") or tag, res["message"]
        return None, res["message"]

    # ------------------------------------------------------------- 内部辅助

    def _parse_codes(self, data: dict[str, Any]) -> list[str]:
        codes: list[str] = []
        raw = data.get("hazard_codes")
        if isinstance(raw, list):
            codes.extend(str(c).strip() for c in raw if str(c).strip())
        items = data.get("items")
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict):
                    code = item.get("hazard_code") or item.get("隐患编号")
                    if code and str(code).strip():
                        codes.append(str(code).strip())
                elif item:
                    codes.append(str(item).strip())
        return codes

    def _resolve_round(
        self, data: dict[str, Any], selected: list[dict[str, Any]]
    ) -> tuple[dict[str, Any] | None, str | None]:
        ref = data.get("safety_ref") or data.get("round_code") or data.get("来源检查")
        safety_rows = store.rows(SAFETY_MODULE)
        if ref:
            ref_s = str(ref).strip()
            if ref_s.isdigit():
                row = next((r for r in safety_rows if int(r.get("id", -1)) == int(ref_s)), None)
                if row:
                    return row, None
            row = next(
                (r for r in safety_rows
                 if r.get("登记编号") == ref_s or r.get("检查轮次") == ref_s),
                None,
            )
            if row:
                return row, None
            return None, f"找不到来源安全检查轮次：{ref_s}"
        refs = {h.get("所属检查") for h in selected if h.get("所属检查")}
        if len(refs) == 1:
            code = next(iter(refs))
            row = next((r for r in safety_rows if r.get("登记编号") == code), None)
            return row, None
        return None, "无法确定批次所属的安全检查轮次"

    @staticmethod
    def _next_id(rows: list[dict[str, Any]]) -> int:
        return max((int(r.get("id", 0)) for r in rows), default=0) + 1

    @staticmethod
    def _next_batch_no(batches: list[dict[str, Any]], now: str) -> str:
        day = now[:10].replace("-", "") or datetime.now().strftime("%Y%m%d")
        seq = len(batches) + 1
        existing = {b.get("批次编号", "") for b in batches}
        while f"PC-{day}-{seq:03d}" in existing:
            seq += 1
        return f"PC-{day}-{seq:03d}"

    def _find_batch(self, ref: Any) -> dict[str, Any] | None:
        if ref is None:
            return None
        batches = store.rows(BATCH_MODULE)
        if isinstance(ref, int) or (isinstance(ref, str) and ref.isdigit()):
            return next((b for b in batches if int(b.get("id", -1)) == int(ref)), None)
        text = str(ref)
        return next(
            (b for b in batches if b.get("批次编号") == text or str(b.get("id")) == text),
            None,
        )

    def _find_safety(self, round_ref: Any) -> dict[str, Any] | None:
        if not round_ref:
            return None
        return next(
            (r for r in store.rows(SAFETY_MODULE) if r.get("登记编号") == round_ref),
            None,
        )

    def _find_tag(self, group: Any) -> dict[str, Any] | None:
        if not group:
            return None
        text = str(group)
        return next(
            (t for t in store.rows(TAG_MODULE)
             if t.get("挂牌组") == text or t.get("挂牌编号") == text),
            None,
        )

    def _latest_batch_for_group(self, group: Any) -> dict[str, Any] | None:
        matches = [b for b in store.rows(BATCH_MODULE) if b.get("挂牌组") == group]
        return sorted(matches, key=lambda b: int(b.get("id", 0)))[-1] if matches else None

    def _find_valid_order(self, round_ref: Any, code: str) -> dict[str, Any] | None:
        for order in store.rows(ORDER_MODULE):
            if order.get("隐患编号") != code or order.get("status") == ORDER_VOID:
                continue
            if round_ref and order.get("安全检查编号") == round_ref:
                return order
        # 兜底：按检查轮次匹配
        hazard = next((h for h in store.rows(HAZARD_MODULE) if str(h.get("隐患编号")) == str(code)), None)
        round_code = (hazard or {}).get("检查轮次")
        if round_code:
            for order in store.rows(ORDER_MODULE):
                if order.get("隐患编号") == code and order.get("检查轮次") == round_code \
                        and order.get("status") != ORDER_VOID:
                    return order
        return None

    def _load_order(self, order_id: Any) -> dict[str, Any] | None:
        try:
            oid = int(order_id)
        except (TypeError, ValueError):
            return next((o for o in store.rows(ORDER_MODULE) if o.get("登记编号") == str(order_id)), None)
        return store.find(ORDER_MODULE, oid)

    def _build_order(
        self,
        hazard: dict[str, Any],
        batch: dict[str, Any],
        dispatcher: str,
        data: dict[str, Any],
        now: str,
    ) -> dict[str, Any]:
        rect_rows = store.rows(ORDER_MODULE)
        order_id = self._next_id(rect_rows)
        due = str(data.get("due_date") or hazard.get("整改期限") or batch.get("检查日期") or "").strip()
        return {
            "id": order_id,
            "status": ORDER_PENDING,
            "pending": True,
            "abnormal": False,
            # 沿用整改记录模块的通用字段，保证 /api/rectify 列表与原有页面可读
            "整改事项": f"{hazard.get('隐患编号')} {hazard.get('隐患描述', '')}",
            "责任班组": "",
            "整改期限": due,
            "复核结果": "",
            "登记编号": f"RECT-{order_id:04d}",
            "负责人": dispatcher,
            "附注": str(data.get("remark") or data.get("附注") or hazard.get("处置要求") or ""),
            # 批次派单关联
            "隐患编号": hazard.get("隐患编号"),
            "隐患描述": hazard.get("隐患描述", ""),
            "检查部位": hazard.get("检查部位", ""),
            "安全检查编号": hazard.get("所属检查"),
            "检查轮次": hazard.get("检查轮次"),
            "批次编号": batch.get("批次编号"),
            "批次ID": batch.get("id"),
            "保护对象": hazard.get("保护对象", ""),
            "箱号": hazard.get("箱号", ""),
            "挂牌组": hazard.get("挂牌组", ""),
            "处置要求": hazard.get("处置要求", ""),
            "派单时间": now,
            "接单时间": None,
            "接单人": "",
            "班次": "",
            "整改完成时间": None,
            "整改说明": "",
            "复核时间": None,
            "复核通过时间": None,
            "复核人": "",
            "复核备注": "",
            "复核记录": [],
            "结清时间": None,
            "指定班组": "",
            "改派记录": [],
            "流转记录": [
                {"at": now, "action": "批次派单", "by": dispatcher,
                 "detail": f"由批次 {batch.get('批次编号')} 派发隐患 {hazard.get('隐患编号')}，等待班组接单"}
            ],
        }

    def _order_view(self, order: dict[str, Any] | None) -> dict[str, Any]:
        if not order:
            return {}
        status = order.get("status", "")
        return {
            "hazard_code": order.get("隐患编号", ""),
            "hazard_desc": order.get("隐患描述", ""),
            "order_id": order.get("id"),
            "order_no": order.get("登记编号", ""),
            "team": order.get("责任班组", ""),
            "designated_team": order.get("指定班组", ""),
            "status": status,
            "pending": bool(order.get("pending")),
            "review_result": order.get("复核结果", ""),
            "reviewer": order.get("复核人", ""),
            "reviewed_at": order.get("复核时间"),
            "passed_at": order.get("复核通过时间"),
            "accepted_at": order.get("接单时间"),
            "completed_at": order.get("整改完成时间"),
            "settled_at": order.get("结清时间"),
            "accepted": bool(order.get("接单时间")),
            "passed": status in PASSED_STATUSES,
            "reassignments": order.get("改派记录", []),
            "flow": order.get("流转记录", []),
        }

    def _hazard_view(self, hazard: dict[str, Any]) -> dict[str, Any]:
        order = self._find_valid_order(hazard.get("所属检查"), str(hazard.get("隐患编号")))
        return {"hazard": hazard, "order": self._order_view(order)}

    @staticmethod
    def _blocker_text(code: str, hazard: dict[str, Any], view: dict[str, Any]) -> str:
        desc = str(hazard.get("隐患描述") or "")[:24]
        status = view.get("status")
        order_no = view.get("order_no") or "无单号"
        team = view.get("team") or view.get("designated_team") or ""
        prefix = f"{code}（{desc}）整改单 {order_no}"
        if status == "未派单":
            return f"{prefix}尚未派发"
        if status == ORDER_PENDING:
            if view.get("designated_team"):
                return f"{prefix}已改派给{view['designated_team']}但尚未接单"
            return f"{prefix}已派发，还没有班组领取"
        if status == ORDER_DOING:
            return f"{prefix}已由{team}接单整改，尚未完成送复核"
        if status == ORDER_REVIEW:
            return f"{prefix}已整改完成，复核结论尚未记录"
        if status == ORDER_FAIL:
            return f"{prefix}复核不通过，需{team}重新整改并再次复核"
        return f"{prefix}状态为「{status}」，未取得通过结论"

    def _out_of_scope_grounding(self, scoped: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """列出同日其他临电箱的接地合格记录，明确它们不能替本箱放行。"""
        round_date = (scoped[0].get("检查日期") if scoped else "") or ""
        result = []
        for report in store.rows(REPORT_MODULE):
            text = f"{report.get('检测项目', '')}{report.get('检测结果', '')}"
            if "接地" not in text:
                continue
            if round_date and str(report.get("检测日期", "")) != str(round_date):
                continue
            result.append({
                "report_no": report.get("登记编号") or report.get("报告编号"),
                "item": report.get("检测项目"),
                "result": report.get("检测结果"),
                "date": report.get("检测日期"),
                "note": "其他临电箱记录，仅对对应箱号有效，不参与本挂牌组放行",
            })
        return result

    def _after_order_change(self, order: dict[str, Any]) -> None:
        batch = self._find_batch(order.get("批次编号"))
        if batch is not None:
            self._sync_batch(batch)
        hazard = next(
            (h for h in store.rows(HAZARD_MODULE)
             if h.get("隐患编号") == order.get("隐患编号")
             and h.get("所属检查") == order.get("安全检查编号")),
            None,
        )
        if hazard is not None:
            hazard["status"] = self._hazard_status_from_order(order)
            hazard["pending"] = order.get("status") not in PASSED_STATUSES
        self._sync_safety(order.get("安全检查编号"))
        self._sync_tag(order.get("挂牌组"))

    @staticmethod
    def _hazard_status_from_order(order: dict[str, Any]) -> str:
        mapping = {
            ORDER_PENDING: "已派单",
            ORDER_DOING: "整改中",
            ORDER_REVIEW: "待复核",
            ORDER_PASS: "复核通过",
            ORDER_FAIL: "复核不通过",
            ORDER_SETTLED: "复核通过",
            ORDER_VOID: "已撤回",
        }
        return mapping.get(order.get("status"), order.get("status", "已派单"))

    def _sync_batch(self, batch: dict[str, Any]) -> None:
        orders = [o for o in store.rows(ORDER_MODULE) if o.get("批次编号") == batch.get("批次编号")]
        batch["order_ids"] = [o["id"] for o in orders]
        batch["派发项数"] = len(batch.get("hazard_codes") or []) or len(orders)
        batch["已接单数"] = sum(1 for o in orders if o.get("接单时间"))
        batch["复核通过数"] = sum(1 for o in orders if o.get("status") in PASSED_STATUSES)
        statuses = [o.get("status") for o in orders]
        if orders and all(s in PASSED_STATUSES for s in statuses):
            status = BATCH_CLOSED
        elif any(s in (ORDER_REVIEW, ORDER_PASS, ORDER_FAIL, ORDER_SETTLED) for s in statuses):
            status = BATCH_REVIEW
        elif any(o.get("接单时间") for o in orders):
            status = BATCH_DOING
        else:
            status = BATCH_CREATED
        batch["批次状态"] = status
        batch["status"] = status
        batch["pending"] = status not in (BATCH_CLOSED, BATCH_VOID)
        batch["abnormal"] = any(o.get("status") == ORDER_FAIL for o in orders)

    def _sync_safety(self, round_ref: Any) -> None:
        safety = self._find_safety(round_ref)
        if safety is None:
            return
        group = safety.get("挂牌组")
        gate = self.gate(group=group, round_ref=round_ref)
        latest_batch = self._latest_batch_for_group(group) if group else None
        snapshot = {
            "synced_at": now_text(),
            "来源批次": (latest_batch or {}).get("批次编号", ""),
            "逐项结论": [
                {
                    "隐患编号": item["hazard_code"],
                    "整改单编号": item["order_no"],
                    "责任班组": item["team"],
                    "当前状态": item["status"],
                    "复核结论": item["review_result"],
                    "复核人": item["reviewer"],
                    "复核通过时间": item["passed_at"],
                    "可结清": item["status"] == ORDER_PASS,
                }
                for item in gate["items"]
            ],
            "挂牌组": gate["tag_group"],
            "保护对象": gate["protected_object"],
            "可摘牌范围": gate["releasable_codes"],
            "可恢复用电": gate["can_release_tag"],
            "阻塞原因": gate["blockers"],
        }
        safety["派单同步"] = snapshot
        safety["隐患闭环情况"] = (
            f"批次 {snapshot['来源批次']}：复核通过 {gate['passed_count']}/{gate['total']} 项；"
            + ("本箱两项均通过，可摘牌恢复用电" if gate["can_release_tag"]
               else "暂不可摘牌：" + "；".join(gate["blockers"]))
        )

    def _sync_tag(self, group: Any) -> None:
        tag = self._find_tag(group)
        if tag is None or tag.get("status") == "已摘牌":
            return
        gate = self.gate(group=group)
        if not gate["total"]:
            return
        tag["逐项复核"] = [
            {"隐患编号": i["hazard_code"], "整改单编号": i["order_no"],
             "责任班组": i["team"], "状态": i["status"], "复核结论": i["review_result"]}
            for i in gate["items"]
        ]
        tag["可摘牌范围"] = (
            "、".join(gate["releasable_codes"]) + " 已通过，可整箱摘牌"
            if gate["all_passed"]
            else f"未满足（{gate['passed_count']}/{gate['total']} 项通过）：" + "；".join(gate["blockers"])
        )

    @staticmethod
    def _ok(order: dict[str, Any], message: str, **extra: Any) -> dict[str, Any]:
        result = {"ok": True, "message": message, "order": order, "entry": order}
        result.update(extra)
        return result

    @staticmethod
    def _fail(message: str, **extra: Any) -> dict[str, Any]:
        result = {"ok": False, "message": message}
        result.update(extra)
        return result


dispatch_service = DispatchService()
