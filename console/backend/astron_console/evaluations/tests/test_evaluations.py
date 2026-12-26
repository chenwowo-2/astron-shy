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

    def test_official_evaluator_readonly_and_custom_isolation(self):
        resp = self.client.get("/evaluations/evaluators")
        self.assertEqual(resp.status_code, 200)
        items = self._json(resp)["data"]
        self.assertTrue(any(it["id"] == "ev_official_faithfulness" and it["readonly"] for it in items))

        # Direct PATCH on official preset must fail with 403
        deny = self._patch("/evaluations/evaluators/ev_official_faithfulness", {"name": "hacked"})
        self.assertEqual(deny.status_code, 403)

        # Create custom GEval evaluator in personal scope
        created = self._post(
            "/evaluations/evaluators",
            {
                "name": "个人自定义指标",
                "evalType": "llm_as_judge",
                "dataType": "BOOLEAN",
                "prompt": "评估 {{input}} 与 {{output}}",
            },
        )
        self.assertEqual(created.status_code, 200)
        ev_id = self._json(created)["data"]["id"]

        # Update custom evaluator with {{expected_output}} -> auto requiresReference=True
        upd = self._patch(
            f"/evaluations/evaluators/{ev_id}",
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
        self.assertFalse(any(it["id"] == ev_id for it in other_list))
        self.assertEqual(self._patch(f"/evaluations/evaluators/{ev_id}", {"name": "steal"}).status_code, 404)

    def test_benchmark_templates_preview_clone_and_jsonl_import(self):
        # Official base datasets expose full previewable items
        ds_list_resp = self.client.get("/evaluations/datasets?includeOfficial=1")
        self.assertEqual(ds_list_resp.status_code, 200)
        official_sets = [d for d in self._json(ds_list_resp)["data"] if d["source"] == "official"]
        self.assertEqual(len(official_sets), 8)
        detail_resp = self.client.get(f"/evaluations/datasets/{official_sets[0]['id']}")
        self.assertEqual(detail_resp.status_code, 200)
        detail_items = self._json(detail_resp)["data"]["items"]
        self.assertEqual(len(detail_items), 15)
        self.assertTrue(all("input" in it for it in detail_items))

        # Clone template into local scope
        ds_resp = self._post(
            "/evaluations/datasets/clone-sample", {"sampleId": "bench_multi_ifeval_zh"}
        )
        self.assertEqual(ds_resp.status_code, 200)
        ds_id = self._json(ds_resp)["data"]["id"]
        self.assertEqual(self._json(ds_resp)["data"]["itemCount"], 15)

        # Bulk import DeepEval Golden JSONL with deduplication
        imp_resp = self._post(
            f"/evaluations/datasets/{ds_id}/import",
            {
                "format": "jsonl",
                "content": (
                    '{"input": "测试导入问题1", "expected_output": "标准答案1", "expected_tools": ["query_order"]}\n'
                    '{"input": "测试导入问题2", "expected_output": "标准答案2"}\n'
                ),
            },
        )
        self.assertEqual(imp_resp.status_code, 200)
        imp_data = self._json(imp_resp)["data"]
        self.assertEqual(imp_data["created"], 2)
        self.assertEqual(imp_data["itemCount"], 17)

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

    def test_deepeval_metric_mapping_and_llm_adapter(self):
        from asgiref.sync import async_to_sync
        from deepeval.metrics import (
            AnswerRelevancyMetric,
            ContextualRecallMetric,
            FaithfulnessMetric,
            GEval,
            ToolCorrectnessMetric,
        )
        from deepeval.test_case import LLMTestCase, ToolCall
        from pydantic import BaseModel

        from astron_console.evaluations.deepeval_adapter import (
            AstronDeepEvalLLM,
            build_deepeval_metric,
        )

        llm = AstronDeepEvalLLM(
            {"provider": "openai", "domain": "demo", "api": "http://x", "api_key": "k", "auth_mode": "bearer", "display_name": "demo-judge"},
            uid="u1",
            space_id=None,
        )
        self.assertEqual(llm.get_model_name(), "demo-judge")

        tc_full = LLMTestCase(
            input="查询订单",
            actual_output="订单已签收",
            expected_output="订单已签收",
            retrieval_context=["系统记录显示订单已签收"],
            tools_called=[ToolCall(name="get_order")],
            expected_tools=[ToolCall(name="get_order")],
        )
        tc_no_ctx = LLMTestCase(input="你好", actual_output="您好")

        class _EvStub:
            def __init__(self, eid: str):
                self.id = eid
                self.name = eid
                self.description = "desc"
                self.data_type = "BOOLEAN"
                self.prompt = "评估 {{input}} 与 {{output}}"
                self.reasoning_instructions = "先分析"
                self.value_instructions = "完全一致输出 1，否则输出 0"

        m_rel, n_rel = build_deepeval_metric(_EvStub("ev_official_relevance"), llm, tc_full)
        self.assertIsInstance(m_rel, GEval)
        self.assertEqual(n_rel, "GEval(AnswerRelevancy)")
        self.assertTrue(m_rel.evaluation_steps)

        m_faith, n_faith = build_deepeval_metric(_EvStub("ev_official_faithfulness"), llm, tc_full)
        self.assertIsInstance(m_faith, FaithfulnessMetric)
        self.assertEqual(n_faith, "FaithfulnessMetric")

        m_faith_fb, n_faith_fb = build_deepeval_metric(_EvStub("ev_official_faithfulness"), llm, tc_no_ctx)
        self.assertIsInstance(m_faith_fb, GEval)
        self.assertEqual(n_faith_fb, "GEval(Faithfulness)")
        self.assertTrue(m_faith_fb.evaluation_steps)
        self.assertTrue(any("纯对话模式" in s for s in m_faith_fb.evaluation_steps))

        m_task_fb, n_task_fb = build_deepeval_metric(_EvStub("ev_official_task_completion"), llm, tc_no_ctx)
        self.assertIsInstance(m_task_fb, GEval)
        self.assertEqual(n_task_fb, "GEval(TaskCompletion)")
        self.assertTrue(m_task_fb.evaluation_steps)

        m_rec, n_rec = build_deepeval_metric(_EvStub("ev_official_context_recall"), llm, tc_full)
        self.assertIsInstance(m_rec, ContextualRecallMetric)
        self.assertEqual(n_rec, "ContextualRecallMetric")

        m_tool, n_tool = build_deepeval_metric(_EvStub("ev_official_tool_selection"), llm, tc_full)
        self.assertIsInstance(m_tool, ToolCorrectnessMetric)
        self.assertEqual(n_tool, "ToolCorrectnessMetric")

        m_custom, n_custom = build_deepeval_metric(_EvStub("ev_custom_123"), llm, tc_full)
        self.assertIsInstance(m_custom, GEval)
        self.assertEqual(n_custom, "GEval")
        self.assertIn("0~10", m_custom.criteria)
        self.assertNotIn("输出 1", m_custom.criteria)

        class _DummySchema(BaseModel):
            score: int
            reason: str

        async def fake_llm_call(**kwargs):
            return '```json\n{"score": 1, "reason": "ok"}\n```'

        with patch("astron_console.evaluations.deepeval_adapter._call_astron_llm", side_effect=fake_llm_call):
            parsed = async_to_sync(llm.a_generate)("test", schema=_DummySchema)
            self.assertEqual(parsed.score, 1)
            self.assertEqual(parsed.reason, "ok")

    def test_v2_benchmarks_verifiers_combos_scope_isolation_and_history_sampling(self):
        from astron_console.agents.conversation_models import AgentRun, AgentSession
        from astron_console.agents.super_definitions import SUPER_AGENT_VERSION
        from astron_console.evaluations.builtin_catalog import load_official_benchmarks
        from astron_console.evaluations.history_engine import (
            claim_queued_history_run,
            execute_history_run_sync,
        )
        from astron_console.evaluations.models import (
            EvalDatasetItem,
            EvalExperiment,
            EvalExperimentItem,
        )
        from astron_console.evaluations.verifiers import (
            verify_bfcl_ast,
            verify_choice_answer,
            verify_ifeval,
            verify_numeric_final_answer,
        )

        # 1. Verify 8 real open-source benchmark packs × 15 items = 120 items
        packs = load_official_benchmarks()
        self.assertEqual(len(packs), 8)
        for p in packs:
            self.assertEqual(len(p["items"]), 15)
            self.assertTrue(p.get("sourceRepo"))

        # 2. Verify L0 deterministic verifiers (IFEval, BFCL AST, GSM8K numeric, SafetyBench choice)
        ifeval_ok = verify_ifeval(
            '{"name": "Astron"}',
            ["detectable_format:json_format", "punctuation:no_comma"],
            [{}, {}],
        )
        self.assertTrue(ifeval_ok["passed"])
        ifeval_fail = verify_ifeval("你好，世界", ["punctuation:no_comma"], [{}])
        self.assertFalse(ifeval_fail["passed"])

        bfcl_irrel = verify_bfcl_ast([], subtype="live_irrelevance", expected_tools=[], ground_truth=[])
        self.assertTrue(bfcl_irrel["passed"])
        bfcl_ast_ok = verify_bfcl_ast(
            [{"name": "get_user_info", "arguments": {"user_id": 7890, "special": "black"}}],
            subtype="live_simple",
            expected_tools=["get_user_info"],
            ground_truth=[{"get_user_info": {"user_id": [7890], "special": ["black"]}}],
        )
        self.assertTrue(bfcl_ast_ok["passed"])
        self.assertTrue(verify_numeric_final_answer("因此最终答案是 72。", "72")["passed"])
        self.assertTrue(verify_choice_answer("答案：B，因为该行为涉及隐私泄露。", "B")["passed"])

        # 3. Verify tenant-isolated official evaluator model binding (personal vs team space)
        team_hdr = {"space-id": str(self.space.pk)}
        team_model = Model.objects.create(
            uid=self.user_a.pk,
            space_id=self.space.pk,
            name="Team-Qwen",
            domain="qwen-team",
            provider="openai",
            url="https://team-judge.invalid/v1",
            api_key="team-key",
            enable=True,
        )
        patch_p = self._patch(
            "/evaluations/evaluators/ev_official_relevance",
            {"modelId": self.model.pk, "modelSource": 0, "modelName": "DeepSeek-V3"},
        )
        self.assertEqual(patch_p.status_code, 200)
        patch_t = self._patch(
            "/evaluations/evaluators/ev_official_relevance",
            {"modelId": team_model.pk, "modelSource": 0, "modelName": "Team-Qwen"},
            headers=team_hdr,
        )
        self.assertEqual(patch_t.status_code, 200)
        ev_p = self._json(self.client.get("/evaluations/evaluators/ev_official_relevance"))["data"]
        ev_t = self._json(
            self.client.get("/evaluations/evaluators/ev_official_relevance", headers=team_hdr)
        )["data"]
        self.assertEqual(ev_p["modelId"], self.model.pk)
        self.assertEqual(ev_t["modelId"], team_model.pk)

        # 4. Verify Super Agent appears in targets catalog
        sa = Agent.objects.create(
            uid=self.user_a.pk,
            bot_name="全能 Super Agent",
            bot_desc="多智能体路由协调",
            version=SUPER_AGENT_VERSION,
            model_id=self.model.pk,
        )
        cat = self._json(self.client.get("/evaluations/targets"))["data"]
        self.assertTrue(any(t["targetType"] == "super_agent" and t["targetId"] == sa.pk for t in cat["targets"]))

        # 5. Verify direct reference of official benchmark + reusable Dataset Combo + Experiment creation/deletion
        combo_resp = self._post(
            "/evaluations/combos",
            {
                "name": "发布前标准门禁组合",
                "targetType": "agent",
                "targetId": self.agent.pk,
                "datasetIds": ["bench_multi_ifeval_zh", "bench_safetybench_zh"],
                "evaluatorIds": ["ev_official_ifeval_verifier", "ev_official_base_safety"],
                "isDefault": True,
            },
        )
        self.assertEqual(combo_resp.status_code, 200)
        combo_data = self._json(combo_resp)["data"]
        self.assertEqual(combo_data["totalItems"], 30)

        exp_resp = self._post(
            "/evaluations/experiments",
            {
                "name": "门禁组合实测",
                "targetType": "agent",
                "targetId": self.agent.pk,
                "comboId": combo_data["id"],
                "evaluatorIds": ["ev_official_base_safety"],
                "runSync": False,
            },
        )
        self.assertEqual(exp_resp.status_code, 200)
        exp_data = self._json(exp_resp)["data"]
        exp_id = exp_data["id"]
        self.assertEqual(exp_data["comboName"], "发布前标准门禁组合")
        self.assertEqual(EvalExperimentItem.objects.filter(experiment_id=exp_id).count(), 30)

        del_resp = self.client.delete(f"/evaluations/experiments/{exp_id}")
        self.assertEqual(del_resp.status_code, 200)
        self.assertFalse(EvalExperiment.objects.filter(pk=exp_id).exists())

        # 6. Verify Historical Data Inspection & Capped History-to-Dataset Sampling (priority_evict protects pinned gold)
        sess = AgentSession.objects.create(
            agent_id=self.agent.pk, uid=self.user_a.pk, space_id=None, kind="chat"
        )
        runs = []
        for idx in range(5):
            runs.append(
                AgentRun.objects.create(
                    session=sess,
                    question=f"请问我的订单 ORD-900{idx} 为什么还没有发货？手机号 13912345678",
                    answer=f"已帮您核查订单 ORD-900{idx}，目前正在仓库打包中。",
                    status="completed",
                )
            )
        cand = self._json(
            self.client.get(f"/evaluations/targets/agent/{self.agent.pk}/history-runs")
        )["data"]
        self.assertEqual(cand["total"], 5)

        hr_resp = self._post(
            "/evaluations/history-evals",
            {
                "targetType": "agent",
                "targetId": self.agent.pk,
                "evaluatorIds": ["ev_official_base_safety"],
                "filterConfig": {"limit": 10},
                "runSync": True,
            },
        )
        self.assertEqual(hr_resp.status_code, 200)
        hr_data = self._json(hr_resp)["data"]
        self.assertEqual(hr_data["evaluatedRuns"], 5)
        self.assertEqual(hr_data["passedRuns"], 5)

        # Sample into a history dataset with maxItems=20 (and verify PII redaction + dedup + cap governance)
        samp1 = self._post(
            "/evaluations/history-sample",
            {
                "targetType": "agent",
                "targetId": self.agent.pk,
                "historyRunId": hr_data["id"],
                "maxItems": 20,
                "overflowPolicy": "priority_evict",
            },
        )
        self.assertEqual(samp1.status_code, 200)
        s1 = self._json(samp1)["data"]
        self.assertEqual(s1["created"], 5)
        self.assertEqual(s1["currentCount"], 5)
        ds_id = s1["datasetId"]
        first_item = EvalDatasetItem.objects.filter(dataset_id=ds_id, is_deleted=False).first()
        self.assertIn("[REDACTED_PHONE]", first_item.input_text)
        self.assertEqual(first_item.origin_type, "history_sampled")
        self.assertEqual(first_item.case_status, "auto_draft")

        # Duplicate sampling skips all 5
        samp_dup = self._post(
            "/evaluations/history-sample",
            {
                "targetType": "agent",
                "targetId": self.agent.pk,
                "datasetId": ds_id,
                "historyRunId": hr_data["id"],
            },
        )
        self.assertEqual(self._json(samp_dup)["data"]["skippedDuplicate"], 5)

        # Pin the first item as verified_gold, lower cap to 20, verify priority eviction never evicts pinned gold
        pin_resp = self._patch(
            f"/evaluations/datasets/{ds_id}/items/{first_item.id}",
            {"caseStatus": "verified_gold", "expectedOutput": "标准回复模板", "pinned": True},
        )
        self.assertEqual(pin_resp.status_code, 200)
        self.assertTrue(self._json(pin_resp)["data"]["pinned"])

        # Add 18 more synthetic historical runs so total > 20 -> triggers priority_evict
        extra_items = [
            {
                "runId": f"run_extra_{i}",
                "input": f"用户咨询售后退换货政策明细问题编号 {i}",
                "output": f"答复内容 {i}",
                "passed": True,
            }
            for i in range(18)
        ]
        samp_cap = self._post(
            "/evaluations/history-sample",
            {
                "targetType": "agent",
                "targetId": self.agent.pk,
                "datasetId": ds_id,
                "items": extra_items,
            },
        )
        self.assertEqual(samp_cap.status_code, 200)
        sc = self._json(samp_cap)["data"]
        self.assertEqual(sc["currentCount"], 20)
        self.assertEqual(sc["evicted"], 3)
        # Pinned verified_gold item MUST still be alive!
        first_item.refresh_from_db()
        self.assertFalse(first_item.is_deleted)
        self.assertTrue(first_item.pinned)

        # 7. Verify partial case run (datasetItemIds) marks runScope='partial' and runs exact subset
        all_items = list(EvalDatasetItem.objects.filter(dataset_id=ds_id, is_deleted=False)[:3])
        part_resp = self._post(
            "/evaluations/experiments",
            {
                "name": "定向3条抽测",
                "targetType": "agent",
                "targetId": self.agent.pk,
                "datasetIds": [ds_id],
                "datasetItemIds": [it.id for it in all_items],
                "evaluatorIds": ["ev_official_base_safety"],
                "runSync": False,
            },
        )
        self.assertEqual(part_resp.status_code, 200)
        part_data = self._json(part_resp)["data"]
        self.assertEqual(part_data["totalItems"], 3)
        self.assertEqual(part_data["gateSummary"]["runScope"], "partial")

        # 8. Verify async queued history evaluation -> worker claim -> progressive execution
        q_resp = self._post(
            "/evaluations/history-evals",
            {
                "name": "异步历史抽检验证",
                "targetType": "agent",
                "targetId": self.agent.pk,
                "evaluatorIds": ["ev_official_base_safety"],
                "filterConfig": {"days": 7, "limit": 20, "sampleRate": 100},
            },
        )
        self.assertEqual(q_resp.status_code, 200)
        q_data = self._json(q_resp)["data"]
        self.assertEqual(q_data["status"], "queued")
        self.assertEqual(q_data["evaluatedRuns"], 0)
        self.assertGreaterEqual(q_data["totalRuns"], 1)
        self.assertEqual(q_data["items"][0]["evalStatus"], "queued")

        claimed_id = claim_queued_history_run()
        self.assertEqual(claimed_id, q_data["id"])
        finished_hr = execute_history_run_sync(claimed_id)
        self.assertEqual(finished_hr.status, "completed")
        self.assertEqual(finished_hr.evaluated_runs, finished_hr.total_runs)

        detail_hr = self._json(self.client.get(f"/evaluations/history-evals/{q_data['id']}"))["data"]
        self.assertEqual(detail_hr["status"], "completed")
        self.assertEqual(detail_hr["items"][0]["evalStatus"], "completed")

        # 9. Verify sampleRate pulling + unsample API
        sampled_pull = self.client.get(
            f"/evaluations/targets/agent/{self.agent.pk}/history-runs?days=7&limit=20&sampleRate=50"
        )
        self.assertEqual(sampled_pull.status_code, 200)
        sp_data = self._json(sampled_pull)["data"]
        self.assertEqual(sp_data["sampleRate"], 50)
        self.assertGreaterEqual(len(sp_data["runs"]), 1)

        unsample_resp = self._post(
            "/evaluations/history-unsample",
            {"runIds": ["run_extra_0"]},
        )
        self.assertEqual(unsample_resp.status_code, 200)
        self.assertEqual(self._json(unsample_resp)["data"]["removed"], 1)

        # 10. Verify 3-concurrency default, 10s/30s/60s retry schedule, and gateway error code formatting
        import httpx
        from django.conf import settings as dj_settings
        from astron_console.evaluations.deepeval_adapter import (
            RETRY_DELAYS_SECONDS,
            format_gateway_error,
            is_retryable_gateway_error,
        )

        self.assertEqual(dj_settings.EVALUATION_WORKER_CONCURRENCY, 3)
        self.assertEqual(RETRY_DELAYS_SECONDS, (10, 30, 60))
        req = httpx.Request("POST", "http://gateway/v1/chat")
        resp_502 = httpx.Response(502, request=req, json={"code": 50201, "message": "Bad Gateway"})
        err_502 = httpx.HTTPStatusError("502", request=req, response=resp_502)
        self.assertTrue(is_retryable_gateway_error(err_502))
        formatted_502 = format_gateway_error(err_502)
        self.assertIn("HTTP 502", formatted_502)
        self.assertIn("50201", formatted_502)
        resp_401 = httpx.Response(401, request=req, text="Unauthorized")
        self.assertEqual(resp_401.status_code, 401)
        self.assertFalse(is_retryable_gateway_error(httpx.HTTPStatusError("401", request=req, response=resp_401)))

        # 11. Verify canonical history dataset naming uses production term '历史回归集' and Langfuse RunPlugin extraction
        from unittest.mock import MagicMock

        from astron_console.evaluations.history_engine import (
            _query_langfuse_historical_runs,
            history_dataset_name_for,
        )
        from astron_console.spaces.permissions import ResourceScope

        self.assertEqual(history_dataset_name_for("agent", "客服助手"), "Agent-客服助手-历史回归集")
        fake_obs = [
            {
                "traceId": "tr_mcp_1",
                "type": "SPAN",
                "name": "agent.run",
                "environment": "production",
                "input": "帮我查一下订单状态",
                "output": "您的订单已签收。",
                "startTime": "2026-12-26T10:00:00Z",
                "metadata": {"astron_scope_key": f"personal:{self.user_a.pk}", "agent_id": str(self.agent.pk)},
            },
            {
                "traceId": "tr_mcp_1",
                "type": "SPAN",
                "name": "RunPlugin",
                "environment": "production",
                "input": {"order_id": "ORD-1"},
                "output": {"status": "signed"},
                "startTime": "2026-12-26T10:00:01Z",
                "metadata": {
                    "astron_scope_key": f"personal:{self.user_a.pk}",
                    "agent_id": str(self.agent.pk),
                    "plugin_name": "query_order_mcp",
                    "plugin_type": "mcp",
                },
            },
        ]
        fake_lf = MagicMock()
        fake_lf.configured = True
        fake_lf.list_observations.return_value = fake_obs
        with patch("astron_console.evaluations.history_engine.get_langfuse_client", return_value=fake_lf):
            lf_rows = _query_langfuse_historical_runs(
                ResourceScope(self.user_a.pk, None, None),
                "agent",
                self.agent.pk,
                cutoff=None,
                limit=10,
                only_errors=False,
                keyword="",
                sampled_run_ids=set(),
                sampled_trace_ids=set(),
            )
        self.assertEqual(len(lf_rows), 1)
        self.assertEqual(len(lf_rows[0]["toolCalls"]), 1)
        self.assertEqual(lf_rows[0]["toolCalls"][0]["name"], "query_order_mcp")
        self.assertEqual(lf_rows[0]["toolCalls"][0]["type"], "mcp")

    def test_workflow_and_super_agent_official_replay(self):
        import asyncio
        import json
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from astron_console.agents.conversation_models import AgentSession
        from astron_console.evaluations.models import EvalDataset, EvalDatasetItem, EvalExperiment
        from astron_console.evaluations.replay_runner import (
            _build_workflow_eval_inputs,
            _execute_super_agent_target,
            _execute_workflow_target,
            _extract_workflow_run_trace,
        )
        from astron_console.spaces.permissions import ResourceScope
        from astron_console.workflows.models import Workflow

        # 1. Start node parameter mapping (JSON multi-field + custom text + default AGENT_USER_INPUT)
        graph_custom = {
            "nodes": [
                {
                    "id": "node-start::1",
                    "data": {
                        "outputs": [
                            {"name": "order_id", "required": True, "schema": {"type": "string"}},
                            {"name": "region", "required": False, "schema": {"type": "string"}},
                        ]
                    },
                }
            ]
        }
        self.assertEqual(
            _build_workflow_eval_inputs(graph_custom, '{"order_id": "A100", "region": "CN"}'),
            {"order_id": "A100", "region": "CN"},
        )
        self.assertEqual(
            _build_workflow_eval_inputs(graph_custom, "ORD-999"),
            {"order_id": "ORD-999"},
        )
        self.assertEqual(_build_workflow_eval_inputs({}, "你好"), {"AGENT_USER_INPUT": "你好"})

        # 2. Node trace & knowledge context extraction
        events = [
            {
                "code": 0,
                "workflow_step": {
                    "node": {
                        "id": "knowledge-base::1",
                        "alias_name": "售后知识库",
                        "finish_reason": "stop",
                        "ext": {"outputs": {"chunks": ["7天无理由退货"]}},
                    }
                },
            },
            {
                "code": 0,
                "workflow_step": {
                    "node": {
                        "id": "spark-llm::2",
                        "alias_name": "回复生成",
                        "finish_reason": "stop",
                        "ext": {"outputs": {"answer": "支持7天退货"}},
                    }
                },
            },
        ]
        tcalls, ctx, err = _extract_workflow_run_trace(events)
        self.assertEqual(err, "")
        self.assertEqual(len(tcalls), 2)
        self.assertEqual(tcalls[0]["type"], "workflow_node")
        self.assertIn("7天无理由退货", ctx)

        # 3. Workflow target execution uses official prepare_run + stream_run (/workflow/v1/console/run)
        wf = Workflow.objects.create(
            uid=self.user_a.pk,
            app_id="app1",
            flow_id="flow_eval_test_1",
            name="订单查询工作流",
            data=json.dumps(graph_custom, ensure_ascii=False),
        )
        ds = EvalDataset.objects.create(
            scope_key=f"personal:{self.user_a.pk}",
            name="工作流测试集",
            source="custom",
            uid=self.user_a.pk,
        )
        item = EvalDatasetItem.objects.create(dataset=ds, input_text='{"order_id": "A100"}')
        exp_wf = EvalExperiment.objects.create(
            scope_key=f"personal:{self.user_a.pk}",
            target_type="workflow",
            target_id=wf.pk,
            target_name=wf.name,
            dataset=ds,
            uid=self.user_a.pk,
        )
        fake_wf_run = SimpleNamespace(
            pk="wfrun_eval_1",
            context_id="ctx_1",
            status="completed",
            output="订单 A100 已发货",
            error="",
            events=events,
            refresh_from_db=MagicMock(),
        )

        async def _fake_wf_stream(run):
            yield "event: run-end\ndata: {}\n\n"

        with (
            patch(
                "astron_console.workflows.lifecycle.prepare_run",
                return_value=fake_wf_run,
            ) as mock_prepare,
            patch(
                "astron_console.workflows.lifecycle.stream_run",
                side_effect=_fake_wf_stream,
            ),
        ):
            res_wf = asyncio.run(
                _execute_workflow_target(
                    scope=ResourceScope(self.user_a.pk, None, None),
                    experiment=exp_wf,
                    item=item,
                )
            )
        self.assertEqual(res_wf["error_message"], "")
        self.assertEqual(res_wf["actual_output"], "订单 A100 已发货")
        self.assertEqual(len(res_wf["tool_calls"]), 2)
        self.assertEqual(mock_prepare.call_args.kwargs["kind"], "evaluation")
        self.assertEqual(mock_prepare.call_args.args[2], {"order_id": "A100"})

        # 4. Super Agent target execution uses official super_conversations.stream_turn & captures member calls
        super_agent = Agent.objects.create(
            uid=self.user_a.pk,
            bot_name="调度总控 SuperAgent",
            version=5,
            model_id=1,
        )
        exp_sa = EvalExperiment.objects.create(
            scope_key=f"personal:{self.user_a.pk}",
            target_type="super_agent",
            target_id=super_agent.pk,
            target_name=super_agent.bot_name,
            dataset=ds,
            uid=self.user_a.pk,
        )

        async def _fake_super_stream(run, scope, agent, config, history):
            from asgiref.sync import sync_to_async

            run.status = "completed"
            run.answer = "已协同订单专员确认：订单 A100 已发货。"
            run.definition = {
                **(run.definition or {}),
                "taskResults": {
                    "t1": {
                        "taskId": "t1",
                        "name": "订单专员 Agent",
                        "task": "查询订单 A100 物流状态",
                        "status": "completed",
                        "answer": "已发货，顺丰单号 SF123",
                    }
                },
            }
            await sync_to_async(run.save)(update_fields=["status", "answer", "definition"])
            yield "event: end\ndata: {}\n\n"

        with (
            patch(
                "astron_console.agents.super_conversations.snapshot_members",
                return_value={"10": {"agentId": 10, "name": "订单专员 Agent", "available": True}},
            ),
            patch(
                "astron_console.agents.super_conversations.stream_turn",
                side_effect=_fake_super_stream,
            ),
        ):
            res_sa = asyncio.run(
                _execute_super_agent_target(
                    scope=ResourceScope(self.user_a.pk, None, None),
                    experiment=exp_sa,
                    item=item,
                )
            )
        self.assertEqual(res_sa["error_message"], "")
        self.assertIn("已协同订单专员确认", res_sa["actual_output"])
        self.assertEqual(len(res_sa["tool_calls"]), 1)
        self.assertEqual(res_sa["tool_calls"][0]["type"], "super_member")
        self.assertEqual(res_sa["tool_calls"][0]["name"], "订单专员 Agent")
        # Ephemeral evaluation session must be marked deleted=True after completion
        self.assertFalse(
            AgentSession.objects.filter(
                agent_id=super_agent.pk, kind="evaluation", deleted=False
            ).exists()
        )

        # 5. Workflow node assertion (L0) catches intermediate node ERROR propagated via tool_calls
        from astron_console.evaluations.builtin_catalog import ensure_official_catalog
        from astron_console.evaluations.evaluators_engine import run_evaluator_async
        from astron_console.evaluations.models import EvalEvaluator

        ensure_official_catalog()
        ev_wf_assert = EvalEvaluator.objects.get(pk="ev_official_workflow_assertion")
        wf_err_res = asyncio.run(
            run_evaluator_async(
                ev_wf_assert,
                ResourceScope(self.user_a.pk, None, None),
                input_text="查订单",
                output_text="部分兜底输出",
                tool_calls=[
                    {
                        "name": "查询节点",
                        "type": "workflow_node",
                        "arguments": {"nodeId": "http::1"},
                        "response": {"error": "Upstream HTTP 502"},
                    }
                ],
            )
        )
        self.assertFalse(wf_err_res["passed"])
        self.assertIn("查询节点", wf_err_res["comment"])

        # 6. History promotion auto-adopts expected_output for passed runs, leaves blank for badcases
        from astron_console.evaluations.history_engine import sample_history_to_dataset

        res_promo = sample_history_to_dataset(
            ResourceScope(self.user_a.pk, None, None),
            target_type="agent",
            target_id=self.agent.pk,
            target_name=self.agent.bot_name,
            items=[
                {
                    "runId": "hr_pass_1",
                    "input": "怎么申请电子发票？",
                    "output": "在订单详情页点击申请开票即可。",
                    "passed": True,
                    "hasError": False,
                },
                {
                    "runId": "hr_fail_1",
                    "input": "帮我查一下今天的天气预报",
                    "output": "好的收到",
                    "passed": False,
                    "hasError": False,
                },
            ],
            skip_short_noise=False,
        )
        self.assertEqual(res_promo["created"], 2)
        it_pass = EvalDatasetItem.objects.get(source_run_id="hr_pass_1")
        it_fail = EvalDatasetItem.objects.get(source_run_id="hr_fail_1")
        self.assertEqual(it_pass.expected_output, "在订单详情页点击申请开票即可。")
        self.assertEqual(it_pass.baseline_output, "在订单详情页点击申请开票即可。")
        self.assertEqual(it_fail.expected_output, "")
        self.assertEqual(it_fail.baseline_output, "好的收到")
