"""Langfuse-first historical conversation/run evaluation and capped history-to-dataset sampling engine."""

import asyncio
import json
import logging
import re
import uuid
from datetime import timedelta
from typing import Any

from asgiref.sync import async_to_sync, sync_to_async
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from astron_console.agents.conversation_models import AgentRun
from astron_console.spaces.permissions import ResourceScope
from astron_console.workflows.runtime_models import WorkflowRun

from .builtin_catalog import redact_pii, scope_key_for
from .evaluators_engine import run_evaluator_async
from .langfuse_client import get_langfuse_client
from .models import (
    EvalDataset,
    EvalDatasetItem,
    EvalEvaluator,
    EvalHistoryRun,
    normalize_input_hash,
)

logger = logging.getLogger(__name__)

PERSONAL_SPACE_ITEM_QUOTA = 2000
TEAM_SPACE_ITEM_QUOTA = 10000
DEFAULT_DATASET_MAX_ITEMS = 200
MIN_DATASET_MAX_ITEMS = 20
MAX_DATASET_MAX_ITEMS = 1000
MAX_BATCH_SAMPLE_SIZE = 200

TARGET_TYPE_PREFIX = {
    "agent": "Agent",
    "workflow": "工作流",
    "super_agent": "SuperAgent",
}


def history_dataset_name_for(target_type: str, target_name: str) -> str:
    prefix = TARGET_TYPE_PREFIX.get(target_type, "Agent")
    clean_name = (target_name or "未命名应用").strip()
    return f"{prefix}-{clean_name}-历史回归集"[:160]


def _slug_name(text: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", (text or "").strip()).strip("_").lower()
    return (cleaned or "history")[:40]


def get_or_create_history_dataset(
    scope: ResourceScope,
    *,
    target_type: str,
    target_id: int,
    target_name: str,
    dataset_name: str = "",
    max_items: int = DEFAULT_DATASET_MAX_ITEMS,
    overflow_policy: str = "priority_evict",
) -> EvalDataset:
    """Find or create the canonical '{Type}-{Name}-历史回归集' dataset for a target."""
    skey = scope_key_for(scope)
    max_items = max(
        MIN_DATASET_MAX_ITEMS,
        min(MAX_DATASET_MAX_ITEMS, int(max_items or DEFAULT_DATASET_MAX_ITEMS)),
    )
    if overflow_policy not in {"priority_evict", "fifo", "reject"}:
        overflow_policy = "priority_evict"

    ds = EvalDataset.objects.filter(
        scope_key=skey,
        source="custom",
        dataset_kind="history",
        target_type=target_type,
        target_id=target_id,
        is_deleted=False,
    ).first()
    if ds is not None:
        return ds

    title = (dataset_name or "").strip()[:160] or history_dataset_name_for(
        target_type, target_name
    )
    lf_name = f"{skey.replace(':', '_')}__{_slug_name(title)}__{uuid.uuid4().hex[:6]}"
    lf_id = ""
    lf = get_langfuse_client()
    if lf.configured:
        try:
            res = lf.create_dataset(
                name=lf_name,
                description=f"由「{target_name}」历史数据评测沉淀的回归测试集",
                metadata={
                    "astron_scope_key": skey,
                    "target_type": target_type,
                    "target_id": target_id,
                    "dataset_kind": "history",
                },
            )
            if isinstance(res, dict) and res.get("id"):
                lf_id = str(res["id"])
        except Exception as exc:
            logger.warning("Langfuse history dataset create skipped: %s", exc)

    return EvalDataset.objects.create(
        source="custom",
        dataset_kind="history",
        scope_key=skey,
        uid=scope.uid,
        space_id=scope.space_id,
        target_type=target_type,
        target_id=target_id,
        name=title,
        description=f"由「{target_name}」历史数据评测沉淀，保留历史原答作为新版本防退化基线",
        tier="Regression",
        max_items=max_items,
        overflow_policy=overflow_policy,
        metadata={
            "defaultEvaluators": [
                "ev_official_pairwise_regression",
                "ev_official_relevance",
                "ev_official_faithfulness",
                "ev_official_base_safety",
            ]
        },
        langfuse_dataset_name=lf_name,
        langfuse_dataset_id=lf_id,
    )


def _extract_tool_calls_and_context(events: list[Any] | None) -> tuple[list[dict[str, Any]], str]:
    tool_calls: list[dict[str, Any]] = []
    context_parts: list[str] = []
    for ev in events or []:
        if not isinstance(ev, dict):
            continue
        ev_type = str(ev.get("type") or ev.get("event") or "").lower()
        if ev_type in {"knowledge", "retrieval", "retriever"}:
            txt = ev.get("response") or ev.get("content") or ev.get("output") or ""
            if txt:
                context_parts.append(str(txt))
        elif ev_type in {"tool", "tool_call", "mcp", "rpa", "workflow"} or ev.get("tool_name") or ev.get("name"):
            name = str(ev.get("tool_name") or ev.get("name") or "").strip()
            if not name:
                continue
            args = ev.get("arguments") or ev.get("input") or {}
            resp = ev.get("response") or ev.get("output") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {"raw": args}
            if isinstance(resp, str):
                try:
                    resp = json.loads(resp)
                except ValueError:
                    resp = {"raw": resp}
            tool_calls.append(
                {
                    "name": name,
                    "type": ev_type or "tool",
                    "arguments": args if isinstance(args, dict) else {"raw": args},
                    "response": resp,
                }
            )
    return tool_calls, "\n".join(context_parts)[:12000]


def _extract_workflow_input(inputs: Any) -> str:
    if isinstance(inputs, str):
        return inputs.strip()
    if isinstance(inputs, dict):
        for key in ("AGENT_USER_INPUT", "input", "query", "question", "text", "prompt"):
            if inputs.get(key):
                return str(inputs[key]).strip()
        if inputs:
            return json.dumps(inputs, ensure_ascii=False)[:2000]
    return ""


def _stringify_io(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, str):
        return val.strip()
    if isinstance(val, dict):
        for k in ("content", "question", "input", "query", "answer", "output", "text"):
            if val.get(k) and isinstance(val[k], str):
                return val[k].strip()
        if isinstance(val.get("messages"), list):
            for msg in reversed(val["messages"]):
                if isinstance(msg, dict) and msg.get("role") == "user" and msg.get("content"):
                    return str(msg["content"]).strip()
    return json.dumps(val, ensure_ascii=False)[:2000]


def _query_langfuse_historical_runs(
    scope: ResourceScope,
    target_type: str,
    target_id: int,
    *,
    cutoff,
    limit: int,
    only_errors: bool,
    keyword: str,
    sampled_run_ids: set[str],
    sampled_trace_ids: set[str],
) -> list[dict[str, Any]]:
    """Primary collector: query historical Langfuse traces/observations across all channels."""
    lf = get_langfuse_client()
    if not lf.configured:
        return []
    skey = scope_key_for(scope)
    try:
        observations = lf.list_observations(limit=min(100, max(limit * 2, 50)))
    except Exception as exc:
        logger.warning("Langfuse historical observation query skipped: %s", exc)
        return []

    grouped: dict[str, dict[str, Any]] = {}
    for obs in observations:
        if not isinstance(obs, dict):
            continue
        env = str(obs.get("environment") or "").lower()
        # Exclude offline evaluation replay traces themselves!
        if env == "evaluation":
            continue
        meta = obs.get("metadata") or {}
        if meta.get("eval_env") == "evaluation" or meta.get("caller") in {
            "console-eval",
            "console-eval-deepeval",
            "console-eval-super-agent",
        }:
            continue
        obs_scope = str(meta.get("astron_scope_key") or "")
        if obs_scope and obs_scope != skey:
            continue
        # Match space_id when astron_scope_key is absent
        if not obs_scope:
            obs_space = meta.get("space_id")
            if scope.space_id is not None and str(obs_space) != str(scope.space_id):
                continue
            if scope.space_id is None and obs_space not in (None, "", "None"):
                continue
        obs_target = str(
            meta.get("agent_id")
            or meta.get("bot_id")
            or meta.get("flow_id")
            or ""
        )
        if obs_target != str(target_id):
            continue

        tid = str(obs.get("traceId") or "")
        if not tid:
            continue
        entry = grouped.setdefault(
            tid,
            {
                "runId": f"lf_{tid}",
                "sessionId": str(meta.get("session_id") or ""),
                "kind": env or "production",
                "dataSource": "langfuse",
                "traceId": tid,
                "versionId": None,
                "versionLabel": str(meta.get("version_id") or obs.get("version") or "已发布"),
                "input": "",
                "output": "",
                "contextParts": [],
                "toolCalls": [],
                "status": "completed",
                "errorCode": "",
                "hasError": False,
                "latencyMs": int((obs.get("latency") or 0) * 1000) if isinstance(obs.get("latency"), (int, float)) else 0,
                "alreadySampled": (tid in sampled_trace_ids) or (f"lf_{tid}" in sampled_run_ids),
                "createdAt": str(obs.get("startTime") or ""),
            },
        )
        obs_type = str(obs.get("type") or "").upper()
        obs_name = str(obs.get("name") or "").lower()
        if str(obs.get("level") or "").upper() == "ERROR":
            entry["hasError"] = True
            entry["status"] = "failed"
            entry["errorCode"] = str(obs.get("statusMessage") or "ERROR")[:120]

        if "retriev" in obs_name or "knowledge" in obs_name:
            ctx = _stringify_io(obs.get("output"))
            if ctx:
                entry["contextParts"].append(ctx)
        elif (
            obs_type == "TOOL"
            or obs_name in {"runplugin", "runworkflowplugin"}
            or obs_name.startswith("evalmocktool:")
            or bool(meta.get("plugin_name") or meta.get("tool_name"))
            or (
                obs_type == "SPAN"
                and (
                    "tool" in obs_name
                    or "mcp" in obs_name
                    or "rpa" in obs_name
                    or "plugin" in obs_name
                    or "skill" in obs_name
                )
            )
        ):
            resolved_name = str(
                meta.get("plugin_name")
                or meta.get("tool_name")
                or str(obs.get("name") or "tool").removeprefix("EvalMockTool:")
            ).strip()
            resolved_type = str(meta.get("plugin_type") or "tool")
            entry["toolCalls"].append(
                {
                    "name": resolved_name or "tool",
                    "type": resolved_type,
                    "arguments": obs.get("input") if isinstance(obs.get("input"), dict) else {"raw": obs.get("input")},
                    "response": obs.get("output"),
                }
            )

        if not entry["input"] and obs.get("input"):
            entry["input"] = _stringify_io(obs.get("input"))
        if obs.get("output") and (
            obs_name in {"agent.run", "workflow.run", "chat"} or not entry["output"]
        ):
            entry["output"] = _stringify_io(obs.get("output"))

    results: list[dict[str, Any]] = []
    for rec in sorted(grouped.values(), key=lambda x: str(x.get("createdAt") or ""), reverse=True):
        if not rec["input"]:
            continue
        if only_errors and not rec["hasError"]:
            continue
        if keyword and keyword.lower() not in rec["input"].lower():
            continue
        ctx_parts = rec.pop("contextParts", [])
        rec["contextText"] = "\n".join(ctx_parts)[:12000]
        if rec["versionLabel"] in {"draft", "Draft", ""}:
            rec["versionLabel"] = "当前草稿"
        results.append(rec)
        if len(results) >= limit:
            break
    return results


def _apply_sample_rate(
    records: list[dict[str, Any]], sample_rate: int, limit: int
) -> list[dict[str, Any]]:
    """Apply deterministic time-spread systematic sampling at sample_rate% capped at limit."""
    if not records:
        return []
    rate = max(1, min(100, int(sample_rate or 100)))
    if rate >= 100:
        return records[:limit]
    total = len(records)
    target_n = min(limit, max(1, int(round(total * rate / 100.0))))
    if target_n >= total:
        return records[:limit]
    if target_n == 1:
        return [records[0]]
    step = (total - 1) / float(target_n - 1)
    picked: list[dict[str, Any]] = []
    used: set[int] = set()
    for i in range(target_n):
        idx = min(total - 1, int(round(i * step)))
        while idx in used and idx + 1 < total:
            idx += 1
        used.add(idx)
        picked.append(records[idx])
    return picked


def query_historical_runs(
    scope: ResourceScope,
    target_type: str,
    target_id: int,
    *,
    limit: int = 50,
    days: int = 7,
    sample_rate: int = 100,
    only_errors: bool = False,
    version_id: int | None = None,
    keyword: str = "",
) -> list[dict[str, Any]]:
    """Query historical runs by combining Langfuse traces (primary, all channels) + Console DB runs (fallback)."""
    limit = max(1, min(100, int(limit or 50)))
    sample_rate = max(1, min(100, int(sample_rate or 100)))
    pool_limit = (
        limit
        if sample_rate >= 100
        else min(500, max(limit, int(round(limit * 100.0 / sample_rate))))
    )
    cutoff = timezone.now() - timedelta(days=max(1, min(365, int(days or 7))))
    skey = scope_key_for(scope)
    kw = (keyword or "").strip()

    sampled_run_ids = set(
        EvalDatasetItem.objects.filter(
            dataset__scope_key=skey,
            dataset__is_deleted=False,
            is_deleted=False,
        )
        .exclude(source_run_id="")
        .values_list("source_run_id", flat=True)
    )
    sampled_trace_ids = set(
        EvalDatasetItem.objects.filter(
            dataset__scope_key=skey,
            dataset__is_deleted=False,
            is_deleted=False,
        )
        .exclude(source_trace_id="")
        .values_list("source_trace_id", flat=True)
    )

    # 1. Primary source: Langfuse historical traces (covers published API / Market / WeChat / Console!)
    lf_records = _query_langfuse_historical_runs(
        scope,
        target_type,
        target_id,
        cutoff=cutoff,
        limit=pool_limit,
        only_errors=only_errors,
        keyword=kw,
        sampled_run_ids=sampled_run_ids,
        sampled_trace_ids=sampled_trace_ids,
    )
    seen_traces = {r["traceId"] for r in lf_records if r.get("traceId")}

    # 2. Fallback / supplement: Console local AgentRun / WorkflowRun
    local_records: list[dict[str, Any]] = []
    if target_type in {"agent", "super_agent"}:
        qs = (
            AgentRun.objects.select_related("session")
            .filter(
                session__agent_id=target_id,
                session__deleted=False,
                create_time__gte=cutoff,
            )
            .exclude(session__kind="evaluation")
        )
        if scope.space_id is None:
            qs = qs.filter(session__uid=scope.uid, session__space_id__isnull=True)
        else:
            qs = qs.filter(session__space_id=scope.space_id)
        if only_errors:
            qs = qs.exclude(error_code="")
        if version_id is not None:
            qs = qs.filter(version_id=version_id)
        if kw:
            qs = qs.filter(question__icontains=kw)
        rows = list(qs.order_by("-create_time")[:pool_limit])
        for r in rows:
            if r.langfuse_trace_id and r.langfuse_trace_id in seen_traces:
                continue
            tool_calls, context_text = _extract_tool_calls_and_context(r.events)
            latency_ms = 0
            if r.finished_at and r.create_time:
                latency_ms = max(0, int((r.finished_at - r.create_time).total_seconds() * 1000))
            ver_label = f"v{r.version_id}" if r.version_id else "当前草稿"
            local_records.append(
                {
                    "runId": r.id,
                    "sessionId": r.session_id,
                    "kind": r.session.kind,
                    "dataSource": "console",
                    "traceId": r.langfuse_trace_id or "",
                    "versionId": r.version_id,
                    "versionLabel": ver_label,
                    "input": (r.question or "").strip(),
                    "output": (r.answer or "").strip(),
                    "contextText": context_text,
                    "toolCalls": tool_calls,
                    "status": r.status,
                    "errorCode": r.error_code or "",
                    "hasError": bool(r.error_code) or r.status in {"failed", "error"},
                    "latencyMs": latency_ms,
                    "alreadySampled": (r.id in sampled_run_ids)
                    or (bool(r.langfuse_trace_id) and r.langfuse_trace_id in sampled_trace_ids),
                    "createdAt": r.create_time.isoformat() if r.create_time else "",
                }
            )
    elif target_type == "workflow":
        qs = (
            WorkflowRun.objects.filter(
                workflow_id=target_id,
                history_hidden=False,
                create_time__gte=cutoff,
            )
            .exclude(kind="evaluation")
        )
        if scope.space_id is None:
            qs = qs.filter(uid=scope.uid, space_id__isnull=True)
        else:
            qs = qs.filter(space_id=scope.space_id)
        if only_errors:
            qs = qs.exclude(error="")
        if version_id is not None:
            qs = qs.filter(version_id=version_id)
        rows = list(qs.order_by("-create_time")[: pool_limit * 2 if kw else pool_limit])
        for r in rows:
            inp = _extract_workflow_input(r.inputs)
            if kw and kw.lower() not in inp.lower():
                continue
            tool_calls, context_text = _extract_tool_calls_and_context(r.events)
            ver_label = f"v{r.version_id}" if r.version_id else "当前草稿"
            local_records.append(
                {
                    "runId": r.id,
                    "sessionId": r.chat_id or "",
                    "kind": r.kind or "workflow",
                    "dataSource": "console",
                    "traceId": "",
                    "versionId": r.version_id,
                    "versionLabel": ver_label,
                    "input": inp,
                    "output": (r.output or "").strip(),
                    "contextText": context_text,
                    "toolCalls": tool_calls,
                    "status": r.status,
                    "errorCode": (r.error or "")[:120],
                    "hasError": bool(r.error) or r.status in {"failed", "error"},
                    "latencyMs": 0,
                    "alreadySampled": r.id in sampled_run_ids,
                    "createdAt": r.create_time.isoformat() if r.create_time else "",
                }
            )
            if len(local_records) >= pool_limit:
                break

    merged = lf_records + local_records
    merged.sort(key=lambda x: str(x.get("createdAt") or ""), reverse=True)
    return _apply_sample_rate(merged, sample_rate, limit)


def create_queued_history_run(
    scope: ResourceScope,
    *,
    target_type: str,
    target_id: int,
    target_name: str,
    evaluator_rows: list[EvalEvaluator],
    run_ids: list[str] | None = None,
    filter_config: dict[str, Any] | None = None,
    judge_model_id: int | None = None,
    judge_model_source: int = 0,
    judge_model_name: str = "",
    name: str = "",
) -> EvalHistoryRun:
    """Create a queued EvalHistoryRun with pre-populated candidate items for async CI-style execution."""
    fcfg = dict(filter_config or {})
    candidates = query_historical_runs(
        scope,
        target_type,
        target_id,
        limit=int(fcfg.get("limit") or 50),
        days=int(fcfg.get("days") or 7),
        sample_rate=int(fcfg.get("sampleRate") or 100),
        only_errors=bool(fcfg.get("onlyErrors", False)),
        version_id=fcfg.get("versionId"),
        keyword=str(fcfg.get("keyword") or ""),
    )
    if run_ids:
        wanted = set(run_ids)
        candidates = [c for c in candidates if c["runId"] in wanted]
    if not candidates:
        raise ValidationError("当前筛选条件下没有可评测的历史对话记录")

    skey = scope_key_for(scope)
    run_title = (name or "").strip()[:160] or (
        f"历史抽检 {timezone.now().strftime('%m-%d %H:%M')}"
    )

    queued_snapshot = [
        {
            **rec,
            "evalStatus": "queued",
            "passed": None,
            "scores": {},
        }
        for rec in candidates
    ]

    history_run = EvalHistoryRun.objects.create(
        scope_key=skey,
        uid=scope.uid,
        space_id=scope.space_id,
        target_type=target_type,
        target_id=target_id,
        target_name=target_name,
        name=run_title,
        filter_config=fcfg,
        evaluator_ids=[e.id for e in evaluator_rows],
        judge_model_id=judge_model_id,
        judge_model_source=judge_model_source,
        judge_model_name=judge_model_name,
        status="queued",
        total_runs=len(queued_snapshot),
        evaluated_runs=0,
        passed_runs=0,
        failed_runs=0,
        pass_rate=0.0,
        items_snapshot=queued_snapshot,
    )
    logger.info(
        "Queued history inspection run id=%s target=%s:%s items=%s",
        history_run.id,
        target_type,
        target_id,
        len(queued_snapshot),
    )
    return history_run


def recover_orphaned_running_history_runs() -> int:
    """On worker startup, fail any history runs left stuck in running from a crashed/restarted process."""
    now = timezone.now()
    orphans = list(EvalHistoryRun.objects.filter(status="running"))
    for hr in orphans:
        hr.status = "failed"
        hr.error_message = "服务重启导致历史抽检中断，请重新发起"
        hr.finished_at = now
        hr.save(update_fields=["status", "error_message", "finished_at"])
    return len(orphans)


def claim_queued_history_run() -> str | None:
    """Atomically claim the next queued EvalHistoryRun for durable worker execution."""
    stale_cutoff = timezone.now() - timedelta(minutes=20)
    EvalHistoryRun.objects.filter(
        status="running", create_time__lt=stale_cutoff, finished_at__isnull=True
    ).update(
        status="failed",
        error_message="历史抽检执行超时或中断，请重新发起",
        finished_at=timezone.now(),
    )
    with transaction.atomic():
        hr = (
            EvalHistoryRun.objects.select_for_update()
            .filter(status="queued")
            .order_by("create_time")
            .first()
        )
        if hr is None:
            return None
        hr.status = "running"
        hr.save(update_fields=["status"])
        return hr.id


def _persist_history_progress(
    history_run: EvalHistoryRun,
    items_snapshot: list[dict[str, Any]],
) -> None:
    dim_totals: dict[str, list[float]] = {}
    evaluated = 0
    passed_count = 0
    failed_count = 0
    for it in items_snapshot:
        if it.get("evalStatus") != "completed":
            continue
        evaluated += 1
        if it.get("passed"):
            passed_count += 1
        else:
            failed_count += 1
        for eid, sc in (it.get("scores") or {}).items():
            val = sc.get("value")
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                dim_totals.setdefault(eid, []).append(float(val))
            else:
                dim_totals.setdefault(eid, []).append(1.0 if sc.get("passed") else 0.0)
    history_run.evaluated_runs = evaluated
    history_run.passed_runs = passed_count
    history_run.failed_runs = failed_count
    history_run.pass_rate = round((passed_count / evaluated) * 100.0, 2) if evaluated else 0.0
    history_run.summary_scores = {
        eid: round(sum(vals) / len(vals), 4) for eid, vals in dim_totals.items() if vals
    }
    history_run.items_snapshot = list(items_snapshot)
    history_run.save(
        update_fields=[
            "evaluated_runs",
            "passed_runs",
            "failed_runs",
            "pass_rate",
            "summary_scores",
            "items_snapshot",
        ]
    )


def execute_history_run_sync(history_run_id: str) -> EvalHistoryRun:
    """Execute a queued/running EvalHistoryRun item by item with live DB progress updates."""
    history_run = EvalHistoryRun.objects.get(pk=history_run_id)
    scope = ResourceScope(history_run.uid, history_run.space_id, None)
    evaluator_rows = list(
        EvalEvaluator.objects.filter(
            id__in=(history_run.evaluator_ids or []),
            is_deleted=False,
        )
    )
    if history_run.status != "running":
        history_run.status = "running"
        history_run.save(update_fields=["status"])

    items_snapshot: list[dict[str, Any]] = [
        dict(it) for it in (history_run.items_snapshot or []) if isinstance(it, dict)
    ]
    lf = get_langfuse_client()
    lock = asyncio.Lock()

    async def _eval_all() -> None:
        sem = asyncio.Semaphore(getattr(settings, "EVALUATION_WORKER_CONCURRENCY", 3))

        async def _eval_one(idx: int) -> None:
            async with sem:
                async with lock:
                    items_snapshot[idx]["evalStatus"] = "running"
                    await sync_to_async(_persist_history_progress)(history_run, items_snapshot)

                rec = items_snapshot[idx]
                scores: dict[str, Any] = {}
                try:
                    for ev in evaluator_rows:
                        try:
                            sc = await asyncio.wait_for(
                                run_evaluator_async(
                                    ev,
                                    scope,
                                    input_text=rec.get("input", ""),
                                    output_text=rec.get("output", ""),
                                    context_text=rec.get("contextText", ""),
                                    tool_calls=rec.get("toolCalls") or [],
                                    override_model_id=history_run.judge_model_id,
                                    override_model_source=history_run.judge_model_source,
                                ),
                                timeout=360,
                            )
                        except asyncio.TimeoutError:
                            sc = {
                                "evaluatorId": ev.id,
                                "name": ev.name,
                                "dataType": ev.data_type,
                                "value": 0,
                                "passed": False,
                                "comment": "[网关超时] 评测器执行超过 360s 自动终止",
                            }
                        except Exception as exc:
                            sc = {
                                "evaluatorId": ev.id,
                                "name": ev.name,
                                "dataType": ev.data_type,
                                "value": 0,
                                "passed": False,
                                "comment": f"评估器执行异常: {exc}"[:400],
                            }
                        scores[ev.id] = sc
                        if rec.get("traceId") and lf.configured:
                            try:
                                await asyncio.to_thread(
                                    lf.create_score,
                                    trace_id=rec["traceId"],
                                    name=ev.name,
                                    value=sc["value"],
                                    data_type=ev.data_type,
                                    comment=sc.get("comment", ""),
                                    metadata={"source": "history_eval", "history_run_id": history_run.id},
                                )
                            except Exception:
                                pass

                    row_passed = (
                        not rec.get("hasError")
                        and (all(bool(s.get("passed")) for s in scores.values()) if scores else True)
                    )
                except Exception as exc:
                    row_passed = False
                    scores["_system"] = {
                        "evaluatorId": "_system",
                        "name": "系统执行",
                        "dataType": "BOOLEAN",
                        "value": 0,
                        "passed": False,
                        "comment": f"执行异常: {exc}"[:400],
                    }

                async with lock:
                    items_snapshot[idx] = {
                        **rec,
                        "evalStatus": "completed",
                        "passed": row_passed,
                        "scores": scores,
                    }
                    await sync_to_async(_persist_history_progress)(history_run, items_snapshot)

        await asyncio.gather(*(_eval_one(i) for i in range(len(items_snapshot))))

    try:
        async_to_sync(_eval_all)()
        _persist_history_progress(history_run, items_snapshot)
        history_run.status = "completed"
        history_run.finished_at = timezone.now()
        history_run.save(update_fields=["status", "finished_at"])
        logger.info(
            "History inspection completed id=%s passed=%s/%s rate=%s%%",
            history_run.id,
            history_run.passed_runs,
            history_run.evaluated_runs,
            history_run.pass_rate,
        )
    except Exception as exc:
        history_run.status = "failed"
        history_run.error_message = f"{type(exc).__name__}: {exc}"[:1000]
        history_run.finished_at = timezone.now()
        history_run.save(update_fields=["status", "error_message", "finished_at"])
        logger.exception("History inspection failed id=%s", history_run.id)
    return history_run


def run_history_inspection_sync(
    scope: ResourceScope,
    *,
    target_type: str,
    target_id: int,
    target_name: str,
    evaluator_rows: list[EvalEvaluator],
    run_ids: list[str] | None = None,
    filter_config: dict[str, Any] | None = None,
    judge_model_id: int | None = None,
    judge_model_source: int = 0,
    judge_model_name: str = "",
    name: str = "",
) -> EvalHistoryRun:
    """Synchronous convenience wrapper (used by unit tests / runSync=True)."""
    hr = create_queued_history_run(
        scope,
        target_type=target_type,
        target_id=target_id,
        target_name=target_name,
        evaluator_rows=evaluator_rows,
        run_ids=run_ids,
        filter_config=filter_config,
        judge_model_id=judge_model_id,
        judge_model_source=judge_model_source,
        judge_model_name=judge_model_name,
        name=name,
    )
    return execute_history_run_sync(hr.id)


def _stratified_cap_items(
    items: list[dict[str, Any]], max_batch: int
) -> list[dict[str, Any]]:
    if len(items) <= max_batch:
        return items
    bad = [x for x in items if x.get("hasError") or x.get("passed") is False]
    good = [x for x in items if x not in bad]
    bad_quota = int(round(max_batch * 0.6))
    chosen = bad[:bad_quota]
    rem = max_batch - len(chosen)
    chosen.extend(good[:rem])
    if len(chosen) < max_batch:
        leftover_bad = bad[bad_quota : bad_quota + (max_batch - len(chosen))]
        chosen.extend(leftover_bad)
    return chosen[:max_batch]


def _find_eviction_candidate(ds: EvalDataset) -> EvalDatasetItem | None:
    if ds.overflow_policy == "reject":
        return None
    base_qs = EvalDatasetItem.objects.filter(
        dataset=ds, is_deleted=False, pinned=False
    )
    if ds.overflow_policy == "fifo":
        return base_qs.order_by("create_time", "id").first()
    draft_qs = base_qs.filter(case_status="auto_draft")
    normal_draft = [
        item
        for item in draft_qs.order_by("create_time", "id")[:50]
        if "正常基线" in (item.tags or [])
    ]
    if normal_draft:
        return normal_draft[0]
    return draft_qs.order_by("create_time", "id").first()


@transaction.atomic
def sample_history_to_dataset(
    scope: ResourceScope,
    *,
    target_type: str,
    target_id: int,
    target_name: str,
    items: list[dict[str, Any]],
    dataset_id: str = "",
    dataset_name: str = "",
    apply_redact_pii: bool = True,
    skip_short_noise: bool = True,
    min_input_chars: int = 4,
    max_batch: int = 50,
    max_items: int = DEFAULT_DATASET_MAX_ITEMS,
    overflow_policy: str = "priority_evict",
) -> dict[str, Any]:
    """Tag historical runs as structured dataset cases, syncing to Langfuse Dataset with 4-tier caps."""
    skey = scope_key_for(scope)
    max_batch = max(1, min(MAX_BATCH_SAMPLE_SIZE, int(max_batch or 50)))
    max_items = max(
        MIN_DATASET_MAX_ITEMS,
        min(MAX_DATASET_MAX_ITEMS, int(max_items or DEFAULT_DATASET_MAX_ITEMS)),
    )
    if overflow_policy not in {"priority_evict", "fifo", "reject"}:
        overflow_policy = "priority_evict"

    if dataset_id:
        ds = EvalDataset.objects.filter(
            pk=dataset_id, scope_key=skey, source="custom", is_deleted=False
        ).first()
        if ds is None:
            raise ValidationError("目标数据集不存在、为系统基础测试集或不属于当前空间")
    else:
        ds = get_or_create_history_dataset(
            scope,
            target_type=target_type,
            target_id=target_id,
            target_name=target_name,
            dataset_name=dataset_name,
            max_items=max_items,
            overflow_policy=overflow_policy,
        )

    space_quota = TEAM_SPACE_ITEM_QUOTA if scope.space_id is not None else PERSONAL_SPACE_ITEM_QUOTA
    space_total = EvalDatasetItem.objects.filter(
        dataset__scope_key=skey,
        dataset__source="custom",
        dataset__is_deleted=False,
        is_deleted=False,
    ).count()

    existing_run_ids = set(
        EvalDatasetItem.objects.filter(dataset=ds, is_deleted=False)
        .exclude(source_run_id="")
        .values_list("source_run_id", flat=True)
    )
    existing_hashes = set(
        EvalDatasetItem.objects.filter(dataset=ds, is_deleted=False)
        .exclude(input_hash="")
        .values_list("input_hash", flat=True)
    )
    current_count = EvalDatasetItem.objects.filter(dataset=ds, is_deleted=False).count()

    lf = get_langfuse_client()
    batch = _stratified_cap_items(items, max_batch)
    created = 0
    evicted = 0
    skipped_dup = 0
    skipped_noise = 0
    blocked_by_cap = 0

    for rec in batch:
        raw_input = str(rec.get("input") or "").strip()
        raw_output = str(rec.get("output") or "").strip()
        tool_calls = rec.get("toolCalls") if isinstance(rec.get("toolCalls"), list) else []
        run_id = str(rec.get("runId") or "").strip()

        if not raw_input:
            skipped_noise += 1
            continue
        if skip_short_noise and len(raw_input) < min_input_chars and not tool_calls:
            skipped_noise += 1
            continue

        clean_in = redact_pii(raw_input) if apply_redact_pii else raw_input
        clean_out = redact_pii(raw_output) if apply_redact_pii else raw_output
        in_hash = normalize_input_hash(clean_in)

        if (run_id and run_id in existing_run_ids) or in_hash in existing_hashes:
            skipped_dup += 1
            continue

        if current_count >= ds.max_items:
            victim = _find_eviction_candidate(ds)
            if victim is None:
                blocked_by_cap += 1
                continue
            victim.is_deleted = True
            victim.update_time = timezone.now()
            victim.save(update_fields=["is_deleted", "update_time"])
            current_count -= 1
            space_total = max(0, space_total - 1)
            evicted += 1

        if space_total >= space_quota:
            blocked_by_cap += 1
            continue

        expected_tools: list[str] = []
        mock_responses: dict[str, Any] = {}
        for tc in tool_calls:
            if isinstance(tc, dict) and tc.get("name"):
                tname = str(tc["name"])
                if tname not in expected_tools:
                    expected_tools.append(tname)
                if tc.get("response") is not None:
                    mock_responses[tname] = tc["response"]

        tags = ["历史沉淀"]
        if rec.get("hasError"):
            tags.append("运行报错")
        elif rec.get("passed") is False:
            tags.append("历史低分")
        else:
            tags.append("正常基线")

        item_meta: dict[str, Any] = {
            "sampled_at": timezone.now().isoformat(),
            "error_code": str(rec.get("errorCode") or ""),
            "latency_ms": int(rec.get("latencyMs") or 0),
            "history_scores": rec.get("scores") or {},
            "data_source": str(rec.get("dataSource") or "console"),
        }
        if rec.get("contextText"):
            item_meta["context"] = str(rec["contextText"])[:8000]

        is_badcase = bool(rec.get("hasError")) or (rec.get("passed") is False)
        auto_expected = "" if is_badcase else clean_out

        item = EvalDatasetItem.objects.create(
            dataset=ds,
            input_text=clean_in,
            expected_output=auto_expected,
            baseline_output=clean_out,
            expected_tools=expected_tools,
            mock_tool_responses=mock_responses,
            origin_type="history_sampled",
            case_status="auto_draft",
            pinned=False,
            source_run_id=run_id,
            source_trace_id=str(rec.get("traceId") or ""),
            source_version_label=str(rec.get("versionLabel") or ""),
            input_hash=in_hash,
            tags=tags,
            metadata=item_meta,
        )
        if lf.configured:
            try:
                res = lf.upsert_dataset_item(
                    dataset_name=ds.langfuse_dataset_name,
                    input_value=item.input_text,
                    source_trace_id=item.source_trace_id or None,
                    metadata={
                        "astron_item_id": item.id,
                        "origin_type": "history_sampled",
                        "tags": tags,
                    },
                )
                if isinstance(res, dict) and res.get("id"):
                    item.langfuse_item_id = str(res["id"])
                    item.save(update_fields=["langfuse_item_id"])
            except Exception:
                pass

        if run_id:
            existing_run_ids.add(run_id)
        existing_hashes.add(in_hash)
        current_count += 1
        space_total += 1
        created += 1

    ds.item_count = EvalDatasetItem.objects.filter(dataset=ds, is_deleted=False).count()
    ds.update_time = timezone.now()
    ds.save(update_fields=["item_count", "update_time"])
    pinned_count = EvalDatasetItem.objects.filter(
        dataset=ds, is_deleted=False, pinned=True
    ).count()

    return {
        "datasetId": ds.id,
        "datasetName": ds.name,
        "created": created,
        "evicted": evicted,
        "skippedDuplicate": skipped_dup,
        "skippedNoise": skipped_noise,
        "blockedByCap": blocked_by_cap,
        "currentCount": ds.item_count,
        "maxItems": ds.max_items,
        "overflowPolicy": ds.overflow_policy,
        "pinnedCount": pinned_count,
        "spaceTotal": space_total,
        "spaceQuota": space_quota,
    }


@transaction.atomic
def remove_sampled_history_items(
    scope: ResourceScope,
    *,
    run_ids: list[str] | None = None,
    trace_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Soft-delete history-sampled dataset items matching runIds or traceIds in current scope."""
    skey = scope_key_for(scope)
    rids = [str(x).strip() for x in (run_ids or []) if str(x).strip()]
    tids = [str(x).strip() for x in (trace_ids or []) if str(x).strip()]
    if not rids and not tids:
        return {"removed": 0}

    from django.db.models import Q

    cond = Q()
    if rids:
        cond |= Q(source_run_id__in=rids)
    if tids:
        cond |= Q(source_trace_id__in=tids)

    qs = EvalDatasetItem.objects.filter(
        cond,
        dataset__scope_key=skey,
        dataset__source="custom",
        dataset__is_deleted=False,
        is_deleted=False,
    )
    affected_ds_ids = list(qs.values_list("dataset_id", flat=True).distinct())
    lf = get_langfuse_client()
    removed = 0
    now = timezone.now()
    for item in qs:
        item.is_deleted = True
        item.update_time = now
        item.save(update_fields=["is_deleted", "update_time"])
        if item.langfuse_item_id and lf.configured:
            try:
                lf.delete_dataset_item(item.langfuse_item_id)
            except Exception:
                pass
        removed += 1

    for ds_id in affected_ds_ids:
        cnt = EvalDatasetItem.objects.filter(dataset_id=ds_id, is_deleted=False).count()
        EvalDataset.objects.filter(pk=ds_id).update(item_count=cnt, update_time=now)

    return {"removed": removed, "affectedDatasets": affected_ds_ids}
