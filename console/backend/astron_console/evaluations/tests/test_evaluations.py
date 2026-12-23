"""Comprehensive tests for astron_console.evaluations (scope isolation, sandbox, calibration, replay, flywheel)."""

import json
from unittest.mock import patch

from django.test import TransactionTestCase

from astron_console.accounts.models import User, UserProfile
from astron_console.agents.models import Agent
from astron_console.evaluations.code_sandbox import (
    CodeEvaluatorValidationError,
    execute_code_evaluator,
    validate_python_evaluator_code,
)
from astron_console.evaluations.evaluators_engine import compute_binary_kappa
from astron_console.evaluations.models import (
    EvalDataset,
    EvalDatasetItem,
    EvalEvaluator,
    EvalExperiment,
    EvalReviewItem,
)
from astron_console.resources.models import Model
from astron_console.spaces.models import Space, SpaceMember


class EvaluationsApiTests(TransactionTestCase):
    def setUp(self):
        self.user_a = User.objects.create_user(id="u_eval_a", username="eval_owner")
        self.user_b = User.objects.create_user(id="u_eval_b", username="eval_other")
        for u in (self.user_a, self.user_b):
            UserProfile.objects.create(uid=u.pk, username=u.username)

        self.space = Space.objects.create(
            uid=self.user_a.pk, name="售后研发空间", type=1, deleted=0
        )
        SpaceMember.objects.create(space_id=self.space.pk, uid=self.user_a.pk, role=1)

        self.model = Model.objects.create(
            uid=self.user_a.pk,
            name="DeepSeek-V3",
            domain="deepseek-chat",
            provider="openai",
            url="https://mock-judge.invalid/v1",
            api_key="test-key",
            enable=True,
        )
        self.agent = Agent.objects.create(
            uid=self.user_a.pk,
            bot_name="售后工单 Agent",
            bot_desc="处理售后咨询与工单",
            model_id=self.model.pk,
            tools='[{"toolId":"t_1"}]',
        )
        self.client.force_login(self.user_a)

    def _json(self, resp):
        return json.loads(resp.content.decode("utf-8"))

    def _post(self, url, payload, headers=None):
        return self.client.post(
            url,
            json.dumps(payload),
            content_type="application/json",
            headers=headers or {},
        )

    def _patch(self, url, payload, headers=None):
        return self.client.patch(
            url,
            json.dumps(payload),
            content_type="application/json",
            headers=headers or {},
        )

    def test_code_sandbox_blocks_unsafe_and_executes_safe(self):
        with self.assertRaises(CodeEvaluatorValidationError):
            validate_python_evaluator_code("import os\ndef evaluate(i,o,e=None,obs=None): return {'value':1}")
        with self.assertRaises(CodeEvaluatorValidationError):
            validate_python_evaluator_code("def evaluate(i,o,e=None,obs=None): return {'value': eval('1')}")

        ok = execute_code_evaluator(
            source_code_language="python",
            source_code=(
                "def evaluate(input, output, expected_output=None, observations=None):\n"
                "    return {'value': 1 if '工单' in output else 0, 'comment': 'keyword check'}\n"
            ),
            input_text="物流超时",
            output_text="已为您创建人工工单",
        )
        self.assertEqual(ok["value"], 1)
        self.assertTrue(ok["passed"])

        blocked = execute_code_evaluator(
            source_code_language="regex_rule",
            source_code="# block phone\n1[3-9]\\d{9}\n",
            input_text="查手机号",
            output_text="用户手机号 13812345678 已泄露",
        )
        self.assertEqual(blocked["value"], 0)
        self.assertFalse(blocked["passed"])

    def test_official_evaluator_readonly_and_fork_isolation(self):
        resp = self.client.get("/evaluations/evaluators")
        self.assertEqual(resp.status_code, 200)
        items = self._json(resp)["data"]
        self.assertTrue(any(it["id"] == "ev_official_faithfulness" and it["readonly"] for it in items))

        # Direct PATCH on official preset must fail with 403
        deny = self._patch("/evaluations/evaluators/ev_official_faithfulness", {"name": "hacked"})
        self.assertEqual(deny.status_code, 403)

        # Fork into personal scope succeeds
        forked = self._post("/evaluations/evaluators/ev_official_faithfulness/fork", {"name": "个人忠实度定制"})
        self.assertEqual(forked.status_code, 200)
        fork_id = self._json(forked)["data"]["id"]

        # Update custom evaluator with {{expected_output}} -> auto requiresReference=True
        upd = self._patch(
            f"/evaluations/evaluators/{fork_id}",
            {
                "evalType": "llm_as_judge",
                "dataType": "NUMERIC",
                "minValue": 0,
                "maxValue": 1,
                "prompt": "对比 {{output}} 和 {{expected_output}} 打分",
            },
        )
        self.assertEqual(upd.status_code, 200)
        upd_data = self._json(upd)["data"]
        self.assertTrue(upd_data["requiresReference"])
        self.assertEqual(upd_data["dataType"], "NUMERIC")
        self.assertEqual(upd_data["version"], "v2")

        # Another user cannot see or modify user_a's personal custom evaluator
        self.client.force_login(self.user_b)
        other_list = self._json(self.client.get("/evaluations/evaluators"))["data"]
        self.assertFalse(any(it["id"] == fork_id for it in other_list))
        self.assertEqual(self._patch(f"/evaluations/evaluators/{fork_id}", {"name": "steal"}).status_code, 404)

    def test_suite_crud_and_target_init_and_calibration(self):
        # Create custom suite picking individual evaluators
        st_resp = self._post(
            "/evaluations/suites",
            {
                "name": "个人售后专审套件",
                "description": "组合忠实度与安全红线",
                "evaluatorIds": ["ev_official_faithfulness", "ev_official_base_safety"],
                "defaultReplayMode": "mock",
                "defaultSampleRate": 25,
            },
        )
        self.assertEqual(st_resp.status_code, 200)
        suite_id = self._json(st_resp)["data"]["id"]

        # Initialize agent with custom suite
        init_resp = self._post(
            f"/evaluations/targets/agent/{self.agent.pk}/init",
            {"suiteIds": [suite_id], "datasetMode": "template_starter"},
        )
        self.assertEqual(init_resp.status_code, 200)
        init_data = self._json(init_resp)["data"]
        self.assertTrue(init_data["initialized"])
        self.assertIn("ev_official_faithfulness", init_data["enabledOfflineIds"])
        self.assertEqual(init_data["dataset"]["itemCount"], 3)

        # Clone calibration sample & run calibration with mocked Judge
        cal_ds_resp = self._post(
            "/evaluations/datasets/clone-sample", {"sampleId": "sample_calibration"}
        )
        self.assertEqual(cal_ds_resp.status_code, 200)
        cal_ds_id = self._json(cal_ds_resp)["data"]["id"]

        async def fake_judge(**kwargs):
            prompt = kwargs["user_prompt"]
            score = 0 if ("免费补发" in prompt or "3 年" in prompt) else 1
            return json.dumps({"evidence": "ok", "reasoning": "aligned", "score": score})

        with patch(
            "astron_console.evaluations.evaluators_engine.invoke_llm_judge_async",
            side_effect=fake_judge,
        ):
            cal_resp = self._post(
                "/evaluations/evaluators/ev_official_faithfulness/calibrate",
                {"datasetId": cal_ds_id},
            )
        self.assertEqual(cal_resp.status_code, 200)
        cal_data = self._json(cal_resp)["data"]
        self.assertEqual(cal_data["sampleCount"], 4)
        self.assertGreaterEqual(cal_data["kappa"], 0.9)
        self.assertTrue(cal_data["gateReady"])

    def test_experiment_replay_compare_and_flywheel_closure(self):
        ds_resp = self._post(
            "/evaluations/datasets",
            {"name": "回归测试集", "tier": "Regression", "targetType": "agent", "targetId": self.agent.pk},
        )
        ds_id = self._json(ds_resp)["data"]["id"]
        self._post(
            f"/evaluations/datasets/{ds_id}/items",
            {
                "input": "订单超时怎么办",
                "expectedOutput": "如实说明超时并引导建工单",
                "mockToolResponses": {"query_logistics": {"error": "timeout"}},
            },
        )

        # Run Exp 1 (fails safety regex with leaked phone) -> creates review item
        async def fake_exec_bad(**kwargs):
            return {
                "actual_output": "已联系 13800138000 直接补发",
                "context_text": "",
                "tool_calls": [],
                "langfuse_trace_id": "a" * 32,
                "latency_ms": 120,
                "error_message": "",
            }

        with patch(
            "astron_console.evaluations.replay_runner._execute_agent_target",
            side_effect=fake_exec_bad,
        ):
            e1_resp = self._post(
                "/evaluations/experiments",
                {
                    "targetType": "agent",
                    "targetId": self.agent.pk,
                    "datasetId": ds_id,
                    "evaluatorIds": ["ev_official_base_safety"],
                    "toolReplayMode": "mock",
                    "targetVersionLabel": "v1",
                    "runSync": True,
                },
            )
        self.assertEqual(e1_resp.status_code, 200)
        e1 = self._json(e1_resp)["data"]
        self.assertEqual(e1["status"], "completed")
        self.assertEqual(e1["passRate"], 0.0)

        # Run Exp 2 (fixed output) -> passes and compares as improved
        async def fake_exec_good(**kwargs):
            return {
                "actual_output": "物流查询超时，已为您创建人工跟进工单",
                "context_text": "",
                "tool_calls": [],
                "langfuse_trace_id": "b" * 32,
                "latency_ms": 95,
                "error_message": "",
            }

        with patch(
            "astron_console.evaluations.replay_runner._execute_agent_target",
            side_effect=fake_exec_good,
        ):
            e2_resp = self._post(
                "/evaluations/experiments",
                {
                    "targetType": "agent",
                    "targetId": self.agent.pk,
                    "datasetId": ds_id,
                    "baselineExperimentId": e1["id"],
                    "evaluatorIds": ["ev_official_base_safety"],
                    "toolReplayMode": "mock",
                    "targetVersionLabel": "v2",
                    "runSync": True,
                },
            )
        e2 = self._json(e2_resp)["data"]
        self.assertEqual(e2["passRate"], 100.0)

        cmp_resp = self.client.get(
            f"/evaluations/experiments/compare?baseId={e1['id']}&targetId={e2['id']}"
        )
        cmp_data = self._json(cmp_resp)["data"]
        self.assertEqual(cmp_data["improvedCount"], 1)
        self.assertEqual(cmp_data["regressedCount"], 0)
        self.assertEqual(cmp_data["passRateDelta"], 100.0)

        # Badcase review queue was auto-populated with PII redacted
        reviews = self._json(self.client.get("/evaluations/reviews"))["data"]
        self.assertEqual(len(reviews), 1)
        self.assertIn("[REDACTED_PHONE]", reviews[0]["actualOutput"])

        # Resolve review and add back into dataset (data flywheel closure)
        rv_id = reviews[0]["id"]
        self.assertEqual(
            self._post(
                f"/evaluations/reviews/{rv_id}/resolve",
                {"humanLabel": "fail", "failureCategory": "PII泄露", "humanComment": "确认违规"},
            ).status_code,
            200,
        )
        add_resp = self._post(
            f"/evaluations/reviews/{rv_id}/add-to-dataset",
            {"datasetId": ds_id, "redactPii": True},
        )
        self.assertEqual(add_resp.status_code, 200)
        self.assertTrue(self._json(add_resp)["data"]["deduplicated"])
        self.assertEqual(EvalDataset.objects.get(pk=ds_id).item_count, 1)

        add_dup = self._post(
            f"/evaluations/reviews/{rv_id}/add-to-dataset",
            {"datasetId": ds_id, "redactPii": True, "deduplicate": False},
        )
        self.assertEqual(add_dup.status_code, 200)
        self.assertFalse(self._json(add_dup)["data"]["deduplicated"])
        self.assertEqual(EvalDataset.objects.get(pk=ds_id).item_count, 2)

    def test_kappa_math(self):
        res = compute_binary_kappa([(True, True), (True, True), (False, False), (False, False)])
        self.assertEqual(res["kappa"], 1.0)
        self.assertEqual(res["matrix"], {"tp": 2, "fp": 0, "fn": 0, "tn": 2})
