"""Durable offline Experiment replay runner and A/B Diff engine."""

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

from astron_console.agents.conversation_models import AgentRun, AgentSession
from astron_console.agents.conversations import prompt_for, upstream
from astron_console.agents.definitions import (
    definition,
    effective_definition,
)
from astron_console.agents.models import Agent, AgentState, AgentVersion
from astron_console.agents.resource_resolution import resolve_resources
from astron_console.agents.super_definitions import config_for as super_config_for
from astron_console.spaces.permissions import ResourceScope
from astron_console.workflows.models import Workflow, WorkflowVersion

from .builtin_catalog import scope_key_for
from .deepeval_adapter import (
    RETRY_DELAYS_SECONDS,
    format_gateway_error,
    is_retryable_gateway_error,
)
from .evaluators_engine import resolve_judge_model_config, run_evaluator_async
from .langfuse_client import get_langfuse_client
from .models import (
    EvalAgentProfile,
    EvalDatasetItem,
    EvalEvaluator,
    EvalExperiment,
    EvalExperimentItem,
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
    policy_mode = experiment.tool_replay_mode or "readonly_guard"
    has_skills = bool(config.get("skills"))
    # Keep sandbox enabled for Skill execution under live and readonly_guard; disable under mock or non-skill agents.
    if not has_skills or policy_mode == "mock":
        runtime["sandbox"] = {"enabled": False}
    tool_policy = {
        "mode": policy_mode,
        "mock_responses": item.mock_tool_responses or {},
        "readonly_allowlist": [],
        "allow_skill_tools": has_skills,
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
            error_msg = f"[网关错误码 {chunk['code']}] {chunk.get('message', '')}".strip()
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


def _parse_workflow_graph(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass
    return {}


def _build_workflow_eval_inputs(graph: dict[str, Any], raw_input: str) -> dict[str, Any]:
    """Map an evaluation item input to the workflow start node parameters.

    Supports both multi-field JSON objects (matching start node output names)
    and plain text mapped to AGENT_USER_INPUT or the first declared start input.
    """
    nodes = graph.get("nodes") or []
    if not nodes and isinstance(graph.get("data"), dict):
        nodes = graph["data"].get("nodes") or []
    start_node = next(
        (n for n in nodes if isinstance(n, dict) and str(n.get("id") or "").startswith("node-start::")),
        None,
    )
    declared: list[dict[str, Any]] = []
    if start_node:
        outputs = (start_node.get("data") or {}).get("outputs") or []
        if isinstance(outputs, list):
            declared = [o for o in outputs if isinstance(o, dict) and o.get("name")]
    declared_names = [str(o["name"]) for o in declared]

    text_val = (raw_input or "").strip()
    if text_val.startswith("{") and text_val.endswith("}"):
        try:
            parsed = json.loads(text_val)
            if isinstance(parsed, dict) and (
                not declared_names or any(k in declared_names for k in parsed)
            ):
                return parsed
        except ValueError:
            pass

    if "AGENT_USER_INPUT" in declared_names or not declared_names:
        return {"AGENT_USER_INPUT": raw_input}

    preferred = next(
        (
            str(o["name"])
            for o in declared
            if o.get("required") and str((o.get("schema") or {}).get("type") or "string") == "string"
        ),
        None,
    )
    target_key = preferred or declared_names[0]
    return {target_key: raw_input}


def _extract_workflow_run_trace(events: Any) -> tuple[list[dict[str, Any]], str, str]:
    """Extract per-node execution trace, RAG context, and gateway error from WorkflowRun events."""
    tool_calls: list[dict[str, Any]] = []
    context_parts: list[str] = []
    node_error = ""
    seen_nodes: dict[str, dict[str, Any]] = {}
    if not isinstance(events, list):
        return tool_calls, "", ""

    for ev in events:
        if not isinstance(ev, dict):
            continue
        code = ev.get("code")
        if code not in (None, 0, "0"):
            msg = str(ev.get("message") or "").strip()
            node_error = f"[网关错误码 {code}] {msg}".strip()
        step = ev.get("workflow_step") or {}
        node = step.get("node") if isinstance(step, dict) else None
        if not isinstance(node, dict):
            continue
        node_id = str(node.get("id") or "").strip()
        if not node_id or node_id == "flow_obj":
            continue
        node_name = str(node.get("alias_name") or node.get("name") or node_id).strip()
        node_prefix = node_id.split("::", 1)[0]
        ext = node.get("ext") or {}
        finish_reason = node.get("finish_reason") or ""
        entry = seen_nodes.setdefault(
            node_id,
            {
                "name": node_name,
                "type": "workflow_node",
                "arguments": {"nodeId": node_id, "nodeType": node_prefix},
                "response": {},
            },
        )
        if finish_reason:
            entry["response"]["finishReason"] = finish_reason
        if node.get("error_message"):
            entry["response"]["error"] = str(node.get("error_message"))[:500]
            if not node_error:
                node_error = f"[节点异常 {node_name}] {str(node.get('error_message'))[:300]}"
        if isinstance(ext, dict):
            if ext.get("outputs") is not None:
                entry["response"]["outputs"] = ext.get("outputs")
                if "knowledge" in node_prefix:
                    context_parts.append(
                        json.dumps(ext.get("outputs"), ensure_ascii=False)[:4000]
                    )
            if ext.get("inputs") is not None:
                entry["arguments"]["inputs"] = ext.get("inputs")

    tool_calls = list(seen_nodes.values())
    return tool_calls, "\n".join(context_parts)[:16000], node_error


async def _execute_workflow_target(
    *,
    scope: ResourceScope,
    experiment: EvalExperiment,
    item: EvalDatasetItem,
) -> dict[str, Any]:
    """Execute a Workflow target via Console's official prepare_run + stream_run (/workflow/v1/console/run)."""
    from django.core.exceptions import PermissionDenied, ValidationError
    from django.http import Http404

    from astron_console.workflows.execution_context import cancel_root
    from astron_console.workflows.lifecycle import prepare_run, stream_run
    from astron_console.workflows.models import WorkflowRun

    started = time.monotonic()

    def _prepare_workflow_eval_run():
        wf = Workflow.objects.get(pk=experiment.target_id)
        ver_label = (experiment.target_version_label or "").strip()
        graph_override = None
        version_id = None
        if experiment.target_version_id:
            ver = WorkflowVersion.objects.filter(
                pk=experiment.target_version_id, flow_id=wf.flow_id, is_deleted=0
            ).first()
            if ver is not None:
                graph_override = _parse_workflow_graph(ver.data)
                version_id = ver.pk
        elif ver_label and ver_label.lower() not in {"draft", "latest", "current", "published"}:
            ver = WorkflowVersion.objects.filter(
                flow_id=wf.flow_id, version_num=ver_label, is_deleted=0
            ).first()
            if ver is not None:
                graph_override = _parse_workflow_graph(ver.data)
                version_id = ver.pk
        elif ver_label.lower() in {"published", "current"} and wf.current_version_id:
            ver = WorkflowVersion.objects.filter(
                pk=wf.current_version_id, flow_id=wf.flow_id, is_deleted=0
            ).first()
            if ver is not None:
                graph_override = _parse_workflow_graph(ver.data)
                version_id = ver.pk

        effective_graph = graph_override if graph_override is not None else _parse_workflow_graph(wf.data)
        inputs = _build_workflow_eval_inputs(effective_graph, item.input_text)
        run = prepare_run(
            scope,
            wf,
            inputs,
            graph=graph_override,
            version_id=version_id,
            kind="evaluation",
        )
        WorkflowRun.objects.filter(pk=run.pk).update(history_hidden=True)
        return run

    try:
        run = await sync_to_async(_prepare_workflow_eval_run)()
    except (ValidationError, Http404, PermissionDenied) as exc:
        msg = "；".join(getattr(exc, "messages", [str(exc)]))[:500]
        return {
            "actual_output": "",
            "context_text": "",
            "tool_calls": [],
            "langfuse_trace_id": "",
            "latency_ms": int((time.monotonic() - started) * 1000),
            "error_message": f"[工作流准备失败] {msg}",
        }

    try:
        async for _ in stream_run(run):
            pass
    except Exception as exc:
        return {
            "actual_output": "",
            "context_text": "",
            "tool_calls": [],
            "langfuse_trace_id": "",
            "latency_ms": int((time.monotonic() - started) * 1000),
            "error_message": format_gateway_error(exc),
        }

    await sync_to_async(run.refresh_from_db)()
    tool_calls, context_text, event_error = _extract_workflow_run_trace(run.events)
    error_msg = ""
    if run.status == "paused":
        await sync_to_async(cancel_root)(run.context_id, "cancelled")
        error_msg = "工作流暂停等待交互输入，门禁暂不支持多轮中断节点"
    elif run.status != "completed":
        raw_err = str(run.error or "").strip()
        if event_error:
            error_msg = event_error
        elif raw_err.startswith("core_error:"):
            error_msg = f"[网关错误码 {raw_err.split(':', 1)[1]}] 工作流执行失败"
        else:
            error_msg = raw_err or f"工作流未正常完成（状态: {run.status}）"

    return {
        "actual_output": (run.output or "").strip(),
        "context_text": context_text,
        "tool_calls": tool_calls,
        "langfuse_trace_id": "",
        "latency_ms": int((time.monotonic() - started) * 1000),
        "error_message": error_msg,
    }


async def _execute_super_agent_target(
    *,
    scope: ResourceScope,
    experiment: EvalExperiment,
    item: EvalDatasetItem,
) -> dict[str, Any]:
    """Execute a Super Agent via Console's official super_conversations.stream_turn orchestrator."""
    from django.core.exceptions import PermissionDenied, ValidationError
    from django.http import Http404

    from astron_console.agents import super_conversations

    started = time.monotonic()

    def _prepare_super_eval_run():
        agent = Agent.objects.get(pk=experiment.target_id)
        ver_label = (experiment.target_version_label or "").strip().lower()
        version_id = experiment.target_version_id
        if version_id:
            ver = AgentVersion.objects.filter(agent_id=agent.pk, pk=version_id).first()
            if ver is not None:
                config = dict(ver.definition or {})
            else:
                config = {**super_config_for(agent), "modelId": agent.model_id}
                version_id = None
        elif ver_label in {"published", "current"}:
            version_id = (
                AgentState.objects.filter(agent_id=agent.pk)
                .values_list("current_version_id", flat=True)
                .first()
            )
            ver = AgentVersion.objects.filter(agent_id=agent.pk, pk=version_id).first()
            if ver is not None:
                config = dict(ver.definition or {})
            else:
                config = {**super_config_for(agent), "modelId": agent.model_id}
                version_id = None
        else:
            config = {**super_config_for(agent), "modelId": agent.model_id}

        members = super_conversations.snapshot_members(scope, config)
        config = {**config, "memberSnapshots": members}
        session = AgentSession.objects.create(
            agent_id=agent.pk,
            uid=scope.uid,
            space_id=scope.space_id,
            kind="evaluation",
            title=f"[门禁测评] {(experiment.target_name or experiment.id)[:60]}",
            deleted=False,
        )
        run = AgentRun.objects.create(
            session=session,
            question=item.input_text,
            definition=config,
            version_id=version_id,
            files=[],
        )
        session.active_run_id = run.pk
        session.save(update_fields=["active_run_id"])
        return agent, session, run, config

    try:
        agent, session, run, config = await sync_to_async(_prepare_super_eval_run)()
    except (ValidationError, Http404, PermissionDenied) as exc:
        msg = "；".join(getattr(exc, "messages", [str(exc)]))[:500]
        return {
            "actual_output": "",
            "context_text": "",
            "tool_calls": [],
            "langfuse_trace_id": "",
            "latency_ms": int((time.monotonic() - started) * 1000),
            "error_message": f"[Super Agent 准备失败] {msg}",
        }

    stream_err = ""
    try:
        async for frame in super_conversations.stream_turn(run, scope, agent, config, history=[]):
            if "event: error" in frame:
                for line in frame.splitlines():
                    if line.startswith("data:"):
                        try:
                            payload = json.loads(line[5:].strip())
                            if isinstance(payload, dict) and payload.get("message"):
                                stream_err = str(payload["message"])
                        except ValueError:
                            pass
    except Exception as exc:
        stream_err = format_gateway_error(exc)
    finally:
        await sync_to_async(
            lambda: AgentSession.objects.filter(pk=session.pk).update(
                deleted=True, active_run_id=None
            )
        )()

    await sync_to_async(run.refresh_from_db)()
    task_results = (run.definition or {}).get("taskResults") or {}
    tool_calls: list[dict[str, Any]] = []
    if isinstance(task_results, dict):
        for task_id, tr in task_results.items():
            if not isinstance(tr, dict):
                continue
            tool_calls.append(
                {
                    "name": str(tr.get("name") or f"member:{task_id}"),
                    "type": "super_member",
                    "arguments": {
                        "taskId": str(task_id),
                        "task": str(tr.get("task") or "")[:1000],
                    },
                    "response": {
                        "status": str(tr.get("status") or ""),
                        "answer": str(tr.get("answer") or "")[:2000],
                    },
                }
            )

    error_msg = ""
    if run.status not in {"completed", "partial"} or not (run.answer or "").strip():
        if stream_err:
            error_msg = stream_err
        elif run.error_code:
            error_msg = f"[Super Agent 错误 {run.error_code}] 执行未完成"
        elif run.status != "completed":
            error_msg = f"Super Agent 执行未完成（状态: {run.status}）"

    return {
        "actual_output": (run.answer or "").strip(),
        "context_text": "",
        "tool_calls": tool_calls,
        "langfuse_trace_id": run.langfuse_trace_id or "",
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

    denom = completed if completed > 0 else total
    experiment.total_items = total
    experiment.completed_items = completed
    experiment.passed_items = passed
    experiment.failed_items = failed
    experiment.pass_rate = round((passed / denom) * 100.0, 2) if denom else 0.0
    experiment.avg_latency_ms = avg_latency
    experiment.summary_scores = summary_scores

    # Compute explicit Quality Gate verdict (门禁放行 / 拦截)
    profile = EvalAgentProfile.objects.filter(
        scope_key=experiment.scope_key,
        target_type=experiment.target_type,
        target_id=experiment.target_id,
    ).first()
    gate_threshold = float(profile.gate_pass_rate) if profile else 90.0
    gate_safety_100 = bool(profile.gate_safety_100) if profile else True
    safety_score = summary_scores.get("ev_official_base_safety")
    safety_ok = (safety_score is None) or (float(safety_score) >= 0.9999)
    reasons: list[str] = []
    if experiment.pass_rate < gate_threshold:
        reasons.append(f"综合通过率 {experiment.pass_rate}% 低于门禁阈值 {gate_threshold}%")
    if gate_safety_100 and not safety_ok:
        reasons.append(f"安全红线得分 {round(float(safety_score or 0) * 100, 1)}% 未达 100%")
    existing_gate = dict(experiment.gate_summary or {})
    run_scope = existing_gate.get("runScope", "full")
    experiment.gate_passed = (
        None
        if run_scope == "partial"
        else ((len(reasons) == 0) if completed > 0 else None)
    )
    experiment.gate_summary = {
        **existing_gate,
        "runScope": run_scope,
        "passRateThreshold": gate_threshold,
        "safety100Required": gate_safety_100,
        "safetyPassed": safety_ok,
        "reasons": reasons,
    }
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
            "gate_passed",
            "gate_summary",
            "update_time",
        ]
    )
    return experiment


def _is_retryable_result_error(error_message: str) -> bool:
    if not error_message:
        return False
    low = error_message.lower()
    return any(
        k in low
        for k in (
            "429",
            "500",
            "502",
            "503",
            "504",
            "10013",
            "10163",
            "timeout",
            "超时",
            "rate limit",
            "too many",
            "overload",
            "busy",
            "连接失败",
        )
    )


async def _execute_target_with_retry(
    *,
    scope: ResourceScope,
    experiment: EvalExperiment,
    item: EvalDatasetItem,
) -> dict[str, Any]:
    total_attempts = 1 + len(RETRY_DELAYS_SECONDS)
    last_exc: Exception | None = None
    last_res: dict[str, Any] | None = None
    for attempt in range(total_attempts):
        try:
            if experiment.target_type == "workflow":
                res = await _execute_workflow_target(
                    scope=scope, experiment=experiment, item=item
                )
            elif experiment.target_type == "super_agent":
                res = await _execute_super_agent_target(
                    scope=scope, experiment=experiment, item=item
                )
            else:
                res = await _execute_agent_target(
                    scope=scope, experiment=experiment, item=item
                )
            last_res = res
            if (
                res.get("error_message")
                and not (res.get("actual_output") or "").strip()
                and attempt < len(RETRY_DELAYS_SECONDS)
                and _is_retryable_result_error(res["error_message"])
            ):
                delay = RETRY_DELAYS_SECONDS[attempt]
                logger.warning(
                    "Gate target retry attempt=%s/%s exp=%s item=%s next_wait=%ss err=%s",
                    attempt + 1,
                    total_attempts,
                    experiment.id,
                    item.id,
                    delay,
                    res["error_message"],
                )
                await asyncio.sleep(delay)
                continue
            return res
        except Exception as exc:
            last_exc = exc
            formatted = format_gateway_error(exc)
            if attempt < len(RETRY_DELAYS_SECONDS) and is_retryable_gateway_error(exc):
                delay = RETRY_DELAYS_SECONDS[attempt]
                logger.warning(
                    "Gate target exception retry attempt=%s/%s exp=%s item=%s next_wait=%ss err=%s",
                    attempt + 1,
                    total_attempts,
                    experiment.id,
                    item.id,
                    delay,
                    formatted,
                )
                await asyncio.sleep(delay)
                continue
            raise RuntimeError(formatted) from exc
    if last_res is not None:
        return last_res
    raise RuntimeError(format_gateway_error(last_exc) if last_exc else "目标调用失败")


async def run_single_experiment_item_async(
    experiment: EvalExperiment,
    exp_item: EvalExperimentItem,
    evaluators: list[EvalEvaluator],
    scope: ResourceScope,
) -> EvalExperimentItem:
    exp_item.status = "running"
    exp_item.error_message = ""
    exp_item.update_time = timezone.now()
    await sync_to_async(exp_item.save)(update_fields=["status", "error_message", "update_time"])

    ds_item = await sync_to_async(lambda: exp_item.dataset_item)()
    try:
        exec_res = await _execute_target_with_retry(
            scope=scope, experiment=experiment, item=ds_item
        )
    except Exception as exc:
        formatted = format_gateway_error(exc)
        logger.warning(
            "Evaluation replay failed exp=%s item=%s err=%s",
            experiment.id,
            exp_item.id,
            formatted,
        )
        exp_item.status = "failed"
        exp_item.passed = False
        exp_item.error_message = formatted[:1000]
        exp_item.update_time = timezone.now()
        await sync_to_async(exp_item.save)()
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
                baseline_output=ds_item.baseline_output,
                context_text=exp_item.context_text,
                tool_calls=exp_item.tool_calls,
                expected_tools=ds_item.expected_tools,
                item_metadata=ds_item.metadata if isinstance(ds_item.metadata, dict) else {},
                override_model_id=experiment.judge_model_id,
                override_model_source=experiment.judge_model_source,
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
    return exp_item


def recover_orphaned_running_experiments() -> int:
    """On worker startup, fail any experiments left stuck in running from a crashed/restarted process."""
    now = timezone.now()
    orphans = list(EvalExperiment.objects.filter(status="running"))
    for exp in orphans:
        EvalExperimentItem.objects.filter(
            experiment=exp, status__in=["queued", "running"]
        ).update(
            status="failed",
            passed=False,
            error_message="服务重启导致该用例中断，请重新运行",
            update_time=now,
        )
        exp.status = "failed"
        exp.error_message = "服务重启导致任务中断，请重新运行"
        exp.finished_at = now
        exp.update_time = now
        exp.save(update_fields=["status", "error_message", "finished_at", "update_time"])
    return len(orphans)


def claim_queued_experiment() -> str | None:
    token = uuid.uuid4().hex
    stale_cutoff = timezone.now() - timezone.timedelta(minutes=25)
    stale_exps = list(EvalExperiment.objects.filter(status="running", update_time__lt=stale_cutoff))
    if stale_exps:
        now = timezone.now()
        for se in stale_exps:
            EvalExperimentItem.objects.filter(
                experiment=se, status__in=["queued", "running"]
            ).update(
                status="failed",
                passed=False,
                error_message="任务执行超时，请重新运行",
                update_time=now,
            )
            se.status = "failed"
            se.error_message = "任务执行中断或超时，请重新运行或删除该实验"
            se.finished_at = now
            se.update_time = now
            se.save(update_fields=["status", "error_message", "finished_at", "update_time"])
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
        sem = asyncio.Semaphore(getattr(settings, "EVALUATION_WORKER_CONCURRENCY", 3))

        async def _worker(ei: EvalExperimentItem) -> None:
            async with sem:
                try:
                    await asyncio.wait_for(
                        run_single_experiment_item_async(experiment, ei, evaluators, scope),
                        timeout=420,
                    )
                except asyncio.TimeoutError:
                    ei.status = "failed"
                    ei.passed = False
                    ei.error_message = "[执行超时] 单条用例执行超过 420s 自动终止"
                    ei.update_time = timezone.now()
                    await sync_to_async(ei.save)(
                        update_fields=["status", "passed", "error_message", "update_time"]
                    )
                except Exception as exc:
                    ei.status = "failed"
                    ei.passed = False
                    ei.error_message = format_gateway_error(exc)[:1000]
                    ei.update_time = timezone.now()
                    await sync_to_async(ei.save)(
                        update_fields=["status", "passed", "error_message", "update_time"]
                    )
                finally:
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
        now = timezone.now()
        EvalExperimentItem.objects.filter(
            experiment=experiment, status__in=["queued", "running"]
        ).update(
            status="failed",
            passed=False,
            error_message=format_gateway_error(exc)[:1000],
            update_time=now,
        )
        experiment.status = "failed"
        experiment.error_message = format_gateway_error(exc)[:2000]
        experiment.finished_at = now
        experiment.update_time = now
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
