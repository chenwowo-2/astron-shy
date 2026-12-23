"""Durable offline Experiment replay runner, A/B Diff engine, and online code-rule poller."""

import asyncio
import json
import logging
import time
import uuid
from typing import Any

import httpx
from asgiref.sync import async_to_sync, sync_to_async
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from astron_console.agents.conversations import prompt_for, upstream
from astron_console.agents.definitions import (
    definition,
    effective_definition,
    resolve_version,
)
from astron_console.agents.models import Agent, AgentVersion
from astron_console.agents.resource_resolution import resolve_resources
from astron_console.spaces.permissions import ResourceScope
from astron_console.workflows.models import Workflow

from .builtin_catalog import redact_pii, scope_key_for
from .evaluators_engine import run_evaluator_async
from .langfuse_client import get_langfuse_client
from .models import (
    EvalDatasetItem,
    EvalEvaluator,
    EvalExperiment,
    EvalExperimentItem,
    EvalOnlineRule,
    EvalReviewItem,
)

logger = logging.getLogger(__name__)


def _build_agent_eval_payload(
    *,
    scope: ResourceScope,
    agent: Agent,
    version_id: int | None,
    experiment: EvalExperiment,
    item: EvalDatasetItem,
) -> dict[str, Any]:
    if version_id:
        ver = AgentVersion.objects.filter(pk=version_id, agent_id=agent.pk).first()
        if ver is not None:
            config = effective_definition(ver.definition)
        else:
            config = definition(agent)
    else:
        config = definition(agent)

    runtime = resolve_resources(scope, config, with_capabilities=False)
    policy_mode = experiment.tool_replay_mode or "mock"
    # Prevent offline evaluation from requiring a live Console ExecutionContext or
    # mutating the user's persistent Docker sandbox workspace.
    if policy_mode != "live" or not config.get("skills"):
        runtime["sandbox"] = {"enabled": False}
    tool_policy = {
        "mode": policy_mode,
        "mock_responses": item.mock_tool_responses or {},
        "readonly_allowlist": [],
    }
    return {
        **runtime,
        "uid": scope.uid,
        "stream": True,
        "messages": [{"role": "user", "content": item.input_text}],
        "instruction": {"reasoning": prompt_for(config), "answer": prompt_for(config)},
        "max_loop_count": config.get("maxLoopCount", 5),
        "meta_data": {
            "caller": "console-eval",
            "source": "evaluation",
            "agent_id": str(agent.pk),
            "space_id": scope.space_id,
            "session_id": f"eval_{experiment.id}",
            "run_id": f"{experiment.id}_{item.id}",
            "caller_sid": f"{experiment.id}_{item.id}",
            "version_id": str(version_id) if version_id else "draft",
            "eval_env": "evaluation",
            "experiment_id": experiment.langfuse_experiment_id or experiment.id,
            "experiment_name": experiment.langfuse_experiment_name or experiment.id,
            "dataset_id": experiment.dataset.langfuse_dataset_id or experiment.dataset_id,
            "dataset_item_id": item.langfuse_item_id or item.id,
            "expected_output": item.expected_output or "",
            "eval_tool_policy": tool_policy,
            "steering": False,
            "tool_checkpoint": False,
        },
    }


async def _execute_agent_target(
    *,
    scope: ResourceScope,
    experiment: EvalExperiment,
    item: EvalDatasetItem,
) -> dict[str, Any]:
    agent = await sync_to_async(Agent.objects.get)(pk=experiment.target_id)
    payload = await sync_to_async(_build_agent_eval_payload)(
        scope=scope,
        agent=agent,
        version_id=experiment.target_version_id,
        experiment=experiment,
        item=item,
    )
    started = time.monotonic()
    answer_parts: list[str] = []
    context_parts: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    trace_id = ""
    error_msg = ""

    async for raw in upstream(payload, direct_completion=False, read_timeout=180):
        if raw == "[DONE]":
            break
        chunk = json.loads(raw)
        if not isinstance(chunk, dict):
            continue
        if chunk.get("langfuse_trace_id") and not trace_id:
            trace_id = str(chunk["langfuse_trace_id"])[:64]
        if chunk.get("code"):
            error_msg = f"Agent error code={chunk['code']}: {chunk.get('message', '')}"
        for choice in chunk.get("choices") or []:
            delta = choice.get("delta") or {}
            if delta.get("content"):
                answer_parts.append(str(delta["content"]))
            for tc in delta.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") or {}
                if tc.get("type") == "knowledge":
                    context_parts.append(str(fn.get("response") or ""))
                else:
                    raw_args = fn.get("arguments") or "{}"
                    raw_resp = fn.get("response") or "{}"
                    try:
                        parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                    except ValueError:
                        parsed_args = {"raw": raw_args}
                    try:
                        parsed_resp = json.loads(raw_resp) if isinstance(raw_resp, str) else raw_resp
                    except ValueError:
                        parsed_resp = {"raw": raw_resp}
                    tool_calls.append(
                        {
                            "name": fn.get("name") or "",
                            "type": tc.get("type") or "tool",
                            "arguments": parsed_args,
                            "response": parsed_resp,
                        }
                    )
    latency_ms = int((time.monotonic() - started) * 1000)
    return {
        "actual_output": "".join(answer_parts),
        "context_text": "\n".join(context_parts)[:16000],
        "tool_calls": tool_calls,
        "langfuse_trace_id": trace_id,
        "latency_ms": latency_ms,
        "error_message": error_msg,
    }


async def _execute_workflow_target(
    *,
    scope: ResourceScope,
    experiment: EvalExperiment,
    item: EvalDatasetItem,
) -> dict[str, Any]:
    wf = await sync_to_async(Workflow.objects.get)(pk=experiment.target_id)
    started = time.monotonic()
    url = settings.WORKFLOW_URL.rstrip("/") + "/workflow/v1/chat/completions"
    body = {
        "flow_id": wf.flow_id or str(wf.pk),
        "uid": scope.uid,
        "parameters": {"AGENT_USER_INPUT": item.input_text},
        "stream": False,
        "ext": {
            "caller": "console-eval",
            "eval_env": "evaluation",
            "space_id": scope.space_id,
            "astron_scope_key": scope_key_for(scope),
            "experiment_id": experiment.langfuse_experiment_id or experiment.id,
            "experiment_name": experiment.langfuse_experiment_name or experiment.id,
            "dataset_id": experiment.dataset.langfuse_dataset_id or experiment.dataset_id,
            "dataset_item_id": item.langfuse_item_id or item.id,
            "expected_output": item.expected_output or "",
        },
    }
    headers = {
        "X-Workflow-Internal-Key": settings.WORKFLOW_INTERNAL_API_KEY or "",
        "x-consumer-username": settings.MAAS_APP_ID or "astron",
    }
    actual_output = ""
    error_msg = ""
    async with httpx.AsyncClient(timeout=180.0) as client:
        resp = await client.post(url, json=body, headers=headers)
        if resp.status_code >= 400:
            error_msg = f"Workflow HTTP {resp.status_code}: {resp.text[:300]}"
        else:
            try:
                data = resp.json()
                choices = data.get("choices") or []
                if choices:
                    actual_output = str(
                        (choices[0].get("message") or choices[0].get("delta") or {}).get(
                            "content", ""
                        )
                    )
                else:
                    actual_output = json.dumps(data, ensure_ascii=False)[:8000]
            except ValueError:
                actual_output = resp.text[:8000]
    return {
        "actual_output": actual_output,
        "context_text": "",
        "tool_calls": [],
        "langfuse_trace_id": "",
        "latency_ms": int((time.monotonic() - started) * 1000),
        "error_message": error_msg,
    }


def _recompute_experiment_summary(experiment: EvalExperiment) -> EvalExperiment:
    items = list(EvalExperimentItem.objects.filter(experiment=experiment))
    total = len(items)
    completed = sum(1 for it in items if it.status in {"completed", "failed"})
    passed = sum(1 for it in items if it.status == "completed" and it.passed)
    failed = sum(1 for it in items if it.status == "failed" or (it.status == "completed" and not it.passed))
    latencies = [it.latency_ms for it in items if it.latency_ms > 0]
    avg_latency = int(sum(latencies) / len(latencies)) if latencies else 0

    dim_totals: dict[str, list[float]] = {}
    for it in items:
        for ev_id, score_obj in (it.scores or {}).items():
            val = score_obj.get("value")
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                dim_totals.setdefault(ev_id, []).append(float(val))
            else:
                dim_totals.setdefault(ev_id, []).append(1.0 if score_obj.get("passed") else 0.0)
    summary_scores = {
        ev_id: round(sum(vals) / len(vals), 4) for ev_id, vals in dim_totals.items() if vals
    }

    experiment.total_items = total
    experiment.completed_items = completed
    experiment.passed_items = passed
    experiment.failed_items = failed
    experiment.pass_rate = round((passed / total) * 100.0, 2) if total else 0.0
    experiment.avg_latency_ms = avg_latency
    experiment.summary_scores = summary_scores
    experiment.update_time = timezone.now()
    experiment.save(
        update_fields=[
            "total_items",
            "completed_items",
            "passed_items",
            "failed_items",
            "pass_rate",
            "avg_latency_ms",
            "summary_scores",
            "update_time",
        ]
    )
    return experiment


async def run_single_experiment_item_async(
    experiment: EvalExperiment,
    exp_item: EvalExperimentItem,
    evaluators: list[EvalEvaluator],
    scope: ResourceScope,
) -> EvalExperimentItem:
    exp_item.status = "running"
    exp_item.error_message = ""
    await sync_to_async(exp_item.save)(update_fields=["status", "error_message", "update_time"])

    ds_item = await sync_to_async(lambda: exp_item.dataset_item)()
    try:
        if experiment.target_type == "workflow":
            exec_res = await _execute_workflow_target(
                scope=scope, experiment=experiment, item=ds_item
            )
        else:
            exec_res = await _execute_agent_target(
                scope=scope, experiment=experiment, item=ds_item
            )
    except Exception as exc:
        logger.warning(
            "Evaluation replay failed exp=%s item=%s err=%s",
            experiment.id,
            exp_item.id,
            type(exc).__name__,
        )
        exp_item.status = "failed"
        exp_item.passed = False
        exp_item.error_message = f"{type(exc).__name__}: {exc}"[:1000]
        exp_item.update_time = timezone.now()
        await sync_to_async(exp_item.save)()
        await sync_to_async(_enqueue_badcase_review)(experiment, exp_item)
        return exp_item

    exp_item.actual_output = exec_res["actual_output"]
    exp_item.context_text = exec_res["context_text"]
    exp_item.tool_calls = exec_res["tool_calls"]
    exp_item.langfuse_trace_id = exec_res["langfuse_trace_id"]
    exp_item.latency_ms = exec_res["latency_ms"]
    exp_item.error_message = exec_res["error_message"]

    # If the Agent/Workflow itself failed before producing output, do not waste
    # Judge tokens or fabricate Faithfulness=1 on an empty response.
    if exp_item.error_message and not exp_item.actual_output.strip():
        exp_item.scores = {}
        exp_item.passed = False
        exp_item.status = "failed"
        exp_item.update_time = timezone.now()
        await sync_to_async(exp_item.save)()
        await sync_to_async(_enqueue_badcase_review)(experiment, exp_item)
        return exp_item

    scores: dict[str, Any] = {}
    lf = get_langfuse_client()
    for ev in evaluators:
        try:
            score_res = await run_evaluator_async(
                ev,
                scope,
                input_text=ds_item.input_text,
                output_text=exp_item.actual_output,
                expected_output=ds_item.expected_output,
                context_text=exp_item.context_text,
                tool_calls=exp_item.tool_calls,
            )
        except Exception as exc:
            score_res = {
                "evaluatorId": ev.id,
                "name": ev.name,
                "dataType": ev.data_type,
                "value": 0,
                "passed": False,
                "comment": f"评估器执行异常: {type(exc).__name__}: {exc}"[:500],
            }
        scores[ev.id] = score_res
        if exp_item.langfuse_trace_id and lf.configured:
            try:
                await asyncio.to_thread(
                    lf.create_score,
                    trace_id=exp_item.langfuse_trace_id,
                    name=ev.name,
                    value=score_res["value"],
                    data_type=ev.data_type,
                    comment=score_res.get("comment", ""),
                    metadata={"experiment_id": experiment.id, "evaluator_id": ev.id},
                )
            except Exception as exc:
                logger.warning("Langfuse score writeback failed trace=%s err=%s", exp_item.langfuse_trace_id, exc)

    exp_item.scores = scores
    exp_item.passed = (
        not exp_item.error_message
        and (all(bool(s.get("passed")) for s in scores.values()) if scores else True)
    )
    exp_item.status = "failed" if exp_item.error_message else "completed"
    exp_item.update_time = timezone.now()
    await sync_to_async(exp_item.save)()
    if not exp_item.passed:
        await sync_to_async(_enqueue_badcase_review)(experiment, exp_item)
    return exp_item


def _enqueue_badcase_review(experiment: EvalExperiment, exp_item: EvalExperimentItem) -> None:
    if EvalReviewItem.objects.filter(
        experiment_id=experiment.id, experiment_item_id=exp_item.id
    ).exists():
        return
    clean_input = redact_pii(exp_item.input_text).strip()
    clean_output = redact_pii(exp_item.actual_output)
    # Deduplicate pending badcases for the same target & identical input across repeated experiments
    existing = (
        EvalReviewItem.objects.filter(
            scope_key=experiment.scope_key,
            target_type=experiment.target_type,
            target_id=experiment.target_id,
            status="pending",
            input_text=clean_input,
        )
        .order_by("-update_time")
        .first()
    )
    if existing is not None:
        existing.experiment_id = experiment.id
        existing.experiment_item_id = exp_item.id
        existing.langfuse_trace_id = exp_item.langfuse_trace_id or existing.langfuse_trace_id
        existing.actual_output = clean_output
        existing.expected_output = exp_item.expected_output or existing.expected_output
        existing.scores_snapshot = exp_item.scores
        existing.hit_count = int(existing.hit_count or 1) + 1
        existing.update_time = timezone.now()
        existing.save(
            update_fields=[
                "experiment_id",
                "experiment_item_id",
                "langfuse_trace_id",
                "actual_output",
                "expected_output",
                "scores_snapshot",
                "hit_count",
                "update_time",
            ]
        )
        return
    EvalReviewItem.objects.create(
        scope_key=experiment.scope_key,
        uid=experiment.uid,
        space_id=experiment.space_id,
        target_type=experiment.target_type,
        target_id=experiment.target_id,
        source="offline",
        experiment_id=experiment.id,
        experiment_item_id=exp_item.id,
        langfuse_trace_id=exp_item.langfuse_trace_id,
        input_text=clean_input,
        actual_output=clean_output,
        expected_output=exp_item.expected_output,
        scores_snapshot=exp_item.scores,
        status="pending",
        hit_count=1,
    )


def claim_queued_experiment() -> str | None:
    token = uuid.uuid4().hex
    with transaction.atomic():
        exp = (
            EvalExperiment.objects.select_for_update()
            .filter(status="queued")
            .order_by("create_time")
            .first()
        )
        if exp is None:
            return None
        exp.status = "running"
        exp.worker_claim_token = token
        exp.started_at = timezone.now()
        exp.update_time = timezone.now()
        exp.save(update_fields=["status", "worker_claim_token", "started_at", "update_time"])
        return exp.id


def execute_experiment_sync(experiment_id: str) -> EvalExperiment:
    experiment = EvalExperiment.objects.select_related("dataset").get(pk=experiment_id)
    scope = ResourceScope(experiment.uid, experiment.space_id, None)
    evaluators = list(
        EvalEvaluator.objects.filter(id__in=experiment.evaluator_ids, is_deleted=False)
    )
    items = list(
        EvalExperimentItem.objects.select_related("dataset_item").filter(experiment=experiment)
    )
    if experiment.status != "running":
        experiment.status = "running"
        experiment.started_at = experiment.started_at or timezone.now()
        experiment.save(update_fields=["status", "started_at"])

    async def _run_all() -> None:
        sem = asyncio.Semaphore(getattr(settings, "EVALUATION_WORKER_CONCURRENCY", 4))

        async def _worker(ei: EvalExperimentItem) -> None:
            async with sem:
                await run_single_experiment_item_async(experiment, ei, evaluators, scope)
                await sync_to_async(_recompute_experiment_summary)(experiment)

        await asyncio.gather(*(_worker(ei) for ei in items))

    try:
        async_to_sync(_run_all)()
        _recompute_experiment_summary(experiment)
        experiment.status = "completed"
        experiment.finished_at = timezone.now()
        experiment.update_time = timezone.now()
        experiment.save(update_fields=["status", "finished_at", "update_time"])
        logger.info(
            "Evaluation experiment completed id=%s passed=%s/%s rate=%s%%",
            experiment.id,
            experiment.passed_items,
            experiment.total_items,
            experiment.pass_rate,
        )
    except Exception as exc:
        experiment.status = "failed"
        experiment.error_message = f"{type(exc).__name__}: {exc}"[:2000]
        experiment.finished_at = timezone.now()
        experiment.update_time = timezone.now()
        experiment.save(update_fields=["status", "error_message", "finished_at", "update_time"])
        logger.exception("Evaluation experiment failed id=%s", experiment.id)
    return experiment


def rerun_experiment_item_sync(
    experiment: EvalExperiment, exp_item: EvalExperimentItem, scope: ResourceScope
) -> EvalExperimentItem:
    evaluators = list(
        EvalEvaluator.objects.filter(id__in=experiment.evaluator_ids, is_deleted=False)
    )
    exp_item.input_text = exp_item.dataset_item.input_text
    exp_item.expected_output = exp_item.dataset_item.expected_output
    exp_item.save(update_fields=["input_text", "expected_output", "update_time"])
    updated = async_to_sync(run_single_experiment_item_async)(
        experiment, exp_item, evaluators, scope
    )
    _recompute_experiment_summary(experiment)
    return updated


def compare_experiments(base: EvalExperiment, target: EvalExperiment) -> dict[str, Any]:
    base_items = {
        it.dataset_item_id: it
        for it in EvalExperimentItem.objects.filter(experiment=base)
    }
    target_items = {
        it.dataset_item_id: it
        for it in EvalExperimentItem.objects.filter(experiment=target)
    }
    common_ids = [did for did in target_items if did in base_items]
    improved, regressed, unchanged = [], [], []
    for did in common_ids:
        b = base_items[did]
        t = target_items[did]
        row = {
            "datasetItemId": did,
            "input": t.input_text[:200],
            "basePassed": b.passed,
            "targetPassed": t.passed,
            "baseLatencyMs": b.latency_ms,
            "targetLatencyMs": t.latency_ms,
            "baseTraceId": b.langfuse_trace_id,
            "targetTraceId": t.langfuse_trace_id,
            "baseScores": b.scores,
            "targetScores": t.scores,
        }
        if not b.passed and t.passed:
            row["change"] = "improved"
            improved.append(row)
        elif b.passed and not t.passed:
            row["change"] = "regressed"
            regressed.append(row)
        else:
            row["change"] = "unchanged"
            unchanged.append(row)

    all_eval_ids = sorted(set((base.summary_scores or {}).keys()) | set((target.summary_scores or {}).keys()))
    metric_deltas = []
    for ev_id in all_eval_ids:
        bv = float((base.summary_scores or {}).get(ev_id, 0.0))
        tv = float((target.summary_scores or {}).get(ev_id, 0.0))
        metric_deltas.append(
            {
                "evaluatorId": ev_id,
                "baseScore": round(bv * 100, 2),
                "targetScore": round(tv * 100, 2),
                "delta": round((tv - bv) * 100, 2),
            }
        )

    return {
        "baseExperimentId": base.id,
        "targetExperimentId": target.id,
        "baseVersion": base.target_version_label,
        "targetVersion": target.target_version_label,
        "basePassRate": base.pass_rate,
        "targetPassRate": target.pass_rate,
        "passRateDelta": round(target.pass_rate - base.pass_rate, 2),
        "improvedCount": len(improved),
        "regressedCount": len(regressed),
        "unchangedCount": len(unchanged),
        "metricDeltas": metric_deltas,
        "items": regressed + improved + unchanged,
    }


def poll_online_code_rules() -> int:
    """Evaluate recent production observations for enabled online rules with Code evaluators."""
    lf = get_langfuse_client()
    if not lf.configured:
        return 0
    rules = list(EvalOnlineRule.objects.filter(enabled=True, is_deleted=False))
    evaluated_count = 0
    for rule in rules:
        code_evals = list(
            EvalEvaluator.objects.filter(
                id__in=rule.evaluator_ids, eval_type="code", is_deleted=False
            )
        )
        if not code_evals:
            continue
        try:
            observations = lf.list_observations(environment="production", limit=20)
        except Exception as exc:
            logger.warning("Online code-rule poll failed rule=%s err=%s", rule.id, exc)
            continue
        scope = ResourceScope(rule.uid, rule.space_id, None)
        for obs in observations:
            meta = obs.get("metadata") or {}
            if meta.get("astron_scope_key") != rule.scope_key:
                continue
            if str(meta.get("agent_id") or meta.get("bot_id") or "") != str(rule.target_id):
                continue
            trace_id = str(obs.get("traceId") or "")
            if not trace_id:
                continue
            for ev in code_evals:
                res = async_to_sync(run_evaluator_async)(
                    ev,
                    scope,
                    input_text=str(obs.get("input") or ""),
                    output_text=str(obs.get("output") or ""),
                )
                try:
                    lf.create_score(
                        trace_id=trace_id,
                        observation_id=obs.get("id"),
                        name=ev.name,
                        value=res["value"],
                        data_type=ev.data_type,
                        comment=res.get("comment", ""),
                        metadata={"rule_id": rule.id, "evaluator_id": ev.id},
                    )
                    evaluated_count += 1
                except Exception:
                    pass
                if not res.get("passed"):
                    if not EvalReviewItem.objects.filter(
                        scope_key=rule.scope_key, langfuse_trace_id=trace_id, source="online"
                    ).exists():
                        EvalReviewItem.objects.create(
                            scope_key=rule.scope_key,
                            uid=rule.uid,
                            space_id=rule.space_id,
                            target_type=rule.target_type,
                            target_id=rule.target_id,
                            source="online",
                            langfuse_trace_id=trace_id,
                            input_text=redact_pii(str(obs.get("input") or "")),
                            actual_output=redact_pii(str(obs.get("output") or "")),
                            scores_snapshot={ev.id: res},
                            status="pending",
                        )
        rule.last_polled_at = timezone.now()
        rule.save(update_fields=["last_polled_at"])
    return evaluated_count
