"""成对对照领域服务：同一组案例对两个模型版本做双模型推理。

核心规则：
- 同案同正文：建任务时快照案例正文并计算正文指纹，两侧调用、每条回执都带同一指纹；
  指纹不符的对照回执拒绝入账，拒绝原因可在回执记录中查询。
- 回执必须绑定具体调用（call_id）；标记为普通预测的回执不能充当任何对照侧结果。
- 一侧已有采纳结果后不再补算；补算会把旧调用置为「已作废」，迟到的旧调用回执被拒绝并留痕。
- 发布报告要求全部已配对项两侧都已采纳，报告逐条关联两侧实际采纳的调用。
"""
from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

from app.store import store

PAIR_MODULES = ("pair_task", "pair_item", "pair_call", "pair_receipt", "pair_report")

# 调用 / 侧别状态
CALL_OPEN = "待回执"
CALL_DONE = "已回执"
CALL_VOID = "已作废"

SIDE_MISSING = "缺一侧"
SIDE_READY = "已齐"

RECEIPT_COMPARISON = "对照"
RECEIPT_ROUTINE = "普通预测"

RECEIPT_VALID = "有效"
RECEIPT_ADOPTED = "已采纳"
RECEIPT_REJECTED = "已拒绝"

TASK_DRAFT = "草稿"
TASK_RUNNING = "对照中"
TASK_PUBLISHED = "已发布"


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _fingerprint(text: str) -> str:
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()[:16]


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def _find(rows: list[dict[str, Any]], entry_id: int) -> dict[str, Any] | None:
    return next((row for row in rows if row["id"] == entry_id), None)


class PairService:
    """成对任务的全部状态流转只允许在此服务内修改。"""

    # ---- 基础读取 -------------------------------------------------------
    @staticmethod
    def list_tasks() -> list[dict[str, Any]]:
        return list(store.rows("pair_task"))

    @staticmethod
    def get_task(task_id: int) -> dict[str, Any] | None:
        return store.find("pair_task", task_id)

    @staticmethod
    def list_items(task_id: int) -> list[dict[str, Any]]:
        return [
            row for row in store.rows("pair_item")
            if row["pair_task_id"] == task_id
        ]

    @staticmethod
    def list_calls(task_id: int | None = None) -> list[dict[str, Any]]:
        rows = store.rows("pair_call")
        if task_id is None:
            return list(rows)
        return [row for row in rows if row["pair_task_id"] == task_id]

    @staticmethod
    def list_receipts(task_id: int | None = None) -> list[dict[str, Any]]:
        rows = store.rows("pair_receipt")
        if task_id is None:
            return list(rows)
        return [row for row in rows if row["pair_task_id"] == task_id]

    @staticmethod
    def list_reports() -> list[dict[str, Any]]:
        return list(store.rows("pair_report"))

    def item_detail(self, item_id: int) -> dict[str, Any] | None:
        """对应案例详情：配对项两侧状态、实际调用、回执与可继续的补算入口。"""
        item = store.find("pair_item", item_id)
        if item is None:
            return None
        calls = [
            row for row in store.rows("pair_call")
            if row["pair_item_id"] == item_id
        ]
        receipts = [
            row for row in store.rows("pair_receipt")
            if row["pair_item_id"] == item_id
        ]
        can_recompute = []
        for side in ("left", "right"):
            side_key = "左侧" if side == "left" else "右侧"
            adopted = item[f"{side}_adopted_call_id"]
            if adopted is None:
                can_recompute.append({
                    "side": side,
                    "side_label": side_key,
                    "action": "补算",
                    "endpoint": f"/api/pair/items/{item_id}/recompute",
                })
        return {
            "item": item,
            "calls": calls,
            "receipt": receipts,
            "can_recompute": can_recompute,
        }

    # ---- 任务与配对项创建 -----------------------------------------------
    def create_task(
        self,
        task_name: str,
        case_refs: list[dict[str, Any]],
        left_model_id: int,
        right_model_id: int,
        owner: str = "质检负责人",
    ) -> tuple[dict[str, Any] | None, str]:
        task_name = (task_name or "").strip()
        if not task_name:
            return None, "任务名称不能为空"
        if left_model_id == right_model_id:
            return None, "两侧必须选择不同的模型版本"
        left_model = store.find("model", left_model_id)
        right_model = store.find("model", right_model_id)
        if left_model is None or right_model is None:
            return None, "指定的模型版本不存在"
        if left_model.get("status") != "已确认" or right_model.get("status") != "已确认":
            return None, "对照只能使用状态为「已确认」的模型版本"
        if not case_refs:
            return None, "至少选择一个案例才能发起整组对照"

        with store.edit_modules("pair_task", "pair_item", "pair_call"):
            tasks = store.rows("pair_task")
            task_id = _next_id(tasks)
            task = {
                "id": task_id,
                "status": TASK_RUNNING,
                "pending": True,
                "abnormal": False,
                "任务名称": task_name,
                "负责人": owner,
                "left_model_id": left_model_id,
                "right_model_id": right_model_id,
                "left_model_version": left_model.get("版本号"),
                "right_model_version": right_model.get("版本号"),
                "案例数量": len(case_refs),
                "开始时间": _now(),
                "登记编号": f"PAIR-T{task_id:04d}",
                "附注": "",
            }
            tasks.append(task)

            items = store.rows("pair_item")
            calls = store.rows("pair_call")
            for ref in case_refs:
                case_id = ref.get("case_id")
                case = store.find("case", case_id) if case_id is not None else None
                if case is None:
                    return None, f"案例 {case_id} 不存在，无法配对"
                # 同案同正文：建任务时固定案例正文快照与指纹，两侧共用同一份。
                body = str(case.get("案例描述", ""))
                fingerprint = _fingerprint(body)
                item_id = _next_id(items)
                item = {
                    "id": item_id,
                    "status": SIDE_MISSING,
                    "pending": True,
                    "abnormal": False,
                    "pair_task_id": task_id,
                    "case_id": case_id,
                    "case_ref": case.get("登记编号"),
                    "case_body_snapshot": body,
                    "body_fingerprint": fingerprint,
                    "left_adopted_call_id": None,
                    "right_adopted_call_id": None,
                }
                items.append(item)
                for side, model_id in (
                    ("left", left_model_id),
                    ("right", right_model_id),
                ):
                    calls.append(self._new_call(calls, task_id, item_id, side, model_id, fingerprint))
        return self.get_task(task_id), ""

    @staticmethod
    def _new_call(
        calls: list[dict[str, Any]],
        task_id: int,
        item_id: int,
        side: str,
        model_id: int,
        fingerprint: str,
        attempt: int = 1,
    ) -> dict[str, Any]:
        return {
            "id": _next_id(calls),
            "status": CALL_OPEN,
            "pending": True,
            "abnormal": False,
            "pair_task_id": task_id,
            "pair_item_id": item_id,
            "side": side,
            "side_label": "左侧" if side == "left" else "右侧",
            "model_id": model_id,
            "attempt": attempt,
            "body_fingerprint": fingerprint,
            "created_at": _now(),
            "closed_at": None,
        }

    # ---- 回执：模型服务送达 ---------------------------------------------
    def deliver_routine_receipt(
        self,
        item_id: int,
        side: str,
        *,
        predicted_category: str,
        confidence: float | str,
        model_id: int | None = None,
    ) -> tuple[dict[str, Any] | None, str, bool]:
        """同案常规预测回执：不属于任何对照调用，永远不能充当对照侧返回。

        返回 (回执, 说明, 是否可接受)；被拒回执仍持久化留痕，第三项为 False。
        """
        if side not in ("left", "right"):
            return None, "侧别只能是 left 或 right", False
        item = store.find("pair_item", item_id)
        if item is None:
            return None, f"已配对项 {item_id} 不存在", False
        task = store.find("pair_task", item["pair_task_id"])
        with store.edit("pair_receipt"):
            receipts = store.rows("pair_receipt")
            receipt = {
                "id": _next_id(receipts),
                "status": RECEIPT_REJECTED,
                "pending": False,
                "abnormal": True,
                "pair_task_id": item["pair_task_id"],
                "pair_item_id": item_id,
                "call_id": None,
                "side": side,
                "side_label": "左侧" if side == "left" else "右侧",
                "model_id": model_id,
                "purpose": RECEIPT_ROUTINE,
                "predicted_category": predicted_category,
                "confidence": confidence,
                "evidence": "",
                "received_at": _now(),
                "reject_reason": (
                    "该回执来自同案常规预测而非对照调用，不能计入双模型对照；"
                    "对照侧仍标记缺失，需等待或补算对照结果"
                ),
                "case_body_fingerprint": item["body_fingerprint"],
                "task_ref": task.get("登记编号") if task else "",
                "case_ref": item.get("case_ref"),
            }
            receipts.append(receipt)
        return receipt, receipt["reject_reason"], False

    def deliver_receipt(
        self,
        call_id: int,
        *,
        purpose: str,
        predicted_category: str,
        confidence: float | str,
        evidence: str = "",
        case_body: str = "",
        model_id: int | None = None,
    ) -> tuple[dict[str, Any] | None, str, bool]:
        """接收模型服务回执。

        送达阶段只登记与校验，不直接写入配对项结果；是否采纳由 write_results 决定，
        从而允许「补跑回执已收件、结果尚未写入」时旧回执迟到的场景被明确拒绝并留痕。
        返回 (回执或None, 说明, 是否可接受)；被拒回执仍持久化并返回 False。
        """
        with store.edit_modules("pair_receipt", "pair_call"):
            receipts = store.rows("pair_receipt")
            call = store.find("pair_call", call_id)
            if call is None:
                return None, f"调用 {call_id} 不存在，回执无法关联", False
            if any(row["call_id"] == call_id for row in receipts):
                return None, f"调用 {call_id} 已有回执，重复送达不予登记", False

            item = store.find("pair_item", call["pair_item_id"])
            task = store.find("pair_task", call["pair_task_id"])
            receipt_id = _next_id(receipts)
            receipt = {
                "id": receipt_id,
                "status": RECEIPT_VALID,
                "pending": True,
                "abnormal": False,
                "pair_task_id": call["pair_task_id"],
                "pair_item_id": call["pair_item_id"],
                "call_id": call_id,
                "side": call["side"],
                "side_label": call["side_label"],
                "model_id": model_id if model_id is not None else call["model_id"],
                "purpose": purpose,
                "predicted_category": predicted_category,
                "confidence": confidence,
                "evidence": evidence,
                "received_at": _now(),
                "reject_reason": "",
                "case_body_fingerprint": _fingerprint(case_body) if case_body else "",
                "task_ref": task.get("登记编号") if task else "",
                "case_ref": item.get("case_ref") if item else "",
            }

            # 规则 1：对照调用只接受用途为「对照」的回执；常规预测走独立入口。
            if purpose != RECEIPT_COMPARISON:
                return None, (
                    "对照调用回执的用途必须是「对照」；常规预测请通过 "
                    "/api/pair/items/{item_id}/routine-receipts 送达"
                ), False

            # 规则 2：调用已作废（该侧已发起补算），迟到的原回执拒绝并留痕。
            if call["status"] == CALL_VOID:
                receipt["status"] = RECEIPT_REJECTED
                receipt["pending"] = False
                receipt["abnormal"] = True
                receipt["reject_reason"] = (
                    f"调用 {call_id} 已因补算作废（第 {call['attempt']} 次原调用），"
                    "迟到回执不予采纳；同侧仅采纳补算调用的结果"
                )
                receipts.append(receipt)
                return receipt, receipt["reject_reason"], False

            # 规则 3：同案对照须使用同一份案例正文，指纹不符拒绝。
            if case_body and _fingerprint(case_body) != call["body_fingerprint"]:
                receipt["status"] = RECEIPT_REJECTED
                receipt["pending"] = False
                receipt["abnormal"] = True
                receipt["reject_reason"] = (
                    "回执案例正文指纹与建任务时的同案正文快照不一致，"
                    "拒绝计入对照（同案须使用同一份案例正文）"
                )
                receipts.append(receipt)
                return receipt, receipt["reject_reason"], False

            # 有效对照回执：仅登记，等待 write_results 采纳写入。
            receipts.append(receipt)
            call["status"] = CALL_DONE
            call["closed_at"] = _now()
            return receipt, "回执已收件，等待写入对照结果", True

    # ---- 写入结果：把有效回执采纳到配对项 --------------------------------
    def write_results(self, task_id: int) -> tuple[dict[str, Any] | None, str]:
        task = store.find("pair_task", task_id)
        if task is None:
            return None, f"成对任务 {task_id} 不存在"
        if task["status"] == TASK_PUBLISHED:
            return None, "任务报告已发布，结果不可再写入"

        with store.edit_modules("pair_item", "pair_receipt"):
            items = {
                row["id"]: row
                for row in store.rows("pair_item")
                if row["pair_task_id"] == task_id
            }
            receipts = store.rows("pair_receipt")
            calls = store.rows("pair_call")
            adopted, rejected = 0, 0
            for receipt in receipts:
                if receipt["pair_task_id"] != task_id:
                    continue
                if receipt["status"] != RECEIPT_VALID:
                    if receipt["status"] == RECEIPT_REJECTED:
                        rejected += 1
                    continue
                item = items.get(receipt["pair_item_id"])
                call = next((c for c in calls if c["id"] == receipt["call_id"]), None)
                if item is None or call is None or call["status"] == CALL_VOID:
                    receipt["status"] = RECEIPT_REJECTED
                    receipt["pending"] = False
                    receipt["abnormal"] = True
                    receipt["reject_reason"] = "所属调用已作废或配对项不存在，未采纳"
                    rejected += 1
                    continue
                side_field = f"{receipt['side']}_adopted_call_id"
                if item[side_field] is not None:
                    # 发布只能采纳一项：同侧后到候选记为拒绝并写明原因。
                    receipt["status"] = RECEIPT_REJECTED
                    receipt["pending"] = False
                    receipt["abnormal"] = True
                    receipt["reject_reason"] = (
                        f"该侧已采纳调用 {item[side_field]} 的结果，"
                        "同一侧只允许一项进入报告，本候选不予采纳"
                    )
                    rejected += 1
                    continue
                item[side_field] = call["id"]
                receipt["status"] = RECEIPT_ADOPTED
                receipt["pending"] = False
                adopted += 1

            for item in items.values():
                ready = (
                    item["left_adopted_call_id"] is not None
                    and item["right_adopted_call_id"] is not None
                )
                item["status"] = SIDE_READY if ready else SIDE_MISSING
                item["pending"] = not ready

        return self.get_task(task_id), f"已采纳 {adopted} 条对照回执，拒绝 {rejected} 条候选"

    # ---- 补算 -----------------------------------------------------------
    def recompute(self, item_id: int, side: str) -> tuple[dict[str, Any] | None, str]:
        """接口恢复后对仍缺一侧的项从对应案例详情继续补算。"""
        if side not in ("left", "right"):
            return None, "侧别只能是 left 或 right"
        item = store.find("pair_item", item_id)
        if item is None:
            return None, f"已配对项 {item_id} 不存在"
        side_field = f"{side}_adopted_call_id"
        if item[side_field] is not None:
            return None, "该侧已采纳对照结果，无需补算"

        with store.edit("pair_call"):
            calls = store.rows("pair_call")
            side_calls = [c for c in calls if c["pair_item_id"] == item_id and c["side"] == side]
            open_calls = [c for c in side_calls if c["status"] != CALL_VOID]
            for old in open_calls:
                old["status"] = CALL_VOID
                old["pending"] = False
                old["closed_at"] = _now()
            model_id = open_calls[0]["model_id"] if open_calls else side_calls[0]["model_id"]
            attempt = max((c["attempt"] for c in side_calls), default=0) + 1
            new_call = self._new_call(
                calls, item["pair_task_id"], item_id, side,
                model_id, item["body_fingerprint"], attempt=attempt,
            )
            calls.append(new_call)
        return new_call, (
            f"已发起第 {new_call['attempt']} 次补算调用 {new_call['id']}，"
            "原调用作废，其迟到回执将被拒绝并留痕"
        )

    # ---- 核对与报告 -----------------------------------------------------
    def check_task(self, task_id: int) -> dict[str, Any] | None:
        """发起对照后从已配对项回执核对：已齐的数据与需要补算的一侧。"""
        task = store.find("pair_task", task_id)
        if task is None:
            return None
        items = self.list_items(task_id)
        receipts = self.list_receipts(task_id)
        rows = []
        ready_count = 0
        for item in items:
            missing = []
            if item["left_adopted_call_id"] is None:
                missing.append("left")
            if item["right_adopted_call_id"] is None:
                missing.append("right")
            if not missing:
                ready_count += 1
            rows.append({
                "item_id": item["id"],
                "case_ref": item["case_ref"],
                "case_id": item["case_id"],
                "status": item["status"],
                "left_adopted_call_id": item["left_adopted_call_id"],
                "right_adopted_call_id": item["right_adopted_call_id"],
                "missing_sides": missing,
                "receipts": [
                    {
                        "receipt_id": r["id"],
                        "call_id": r["call_id"],
                        "side": r["side"],
                        "purpose": r["purpose"],
                        "status": r["status"],
                        "reject_reason": r["reject_reason"],
                    }
                    for r in receipts if r["pair_item_id"] == item["id"]
                ],
            })
        return {
            "task": task,
            "total": len(items),
            "ready": ready_count,
            "waiting": len(items) - ready_count,
            "items": rows,
        }

    def publish_report(self, task_id: int) -> tuple[dict[str, Any] | None, str]:
        task = store.find("pair_task", task_id)
        if task is None:
            return None, f"成对任务 {task_id} 不存在"
        check = self.check_task(task_id)
        assert check is not None
        if check["waiting"]:
            missing_desc = [
                f"{row['case_ref']} 缺{'、'.join('左侧' if s == 'left' else '右侧' for s in row['missing_sides'])}"
                for row in check["items"] if row["missing_sides"]
            ]
            return None, "仍有已配对项缺少一侧结果，不能发布：" + "；".join(missing_desc)

        with store.edit_modules("pair_report", "pair_task"):
            reports = store.rows("pair_report")
            live_task = store.find("pair_task", task_id)
            items = self.list_items(task_id)
            receipts = self.list_receipts(task_id)
            detail_rows = []
            divergence = 0
            for item in items:
                left_call_id = item["left_adopted_call_id"]
                right_call_id = item["right_adopted_call_id"]
                left_receipt = next(
                    (r for r in receipts
                     if r["call_id"] == left_call_id and r["status"] == RECEIPT_ADOPTED),
                    None,
                )
                right_receipt = next(
                    (r for r in receipts
                     if r["call_id"] == right_call_id and r["status"] == RECEIPT_ADOPTED),
                    None,
                )
                same = (
                    left_receipt is not None
                    and right_receipt is not None
                    and left_receipt["predicted_category"] == right_receipt["predicted_category"]
                )
                if not same:
                    divergence += 1
                # 逐条关联两边的实际调用；被拒绝的同侧候选只作留痕，不进入报告数据。
                detail_rows.append({
                    "item_id": item["id"],
                    "case_ref": item["case_ref"],
                    "body_fingerprint": item["body_fingerprint"],
                    "left": {
                        "call_id": left_call_id,
                        "receipt_id": left_receipt["id"] if left_receipt else None,
                        "model_version": task["left_model_version"],
                        "predicted_category": left_receipt["predicted_category"] if left_receipt else None,
                        "confidence": left_receipt["confidence"] if left_receipt else None,
                    },
                    "right": {
                        "call_id": right_call_id,
                        "receipt_id": right_receipt["id"] if right_receipt else None,
                        "model_version": task["right_model_version"],
                        "predicted_category": right_receipt["predicted_category"] if right_receipt else None,
                        "confidence": right_receipt["confidence"] if right_receipt else None,
                    },
                    "is_divergence": not same,
                })
            report_id = _next_id(reports)
            report = {
                "id": report_id,
                "status": "已发布",
                "pending": False,
                "abnormal": divergence > 0,
                "pair_task_id": task_id,
                "报告名称": f"{task['任务名称']}-分歧报告",
                "登记编号": f"PAIR-R{report_id:04d}",
                "负责人": task.get("负责人"),
                "发布时间": _now(),
                "案例数量": len(items),
                "分歧数量": divergence,
                "left_model_version": task["left_model_version"],
                "right_model_version": task["right_model_version"],
                "rows": detail_rows,
                "rejected_receipts": [
                    {
                        "receipt_id": r["id"],
                        "case_ref": r["case_ref"],
                        "side": r["side_label"],
                        "call_id": r["call_id"],
                        "reason": r["reject_reason"],
                    }
                    for r in receipts if r["status"] == RECEIPT_REJECTED
                ],
            }
            reports.append(report)

            live_task["status"] = TASK_PUBLISHED
            live_task["pending"] = False
            live_task["abnormal"] = divergence > 0
        return store.find("pair_report", report_id), ""


pair_service = PairService()
