"""成对对照 HTTP 接口端到端测试：启动真实 uvicorn 进程，用标准库 urllib 调用。

验证 /api/pair/* 固定路由未被通用 /api/{module} 动态路由抢占，
并在真实网络层走通「创建→回执→补算→迟到回执→核对→发布报告」全链路。
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
VENV_PYTHON = os.path.join(ROOT, ".venv", "bin", "python")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class PairApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="pair-api-")
        cls.port = _free_port()
        env = dict(os.environ, WORKBENCH_DB=os.path.join(cls.tmp, "workbench.sqlite3"))
        cls.proc = subprocess.Popen(
            [
                VENV_PYTHON, "-m", "uvicorn", "app.main:app",
                "--host", "127.0.0.1", "--port", str(cls.port),
            ],
            cwd=ROOT, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        base = f"http://127.0.0.1:{cls.port}/api/health"
        for _ in range(50):
            try:
                with urllib.request.urlopen(base, timeout=1) as resp:
                    if resp.status == 200:
                        break
            except OSError:
                time.sleep(0.2)
        else:
            cls.proc.terminate()
            raise RuntimeError("后端服务未在预期时间内启动")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=10)

    def request(self, method: str, path: str, payload: dict | None = None,
                expect_error: bool = False):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=data, method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = json.loads(exc.read().decode("utf-8"))
            if not expect_error:
                raise AssertionError(f"{method} {path} 返回 {exc.code}: {body}") from None
            return exc.code, body

    def test_full_pair_flow_over_http(self):
        # 准备两个已确认模型与一个案例（走通用资源路由登记后确认）
        _, model_a = self.request("POST", "/api/model", {"values": {
            "版本号": "http-v1", "训练日期": "2026-11-01", "训练样本数": "100",
        }})
        _, model_b = self.request("POST", "/api/model", {"values": {
            "版本号": "http-v2", "训练日期": "2026-11-02", "训练样本数": "100",
        }})
        for created in (model_a, model_b):
            mid = created["entry"]["id"]
            self.request("POST", f"/api/model/{mid}/actions", {"action": "确认模型"})
        _, case_resp = self.request("POST", "/api/case", {"values": {
            "案例描述": "HTTP 链路同案正文", "收集渠道": "线上", "收件日期": "2026-12-03",
        }})
        case_id = case_resp["entry"]["id"]

        # 1. 创建成对任务（同案同正文，两个模型版本）
        status, created = self.request("POST", "/api/pair/tasks", {
            "task_name": "HTTP成对对照",
            "case_ids": [case_id],
            "left_model_id": model_a["entry"]["id"],
            "right_model_id": model_b["entry"]["id"],
        })
        self.assertEqual(status, 200)
        self.assertTrue(created["ok"])
        task_id = created["entry"]["id"]

        # 固定路由未被 /api/{module} 抢占：能拿到配对项与调用
        status, items_resp = self.request("GET", f"/api/pair/tasks/{task_id}/items")
        self.assertEqual(status, 200)
        self.assertEqual(items_resp["total"], 1)
        item_id = items_resp["items"][0]["id"]
        fingerprint = items_resp["items"][0]["body_fingerprint"]

        status, calls_resp = self.request("GET", f"/api/pair/tasks/{task_id}/calls")
        self.assertEqual(status, 200)
        calls = calls_resp["items"]
        left_call = next(c for c in calls if c["side"] == "left")
        right_call = next(c for c in calls if c["side"] == "right")

        # 未知模块仍由通用路由返回 404，说明两套路由共存正常
        code, body = self.request("GET", "/api/pair_task", expect_error=True)
        self.assertEqual(code, 404)
        self.assertIn("未知业务模块", body["detail"])

        # 2. 左回执正常；右侧模拟发送失败（不送达），常规预测先到不算数
        status, left_receipt = self.request(
            "POST", f"/api/pair/calls/{left_call['id']}/receipts",
            {"purpose": "对照", "predicted_category": "性能问题", "confidence": 0.91,
             "case_body": "HTTP 链路同案正文"},
        )
        self.assertEqual(left_receipt["entry"]["status"], "有效")

        status, routine = self.request(
            "POST", f"/api/pair/items/{item_id}/routine-receipts",
            {"side": "right", "predicted_category": "性能问题", "confidence": 0.7},
            expect_error=True,
        )
        self.assertEqual(status, 422)
        self.assertIn("常规预测", routine["detail"]["reject_reason"])

        # 3. 补算右侧
        status, recompute = self.request(
            "POST", f"/api/pair/items/{item_id}/recompute", {"side": "right"})
        rerun_call = recompute["entry"]
        self.assertEqual(rerun_call["attempt"], 2)

        # 补跑回执先收件
        self.request("POST", f"/api/pair/calls/{rerun_call['id']}/receipts", {
            "purpose": "对照", "predicted_category": "配置问题", "confidence": 0.65,
            "case_body": "HTTP 链路同案正文",
        })
        # 迟到的原右回执：HTTP 422，记录已留痕、原因可查
        code, late = self.request(
            "POST", f"/api/pair/calls/{right_call['id']}/receipts",
            {"purpose": "对照", "predicted_category": "性能问题", "confidence": 0.6,
             "case_body": "HTTP 链路同案正文"},
            expect_error=True,
        )
        self.assertEqual(code, 422)
        self.assertIn("作废", late["detail"]["reject_reason"])
        self.assertIsNotNone(late["detail"]["receipt_id"])

        # 未写入前核对视图仍显示右侧缺失（送达≠采纳）
        status, check = self.request("GET", f"/api/pair/tasks/{task_id}/check")
        self.assertEqual(check["waiting"], 1)
        self.assertIn("right", check["items"][0]["missing_sides"])

        # 4. 写入结果后两侧已齐
        self.request("POST", f"/api/pair/tasks/{task_id}/write-results", {})
        status, check = self.request("GET", f"/api/pair/tasks/{task_id}/check")
        self.assertEqual(check["ready"], 1)
        self.assertEqual(check["waiting"], 0)

        # 5. 发布报告：左原结果 + 实际采纳的右补算结果，逐条关联实际调用
        status, published = self.request("POST", f"/api/pair/tasks/{task_id}/publish", {})
        self.assertTrue(published["ok"])
        report = published["entry"]
        row = report["rows"][0]
        self.assertEqual(row["body_fingerprint"], fingerprint)
        self.assertEqual(row["left"]["call_id"], left_call["id"])
        self.assertEqual(row["left"]["predicted_category"], "性能问题")
        self.assertEqual(row["right"]["call_id"], rerun_call["id"])
        self.assertEqual(row["right"]["predicted_category"], "配置问题")
        self.assertNotEqual(row["right"]["call_id"], right_call["id"])
        reasons = " ".join(r["reason"] for r in report["rejected_receipts"])
        self.assertIn("作废", reasons)
        self.assertIn("常规预测", reasons)
        # 同案同正文：报告行与回执都能关联到案例登记编号
        self.assertTrue(row["case_ref"].startswith("CASE-"))
        self.assertTrue(
            all(r["case_ref"].startswith("CASE-") for r in report["rejected_receipts"]))

        # 报告列表可查；已发布任务再写结果被拒
        status, reports = self.request("GET", "/api/pair/reports")
        self.assertEqual(reports["total"], 1)
        code, body = self.request(
            "POST", f"/api/pair/tasks/{task_id}/write-results", {}, expect_error=True)
        self.assertEqual(code, 400)
        self.assertIn("已发布", body["detail"])

    def test_existing_modules_and_overview_still_work(self):
        """store 改造不影响既有 20 个通用模块：概览计数与通用列表/动作仍可用。"""
        status, overview = self.request("GET", "/api/overview")
        self.assertEqual(status, 200)
        names = [m["name"] for m in overview["modules"]]
        for expected in ("case", "model", "batch", "comparison",
                         "pair_task", "pair_item", "pair_call", "pair_receipt", "pair_report"):
            self.assertIn(expected, names)
        self.assertEqual(overview["cards"][0]["value"], len(names))

        # 通用资源路由只服务注册了领域服务的 20 个模块；
        # pair_* 刻意不进通用路由，避免绕过对照规则做通用增改。
        pair_modules = {"pair_task", "pair_item", "pair_call", "pair_receipt", "pair_report"}
        generic_names = [name for name in names if name not in pair_modules]
        for name in generic_names:
            status, page = self.request("GET", f"/api/{name}?page=1&size=5")
            self.assertEqual(status, 200, name)
            self.assertIn("items", page)
        for name in pair_modules:
            code, _ = self.request("GET", f"/api/{name}", expect_error=True)
            self.assertEqual(code, 404, name)

        # 通用动作链路仍正常（batch 登记→确认批次）
        _, created = self.request("POST", "/api/batch", {"values": {
            "任务名称": "通用模块冒烟批次", "案例数量": "1", "开始时间": "2026-12-03",
        }})
        batch_id = created["entry"]["id"]
        status, acted = self.request(
            "POST", f"/api/batch/{batch_id}/actions", {"action": "确认批次"})
        self.assertEqual(status, 200)
        self.assertEqual(acted["entry"]["status"], "已确认")


if __name__ == "__main__":
    unittest.main(verbosity=2)
