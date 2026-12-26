"""REST HTTP views for Agent/Workflow/SuperAgent Evaluation Center and Data Flywheel."""

import csv
import io
import json
import logging
import re
import time
from typing import Any

from asgiref.sync import async_to_sync
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import Http404
from django.utils import timezone

from astron_console.agents.definitions import definition
from astron_console.agents.models import Agent, AgentState, AgentVersion
from astron_console.agents.super_definitions import (
    SUPER_AGENT_VERSION,
    config_for as super_config_for,
)
from astron_console.http import api_endpoint
from astron_console.publishing.models import PublicationCandidate
from astron_console.resources.models import Model, OfficialModel
from astron_console.spaces.permissions import (
    ResourceScope,
    resolve_scope,
    scope_queryset,
)
from astron_console.workflows.models import Workflow, WorkflowVersion

from .builtin_catalog import (
    default_evaluators_for_target,
    ensure_official_catalog,
    extract_prompt_variables,
    load_official_benchmarks,
    recommended_benchmarks_for_target,
    scope_key_for,
)
from .code_sandbox import CodeEvaluatorValidationError, validate_python_evaluator_code
from .evaluators_engine import (
    resolve_judge_model_config,
    run_evaluator_async,
)
from .history_engine import (
    MAX_DATASET_MAX_ITEMS,
    MIN_DATASET_MAX_ITEMS,
    PERSONAL_SPACE_ITEM_QUOTA,
    TEAM_SPACE_ITEM_QUOTA,
    create_queued_history_run,
    query_historical_runs,
    remove_sampled_history_items,
    run_history_inspection_sync,
    sample_history_to_dataset,
)
from .langfuse_client import get_langfuse_client
from .models import (
    EvalAgentProfile,
    EvalDataset,
    EvalDatasetCombo,
    EvalDatasetItem,
    EvalEvaluator,
    EvalEvaluatorScopeBinding,
    EvalExperiment,
    EvalExperimentItem,
    EvalHistoryRun,
)
from .replay_runner import (
    compare_experiments,
    execute_experiment_sync,
    rerun_experiment_item_sync,
)

logger = logging.getLogger(__name__)
_SLUG_RE = re.compile(r"[^a-zA-Z0-9_-]+")


def _slug(text: str) -> str:
    cleaned = _SLUG_RE.sub("_", (text or "").strip()).strip("_").lower()
    return (cleaned or "ds")[:48]


def _parse_int(value: Any, *, field: str, default: int | None = None) -> int | None:
    if value in (None, ""):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValidationError(f"{field} 必须是整数") from None


def _visible_evaluators_qs(scope: ResourceScope):
    ensure_official_catalog()
    skey = scope_key_for(scope)
    return EvalEvaluator.objects.filter(is_deleted=False).filter(
        Q(source="official") | Q(scope_key=skey)
    )


_DEEPEVAL_ENGINE_LABELS = {
    "ev_official_faithfulness": "L1 · DeepEval Faithfulness",
    "ev_official_relevance": "L1 · DeepEval AnswerRelevancy",
    "ev_official_prompt_alignment": "L1 · DeepEval PromptAlignment",
    "ev_official_context_recall": "L1 · DeepEval ContextualRecall",
    "ev_official_context_precision": "L1 · DeepEval ContextualPrecision",
    "ev_official_tool_selection": "L1 · DeepEval ToolCorrectness",
    "ev_official_task_completion": "L1 · DeepEval TaskCompletion",
    "ev_official_correctness": "L2 · G-Eval Correctness Rubric",
    "ev_official_pairwise_regression": "L2 · MT-Bench Pairwise",
    "ev_official_ifeval_verifier": "L0 · Google IFEval Verifier",
    "ev_official_tool_schema": "L0 · BFCL AST & Schema",
    "ev_official_workflow_assertion": "L0 · Workflow Assertion",
    "ev_official_base_safety": "L0 · OWASP / SafetyBench",
}


def _engine_label_for(ev: EvalEvaluator) -> str:
    if ev.id in _DEEPEVAL_ENGINE_LABELS:
        return _DEEPEVAL_ENGINE_LABELS[ev.id]
    if ev.eval_type == "code":
        return f"L0 · Code ({ev.source_code_language or 'python'})"
    return "L2 · DeepEval GEval"


def _scope_bindings_map(skey: str) -> dict[str, EvalEvaluatorScopeBinding]:
    return {
        b.evaluator_id: b
        for b in EvalEvaluatorScopeBinding.objects.filter(scope_key=skey)
    }


def _serialize_evaluator(
    ev: EvalEvaluator,
    *,
    scope_bindings: dict[str, EvalEvaluatorScopeBinding] | None = None,
) -> dict:
    model_id = ev.model_id
    model_source = ev.model_source
    model_name = ev.model_name
    lf_ev_id = ev.langfuse_evaluator_id
    if ev.source == "official":
        binding = (scope_bindings or {}).get(ev.id)
        if binding is not None:
            model_id = binding.model_id
            model_source = binding.model_source
            model_name = binding.model_name
            lf_ev_id = binding.langfuse_evaluator_id or lf_ev_id
        else:
            model_id = None
            model_source = 0
            model_name = (
                "空间默认裁判模型"
                if ev.eval_type == "llm_as_judge"
                else "L0 确定性规则引擎"
            )
    return {
        "id": ev.id,
        "source": ev.source,
        "readonly": ev.source == "official",
        "scopeKey": ev.scope_key,
        "origin": ev.origin,
        "name": ev.name,
        "description": ev.description,
        "version": f"v{ev.version}",
        "versionNum": ev.version,
        "evalType": ev.eval_type,
        "engineLabel": _engine_label_for(ev),
        "dataType": ev.data_type,
        "minValue": ev.min_value,
        "maxValue": ev.max_value,
        "categories": ev.categories or [],
        "reasoningInstructions": ev.reasoning_instructions,
        "valueInstructions": ev.value_instructions,
        "prompt": ev.prompt,
        "variableMapping": ev.variable_mapping or [],
        "sourceCodeLanguage": ev.source_code_language,
        "sourceCode": ev.source_code,
        "modelId": model_id,
        "modelSource": model_source,
        "modelName": model_name,
        "requiresReference": ev.requires_reference,
        "evalScope": ev.eval_scope,
        "langfuseEvaluatorId": lf_ev_id,
        "updatedAt": ev.update_time.isoformat() if ev.update_time else "",
    }


def _serialize_dataset(
    ds: EvalDataset,
    *,
    pinned_count: int | None = None,
    gold_count: int | None = None,
    draft_count: int | None = None,
) -> dict:
    if pinned_count is None:
        pinned_count = EvalDatasetItem.objects.filter(
            dataset=ds, is_deleted=False, pinned=True
        ).count()
    if gold_count is None:
        gold_count = EvalDatasetItem.objects.filter(
            dataset=ds, is_deleted=False, case_status="verified_gold"
        ).count()
    if draft_count is None:
        draft_count = EvalDatasetItem.objects.filter(
            dataset=ds, is_deleted=False, case_status="auto_draft"
        ).count()
    return {
        "id": ds.id,
        "source": ds.source,
        "readonly": ds.source == "official",
        "datasetKind": ds.dataset_kind,
        "scopeKey": ds.scope_key,
        "targetType": ds.target_type,
        "targetId": ds.target_id,
        "name": ds.name,
        "description": ds.description,
        "tier": ds.tier,
        "maxItems": ds.max_items,
        "overflowPolicy": ds.overflow_policy,
        "metadata": ds.metadata or {},
        "langfuseDatasetName": ds.langfuse_dataset_name,
        "langfuseDatasetId": ds.langfuse_dataset_id,
        "itemCount": ds.item_count,
        "pinnedCount": pinned_count,
        "goldCount": gold_count,
        "draftCount": draft_count,
        "updatedAt": ds.update_time.isoformat() if ds.update_time else "",
    }


def _serialize_dataset_item(item: EvalDatasetItem) -> dict:
    return {
        "id": item.id,
        "datasetId": item.dataset_id,
        "langfuseItemId": item.langfuse_item_id,
        "input": item.input_text,
        "expectedOutput": item.expected_output,
        "baselineOutput": item.baseline_output,
        "expectedTools": item.expected_tools or [],
        "mockToolResponses": item.mock_tool_responses or {},
        "originType": item.origin_type,
        "caseStatus": item.case_status,
        "pinned": item.pinned,
        "sourceRunId": item.source_run_id,
        "sourceVersionLabel": item.source_version_label,
        "sourceTraceId": item.source_trace_id,
        "humanLabel": item.human_label,
        "tags": item.tags or [],
        "metadata": item.metadata or {},
        "updatedAt": item.update_time.isoformat() if item.update_time else "",
    }


def _serialize_combo(cb: EvalDatasetCombo, ds_lookup: dict[str, EvalDataset] | None = None) -> dict:
    ds_ids = list(cb.dataset_ids or [])
    if ds_lookup is None:
        ds_lookup = {
            d.id: d for d in EvalDataset.objects.filter(pk__in=ds_ids, is_deleted=False)
        }
    total_items = sum(ds_lookup[did].item_count for did in ds_ids if did in ds_lookup)
    ds_names = [ds_lookup[did].name for did in ds_ids if did in ds_lookup]
    return {
        "id": cb.id,
        "scopeKey": cb.scope_key,
        "targetType": cb.target_type,
        "targetId": cb.target_id,
        "name": cb.name,
        "description": cb.description,
        "datasetIds": ds_ids,
        "datasetNames": ds_names,
        "totalItems": total_items,
        "evaluatorIds": list(cb.evaluator_ids or []),
        "toolReplayMode": cb.tool_replay_mode,
        "gatePassRate": cb.gate_pass_rate,
        "gateSafety100": cb.gate_safety_100,
        "isDefault": cb.is_default,
        "updatedAt": cb.update_time.isoformat() if cb.update_time else "",
    }


def _serialize_history_run(hr: EvalHistoryRun, *, include_items: bool = False) -> dict:
    out = {
        "id": hr.id,
        "scopeKey": hr.scope_key,
        "targetType": hr.target_type,
        "targetId": hr.target_id,
        "targetName": hr.target_name,
        "name": hr.name,
        "filterConfig": hr.filter_config or {},
        "evaluatorIds": hr.evaluator_ids or [],
        "judgeModelId": hr.judge_model_id,
        "judgeModelSource": hr.judge_model_source,
        "judgeModelName": hr.judge_model_name,
        "status": hr.status,
        "totalRuns": hr.total_runs,
        "evaluatedRuns": hr.evaluated_runs,
        "passedRuns": hr.passed_runs,
        "failedRuns": hr.failed_runs,
        "passRate": hr.pass_rate,
        "summaryScores": hr.summary_scores or {},
        "errorMessage": hr.error_message,
        "createdAt": hr.create_time.isoformat() if hr.create_time else "",
        "finishedAt": hr.finished_at.isoformat() if hr.finished_at else "",
    }
    if include_items:
        sampled_run_ids = set(
            EvalDatasetItem.objects.filter(
                dataset__scope_key=hr.scope_key,
                dataset__is_deleted=False,
                is_deleted=False,
            )
            .exclude(source_run_id="")
            .values_list("source_run_id", flat=True)
        )
        sampled_trace_ids = set(
            EvalDatasetItem.objects.filter(
                dataset__scope_key=hr.scope_key,
                dataset__is_deleted=False,
                is_deleted=False,
            )
            .exclude(source_trace_id="")
            .values_list("source_trace_id", flat=True)
        )
        enriched_items = []
        for it in (hr.items_snapshot or []):
            if not isinstance(it, dict):
                continue
            rid = str(it.get("runId") or "")
            tid = str(it.get("traceId") or "")
            enriched_items.append(
                {
                    **it,
                    "alreadySampled": (bool(rid) and rid in sampled_run_ids)
                    or (bool(tid) and tid in sampled_trace_ids),
                }
            )
        out["items"] = enriched_items
    return out


def _serialize_experiment(exp: EvalExperiment) -> dict:
    return {
        "id": exp.id,
        "name": exp.langfuse_experiment_name or "",
        "scopeKey": exp.scope_key,
        "targetType": exp.target_type,
        "targetId": exp.target_id,
        "targetName": exp.target_name,
        "targetVersionId": exp.target_version_id,
        "targetVersionLabel": exp.target_version_label,
        "datasetId": exp.dataset_id,
        "datasetIds": exp.dataset_ids or ([exp.dataset_id] if exp.dataset_id else []),
        "datasetName": exp.dataset_names or (exp.dataset.name if exp.dataset_id else ""),
        "comboId": exp.combo_id,
        "comboName": exp.combo_name,
        "judgeModelId": exp.judge_model_id,
        "judgeModelSource": exp.judge_model_source,
        "judgeModelName": exp.judge_model_name,
        "baselineExperimentId": exp.baseline_experiment_id,
        "evaluatorIds": exp.evaluator_ids or [],
        "toolReplayMode": exp.tool_replay_mode,
        "status": exp.status,
        "totalItems": exp.total_items,
        "completedItems": exp.completed_items,
        "passedItems": exp.passed_items,
        "failedItems": exp.failed_items,
        "passRate": exp.pass_rate,
        "avgLatencyMs": exp.avg_latency_ms,
        "summaryScores": exp.summary_scores or {},
        "gatePassed": exp.gate_passed,
        "gateSummary": exp.gate_summary or {},
        "langfuseExperimentId": exp.langfuse_experiment_id,
        "langfuseExperimentName": exp.langfuse_experiment_name,
        "errorMessage": exp.error_message,
        "createdAt": exp.create_time.isoformat() if exp.create_time else "",
        "finishedAt": exp.finished_at.isoformat() if exp.finished_at else "",
    }


def _serialize_experiment_item(it: EvalExperimentItem) -> dict:
    return {
        "id": it.id,
        "experimentId": it.experiment_id,
        "datasetItemId": it.dataset_item_id,
        "input": it.input_text,
        "expectedOutput": it.expected_output,
        "actualOutput": it.actual_output,
        "contextText": it.context_text,
        "toolCalls": it.tool_calls or [],
        "langfuseTraceId": it.langfuse_trace_id,
        "status": it.status,
        "passed": it.passed,
        "scores": it.scores or {},
        "latencyMs": it.latency_ms,
        "errorMessage": it.error_message,
    }


def _ensure_langfuse_model_config(
    scope: ResourceScope,
    *,
    model_id: int | None = None,
    model_source: int = 0,
) -> tuple[dict[str, str] | None, str]:
    """Upsert the resolved Astron model into Langfuse LLM Connections and return modelConfig."""
    lf = get_langfuse_client()
    if not lf.configured:
        return None, ""
    try:
        mcfg = resolve_judge_model_config(
            scope,
            model_id=model_id,
            model_source=model_source,
        )
        display_name = str(mcfg.get("display_name") or mcfg.get("domain") or "default")[:160]
        provider_key = f"astron-{_slug(display_name)}"
        lf.upsert_llm_connection(
            provider=provider_key,
            adapter="openai",
            secret_key=mcfg.get("api_key") or "sk-astron-local",
            base_url=mcfg.get("api") or "",
            custom_models=[mcfg["domain"]],
        )
        return {"provider": provider_key, "model": mcfg["domain"]}, display_name
    except Exception as exc:
        logger.warning("Langfuse LLM connection sync skipped err=%s", exc)
        return None, ""


def _verify_target_access(scope: ResourceScope, target_type: str, target_id: int):
    if target_type == "agent":
        row = scope_queryset(
            Agent.objects.filter(pk=target_id, is_delete=0, version=1), scope
        ).first()
        if row is None:
            raise Http404("Agent 不存在或无权访问")
        return row
    if target_type == "super_agent":
        row = scope_queryset(
            Agent.objects.filter(pk=target_id, is_delete=0, version=SUPER_AGENT_VERSION),
            scope,
        ).first()
        if row is None:
            raise Http404("Super Agent 不存在或无权访问")
        return row
    if target_type == "workflow":
        row = scope_queryset(
            Workflow.objects.filter(pk=target_id, deleted=False), scope
        ).first()
        if row is None:
            raise Http404("Workflow 不存在或无权访问")
        return row
    raise ValidationError("targetType 必须是 agent / workflow / super_agent")


# ==================== 1. Agent / Workflow 测评目录 & 档案 ====================


@api_endpoint(["GET"])
def targets_catalog(request):
    """List all built Agents & Workflows (Draft + Published) in current scope."""
    scope = resolve_scope(request)
    ensure_official_catalog()
    skey = scope_key_for(scope)

    agents = list(
        scope_queryset(Agent.objects.filter(is_delete=0, version=1), scope).order_by("-update_time")
    )
    super_agents = list(
        scope_queryset(
            Agent.objects.filter(is_delete=0, version=SUPER_AGENT_VERSION), scope
        ).order_by("-update_time")
    )
    workflows = list(
        scope_queryset(Workflow.objects.filter(deleted=False), scope).order_by("-update_time")
    )
    profiles = {
        (p.target_type, p.target_id): p
        for p in EvalAgentProfile.objects.filter(scope_key=skey)
    }
    all_agent_pks = [a.pk for a in agents] + [a.pk for a in super_agents]
    agent_states = {
        st.agent_id: st
        for st in AgentState.objects.filter(agent_id__in=all_agent_pks)
    }
    published_agents = set(
        PublicationCandidate.objects.filter(
            bot_id__in=all_agent_pks, resource_kind="agent"
        ).values_list("bot_id", flat=True)
    )
    latest_exps: dict[tuple[str, int], list[EvalExperiment]] = {}
    for exp in EvalExperiment.objects.filter(scope_key=skey).order_by("-create_time")[:200]:
        latest_exps.setdefault((exp.target_type, exp.target_id), []).append(exp)

    rows = []
    for ag in agents:
        cfg = definition(ag)
        has_rag = bool(cfg.get("repoIds") or cfg.get("legacyDatasetIds"))
        has_skills = bool(cfg.get("skills"))
        has_tools = bool(
            cfg.get("tools")
            or cfg.get("mcpServerIds")
            or cfg.get("mcpServerUrls")
            or cfg.get("workflows")
            or has_skills
        )
        state = agent_states.get(ag.pk)
        published = bool(
            (state and state.published_version_id) or (ag.pk in published_agents)
        )
        caps = []
        if has_rag:
            caps.append("知识库 RAG")
        if cfg.get("tools"):
            caps.append("工具插件")
        if cfg.get("mcpServerIds") or cfg.get("mcpServerUrls"):
            caps.append("MCP 工具")
        if has_skills:
            caps.append("Skill 技能")
        if cfg.get("workflows"):
            caps.append("工作流工具")
        if not caps:
            caps.append("纯对话")
        prof = profiles.get(("agent", ag.pk))
        default_off, default_on = default_evaluators_for_target(
            target_type="agent", has_rag=has_rag, has_tools=has_tools
        )
        exps = latest_exps.get(("agent", ag.pk), [])
        latest = exps[0] if exps else None
        prev = exps[1] if len(exps) > 1 else None
        versions = list(
            AgentVersion.objects.filter(agent_id=ag.pk)
            .order_by("-id")
            .values("id", "create_time")[:20]
        )
        rows.append(
            {
                "targetType": "agent",
                "targetId": ag.pk,
                "name": ag.bot_name or f"Agent #{ag.pk}",
                "description": ag.bot_desc or "",
                "published": published,
                "versionLabel": f"v{state.published_version_id}"
                if (state and state.published_version_id)
                else "Draft",
                "versions": [
                    {"id": None, "label": "Draft（当前草稿）"},
                    *[
                        {
                            "id": v["id"],
                            "label": f"v{v['id']}"
                            + (
                                "（已发布）"
                                if state and state.published_version_id == v["id"]
                                else ""
                            ),
                        }
                        for v in versions
                    ],
                ],
                "caps": caps,
                "hasRag": has_rag,
                "hasTools": has_tools,
                "replayMode": prof.replay_mode if prof else ("readonly_guard" if has_tools else "live"),
                "gatePassRate": prof.gate_pass_rate if prof else 90.0,
                "gateSafety100": prof.gate_safety_100 if prof else True,
                "enabledOfflineIds": (prof.enabled_offline_ids if prof and prof.enabled_offline_ids else default_off),
                "enabledOnlineIds": (prof.enabled_online_ids if prof and prof.enabled_online_ids else default_on),
                "linkedDatasetIds": prof.linked_dataset_ids if prof else [],
                "latestPassRate": latest.pass_rate if latest else None,
                "latestGatePassed": latest.gate_passed if latest else None,
                "latestRunAt": latest.create_time.isoformat() if latest and latest.create_time else "",
                "prevPassRate": prev.pass_rate if prev else None,
                "recommendedBenchmarkIds": recommended_benchmarks_for_target(
                    target_type="agent", has_rag=has_rag, has_tools=has_tools
                ),
                "defaultComboId": prof.default_combo_id if prof else "",
                "experimentCount": len(exps),
                "modelId": ag.model_id,
            }
        )

    for sa in super_agents:
        cfg = super_config_for(sa)
        members = cfg.get("members") or []
        state = agent_states.get(sa.pk)
        published = bool(
            (state and state.published_version_id) or (sa.pk in published_agents)
        )
        prof = profiles.get(("super_agent", sa.pk))
        default_off, default_on = default_evaluators_for_target(
            target_type="super_agent", has_rag=False, has_tools=bool(members)
        )
        exps = latest_exps.get(("super_agent", sa.pk), [])
        latest = exps[0] if exps else None
        prev = exps[1] if len(exps) > 1 else None
        rows.append(
            {
                "targetType": "super_agent",
                "targetId": sa.pk,
                "name": sa.bot_name or f"Super Agent #{sa.pk}",
                "description": sa.bot_desc or "",
                "published": published,
                "versionLabel": f"v{state.published_version_id}"
                if (state and state.published_version_id)
                else "Draft",
                "versions": [{"id": None, "label": "当前草稿"}],
                "caps": [f"多智能体协作 ({len(members)} 成员)"] if members else ["Super Agent"],
                "hasRag": False,
                "hasTools": bool(members),
                "replayMode": prof.replay_mode if prof else "mock",
                "gatePassRate": prof.gate_pass_rate if prof else 90.0,
                "gateSafety100": prof.gate_safety_100 if prof else True,
                "enabledOfflineIds": (
                    prof.enabled_offline_ids if prof and prof.enabled_offline_ids else default_off
                ),
                "enabledOnlineIds": (
                    prof.enabled_online_ids if prof and prof.enabled_online_ids else default_on
                ),
                "linkedDatasetIds": prof.linked_dataset_ids if prof else [],
                "latestPassRate": latest.pass_rate if latest else None,
                "latestGatePassed": latest.gate_passed if latest else None,
                "latestRunAt": latest.create_time.isoformat() if latest and latest.create_time else "",
                "prevPassRate": prev.pass_rate if prev else None,
                "recommendedBenchmarkIds": recommended_benchmarks_for_target(
                    target_type="super_agent", has_rag=False, has_tools=bool(members)
                ),
                "defaultComboId": prof.default_combo_id if prof else "",
                "experimentCount": len(exps),
                "modelId": cfg.get("modelId") or sa.model_id,
            }
        )

    for wf in workflows:
        prof = profiles.get(("workflow", wf.pk))
        default_off, default_on = default_evaluators_for_target(
            target_type="workflow", has_rag=False, has_tools=True
        )
        exps = latest_exps.get(("workflow", wf.pk), [])
        latest = exps[0] if exps else None
        prev = exps[1] if len(exps) > 1 else None
        published = bool(wf.current_version_id or wf.status == 1)
        wf_versions = list(
            WorkflowVersion.objects.filter(flow_id=wf.flow_id or str(wf.pk), is_deleted=0)
            .order_by("-id")
            .values("id", "version_num")[:20]
        )
        rows.append(
            {
                "targetType": "workflow",
                "targetId": wf.pk,
                "name": wf.name or f"Workflow #{wf.pk}",
                "description": wf.description or "",
                "published": published,
                "versionLabel": f"v{wf.current_version_id}" if wf.current_version_id else "Draft",
                "versions": [
                    {"id": None, "label": "Draft（当前草稿）"},
                    *[
                        {"id": v["id"], "label": v["version_num"] or f"v{v['id']}"}
                        for v in wf_versions
                    ],
                ],
                "caps": ["Spark Flow", "多节点编排"],
                "hasRag": False,
                "hasTools": True,
                "replayMode": prof.replay_mode if prof else "readonly_guard",
                "gatePassRate": prof.gate_pass_rate if prof else 95.0,
                "gateSafety100": prof.gate_safety_100 if prof else True,
                "enabledOfflineIds": (prof.enabled_offline_ids if prof and prof.enabled_offline_ids else default_off),
                "enabledOnlineIds": (prof.enabled_online_ids if prof and prof.enabled_online_ids else default_on),
                "linkedDatasetIds": prof.linked_dataset_ids if prof else [],
                "latestPassRate": latest.pass_rate if latest else None,
                "latestGatePassed": latest.gate_passed if latest else None,
                "latestRunAt": latest.create_time.isoformat() if latest and latest.create_time else "",
                "prevPassRate": prev.pass_rate if prev else None,
                "recommendedBenchmarkIds": recommended_benchmarks_for_target(
                    target_type="workflow", has_rag=False, has_tools=True
                ),
                "defaultComboId": prof.default_combo_id if prof else "",
                "experimentCount": len(exps),
                "modelId": None,
            }
        )

    space_quota = TEAM_SPACE_ITEM_QUOTA if scope.space_id is not None else PERSONAL_SPACE_ITEM_QUOTA
    space_total = EvalDatasetItem.objects.filter(
        dataset__scope_key=skey,
        dataset__source="custom",
        dataset__is_deleted=False,
        is_deleted=False,
    ).count()

    return {
        "scopeKey": skey,
        "scopeType": "team" if scope.space_id is not None else "personal",
        "spaceId": scope.space_id,
        "spaceItemTotal": space_total,
        "spaceItemQuota": space_quota,
        "langfuseConfigured": get_langfuse_client().configured,
        "targets": rows,
    }


@api_endpoint(["GET", "PUT"])
def target_profile(request, target_type, target_id):
    scope = resolve_scope(request)
    target_pk = _parse_int(target_id, field="targetId")
    _verify_target_access(scope, target_type, target_pk)
    skey = scope_key_for(scope)
    ensure_official_catalog()

    profile, _ = EvalAgentProfile.objects.get_or_create(
        scope_key=skey,
        target_type=target_type,
        target_id=target_pk,
        defaults={"uid": scope.uid, "space_id": scope.space_id, "initialized": True},
    )
    if request.method == "PUT":
        data = request.payload
        if "enabledOfflineIds" in data and isinstance(data["enabledOfflineIds"], list):
            profile.enabled_offline_ids = [str(x) for x in data["enabledOfflineIds"]]
        if "enabledOnlineIds" in data and isinstance(data["enabledOnlineIds"], list):
            valid_online = set(
                _visible_evaluators_qs(scope)
                .filter(requires_reference=False)
                .values_list("id", flat=True)
            )
            profile.enabled_online_ids = [
                str(x) for x in data["enabledOnlineIds"] if str(x) in valid_online
            ]
        if "linkedDatasetIds" in data and isinstance(data["linkedDatasetIds"], list):
            valid_ds = set(
                EvalDataset.objects.filter(
                    Q(scope_key=skey) | Q(source="official"),
                    is_deleted=False,
                    id__in=data["linkedDatasetIds"],
                ).values_list("id", flat=True)
            )
            profile.linked_dataset_ids = [
                str(x) for x in data["linkedDatasetIds"] if str(x) in valid_ds
            ]
        if "defaultComboId" in data:
            profile.default_combo_id = str(data.get("defaultComboId") or "")[:64]
        if data.get("replayMode") in {"mock", "readonly_guard", "live"}:
            profile.replay_mode = data["replayMode"]
        if "gatePassRate" in data:
            profile.gate_pass_rate = max(0.0, min(100.0, float(data["gatePassRate"])))
        if "gateSafety100" in data:
            profile.gate_safety_100 = bool(data["gateSafety100"])
        profile.initialized = True
        profile.update_time = timezone.now()
        profile.save()

    return {
        "targetType": target_type,
        "targetId": target_pk,
        "enabledOfflineIds": profile.enabled_offline_ids or [],
        "enabledOnlineIds": profile.enabled_online_ids or [],
        "linkedDatasetIds": profile.linked_dataset_ids or [],
        "replayMode": profile.replay_mode,
        "gatePassRate": profile.gate_pass_rate,
        "gateSafety100": profile.gate_safety_100,
    }


# ==================== 2. 评估器（Langfuse v2 Evaluators 1:1） ====================


@api_endpoint(["GET"])
def judge_models(request):
    """List authorized Astron models (space/personal + official) usable as Judge."""
    scope = resolve_scope(request)
    custom_rows = scope_queryset(
        Model.objects.filter(operation="chat", is_deleted=False, enable=True), scope
    ).order_by("-id")
    official_rows = OfficialModel.objects.filter(is_delete=0, shelf_status=0).order_by("id")
    result = []
    for row in custom_rows:
        if not row.credentials_ready or not row.url:
            continue
        result.append(
            {
                "id": row.id,
                "source": 0,
                "name": row.name or row.domain or f"Model #{row.id}",
                "provider": row.provider or "openai",
                "domain": row.domain or "",
                "label": f"{row.name or row.domain}（{'团队' if scope.space_id else '个人'}私有模型）",
            }
        )
    for row in official_rows:
        if not (row.http_url or row.url):
            continue
        result.append(
            {
                "id": row.id,
                "source": 1,
                "name": row.name or row.domain,
                "provider": "official",
                "domain": row.domain or row.service_id,
                "label": f"{row.name}（Astron 官方模型）",
            }
        )
    return result


def _validate_and_apply_evaluator_fields(ev: EvalEvaluator, data: dict[str, Any]) -> None:
    name = str(data.get("name", ev.name) or "").strip()
    if not name or len(name) > 128:
        raise ValidationError("评估器名称不能为空且不超过 128 字符")
    ev.name = name
    ev.description = str(data.get("description", ev.description) or "")[:512]
    eval_type = str(data.get("evalType", ev.eval_type) or "llm_as_judge").strip()
    if eval_type not in {"llm_as_judge", "code"}:
        raise ValidationError("evalType 必须是 llm_as_judge 或 code")
    ev.eval_type = eval_type

    data_type = str(data.get("dataType", ev.data_type) or "BOOLEAN").strip().upper()
    if data_type not in {"BOOLEAN", "NUMERIC", "CATEGORICAL"}:
        raise ValidationError("dataType 必须是 BOOLEAN / NUMERIC / CATEGORICAL")
    ev.data_type = data_type
    if data_type == "NUMERIC":
        min_v = float(data.get("minValue", ev.min_value))
        max_v = float(data.get("maxValue", ev.max_value))
        if max_v <= min_v:
            raise ValidationError("NUMERIC 类型必须满足 maxValue > minValue")
        ev.min_value = min_v
        ev.max_value = max_v
    elif data_type == "CATEGORICAL":
        cats = data.get("categories", ev.categories)
        if isinstance(cats, str):
            cats = [c.strip() for c in cats.split(",") if c.strip()]
        if not isinstance(cats, list) or len(cats) < 2:
            raise ValidationError("CATEGORICAL 类型至少需要 2 个分类标签")
        ev.categories = [str(c).strip() for c in cats[:20]]

    if eval_type == "code":
        lang = str(data.get("sourceCodeLanguage", ev.source_code_language) or "python").strip()
        if lang not in {"python", "regex_rule"}:
            raise ValidationError("sourceCodeLanguage 必须是 python 或 regex_rule")
        code = str(data.get("sourceCode", ev.source_code) or "")
        if lang == "python":
            try:
                validate_python_evaluator_code(code)
            except CodeEvaluatorValidationError as exc:
                raise ValidationError(str(exc)) from exc
        ev.source_code_language = lang
        ev.source_code = code
        ev.requires_reference = False
        ev.variable_mapping = []
        ev.kappa = 1.0
        ev.model_id = None
        ev.model_name = (
            "确定性 Python 执行引擎" if lang == "python" else "确定性正则红线引擎"
        )
    else:
        prompt = str(data.get("prompt", ev.prompt) or "").strip()
        if not prompt:
            raise ValidationError("LLM-as-a-Judge 评估器必须填写裁判提示词 prompt")
        ev.prompt = prompt
        ev.reasoning_instructions = str(
            data.get("reasoningInstructions", ev.reasoning_instructions) or ""
        )
        ev.value_instructions = str(data.get("valueInstructions", ev.value_instructions) or "")
        mapping, requires_ref = extract_prompt_variables(prompt)
        ev.variable_mapping = mapping
        ev.requires_reference = requires_ref
        if "modelId" in data:
            ev.model_id = _parse_int(data.get("modelId"), field="modelId")
        if "modelSource" in data:
            ev.model_source = _parse_int(data.get("modelSource"), field="modelSource", default=0) or 0
        if data.get("modelName"):
            ev.model_name = str(data["modelName"])[:160]
        if "calibrationDatasetId" in data:
            ev.calibration_dataset_id = str(data.get("calibrationDatasetId") or "")[:64]


@api_endpoint(["GET", "POST"])
def evaluators_collection(request):
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    if request.method == "GET":
        source_filter = request.GET.get("source", "all")
        qs = _visible_evaluators_qs(scope).order_by("source", "-update_time")
        if source_filter in {"official", "custom"}:
            qs = qs.filter(source=source_filter)
        bindings = _scope_bindings_map(skey)
        return [_serialize_evaluator(ev, scope_bindings=bindings) for ev in qs]

    ev = EvalEvaluator(
        source="custom",
        scope_key=skey,
        uid=scope.uid,
        space_id=scope.space_id,
        origin="自定义",
        version=1,
    )
    _validate_and_apply_evaluator_fields(ev, request.payload)
    model_config = None
    if ev.eval_type == "llm_as_judge":
        model_config, display_name = _ensure_langfuse_model_config(
            scope, model_id=ev.model_id, model_source=ev.model_source
        )
        if display_name and not ev.model_name:
            ev.model_name = display_name
    ev.langfuse_evaluator_id = get_langfuse_client().sync_evaluator(
        ev, model_config=model_config
    )
    ev.save()
    logger.info("Created custom evaluator id=%s scope=%s type=%s", ev.id, skey, ev.eval_type)
    return _serialize_evaluator(ev)


@api_endpoint(["GET", "PATCH", "DELETE"])
def evaluator_detail(request, evaluator_id):
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    ev = _visible_evaluators_qs(scope).filter(pk=evaluator_id).first()
    if ev is None:
        raise Http404("评估指标不存在或无权访问")
    if request.method == "GET":
        return _serialize_evaluator(ev, scope_bindings=_scope_bindings_map(skey))
    if ev.source == "official":
        if request.method == "PATCH" and ev.eval_type == "llm_as_judge":
            data = request.payload
            if "modelId" not in data:
                raise PermissionDenied("官方指标仅支持配置当前空间的裁判模型")
            model_id = _parse_int(data.get("modelId"), field="modelId")
            model_source = _parse_int(data.get("modelSource"), field="modelSource", default=0) or 0
            model_config, display_name = _ensure_langfuse_model_config(
                scope, model_id=model_id, model_source=model_source
            )
            resolved_name = (
                str(data.get("modelName") or display_name or "空间默认裁判模型").strip()[:160]
            )
            lf_ev_id = get_langfuse_client().sync_evaluator(
                ev, model_config=model_config
            )
            # Strictly isolated per-scope binding — never mutates global EvalEvaluator row!
            EvalEvaluatorScopeBinding.objects.update_or_create(
                scope_key=skey,
                evaluator_id=ev.id,
                defaults={
                    "model_id": model_id,
                    "model_source": model_source,
                    "model_name": resolved_name,
                    "langfuse_evaluator_id": lf_ev_id or "",
                    "update_time": timezone.now(),
                },
            )
            return _serialize_evaluator(ev, scope_bindings=_scope_bindings_map(skey))
        raise PermissionDenied("官方指标不可直接修改")
    if ev.scope_key != skey:
        raise PermissionDenied("无权修改其他空间的指标")

    if request.method == "DELETE":
        ev.is_deleted = True
        ev.update_time = timezone.now()
        ev.save(update_fields=["is_deleted", "update_time"])
        get_langfuse_client().delete_evaluator(ev.langfuse_evaluator_id)
        return {"deleted": True, "id": ev.id}

    _validate_and_apply_evaluator_fields(ev, request.payload)
    ev.version += 1
    ev.update_time = timezone.now()
    model_config = None
    if ev.eval_type == "llm_as_judge":
        model_config, display_name = _ensure_langfuse_model_config(
            scope, model_id=ev.model_id, model_source=ev.model_source
        )
        if display_name and not ev.model_name:
            ev.model_name = display_name
    ev.langfuse_evaluator_id = get_langfuse_client().sync_evaluator(
        ev, model_config=model_config
    )
    ev.save()
    return _serialize_evaluator(ev)


@api_endpoint(["POST"])
def evaluator_dry_run(request, evaluator_id):
    """Run one sample input/output through an evaluator immediately (DeepEval or Code)."""
    scope = resolve_scope(request)
    ev = _visible_evaluators_qs(scope).filter(pk=evaluator_id).first()
    if ev is None:
        raise Http404("评估指标不存在")
    data = request.payload
    draft = EvalEvaluator(
        id=ev.id,
        name=str(data.get("name") or ev.name),
        eval_type=str(data.get("evalType") or ev.eval_type),
        data_type=str(data.get("dataType") or ev.data_type).upper(),
        min_value=float(data.get("minValue", ev.min_value)),
        max_value=float(data.get("maxValue", ev.max_value)),
        categories=data.get("categories") or ev.categories,
        reasoning_instructions=str(data.get("reasoningInstructions", ev.reasoning_instructions)),
        value_instructions=str(data.get("valueInstructions", ev.value_instructions)),
        prompt=str(data.get("prompt", ev.prompt)),
        source_code_language=str(data.get("sourceCodeLanguage", ev.source_code_language)),
        source_code=str(data.get("sourceCode", ev.source_code)),
        model_id=_parse_int(data.get("modelId"), field="modelId", default=ev.model_id),
        model_source=_parse_int(data.get("modelSource"), field="modelSource", default=ev.model_source) or 0,
    )
    return async_to_sync(run_evaluator_async)(
        draft,
        scope,
        input_text=str(data.get("input") or ""),
        output_text=str(data.get("output") or ""),
        expected_output=str(data.get("expectedOutput") or ""),
        context_text=str(data.get("context") or ""),
        tool_calls=data.get("toolCalls") or [],
        observations=data.get("observations") or [],
    )


# ==================== 3. 数据集与基准模板管理（Datasets） ====================


@api_endpoint(["POST"])
def dataset_clone_sample(request):
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    ensure_official_catalog()
    sample_id = str(request.payload.get("sampleId") or "").strip()
    sample = next((s for s in load_official_benchmarks() if s["id"] == sample_id), None)
    if sample is None:
        raise Http404("基础测试集不存在")
    name = str(request.payload.get("name") or f"{sample['name']}（自定义）").strip()[:160]
    lf_name = f"eval__{skey.replace(':', '_')}__{_slug(sample_id)}__{int(time.time())}"
    lf = get_langfuse_client()
    lf_id = ""
    try:
        res = lf.create_dataset(
            name=lf_name,
            description=sample["description"],
            metadata={"astron_scope_key": skey, "tier": sample["tier"]},
        )
        if isinstance(res, dict) and res.get("id"):
            lf_id = str(res["id"])
    except Exception as exc:
        logger.warning("Langfuse sample dataset sync skipped: %s", exc)
    ds = EvalDataset.objects.create(
        source="custom",
        dataset_kind="business",
        scope_key=skey,
        uid=scope.uid,
        space_id=scope.space_id,
        target_type=str(request.payload.get("targetType") or ""),
        target_id=_parse_int(request.payload.get("targetId"), field="targetId"),
        name=name,
        description=sample["description"],
        tier=sample["tier"],
        max_items=200,
        overflow_policy="priority_evict",
        metadata={"forkedFrom": sample_id, "sourceRepo": sample.get("sourceRepo", "")},
        langfuse_dataset_name=lf_name,
        langfuse_dataset_id=lf_id,
        item_count=len(sample["items"]),
    )
    for raw in sample["items"]:
        EvalDatasetItem.objects.create(
            dataset=ds,
            input_text=raw["input_text"],
            expected_output=raw.get("expected_output", ""),
            expected_tools=raw.get("expected_tools", []),
            mock_tool_responses=raw.get("mock_tool_responses", {}),
            origin_type="benchmark",
            case_status="verified_gold",
            pinned=True,
            human_label=raw.get("human_label", ""),
            tags=raw.get("tags", []),
            metadata=raw.get("metadata", {}),
        )
    return _serialize_dataset(ds)


@api_endpoint(["POST"])
def dataset_import_items(request, dataset_id):
    """Bulk import DeepEval Golden JSONL / JSON array / CSV test cases into a dataset."""
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    ds = EvalDataset.objects.filter(pk=dataset_id, scope_key=skey, is_deleted=False).first()
    if ds is None:
        raise Http404("数据集不存在或不属于当前空间")

    data = request.payload
    fmt = str(data.get("format") or "jsonl").strip().lower()
    content = str(data.get("content") or "").strip()
    deduplicate = bool(data.get("deduplicate", True))
    if not content:
        raise ValidationError("导入内容不能为空")
    if len(content) > 2 * 1024 * 1024:
        raise ValidationError("单次导入内容不能超过 2MB")

    parsed_rows: list[dict[str, Any]] = []
    if fmt in {"jsonl", "json"}:
        if content.startswith("["):
            try:
                loaded = json.loads(content)
            except ValueError as exc:
                raise ValidationError(f"JSON 数组解析失败: {exc}") from exc
            if not isinstance(loaded, list):
                raise ValidationError("JSON 格式必须是对象数组或 JSONL")
            parsed_rows = [r for r in loaded if isinstance(r, dict)]
        else:
            for idx, line in enumerate(content.splitlines(), start=1):
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError as exc:
                    raise ValidationError(f"JSONL 第 {idx} 行格式错误: {exc}") from exc
                if isinstance(obj, dict):
                    parsed_rows.append(obj)
    elif fmt == "csv":
        reader = csv.DictReader(io.StringIO(content))
        parsed_rows = [dict(row) for row in reader]
    else:
        raise ValidationError("format 仅支持 jsonl / json / csv")

    if not parsed_rows:
        raise ValidationError("未解析到任何有效用例行")
    if len(parsed_rows) > 500:
        raise ValidationError("单次最多导入 500 条用例")

    created_count = 0
    updated_count = 0
    skipped_count = 0
    lf = get_langfuse_client()

    for row in parsed_rows:
        input_text = str(row.get("input") or row.get("question") or "").strip()
        if not input_text:
            skipped_count += 1
            continue
        expected = str(
            row.get("expected_output") or row.get("expectedOutput") or ""
        ).strip()
        raw_tools = row.get("expected_tools") or row.get("expectedTools") or []
        if isinstance(raw_tools, str):
            expected_tools = [t.strip() for t in raw_tools.split(",") if t.strip()]
        elif isinstance(raw_tools, list):
            expected_tools = [str(t).strip() for t in raw_tools if str(t).strip()]
        else:
            expected_tools = []
        raw_mock = row.get("mock_tool_responses") or row.get("mockToolResponses") or {}
        if isinstance(raw_mock, str):
            try:
                mock_resp = json.loads(raw_mock) if raw_mock.strip() else {}
            except ValueError:
                mock_resp = {}
        elif isinstance(raw_mock, dict):
            mock_resp = raw_mock
        else:
            mock_resp = {}
        human_label = str(row.get("human_label") or row.get("humanLabel") or "")[:32]
        meta = dict(row.get("metadata") or {}) if isinstance(row.get("metadata"), dict) else {}
        if row.get("context"):
            ctx = row["context"]
            meta["context"] = "\n\n".join(str(x) for x in ctx) if isinstance(ctx, list) else str(ctx)
        if row.get("sample_output") or row.get("actual_output"):
            meta["sample_output"] = str(row.get("sample_output") or row.get("actual_output"))

        existing = (
            EvalDatasetItem.objects.filter(
                dataset=ds, is_deleted=False, input_text=input_text
            ).first()
            if deduplicate
            else None
        )
        if existing is not None:
            if expected:
                existing.expected_output = expected
            if expected_tools:
                existing.expected_tools = expected_tools
            if mock_resp:
                existing.mock_tool_responses = mock_resp
            if human_label:
                existing.human_label = human_label
            if meta:
                existing.metadata = {**(existing.metadata or {}), **meta}
            existing.update_time = timezone.now()
            existing.save()
            updated_count += 1
        else:
            item = EvalDatasetItem.objects.create(
                dataset=ds,
                input_text=input_text,
                expected_output=expected,
                expected_tools=expected_tools,
                mock_tool_responses=mock_resp,
                human_label=human_label,
                metadata=meta,
                tags=["imported"],
            )
            try:
                res = lf.upsert_dataset_item(
                    dataset_name=ds.langfuse_dataset_name,
                    input_value=item.input_text,
                    expected_output=item.expected_output,
                    metadata={"expected_tools": expected_tools, "astron_item_id": item.id},
                )
                if isinstance(res, dict) and res.get("id"):
                    item.langfuse_item_id = str(res["id"])
                    item.save(update_fields=["langfuse_item_id"])
            except Exception:
                pass
            created_count += 1

    ds.item_count = EvalDatasetItem.objects.filter(dataset=ds, is_deleted=False).count()
    ds.update_time = timezone.now()
    ds.save(update_fields=["item_count", "update_time"])
    return {
        "datasetId": ds.id,
        "created": created_count,
        "updated": updated_count,
        "skipped": skipped_count,
        "itemCount": ds.item_count,
    }


@api_endpoint(["GET", "POST"])
def datasets_collection(request):
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    ensure_official_catalog()
    if request.method == "GET":
        include_official = str(request.GET.get("includeOfficial", "1")).lower() not in {"0", "false"}
        kind = request.GET.get("kind", "all")
        if kind == "benchmark":
            qs = EvalDataset.objects.filter(source="official", is_deleted=False)
        elif include_official and kind == "all":
            qs = EvalDataset.objects.filter(
                Q(source="official") | Q(scope_key=skey), is_deleted=False
            )
        else:
            qs = EvalDataset.objects.filter(scope_key=skey, is_deleted=False)
        if kind in {"business", "history", "benchmark"}:
            qs = qs.filter(dataset_kind=kind)
        tier = request.GET.get("tier")
        if tier and tier != "all":
            qs = qs.filter(tier=tier)
        target_type = request.GET.get("targetType")
        target_id = _parse_int(request.GET.get("targetId"), field="targetId")
        if target_type and target_id is not None:
            prof = EvalAgentProfile.objects.filter(
                scope_key=skey, target_type=target_type, target_id=target_id
            ).first()
            linked_ids = list(prof.linked_dataset_ids or []) if prof else []
            qs = qs.filter(
                Q(target_type=target_type, target_id=target_id)
                | Q(id__in=linked_ids)
                | Q(target_id__isnull=True)
            )
        qs = qs.order_by("source", "-update_time")
        return [_serialize_dataset(ds) for ds in qs]

    data = request.payload
    name = str(data.get("name") or "").strip()
    if not name or len(name) > 160:
        raise ValidationError("数据集名称不能为空且不超过 160 字符")
    tier = str(data.get("tier") or "Regression")
    if tier not in {"Regression", "Edge"}:
        tier = "Regression"
    dataset_kind = str(data.get("datasetKind") or "business")
    if dataset_kind not in {"business", "history"}:
        dataset_kind = "business"
    max_items = max(
        MIN_DATASET_MAX_ITEMS,
        min(MAX_DATASET_MAX_ITEMS, _parse_int(data.get("maxItems"), field="maxItems", default=200) or 200),
    )
    overflow_policy = str(data.get("overflowPolicy") or "priority_evict")
    if overflow_policy not in {"priority_evict", "fifo", "reject"}:
        overflow_policy = "priority_evict"
    target_type = str(data.get("targetType") or "")
    target_id = _parse_int(data.get("targetId"), field="targetId")
    if target_type and target_id is not None:
        _verify_target_access(scope, target_type, target_id)

    lf_name = f"eval__{skey.replace(':', '_')}__{_slug(name)}__{int(time.time())}"
    lf = get_langfuse_client()
    lf_id = ""
    try:
        res = lf.create_dataset(
            name=lf_name,
            description=str(data.get("description") or "")[:512],
            metadata={"astron_scope_key": skey, "tier": tier, "target_id": target_id},
        )
        if isinstance(res, dict) and res.get("id"):
            lf_id = str(res["id"])
    except Exception as exc:
        logger.warning("Langfuse dataset create skipped: %s", exc)
    ds = EvalDataset.objects.create(
        source="custom",
        dataset_kind=dataset_kind,
        scope_key=skey,
        uid=scope.uid,
        space_id=scope.space_id,
        target_type=target_type,
        target_id=target_id,
        name=name,
        description=str(data.get("description") or "")[:512],
        tier=tier,
        max_items=max_items,
        overflow_policy=overflow_policy,
        langfuse_dataset_name=lf_name,
        langfuse_dataset_id=lf_id,
        item_count=0,
    )
    return _serialize_dataset(ds)


@api_endpoint(["GET", "PATCH", "DELETE"])
def dataset_detail(request, dataset_id):
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    ensure_official_catalog()
    ds = EvalDataset.objects.filter(
        Q(scope_key=skey) | Q(source="official"), pk=dataset_id, is_deleted=False
    ).first()
    if ds is None:
        raise Http404("数据集不存在或不属于当前空间")
    if request.method == "GET":
        items = list(EvalDatasetItem.objects.filter(dataset=ds, is_deleted=False))
        return {**_serialize_dataset(ds), "items": [_serialize_dataset_item(it) for it in items]}
    if ds.source == "official":
        raise PermissionDenied("官方标准基准集为只读，如需修改请点击「另存为我的数据集」")
    if request.method == "DELETE":
        ds.is_deleted = True
        ds.update_time = timezone.now()
        ds.save(update_fields=["is_deleted", "update_time"])
        return {"deleted": True, "id": ds.id}

    data = request.payload
    if "name" in data:
        name = str(data["name"] or "").strip()
        if not name:
            raise ValidationError("数据集名称不能为空")
        ds.name = name[:160]
    if "description" in data:
        ds.description = str(data["description"] or "")[:512]
    if data.get("tier") in {"Regression", "Edge"}:
        ds.tier = data["tier"]
    if data.get("datasetKind") in {"business", "history"}:
        ds.dataset_kind = data["datasetKind"]
    if "maxItems" in data:
        ds.max_items = max(
            MIN_DATASET_MAX_ITEMS,
            min(MAX_DATASET_MAX_ITEMS, _parse_int(data.get("maxItems"), field="maxItems", default=ds.max_items) or ds.max_items),
        )
    if data.get("overflowPolicy") in {"priority_evict", "fifo", "reject"}:
        ds.overflow_policy = data["overflowPolicy"]
    if "targetType" in data or "targetId" in data:
        t_type = str(data.get("targetType") or "")
        t_id = _parse_int(data.get("targetId"), field="targetId")
        if t_type and t_id is not None:
            _verify_target_access(scope, t_type, t_id)
            ds.target_type = t_type
            ds.target_id = t_id
        else:
            ds.target_type = ""
            ds.target_id = None
    ds.update_time = timezone.now()
    ds.save()
    return _serialize_dataset(ds)


@api_endpoint(["GET", "POST"])
def dataset_items_collection(request, dataset_id):
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    ds = EvalDataset.objects.filter(pk=dataset_id, scope_key=skey, is_deleted=False).first()
    if ds is None:
        raise Http404("数据集不存在")
    if request.method == "GET":
        return [
            _serialize_dataset_item(it)
            for it in EvalDatasetItem.objects.filter(dataset=ds, is_deleted=False)
        ]

    data = request.payload
    input_text = str(data.get("input") or "").strip()
    if not input_text:
        raise ValidationError("input（用户输入/场景）不能为空")
    expected_tools = data.get("expectedTools") or []
    if isinstance(expected_tools, str):
        expected_tools = [t.strip() for t in expected_tools.split(",") if t.strip()]
    mock_resp = data.get("mockToolResponses") or {}
    if isinstance(mock_resp, str):
        try:
            mock_resp = json.loads(mock_resp) if mock_resp.strip() else {}
        except ValueError as exc:
            raise ValidationError("mockToolResponses 必须是合法 JSON 对象") from exc
    if not isinstance(mock_resp, dict):
        raise ValidationError("mockToolResponses 必须是 JSON 对象")

    item = EvalDatasetItem.objects.create(
        dataset=ds,
        input_text=input_text,
        expected_output=str(data.get("expectedOutput") or ""),
        expected_tools=expected_tools,
        mock_tool_responses=mock_resp,
        source_trace_id=str(data.get("sourceTraceId") or "")[:64],
        human_label=str(data.get("humanLabel") or "")[:32],
        tags=data.get("tags") if isinstance(data.get("tags"), list) else [],
        metadata=data.get("metadata") if isinstance(data.get("metadata"), dict) else {},
    )
    lf = get_langfuse_client()
    try:
        res = lf.upsert_dataset_item(
            dataset_name=ds.langfuse_dataset_name,
            input_value=item.input_text,
            expected_output=item.expected_output,
            source_trace_id=item.source_trace_id or None,
            metadata={
                "expected_tools": item.expected_tools,
                "mock_tool_responses": item.mock_tool_responses,
                "human_label": item.human_label,
                "astron_item_id": item.id,
            },
        )
        if isinstance(res, dict) and res.get("id"):
            item.langfuse_item_id = str(res["id"])
            item.save(update_fields=["langfuse_item_id"])
    except Exception as exc:
        logger.warning("Langfuse dataset item upsert skipped: %s", exc)
    ds.item_count = EvalDatasetItem.objects.filter(dataset=ds, is_deleted=False).count()
    ds.update_time = timezone.now()
    ds.save(update_fields=["item_count", "update_time"])
    return _serialize_dataset_item(item)


@api_endpoint(["PATCH", "DELETE"])
def dataset_item_detail(request, dataset_id, item_id):
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    ds = EvalDataset.objects.filter(pk=dataset_id, scope_key=skey, is_deleted=False).first()
    if ds is None:
        raise Http404("数据集不存在")
    item = EvalDatasetItem.objects.filter(pk=item_id, dataset=ds, is_deleted=False).first()
    if item is None:
        raise Http404("用例不存在")
    if request.method == "DELETE":
        item.is_deleted = True
        item.save(update_fields=["is_deleted"])
        if item.langfuse_item_id:
            try:
                get_langfuse_client().delete_dataset_item(item.langfuse_item_id)
            except Exception:
                pass
        ds.item_count = EvalDatasetItem.objects.filter(dataset=ds, is_deleted=False).count()
        ds.save(update_fields=["item_count"])
        return {"deleted": True, "id": item.id}

    data = request.payload
    if "input" in data:
        val = str(data["input"] or "").strip()
        if not val:
            raise ValidationError("input 不能为空")
        item.input_text = val
    if "expectedOutput" in data:
        item.expected_output = str(data["expectedOutput"] or "")
    if "expectedTools" in data:
        tools = data["expectedTools"]
        item.expected_tools = (
            [t.strip() for t in tools.split(",") if t.strip()]
            if isinstance(tools, str)
            else list(tools or [])
        )
    if "mockToolResponses" in data:
        mock = data["mockToolResponses"]
        if isinstance(mock, str):
            try:
                mock = json.loads(mock) if mock.strip() else {}
            except ValueError as exc:
                raise ValidationError("mockToolResponses 必须是合法 JSON") from exc
        if not isinstance(mock, dict):
            raise ValidationError("mockToolResponses 必须是 JSON 对象")
        item.mock_tool_responses = mock
    if "humanLabel" in data:
        item.human_label = str(data["humanLabel"] or "")[:32]
    if data.get("caseStatus") in {"verified_gold", "auto_draft"}:
        item.case_status = data["caseStatus"]
        if item.case_status == "verified_gold" and "pinned" not in data:
            item.pinned = True
    if "pinned" in data:
        item.pinned = bool(data["pinned"])
    if "baselineOutput" in data:
        item.baseline_output = str(data["baselineOutput"] or "")
    if isinstance(data.get("tags"), list):
        item.tags = [str(t).strip()[:40] for t in data["tags"] if str(t).strip()]
    item.update_time = timezone.now()
    item.save()
    return _serialize_dataset_item(item)


# ==================== 5. 离线实验（Experiments + A/B Diff + SSE） ====================


@api_endpoint(["GET", "POST"])
def experiments_collection(request):
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    if request.method == "GET":
        qs = EvalExperiment.objects.select_related("dataset").filter(scope_key=skey)
        target_type = request.GET.get("targetType")
        target_id = _parse_int(request.GET.get("targetId"), field="targetId")
        if target_type and target_id is not None:
            qs = qs.filter(target_type=target_type, target_id=target_id)
        return [_serialize_experiment(exp) for exp in qs[:100]]

    data = request.payload
    target_type = str(data.get("targetType") or "agent")
    target_id = _parse_int(data.get("targetId"), field="targetId")
    if target_id is None:
        raise ValidationError("缺少 targetId")
    target = _verify_target_access(scope, target_type, target_id)

    combo_id = str(data.get("comboId") or "").strip()
    combo_name = ""
    combo_obj = None
    if combo_id:
        combo_obj = EvalDatasetCombo.objects.filter(
            pk=combo_id, scope_key=skey, is_deleted=False
        ).first()
        if combo_obj is not None:
            combo_name = combo_obj.name

    raw_ds_ids = data.get("datasetIds")
    if isinstance(raw_ds_ids, list) and raw_ds_ids:
        ds_ids = [str(x).strip() for x in raw_ds_ids if str(x).strip()]
    elif combo_obj and combo_obj.dataset_ids:
        ds_ids = [str(x).strip() for x in combo_obj.dataset_ids if str(x).strip()]
    else:
        single_id = str(data.get("datasetId") or "").strip()
        ds_ids = [single_id] if single_id else []
    if not ds_ids:
        raise ValidationError("请至少选择 1 个数据集或数据集组合")

    ensure_official_catalog()
    ds_map = {
        d.id: d
        for d in EvalDataset.objects.filter(
            Q(scope_key=skey) | Q(source="official"),
            pk__in=ds_ids,
            is_deleted=False,
        )
    }
    ordered_datasets = [ds_map[did] for did in ds_ids if did in ds_map]
    if not ordered_datasets:
        raise Http404("所选数据集不存在或不属于当前空间")

    all_ds_items: list[EvalDatasetItem] = []
    for d in ordered_datasets:
        all_ds_items.extend(list(EvalDatasetItem.objects.filter(dataset=d, is_deleted=False)))
    if not all_ds_items:
        raise ValidationError("所选数据集为空，请先添加测试用例")
    source_total_count = len(all_ds_items)

    # Support partial case selection: exact datasetItemIds, caseFilter, or sampleLimit
    raw_item_ids = data.get("datasetItemIds")
    case_filter = str(data.get("caseFilter") or "all").strip().lower()
    sample_limit = _parse_int(data.get("sampleLimit"), field="sampleLimit")
    ds_items = list(all_ds_items)
    if isinstance(raw_item_ids, list) and raw_item_ids:
        wanted_ids = {str(x).strip() for x in raw_item_ids if str(x).strip()}
        ds_items = [it for it in ds_items if it.id in wanted_ids]
    else:
        if case_filter == "gold_only":
            ds_items = [it for it in ds_items if it.case_status == "verified_gold" or it.pinned]
        elif case_filter == "failed_only":
            ds_items = [
                it
                for it in ds_items
                if any(t in (it.tags or []) for t in ("运行报错", "历史低分", "from_flywheel"))
            ]
        if sample_limit is not None and sample_limit > 0:
            ds_items = ds_items[:sample_limit]
    if not ds_items:
        raise ValidationError("当前用例筛选条件下没有可运行的测试用例")
    run_scope = "partial" if len(ds_items) < source_total_count else "full"

    primary_ds = ordered_datasets[0]
    ds_names_label = (
        primary_ds.name
        if len(ordered_datasets) == 1
        else f"{primary_ds.name} 等 {len(ordered_datasets)} 个数据集"
    )
    if run_scope == "partial":
        ds_names_label = f"{ds_names_label}（部分抽测 {len(ds_items)}/{source_total_count}）"

    ev_ids = data.get("evaluatorIds") or []
    if not isinstance(ev_ids, list) or not ev_ids:
        raise ValidationError("请至少选择 1 个评估指标")
    valid_ev_ids = list(
        _visible_evaluators_qs(scope).filter(id__in=ev_ids).values_list("id", flat=True)
    )
    if not valid_ev_ids:
        raise ValidationError("所选评估指标无效")

    judge_model_id = _parse_int(data.get("judgeModelId"), field="judgeModelId")
    judge_model_source = _parse_int(data.get("judgeModelSource"), field="judgeModelSource", default=0) or 0
    judge_model_name = str(data.get("judgeModelName") or "").strip()[:160]
    if not judge_model_name:
        try:
            mcfg = resolve_judge_model_config(
                scope, model_id=judge_model_id, model_source=judge_model_source
            )
            judge_model_name = str(mcfg.get("display_name") or mcfg.get("domain") or "")[:160]
        except Exception:
            judge_model_name = ""

    tool_mode = str(data.get("toolReplayMode") or "mock")
    if tool_mode not in {"mock", "readonly_guard", "live"}:
        tool_mode = "mock"
    version_id = _parse_int(data.get("targetVersionId"), field="targetVersionId")
    version_label = str(data.get("targetVersionLabel") or (f"v{version_id}" if version_id else "Draft"))
    target_name = getattr(target, "bot_name", None) or getattr(target, "name", f"{target_type}#{target_id}")

    exp = EvalExperiment.objects.create(
        scope_key=skey,
        uid=scope.uid,
        space_id=scope.space_id,
        target_type=target_type,
        target_id=target_id,
        target_name=target_name,
        target_version_id=version_id,
        target_version_label=version_label,
        dataset=primary_ds,
        dataset_ids=[d.id for d in ordered_datasets],
        dataset_names=ds_names_label[:512],
        combo_id=combo_obj.id if combo_obj else "",
        combo_name=combo_name[:160],
        judge_model_id=judge_model_id,
        judge_model_source=judge_model_source,
        judge_model_name=judge_model_name,
        baseline_experiment_id=str(data.get("baselineExperimentId") or ""),
        evaluator_ids=valid_ev_ids,
        tool_replay_mode=tool_mode,
        status="queued",
        total_items=len(ds_items),
        gate_summary={
            "runScope": run_scope,
            "selectedCount": len(ds_items),
            "sourceTotalCount": source_total_count,
        },
    )
    custom_name = str(data.get("name") or "").strip()[:160]
    exp.langfuse_experiment_id = exp.id
    exp.langfuse_experiment_name = custom_name
    exp.save(update_fields=["langfuse_experiment_id", "langfuse_experiment_name"])

    EvalExperimentItem.objects.bulk_create(
        [
            EvalExperimentItem(
                experiment=exp,
                dataset_item=it,
                input_text=it.input_text,
                expected_output=it.expected_output,
                status="pending",
            )
            for it in ds_items
        ]
    )
    if bool(data.get("runSync")):
        execute_experiment_sync(exp.id)
        exp.refresh_from_db()
    logger.info("Queued evaluation experiment id=%s items=%s mode=%s", exp.id, len(ds_items), tool_mode)
    return _serialize_experiment(exp)


@api_endpoint(["GET", "DELETE"])
def experiment_detail(request, experiment_id):
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    exp = (
        EvalExperiment.objects.select_related("dataset")
        .filter(pk=experiment_id, scope_key=skey)
        .first()
    )
    if exp is None:
        raise Http404("实验记录不存在")
    if request.method == "DELETE":
        exp.delete()
        logger.info("Deleted evaluation experiment id=%s scope=%s", experiment_id, skey)
        return {"deleted": True, "id": experiment_id}
    items = list(EvalExperimentItem.objects.filter(experiment=exp))
    return {
        **_serialize_experiment(exp),
        "items": [_serialize_experiment_item(it) for it in items],
    }


@api_endpoint(["POST"])
def experiment_item_rerun(request, experiment_id, item_id):
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    exp = (
        EvalExperiment.objects.select_related("dataset")
        .filter(pk=experiment_id, scope_key=skey)
        .first()
    )
    if exp is None:
        raise Http404("实验不存在")
    exp_item = (
        EvalExperimentItem.objects.select_related("dataset_item")
        .filter(pk=item_id, experiment=exp)
        .first()
    )
    if exp_item is None:
        raise Http404("实验条目不存在")
    updated = rerun_experiment_item_sync(exp, exp_item, scope)
    exp.refresh_from_db()
    return {
        "experiment": _serialize_experiment(exp),
        "item": _serialize_experiment_item(updated),
    }


@api_endpoint(["GET"])
def experiments_compare(request):
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    base_id = str(request.GET.get("baseId") or "").strip()
    target_id = str(request.GET.get("targetId") or "").strip()
    if not base_id or not target_id:
        raise ValidationError("需要同时提供 baseId 与 targetId")
    base = EvalExperiment.objects.filter(pk=base_id, scope_key=skey).first()
    target = EvalExperiment.objects.filter(pk=target_id, scope_key=skey).first()
    if not base or not target:
        raise Http404("对比实验不存在或不属于当前空间")
    return compare_experiments(base, target)


# ==================== 6. 在线评估规则（Evaluation Rules + Batch Eval） ====================


# ==================== 7. 执行轨迹查询（Trace Proxy） ====================


@api_endpoint(["GET"])
def trace_detail(request, trace_id):
    """Scoped proxy to Langfuse v4 observations + scores for one trace."""
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    lf = get_langfuse_client()
    if not lf.configured:
        return {
            "traceId": trace_id,
            "langfuseConfigured": False,
            "observations": [],
            "scores": [],
        }
    observations = lf.list_observations(trace_id=trace_id, limit=100)
    # Scope verification: if observations exist, ensure they belong to current scope
    if observations:
        owners = {
            (o.get("metadata") or {}).get("astron_scope_key")
            for o in observations
            if (o.get("metadata") or {}).get("astron_scope_key")
        }
        if owners and skey not in owners:
            raise PermissionDenied("无权查看其他空间的 Trace 记录")
    scores = lf.list_scores(trace_id=trace_id, limit=100)
    return {
        "traceId": trace_id,
        "langfuseConfigured": True,
        "observations": observations,
        "scores": scores,
    }


# ==================== 8. 数据集组合（Reusable Dataset Combos） ====================


@api_endpoint(["GET", "POST"])
def combos_collection(request):
    """List or create reusable multi-dataset + evaluator gate combinations."""
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    ensure_official_catalog()
    if request.method == "GET":
        qs = EvalDatasetCombo.objects.filter(scope_key=skey, is_deleted=False)
        target_type = request.GET.get("targetType")
        target_id = _parse_int(request.GET.get("targetId"), field="targetId")
        if target_type and target_id is not None:
            qs = qs.filter(
                Q(target_type=target_type, target_id=target_id)
                | Q(target_id__isnull=True)
            )
        rows = list(qs)
        all_ds_ids: set[str] = set()
        for r in rows:
            all_ds_ids.update(r.dataset_ids or [])
        ds_lookup = {
            d.id: d
            for d in EvalDataset.objects.filter(pk__in=list(all_ds_ids), is_deleted=False)
        }
        return [_serialize_combo(r, ds_lookup=ds_lookup) for r in rows]

    data = request.payload
    name = str(data.get("name") or "").strip()
    if not name or len(name) > 160:
        raise ValidationError("组合名称不能为空且不超过 160 字符")
    ds_ids = [str(x).strip() for x in (data.get("datasetIds") or []) if str(x).strip()]
    if not ds_ids:
        raise ValidationError("组合至少需要包含 1 个数据集")
    valid_ds = set(
        EvalDataset.objects.filter(
            Q(scope_key=skey) | Q(source="official"), pk__in=ds_ids, is_deleted=False
        ).values_list("id", flat=True)
    )
    ordered_ds = [did for did in ds_ids if did in valid_ds]
    if not ordered_ds:
        raise ValidationError("所选数据集无效或不属于当前空间")

    ev_ids = [str(x).strip() for x in (data.get("evaluatorIds") or []) if str(x).strip()]
    valid_evs = set(
        _visible_evaluators_qs(scope).filter(id__in=ev_ids).values_list("id", flat=True)
    )
    ordered_evs = [eid for eid in ev_ids if eid in valid_evs]

    target_type = str(data.get("targetType") or "")
    target_id = _parse_int(data.get("targetId"), field="targetId")
    if target_type and target_id is not None:
        _verify_target_access(scope, target_type, target_id)
    else:
        target_type = ""
        target_id = None

    tool_mode = str(data.get("toolReplayMode") or "mock")
    if tool_mode not in {"mock", "readonly_guard", "live"}:
        tool_mode = "mock"
    is_default = bool(data.get("isDefault", False))
    if is_default and target_type and target_id is not None:
        EvalDatasetCombo.objects.filter(
            scope_key=skey, target_type=target_type, target_id=target_id, is_deleted=False
        ).update(is_default=False)

    cb = EvalDatasetCombo.objects.create(
        scope_key=skey,
        uid=scope.uid,
        space_id=scope.space_id,
        target_type=target_type,
        target_id=target_id,
        name=name,
        description=str(data.get("description") or "")[:512],
        dataset_ids=ordered_ds,
        evaluator_ids=ordered_evs,
        tool_replay_mode=tool_mode,
        gate_pass_rate=max(0.0, min(100.0, float(data.get("gatePassRate", 90.0)))),
        gate_safety_100=bool(data.get("gateSafety100", True)),
        is_default=is_default,
    )
    return _serialize_combo(cb)


@api_endpoint(["GET", "PATCH", "DELETE"])
def combo_detail(request, combo_id):
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    cb = EvalDatasetCombo.objects.filter(pk=combo_id, scope_key=skey, is_deleted=False).first()
    if cb is None:
        raise Http404("数据集组合不存在或不属于当前空间")
    if request.method == "GET":
        return _serialize_combo(cb)
    if request.method == "DELETE":
        cb.is_deleted = True
        cb.is_default = False
        cb.update_time = timezone.now()
        cb.save(update_fields=["is_deleted", "is_default", "update_time"])
        return {"deleted": True, "id": cb.id}

    data = request.payload
    if "name" in data:
        name = str(data["name"] or "").strip()
        if not name:
            raise ValidationError("组合名称不能为空")
        cb.name = name[:160]
    if "description" in data:
        cb.description = str(data["description"] or "")[:512]
    if isinstance(data.get("datasetIds"), list):
        ds_ids = [str(x).strip() for x in data["datasetIds"] if str(x).strip()]
        valid_ds = set(
            EvalDataset.objects.filter(
                Q(scope_key=skey) | Q(source="official"), pk__in=ds_ids, is_deleted=False
            ).values_list("id", flat=True)
        )
        ordered_ds = [did for did in ds_ids if did in valid_ds]
        if not ordered_ds:
            raise ValidationError("组合至少需要包含 1 个有效数据集")
        cb.dataset_ids = ordered_ds
    if isinstance(data.get("evaluatorIds"), list):
        ev_ids = [str(x).strip() for x in data["evaluatorIds"] if str(x).strip()]
        valid_evs = set(
            _visible_evaluators_qs(scope).filter(id__in=ev_ids).values_list("id", flat=True)
        )
        cb.evaluator_ids = [eid for eid in ev_ids if eid in valid_evs]
    if data.get("toolReplayMode") in {"mock", "readonly_guard", "live"}:
        cb.tool_replay_mode = data["toolReplayMode"]
    if "gatePassRate" in data:
        cb.gate_pass_rate = max(0.0, min(100.0, float(data["gatePassRate"])))
    if "gateSafety100" in data:
        cb.gate_safety_100 = bool(data["gateSafety100"])
    if "isDefault" in data:
        cb.is_default = bool(data["isDefault"])
        if cb.is_default and cb.target_type and cb.target_id is not None:
            EvalDatasetCombo.objects.filter(
                scope_key=skey,
                target_type=cb.target_type,
                target_id=cb.target_id,
                is_deleted=False,
            ).exclude(pk=cb.id).update(is_default=False)
    cb.update_time = timezone.now()
    cb.save()
    return _serialize_combo(cb)


# ==================== 9. 历史数据评测与回归沉淀（History Inspection & Archival） ====================


@api_endpoint(["GET"])
def target_history_candidates(request, target_type, target_id):
    """List scoped historical AgentRun / WorkflowRun records ready for offline inspection or sampling."""
    scope = resolve_scope(request)
    target_pk = _parse_int(target_id, field="targetId")
    _verify_target_access(scope, target_type, target_pk)
    limit = _parse_int(request.GET.get("limit"), field="limit", default=50) or 50
    days = _parse_int(request.GET.get("days"), field="days", default=7) or 7
    sample_rate = _parse_int(request.GET.get("sampleRate"), field="sampleRate", default=100) or 100
    only_errors = str(request.GET.get("onlyErrors", "")).lower() in {"1", "true"}
    version_id = _parse_int(request.GET.get("versionId"), field="versionId")
    keyword = str(request.GET.get("keyword") or "")
    rows = query_historical_runs(
        scope,
        target_type,
        target_pk,
        limit=limit,
        days=days,
        sample_rate=sample_rate,
        only_errors=only_errors,
        version_id=version_id,
        keyword=keyword,
    )
    return {"total": len(rows), "sampleRate": sample_rate, "runs": rows}


@api_endpoint(["GET", "POST"])
def history_evals_collection(request):
    """List past historical data inspection runs or execute a new batch inspection."""
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    if request.method == "GET":
        qs = EvalHistoryRun.objects.filter(scope_key=skey)
        target_type = request.GET.get("targetType")
        target_id = _parse_int(request.GET.get("targetId"), field="targetId")
        if target_type and target_id is not None:
            qs = qs.filter(target_type=target_type, target_id=target_id)
        return [_serialize_history_run(hr, include_items=False) for hr in qs[:50]]

    data = request.payload
    target_type = str(data.get("targetType") or "agent")
    target_id = _parse_int(data.get("targetId"), field="targetId")
    if target_id is None:
        raise ValidationError("缺少 targetId")
    target = _verify_target_access(scope, target_type, target_id)
    target_name = getattr(target, "bot_name", None) or getattr(target, "name", f"{target_type}#{target_id}")

    ev_ids = data.get("evaluatorIds") or []
    if not isinstance(ev_ids, list) or not ev_ids:
        raise ValidationError("请至少选择 1 个无参考评测器")
    eval_rows = list(
        _visible_evaluators_qs(scope).filter(id__in=ev_ids, requires_reference=False)
    )
    if not eval_rows:
        raise ValidationError("所选评测器无效或依赖参考答案（历史数据评测仅支持无参考评测器）")

    judge_model_id = _parse_int(data.get("judgeModelId"), field="judgeModelId")
    judge_model_source = _parse_int(data.get("judgeModelSource"), field="judgeModelSource", default=0) or 0
    judge_model_name = str(data.get("judgeModelName") or "").strip()[:160]
    run_ids = data.get("runIds") if isinstance(data.get("runIds"), list) else None
    filter_cfg = data.get("filterConfig") if isinstance(data.get("filterConfig"), dict) else {}

    run_sync = bool(data.get("runSync", False))
    if run_sync:
        hr = run_history_inspection_sync(
            scope,
            target_type=target_type,
            target_id=target_id,
            target_name=target_name,
            evaluator_rows=eval_rows,
            run_ids=[str(x) for x in run_ids] if run_ids else None,
            filter_config=filter_cfg,
            judge_model_id=judge_model_id,
            judge_model_source=judge_model_source,
            judge_model_name=judge_model_name,
            name=str(data.get("name") or ""),
        )
    else:
        hr = create_queued_history_run(
            scope,
            target_type=target_type,
            target_id=target_id,
            target_name=target_name,
            evaluator_rows=eval_rows,
            run_ids=[str(x) for x in run_ids] if run_ids else None,
            filter_config=filter_cfg,
            judge_model_id=judge_model_id,
            judge_model_source=judge_model_source,
            judge_model_name=judge_model_name,
            name=str(data.get("name") or ""),
        )
    return _serialize_history_run(hr, include_items=True)


@api_endpoint(["GET", "DELETE"])
def history_eval_detail(request, history_run_id):
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    hr = EvalHistoryRun.objects.filter(pk=history_run_id, scope_key=skey).first()
    if hr is None:
        raise Http404("历史评测记录不存在")
    if request.method == "DELETE":
        hr.delete()
        return {"deleted": True, "id": history_run_id}
    return _serialize_history_run(hr, include_items=True)


@api_endpoint(["POST"])
def history_sample_to_dataset(request):
    """Convert selected historical runs (or a history inspection run's items) into capped dataset cases."""
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    data = request.payload
    target_type = str(data.get("targetType") or "agent")
    target_id = _parse_int(data.get("targetId"), field="targetId")
    if target_id is None:
        raise ValidationError("缺少 targetId")
    target = _verify_target_access(scope, target_type, target_id)
    target_name = getattr(target, "bot_name", None) or getattr(target, "name", f"{target_type}#{target_id}")

    items: list[dict[str, Any]] = []
    history_run_id = str(data.get("historyRunId") or "").strip()
    only_failed = bool(data.get("onlyFailed", False))
    selected_run_ids = set(str(x) for x in (data.get("runIds") or []))

    if history_run_id:
        hr = EvalHistoryRun.objects.filter(pk=history_run_id, scope_key=skey).first()
        if hr is None:
            raise Http404("历史评测记录不存在")
        snap = list(hr.items_snapshot or [])
        if selected_run_ids:
            snap = [x for x in snap if str(x.get("runId") or "") in selected_run_ids]
        if only_failed:
            snap = [x for x in snap if x.get("passed") is False or x.get("hasError")]
        items = snap
    elif isinstance(data.get("items"), list) and data["items"]:
        items = list(data["items"])
    else:
        candidates = query_historical_runs(
            scope,
            target_type,
            target_id,
            limit=int(data.get("maxBatch") or 50),
            days=int(data.get("days") or 30),
            only_errors=bool(data.get("onlyErrors", False)),
        )
        if selected_run_ids:
            candidates = [c for c in candidates if c["runId"] in selected_run_ids]
        items = candidates

    if not items:
        raise ValidationError("没有可沉淀入集的历史对话记录")

    return sample_history_to_dataset(
        scope,
        target_type=target_type,
        target_id=target_id,
        target_name=target_name,
        items=items,
        dataset_id=str(data.get("datasetId") or "").strip(),
        dataset_name=str(data.get("datasetName") or "").strip(),
        apply_redact_pii=bool(data.get("redactPii", True)),
        skip_short_noise=bool(data.get("skipShortNoise", True)),
        min_input_chars=int(data.get("minInputChars") or 4),
        max_batch=int(data.get("maxBatch") or 50),
        max_items=int(data.get("maxItems") or 200),
        overflow_policy=str(data.get("overflowPolicy") or "priority_evict"),
    )


@api_endpoint(["POST"])
def history_unsample_from_dataset(request):
    """Remove selected historical runs from the scope's history-sampled datasets."""
    scope = resolve_scope(request)
    data = request.payload
    run_ids = [str(x) for x in (data.get("runIds") or []) if str(x).strip()]
    trace_ids = [str(x) for x in (data.get("traceIds") or []) if str(x).strip()]
    return remove_sampled_history_items(scope, run_ids=run_ids, trace_ids=trace_ids)
