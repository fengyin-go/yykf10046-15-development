"""成对双模型对照端到端领域测试（标准库 unittest，隔离临时数据库）。

覆盖需求中的关键时序：
1. 同案同正文创建任务，分别查到两个模型版本；
2. 左回执正常；右原调用完成但回执发送失败，值班员补算；
3. 旧右回执迟到于「补跑已收件、结果未写入」时刻，只允许一项进报告，另一候选可查原因；
4. 右回执未到时同案普通预测先回来，对照仍显示右侧缺失；
5. 完整报告同时核对左侧原结果与实际采纳的右侧结果，且逐条关联两侧实际调用。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

_TMP = tempfile.mkdtemp(prefix="pair-test-")
os.environ["WORKBENCH_DB"] = os.path.join(_TMP, "workbench.sqlite3")

from app.services.pair import (  # noqa: E402
    CALL_DONE,
    CALL_OPEN,
    CALL_VOID,
    RECEIPT_ADOPTED,
    RECEIPT_REJECTED,
    RECEIPT_VALID,
    SIDE_MISSING,
    SIDE_READY,
    pair_service,
)
from app.store import store  # noqa: E402

CASE_BODY = "同一案例正文：登录后订单页偶发 500，影响下单"
CASE_BODY_2 = "第二组案例正文：导出报表文件名乱码"


def _seed_model(version: str) -> int:
    with store.edit("model"):
        rows = store.rows("model")
        mid = max((int(r["id"]) for r in rows), default=0) + 1
        rows.append({
            "id": mid, "status": "已确认", "pending": False, "abnormal": False,
            "版本号": version, "训练日期": "2026-11-01", "训练样本数": "1000",
            "准确率": "0.9", "登记编号": f"MODE-T{mid}", "负责人": "训练组", "附注": "",
        })
    return mid


def _seed_case(body: str) -> int:
    with store.edit("case"):
        rows = store.rows("case")
        cid = max((int(r["id"]) for r in rows), default=0) + 1
        rows.append({
            "id": cid, "status": "已确认", "pending": False, "abnormal": False,
            "案例描述": body, "收集渠道": "线上", "收件日期": "2026-12-01",
            "紧急程度": "高", "登记编号": f"CASE-T{cid}", "负责人": "值班员", "附注": "",
        })
    return cid


class PairFlowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.left_model = _seed_model("model-v10")
        cls.right_model = _seed_model("model-v20")
        cls.case_id = _seed_case(CASE_BODY)
        cls.case_id_2 = _seed_case(CASE_BODY_2)

    def setUp(self):
        task, err = pair_service.create_task(
            "整组对照-双模型",
            [{"case_id": self.case_id}, {"case_id": self.case_id_2}],
            self.left_model, self.right_model,
        )
        self.assertIsNotNone(task, err)
        self.task_id = task["id"]
        self.items = pair_service.list_items(self.task_id)
        self.item = next(i for i in self.items if i["case_id"] == self.case_id)
        self.item2 = next(i for i in self.items if i["case_id"] == self.case_id_2)
        calls = pair_service.list_calls(self.task_id)
        self.left_call = next(c for c in calls if c["pair_item_id"] == self.item["id"] and c["side"] == "left")
        self.right_call = next(c for c in calls if c["pair_item_id"] == self.item["id"] and c["side"] == "right")
        self.left_call_2 = next(c for c in calls if c["pair_item_id"] == self.item2["id"] and c["side"] == "left")
        self.right_call_2 = next(c for c in calls if c["pair_item_id"] == self.item2["id"] and c["side"] == "right")

    def test_01_same_body_snapshot_and_two_model_versions(self):
        """同案同正文：配对项快照与指纹一致，两侧调用分别绑定两个模型版本。"""
        self.assertEqual(self.item["case_body_snapshot"], CASE_BODY)
        self.assertEqual(self.left_call["body_fingerprint"], self.item["body_fingerprint"])
        self.assertEqual(self.right_call["body_fingerprint"], self.item["body_fingerprint"])
        self.assertEqual(self.left_call["model_id"], self.left_model)
        self.assertEqual(self.right_call["model_id"], self.right_model)
        self.assertNotEqual(self.left_call["model_id"], self.right_call["model_id"])
        self.assertEqual(self.left_call["status"], CALL_OPEN)
        check = pair_service.check_task(self.task_id)
        self.assertEqual(check["total"], 2)
        self.assertEqual(check["ready"], 0)
        self.assertEqual(check["waiting"], 2)
        self.assertEqual(check["items"][0]["missing_sides"], ["left", "right"])

    def test_02_routine_prediction_does_not_fill_comparison_side(self):
        """右对照回执未到时，同案普通预测先回来，对照仍显示右侧缺失。"""
        routine, _, accepted = pair_service.deliver_routine_receipt(
            self.item["id"], "right",
            predicted_category="性能问题", confidence=0.81,
        )
        self.assertFalse(accepted)
        self.assertEqual(routine["status"], RECEIPT_REJECTED)
        self.assertIn("常规预测", routine["reject_reason"])
        pair_service.write_results(self.task_id)
        detail = pair_service.item_detail(self.item["id"])
        self.assertIsNone(detail["item"]["right_adopted_call_id"])
        self.assertEqual(detail["item"]["status"], SIDE_MISSING)
        self.assertTrue(any(c["side"] == "right" for c in detail["can_recompute"]))
        check = pair_service.check_task(self.task_id)
        row = next(r for r in check["items"] if r["item_id"] == self.item["id"])
        self.assertIn("right", row["missing_sides"])

    def test_03_full_flow_recompute_late_receipt_and_publish(self):
        """完整叙事：左已回→右发送失败→普通预测先到不算数→补算→旧回执迟到→报告只采纳一项。"""
        # 左侧正常回执并写入
        pair_service.deliver_receipt(
            self.left_call["id"], purpose="对照",
            predicted_category="性能问题", confidence=0.92,
            evidence="堆栈指向订单服务超时", case_body=CASE_BODY,
        )
        pair_service.write_results(self.task_id)
        self.item = store.find("pair_item", self.item["id"])
        self.assertEqual(self.item["left_adopted_call_id"], self.left_call["id"])
        self.assertIsNone(self.item["right_adopted_call_id"])

        # 右侧原调用「曾完成但发送回执失败」：服务端未收到回执，调用仍待回执。
        self.assertEqual(self.right_call["status"], CALL_OPEN)

        # 右回执没到时，同案普通预测先回来：不能当成对照返回，右侧仍缺失。
        routine, _, accepted = pair_service.deliver_routine_receipt(
            self.item["id"], "right",
            predicted_category="性能问题", confidence=0.8,
        )
        self.assertFalse(accepted)
        self.assertEqual(routine["status"], RECEIPT_REJECTED)

        # 值班员从对应案例详情继续补算
        detail = pair_service.item_detail(self.item["id"])
        recompute_entry = next(c for c in detail["can_recompute"] if c["side"] == "right")
        self.assertEqual(recompute_entry["action"], "补算")
        rerun_call, _ = pair_service.recompute(self.item["id"], "right")
        self.assertEqual(store.find("pair_call", self.right_call["id"])["status"], CALL_VOID)
        self.assertEqual(rerun_call["status"], CALL_OPEN)
        self.assertEqual(rerun_call["attempt"], 2)

        # 补跑回执先收件（尚未写入结果）
        rerun_receipt, _, accepted = pair_service.deliver_receipt(
            rerun_call["id"], purpose="对照",
            predicted_category="配置问题", confidence=0.77,
            evidence="网关超时配置过短", case_body=CASE_BODY,
        )
        self.assertTrue(accepted)
        self.assertEqual(rerun_receipt["status"], RECEIPT_VALID)

        # 旧右回执此刻才迟到：拒绝并留下可查原因，不能与补跑结果一起计入。
        late, _, late_accepted = pair_service.deliver_receipt(
            self.right_call["id"], purpose="对照",
            predicted_category="性能问题", confidence=0.66, case_body=CASE_BODY,
        )
        self.assertFalse(late_accepted)
        self.assertEqual(late["status"], RECEIPT_REJECTED)
        self.assertIn("作废", late["reject_reason"])
        self.assertIn(str(self.right_call["id"]), late["reject_reason"])

        # 写入结果：同一侧只采纳补跑这一项
        pair_service.write_results(self.task_id)
        self.item = store.find("pair_item", self.item["id"])
        self.assertEqual(self.item["right_adopted_call_id"], rerun_call["id"])
        self.assertEqual(store.find("pair_receipt", rerun_receipt["id"])["status"], RECEIPT_ADOPTED)
        self.assertEqual(store.find("pair_receipt", late["id"])["status"], RECEIPT_REJECTED)

        # 第二案例两侧原调用正常返回（结论一致，不计分歧）
        pair_service.deliver_receipt(
            self.left_call_2["id"], purpose="对照",
            predicted_category="兼容性问题", confidence=0.88, case_body=CASE_BODY_2,
        )
        pair_service.deliver_receipt(
            self.right_call_2["id"], purpose="对照",
            predicted_category="兼容性问题", confidence=0.71, case_body=CASE_BODY_2,
        )
        pair_service.write_results(self.task_id)
        self.assertEqual(store.find("pair_item", self.item2["id"])["status"], SIDE_READY)
        self.assertEqual(pair_service.check_task(self.task_id)["waiting"], 0)

        # 发布报告：逐条关联两边实际调用，核对左原结果与实际采纳的右结果
        report, err = pair_service.publish_report(self.task_id)
        self.assertIsNotNone(report, err)
        self.assertEqual(report["案例数量"], 2)
        self.assertEqual(report["分歧数量"], 1)

        row1 = next(r for r in report["rows"] if r["case_ref"] == self.item["case_ref"])
        self.assertEqual(row1["left"]["call_id"], self.left_call["id"])
        self.assertEqual(row1["left"]["predicted_category"], "性能问题")
        self.assertEqual(row1["right"]["call_id"], rerun_call["id"])
        self.assertEqual(row1["right"]["predicted_category"], "配置问题")
        self.assertNotEqual(row1["right"]["call_id"], self.right_call["id"])
        self.assertTrue(row1["is_divergence"])
        self.assertIsNotNone(row1["left"]["receipt_id"])
        self.assertIsNotNone(row1["right"]["receipt_id"])
        self.assertEqual(row1["body_fingerprint"], self.item["body_fingerprint"])

        # 被拒绝的同侧候选（迟到旧右回执 + 常规预测）可查原因，但不计入报告结果
        rejected = report["rejected_receipts"]
        reasons = " ".join(r["reason"] for r in rejected)
        self.assertIn("作废", reasons)
        self.assertIn("常规预测", reasons)
        adopted_right_calls = [r["right"]["call_id"] for r in report["rows"]]
        self.assertNotIn(self.right_call["id"], adopted_right_calls)

        self.assertEqual(pair_service.get_task(self.task_id)["status"], "已发布")
        again, again_msg = pair_service.write_results(self.task_id)
        self.assertIsNone(again)
        self.assertIn("已发布", again_msg)

    def test_04_fingerprint_mismatch_rejected(self):
        """同案对照须使用同一份案例正文：正文被改动的回执拒绝并可查原因。"""
        bad, _, accepted = pair_service.deliver_receipt(
            self.left_call_2["id"], purpose="对照", predicted_category="其他",
            confidence=0.5, case_body=CASE_BODY_2 + "被人改过的正文",
        )
        self.assertFalse(accepted)
        self.assertEqual(bad["status"], RECEIPT_REJECTED)
        self.assertIn("指纹", bad["reject_reason"])
        # 被拒后该侧仍可从案例详情补算
        detail = pair_service.item_detail(self.item2["id"])
        self.assertTrue(any(c["side"] == "left" for c in detail["can_recompute"]))

    def test_05_publish_blocked_when_side_missing(self):
        """接口恢复后仍缺一侧的项不能发布，并指明缺哪一侧。"""
        pair_service.deliver_receipt(
            self.left_call["id"], purpose="对照",
            predicted_category="性能问题", confidence=0.9, case_body=CASE_BODY,
        )
        pair_service.write_results(self.task_id)
        report, message = pair_service.publish_report(self.task_id)
        self.assertIsNone(report)
        self.assertIn("缺少一侧", message)
        self.assertIn(self.item["case_ref"], message)

    def test_06_duplicate_receipt_and_same_model_rejected(self):
        """重复回执拒绝登记；同模型版本不能组成对照；模型须已确认。"""
        pair_service.deliver_receipt(
            self.left_call["id"], purpose="对照",
            predicted_category="x", confidence=0.9, case_body=CASE_BODY,
        )
        dup, dup_msg, accepted = pair_service.deliver_receipt(
            self.left_call["id"], purpose="对照",
            predicted_category="y", confidence=0.8, case_body=CASE_BODY,
        )
        self.assertIsNone(dup)
        self.assertFalse(accepted)
        self.assertIn("重复送达", dup_msg)

        bad_task, err = pair_service.create_task(
            "非法对照", [{"case_id": self.case_id}],
            self.left_model, self.left_model,
        )
        self.assertIsNone(bad_task)
        self.assertIn("不同的模型版本", err)

        missing, err = pair_service.create_task(
            "缺模型对照", [{"case_id": self.case_id}],
            self.left_model, 999999,
        )
        self.assertIsNone(missing)
        self.assertIn("模型版本不存在", err)


if __name__ == "__main__":
    unittest.main(verbosity=2)
