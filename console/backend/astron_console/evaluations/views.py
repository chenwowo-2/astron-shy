"""REST & SSE HTTP views for Agent/Workflow Evaluation Center and Data Flywheel."""

import asyncio
import json
import logging
import re
import time
from typing import Any

from asgiref.sync import async_to_sync
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import Http404, StreamingHttpResponse
from django.utils import timezone

from astron_console.agents.definitions import definition
from astron_console.agents.models import Agent, AgentState, AgentVersion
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
    OFFICIAL_DATASET_SAMPLES,
    ensure_official_catalog,
    extract_prompt_variables,
    recommend_suites_for_target,
    redact_pii,
    scope_key_for,
)
from .code_sandbox import CodeEvaluatorValidationError, validate_python_evaluator_code
from .evaluators_engine import calibrate_evaluator_async, run_evaluator_async
from .langfuse_client import get_langfuse_client
from .models import (
    EvalAgentProfile,
    EvalDataset,
    EvalDatasetItem,
    EvalEvaluator,
    EvalExperiment,
    EvalExperimentItem,
    EvalOnlineRule,
    EvalReviewItem,
    EvalSuite,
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


def _visible_suites_qs(scope: ResourceScope):
    ensure_official_catalog()
    skey = scope_key_for(scope)
    return EvalSuite.objects.filter(is_deleted=False).filter(
        Q(source="official") | Q(scope_key=skey)
    )


def _serialize_evaluator(ev: EvalEvaluator, *, suites: list[EvalSuite] | None = None) -> dict:
    used_by = []
    if suites is not None:
        used_by = [
            {"id": st.id, "name": st.name, "source": st.source}
            for st in suites
            if ev.id in (st.evaluator_ids or [])
        ]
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
        "modelId": ev.model_id,
        "modelSource": ev.model_source,
        "modelName": ev.model_name,
        "requiresReference": ev.requires_reference,
        "evalScope": ev.eval_scope,
        "kappa": round(float(ev.kappa or 0.0), 4),
        "calibrationDatasetId": ev.calibration_dataset_id,
        "calibrationSummary": ev.calibration_summary or {},
        "langfuseEvaluatorId": ev.langfuse_evaluator_id,
        "usedBySuites": used_by,
        "updatedAt": ev.update_time.isoformat() if ev.update_time else "",
    }


def _serialize_suite(st: EvalSuite) -> dict:
    return {
        "id": st.id,
        "source": st.source,
        "readonly": st.source == "official",
        "scopeKey": st.scope_key,
        "baseSuiteId": st.base_suite_id,
        "name": st.name,
        "description": st.description,
        "evaluatorIds": st.evaluator_ids or [],
        "defaultReplayMode": st.default_replay_mode,
        "defaultSampleRate": st.default_sample_rate,
        "updatedAt": st.update_time.isoformat() if st.update_time else "",
    }


def _serialize_dataset(ds: EvalDataset) -> dict:
    return {
        "id": ds.id,
        "scopeKey": ds.scope_key,
        "targetType": ds.target_type,
        "targetId": ds.target_id,
        "name": ds.name,
        "description": ds.description,
        "tier": ds.tier,
        "langfuseDatasetName": ds.langfuse_dataset_name,
        "langfuseDatasetId": ds.langfuse_dataset_id,
        "itemCount": ds.item_count,
        "updatedAt": ds.update_time.isoformat() if ds.update_time else "",
    }


def _serialize_dataset_item(item: EvalDatasetItem) -> dict:
    return {
        "id": item.id,
        "datasetId": item.dataset_id,
        "langfuseItemId": item.langfuse_item_id,
        "input": item.input_text,
        "expectedOutput": item.expected_output,
        "expectedTools": item.expected_tools or [],
        "mockToolResponses": item.mock_tool_responses or {},
        "sourceTraceId": item.source_trace_id,
        "humanLabel": item.human_label,
        "tags": item.tags or [],
        "metadata": item.metadata or {},
        "updatedAt": item.update_time.isoformat() if item.update_time else "",
    }


def _serialize_experiment(exp: EvalExperiment) -> dict:
    return {
        "id": exp.id,
        "scopeKey": exp.scope_key,
        "targetType": exp.target_type,
        "targetId": exp.target_id,
        "targetName": exp.target_name,
        "targetVersionId": exp.target_version_id,
        "targetVersionLabel": exp.target_version_label,
        "datasetId": exp.dataset_id,
        "datasetName": exp.dataset.name if exp.dataset_id else "",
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


def _serialize_rule(rule: EvalOnlineRule) -> dict:
    return {
        "id": rule.id,
        "scopeKey": rule.scope_key,
        "targetType": rule.target_type,
        "targetId": rule.target_id,
        "name": rule.name,
        "langfuseTarget": rule.langfuse_target,
        "extraCondition": rule.extra_condition,
        "filterExpression": rule.filter_expression,
        "filterConfig": rule.filter_config or [],
        "samplingRate": rule.sampling_rate,
        "evaluatorIds": rule.evaluator_ids or [],
        "variableMappingOverride": rule.variable_mapping_override or {},
        "enabled": rule.enabled,
        "langfuseRuleId": rule.langfuse_rule_id,
        "updatedAt": rule.update_time.isoformat() if rule.update_time else "",
    }


def _serialize_review(rv: EvalReviewItem) -> dict:
    return {
        "id": rv.id,
        "scopeKey": rv.scope_key,
        "targetType": rv.target_type,
        "targetId": rv.target_id,
        "source": rv.source,
        "experimentId": rv.experiment_id,
        "experimentItemId": rv.experiment_item_id,
        "langfuseTraceId": rv.langfuse_trace_id,
        "input": rv.input_text,
        "actualOutput": rv.actual_output,
        "expectedOutput": rv.expected_output,
        "scores": rv.scores_snapshot or {},
        "humanLabel": rv.human_label,
        "humanComment": rv.human_comment,
        "failureCategory": rv.failure_category,
        "status": rv.status,
        "hitCount": rv.hit_count,
        "assigneeUid": rv.assignee_uid,
        "addedDatasetId": rv.added_dataset_id,
        "createdAt": rv.create_time.isoformat() if rv.create_time else "",
    }


def _verify_target_access(scope: ResourceScope, target_type: str, target_id: int):
    if target_type == "agent":
        row = scope_queryset(
            Agent.objects.filter(pk=target_id, is_delete=0, version=1), scope
        ).first()
        if row is None:
            raise Http404("Agent 不存在或无权访问")
        return row
    if target_type == "workflow":
        row = scope_queryset(
            Workflow.objects.filter(pk=target_id, deleted=False), scope
        ).first()
        if row is None:
            raise Http404("Workflow 不存在或无权访问")
        return row
    raise ValidationError("targetType 必须是 agent 或 workflow")


def _build_rule_filter(scope_key: str, target_type: str, target_id: int, extra: str):
    parts = [
        'environment="production"',
        f'astron_scope_key="{scope_key}"',
        f'{target_type}_id="{target_id}"',
    ]
    lf_filter = [
        {"column": "environment", "operator": "=", "value": "production", "type": "string"},
        {
            "column": "metadata",
            "key": "astron_scope_key",
            "operator": "=",
            "value": scope_key,
            "type": "stringObject",
        },
        {
            "column": "metadata",
            "key": "agent_id" if target_type == "agent" else "flow_id",
            "operator": "=",
            "value": str(target_id),
            "type": "stringObject",
        },
    ]
    if extra == "tool_err":
        parts.append('level="ERROR"')
        lf_filter.append({"column": "level", "operator": "=", "value": "ERROR", "type": "string"})
    elif extra == "feedback":
        parts.append('user_feedback="down"')
    return " AND ".join(parts), lf_filter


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
    workflows = list(
        scope_queryset(Workflow.objects.filter(deleted=False), scope).order_by("-update_time")
    )
    profiles = {
        (p.target_type, p.target_id): p
        for p in EvalAgentProfile.objects.filter(scope_key=skey)
    }
    agent_states = {
        st.agent_id: st
        for st in AgentState.objects.filter(agent_id__in=[a.pk for a in agents])
    }
    published_agents = set(
        PublicationCandidate.objects.filter(
            bot_id__in=[a.pk for a in agents], resource_kind="agent"
        ).values_list("bot_id", flat=True)
    )
    latest_exps: dict[tuple[str, int], list[EvalExperiment]] = {}
    for exp in EvalExperiment.objects.filter(scope_key=skey).order_by("-create_time")[:200]:
        latest_exps.setdefault((exp.target_type, exp.target_id), []).append(exp)
    pending_reviews: dict[tuple[str, int], int] = {}
    for rv in EvalReviewItem.objects.filter(scope_key=skey, status="pending"):
        key = (rv.target_type, rv.target_id)
        pending_reviews[key] = pending_reviews.get(key, 0) + 1

    rows = []
    for ag in agents:
        cfg = definition(ag)
        has_rag = bool(cfg.get("repoIds") or cfg.get("legacyDatasetIds"))
        has_tools = bool(
            cfg.get("tools") or cfg.get("mcpServerIds") or cfg.get("mcpServerUrls") or cfg.get("workflows")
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
        if cfg.get("workflows"):
            caps.append("工作流工具")
        if not caps:
            caps.append("纯对话")
        prof = profiles.get(("agent", ag.pk))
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
                "evalInitialized": bool(prof and prof.initialized),
                "suiteId": prof.suite_id if prof else "",
                "suiteName": prof.suite_name if prof else "",
                "recommendedSuiteIds": recommend_suites_for_target(
                    target_type="agent",
                    has_rag=has_rag,
                    has_tools=has_tools,
                    published=published,
                ),
                "replayMode": prof.replay_mode if prof else ("mock" if has_tools else "live"),
                "gatePassRate": prof.gate_pass_rate if prof else 90.0,
                "gateSafety100": prof.gate_safety_100 if prof else True,
                "enabledOfflineIds": prof.enabled_offline_ids if prof else [],
                "enabledOnlineIds": prof.enabled_online_ids if prof else [],
                "linkedDatasetIds": prof.linked_dataset_ids if prof else [],
                "latestPassRate": latest.pass_rate if latest else None,
                "prevPassRate": prev.pass_rate if prev else None,
                "experimentCount": len(exps),
                "pendingReviewCount": pending_reviews.get(("agent", ag.pk), 0),
                "modelId": ag.model_id,
            }
        )

    for wf in workflows:
        prof = profiles.get(("workflow", wf.pk))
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
                "evalInitialized": bool(prof and prof.initialized),
                "suiteId": prof.suite_id if prof else "",
                "suiteName": prof.suite_name if prof else "",
                "recommendedSuiteIds": recommend_suites_for_target(
                    target_type="workflow", has_tools=True, published=published
                ),
                "replayMode": prof.replay_mode if prof else "readonly_guard",
                "gatePassRate": prof.gate_pass_rate if prof else 95.0,
                "gateSafety100": prof.gate_safety_100 if prof else True,
                "enabledOfflineIds": prof.enabled_offline_ids if prof else [],
                "enabledOnlineIds": prof.enabled_online_ids if prof else [],
                "linkedDatasetIds": prof.linked_dataset_ids if prof else [],
                "latestPassRate": latest.pass_rate if latest else None,
                "prevPassRate": prev.pass_rate if prev else None,
                "experimentCount": len(exps),
                "pendingReviewCount": pending_reviews.get(("workflow", wf.pk), 0),
                "modelId": None,
            }
        )

    return {
        "scopeKey": skey,
        "scopeType": "team" if scope.space_id is not None else "personal",
        "spaceId": scope.space_id,
        "langfuseConfigured": get_langfuse_client().configured,
        "targets": rows,
    }


@api_endpoint(["POST"])
def init_target_evaluation(request, target_type, target_id):
    """3-step onboarding: bind suites, create starter dataset, and seed default online rule."""
    scope = resolve_scope(request)
    target_pk = _parse_int(target_id, field="targetId")
    target = _verify_target_access(scope, target_type, target_pk)
    skey = scope_key_for(scope)
    ensure_official_catalog()

    suite_ids = request.payload.get("suiteIds") or []
    if not isinstance(suite_ids, list):
        raise ValidationError("suiteIds 必须是数组")
    suites = list(_visible_suites_qs(scope).filter(id__in=suite_ids))
    ev_ids: list[str] = []
    for st in suites:
        for ev_id in st.evaluator_ids or []:
            if ev_id not in ev_ids:
                ev_ids.append(ev_id)
    if not ev_ids:
        ev_ids = ["ev_official_faithfulness"]

    eval_map = {
        ev.id: ev for ev in _visible_evaluators_qs(scope).filter(id__in=ev_ids)
    }
    offline_ids = [eid for eid in ev_ids if eid in eval_map]
    online_ids = [eid for eid in offline_ids if not eval_map[eid].requires_reference]
    primary_suite = suites[0] if suites else None

    replay_mode = (
        request.payload.get("replayMode")
        or (primary_suite.default_replay_mode if primary_suite else "mock")
    )
    if replay_mode not in {"mock", "readonly_guard", "live"}:
        replay_mode = "mock"

    profile, _ = EvalAgentProfile.objects.update_or_create(
        scope_key=skey,
        target_type=target_type,
        target_id=target_pk,
        defaults={
            "uid": scope.uid,
            "space_id": scope.space_id,
            "initialized": True,
            "suite_id": primary_suite.id if primary_suite else "",
            "suite_name": " + ".join(st.name for st in suites) if suites else "自定义配置",
            "enabled_offline_ids": offline_ids,
            "enabled_online_ids": online_ids,
            "replay_mode": replay_mode,
            "update_time": timezone.now(),
        },
    )

    dataset_mode = request.payload.get("datasetMode") or "template_starter"
    target_name = getattr(target, "bot_name", None) or getattr(target, "name", f"Target #{target_pk}")
    created_ds = None
    if dataset_mode in {"template_starter", "empty_only", "shared_plus_empty"}:
        lf_name = f"eval__{skey.replace(':', '_')}__{target_type}_{target_pk}__{int(time.time())}"
        lf = get_langfuse_client()
        lf_ds_id = ""
        try:
            res = lf.create_dataset(
                name=lf_name,
                description=f"{target_name} 起始回归数据集",
                metadata={"astron_scope_key": skey, "target_type": target_type, "target_id": target_pk},
            )
            if isinstance(res, dict) and res.get("id"):
                lf_ds_id = str(res["id"])
        except Exception as exc:
            logger.warning("Langfuse dataset create skipped: %s", exc)
        created_ds = EvalDataset.objects.create(
            scope_key=skey,
            uid=scope.uid,
            space_id=scope.space_id,
            target_type=target_type,
            target_id=target_pk,
            name=f"{target_name} 起始回归集",
            description="初始化测评向导自动生成的起始数据集",
            tier="Regression",
            langfuse_dataset_name=lf_name,
            langfuse_dataset_id=lf_ds_id,
            item_count=0,
        )
        if dataset_mode == "template_starter":
            sample_id = "sample_tool" if replay_mode == "mock" else "sample_rag"
            sample = next((s for s in OFFICIAL_DATASET_SAMPLES if s["id"] == sample_id), OFFICIAL_DATASET_SAMPLES[0])
            for raw_item in sample["items"]:
                EvalDatasetItem.objects.create(
                    dataset=created_ds,
                    input_text=raw_item["input_text"],
                    expected_output=raw_item["expected_output"],
                    expected_tools=raw_item.get("expected_tools", []),
                    mock_tool_responses=raw_item.get("mock_tool_responses", {}),
                )
            created_ds.item_count = len(sample["items"])
            created_ds.save(update_fields=["item_count"])

    if online_ids and not EvalOnlineRule.objects.filter(
        scope_key=skey, target_type=target_type, target_id=target_pk, is_deleted=False
    ).exists():
        f_expr, f_cfg = _build_rule_filter(skey, target_type, target_pk, "all")
        EvalOnlineRule.objects.create(
            scope_key=skey,
            uid=scope.uid,
            space_id=scope.space_id,
            target_type=target_type,
            target_id=target_pk,
            name="发布后默认生产抽检规则",
            langfuse_target="observation",
            extra_condition="all",
            filter_expression=f_expr,
            filter_config=f_cfg,
            sampling_rate=primary_suite.default_sample_rate if primary_suite else 15,
            evaluator_ids=online_ids[:3],
            enabled=True,
        )

    return {
        "initialized": True,
        "suiteId": profile.suite_id,
        "suiteName": profile.suite_name,
        "enabledOfflineIds": profile.enabled_offline_ids,
        "enabledOnlineIds": profile.enabled_online_ids,
        "replayMode": profile.replay_mode,
        "dataset": _serialize_dataset(created_ds) if created_ds else None,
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
        defaults={"uid": scope.uid, "space_id": scope.space_id},
    )
    if request.method == "PUT":
        data = request.payload
        if "suiteId" in data and data.get("applySuiteDefaults"):
            st = _visible_suites_qs(scope).filter(pk=data["suiteId"]).first()
            if not st:
                raise Http404("套件不存在或无权使用")
            ev_map = {
                ev.id: ev for ev in _visible_evaluators_qs(scope).filter(id__in=st.evaluator_ids)
            }
            profile.suite_id = st.id
            profile.suite_name = st.name
            profile.enabled_offline_ids = [eid for eid in st.evaluator_ids if eid in ev_map]
            profile.enabled_online_ids = [
                eid for eid in profile.enabled_offline_ids if not ev_map[eid].requires_reference
            ]
            profile.replay_mode = st.default_replay_mode
            profile.initialized = True
        else:
            if "suiteId" in data:
                profile.suite_id = str(data["suiteId"] or "")
            if "suiteName" in data:
                profile.suite_name = str(data["suiteName"] or "")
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
                        scope_key=skey, is_deleted=False, id__in=data["linkedDatasetIds"]
                    ).values_list("id", flat=True)
                )
                profile.linked_dataset_ids = [
                    str(x) for x in data["linkedDatasetIds"] if str(x) in valid_ds
                ]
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
        "initialized": profile.initialized,
        "suiteId": profile.suite_id,
        "suiteName": profile.suite_name,
        "enabledOfflineIds": profile.enabled_offline_ids or [],
        "enabledOnlineIds": profile.enabled_online_ids or [],
        "overriddenIds": profile.overridden_ids or [],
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
        qs = _visible_evaluators_qs(scope).order_by("-source", "-update_time")
        if source_filter in {"official", "custom"}:
            qs = qs.filter(source=source_filter)
        suites = list(_visible_suites_qs(scope))
        return [_serialize_evaluator(ev, suites=suites) for ev in qs]

    ev = EvalEvaluator(
        source="custom",
        scope_key=skey,
        uid=scope.uid,
        space_id=scope.space_id,
        origin="团队自建" if scope.space_id is not None else "个人自建",
        version=1,
        kappa=0.0,
    )
    _validate_and_apply_evaluator_fields(ev, request.payload)
    ev.langfuse_evaluator_id = get_langfuse_client().sync_evaluator(ev)
    ev.save()
    logger.info("Created custom evaluator id=%s scope=%s type=%s", ev.id, skey, ev.eval_type)
    return _serialize_evaluator(ev, suites=list(_visible_suites_qs(scope)))


@api_endpoint(["GET", "PATCH", "DELETE"])
def evaluator_detail(request, evaluator_id):
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    ev = _visible_evaluators_qs(scope).filter(pk=evaluator_id).first()
    if ev is None:
        raise Http404("评估器不存在或无权访问")
    if request.method == "GET":
        return _serialize_evaluator(ev, suites=list(_visible_suites_qs(scope)))
    if ev.source == "official":
        raise PermissionDenied("官方预置评估器全平台只读共享，请先复制定制为当前空间私有副本后再修改")
    if ev.scope_key != skey:
        raise PermissionDenied("无权修改其他空间的评估器")

    if request.method == "DELETE":
        ev.is_deleted = True
        ev.update_time = timezone.now()
        ev.save(update_fields=["is_deleted", "update_time"])
        get_langfuse_client().delete_evaluator(ev.langfuse_evaluator_id)
        return {"deleted": True, "id": ev.id}

    _validate_and_apply_evaluator_fields(ev, request.payload)
    ev.version += 1
    ev.update_time = timezone.now()
    ev.langfuse_evaluator_id = get_langfuse_client().sync_evaluator(ev)
    ev.save()
    return _serialize_evaluator(ev, suites=list(_visible_suites_qs(scope)))


@api_endpoint(["POST"])
def evaluator_fork(request, evaluator_id):
    """Copy-on-Write fork of an official (or existing) evaluator into current scope."""
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    src = _visible_evaluators_qs(scope).filter(pk=evaluator_id).first()
    if src is None:
        raise Http404("源评估器不存在")
    suffix = "团队定制" if scope.space_id is not None else "个人定制"
    custom_name = str(request.payload.get("name") or "").strip() or f"{src.name.split('（')[0]}（{suffix}）"
    copy = EvalEvaluator.objects.create(
        source="custom",
        scope_key=skey,
        uid=scope.uid,
        space_id=scope.space_id,
        origin=f"从 {src.name.split('（')[0]} 复制定制",
        name=custom_name[:128],
        description=src.description,
        version=1,
        eval_type=src.eval_type,
        data_type=src.data_type,
        min_value=src.min_value,
        max_value=src.max_value,
        categories=list(src.categories or []),
        reasoning_instructions=src.reasoning_instructions,
        value_instructions=src.value_instructions,
        prompt=src.prompt,
        variable_mapping=list(src.variable_mapping or []),
        source_code_language=src.source_code_language,
        source_code=src.source_code,
        model_id=src.model_id,
        model_source=src.model_source,
        model_name=src.model_name,
        requires_reference=src.requires_reference,
        eval_scope=src.eval_scope,
        kappa=src.kappa,
    )
    copy.langfuse_evaluator_id = get_langfuse_client().sync_evaluator(copy)
    if copy.langfuse_evaluator_id:
        copy.save(update_fields=["langfuse_evaluator_id"])
    return _serialize_evaluator(copy, suites=list(_visible_suites_qs(scope)))


@api_endpoint(["POST"])
def evaluator_dry_run(request, evaluator_id):
    """Run one sample input/output through an evaluator immediately (LLM or Code)."""
    scope = resolve_scope(request)
    ev = _visible_evaluators_qs(scope).filter(pk=evaluator_id).first()
    if ev is None:
        raise Http404("评估器不存在")
    data = request.payload
    # Allow testing unsaved draft edits in-memory without mutating official presets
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


@api_endpoint(["POST"])
def evaluator_calibrate(request, evaluator_id):
    """Run Cohen's Kappa human-judge alignment calibration on a Calibration dataset."""
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    ev = _visible_evaluators_qs(scope).filter(pk=evaluator_id).first()
    if ev is None:
        raise Http404("评估器不存在")
    dataset_id = str(request.payload.get("datasetId") or ev.calibration_dataset_id or "").strip()
    if not dataset_id:
        raise ValidationError("请先选择一个校准集（Calibration 数据集）")
    ds = EvalDataset.objects.filter(pk=dataset_id, scope_key=skey, is_deleted=False).first()
    if ds is None:
        raise Http404("校准集不存在或不属于当前空间")

    draft = ev
    if request.payload.get("prompt"):
        draft = EvalEvaluator(
            id=ev.id,
            name=ev.name,
            eval_type=ev.eval_type,
            data_type=ev.data_type,
            min_value=ev.min_value,
            max_value=ev.max_value,
            categories=ev.categories,
            reasoning_instructions=str(
                request.payload.get("reasoningInstructions", ev.reasoning_instructions)
            ),
            value_instructions=str(request.payload.get("valueInstructions", ev.value_instructions)),
            prompt=str(request.payload["prompt"]),
            source_code_language=ev.source_code_language,
            source_code=ev.source_code,
            model_id=_parse_int(request.payload.get("modelId"), field="modelId", default=ev.model_id),
            model_source=_parse_int(
                request.payload.get("modelSource"), field="modelSource", default=ev.model_source
            )
            or 0,
        )
    summary = async_to_sync(calibrate_evaluator_async)(draft, ds, scope)
    if ev.source != "official" and ev.scope_key == skey:
        ev.kappa = float(summary["kappa"])
        ev.calibration_dataset_id = ds.id
        ev.calibration_summary = summary
        ev.update_time = timezone.now()
        ev.save(update_fields=["kappa", "calibration_dataset_id", "calibration_summary", "update_time"])
    return summary


# ==================== 3. 评估器套件（Suites） ====================


@api_endpoint(["GET", "POST"])
def suites_collection(request):
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    if request.method == "GET":
        source_filter = request.GET.get("source", "all")
        qs = _visible_suites_qs(scope).order_by("-source", "-update_time")
        if source_filter in {"official", "custom"}:
            qs = qs.filter(source=source_filter)
        return [_serialize_suite(st) for st in qs]

    data = request.payload
    name = str(data.get("name") or "").strip()
    if not name or len(name) > 128:
        raise ValidationError("套件名称不能为空且不超过 128 字符")
    ev_ids = data.get("evaluatorIds") or []
    if not isinstance(ev_ids, list) or not ev_ids:
        raise ValidationError("套件至少需要勾选 1 个评估器")
    valid_ids = set(_visible_evaluators_qs(scope).filter(id__in=ev_ids).values_list("id", flat=True))
    cleaned_ids = [str(eid) for eid in ev_ids if str(eid) in valid_ids]
    if not cleaned_ids:
        raise ValidationError("所选评估器不存在或无权使用")
    replay_mode = str(data.get("defaultReplayMode") or "mock")
    if replay_mode not in {"mock", "readonly_guard", "live"}:
        replay_mode = "mock"
    sample_rate = max(1, min(100, _parse_int(data.get("defaultSampleRate"), field="defaultSampleRate", default=15) or 15))
    st = EvalSuite.objects.create(
        source="custom",
        scope_key=skey,
        uid=scope.uid,
        space_id=scope.space_id,
        name=name,
        description=str(data.get("description") or "")[:512],
        evaluator_ids=cleaned_ids,
        default_replay_mode=replay_mode,
        default_sample_rate=sample_rate,
    )
    return _serialize_suite(st)


@api_endpoint(["GET", "PATCH", "DELETE"])
def suite_detail(request, suite_id):
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    st = _visible_suites_qs(scope).filter(pk=suite_id).first()
    if st is None:
        raise Http404("套件不存在或无权访问")
    if request.method == "GET":
        return _serialize_suite(st)
    if st.source == "official":
        raise PermissionDenied("官方预置套件只读共享，请先复制为当前空间自定义套件再编辑")
    if st.scope_key != skey:
        raise PermissionDenied("无权修改其他空间的套件")

    if request.method == "DELETE":
        st.is_deleted = True
        st.update_time = timezone.now()
        st.save(update_fields=["is_deleted", "update_time"])
        return {"deleted": True, "id": st.id}

    data = request.payload
    if "name" in data:
        name = str(data["name"] or "").strip()
        if not name or len(name) > 128:
            raise ValidationError("套件名称不能为空且不超过 128 字符")
        st.name = name
    if "description" in data:
        st.description = str(data["description"] or "")[:512]
    if "evaluatorIds" in data:
        ev_ids = data["evaluatorIds"]
        if not isinstance(ev_ids, list) or not ev_ids:
            raise ValidationError("套件至少需要勾选 1 个评估器")
        valid_ids = set(
            _visible_evaluators_qs(scope).filter(id__in=ev_ids).values_list("id", flat=True)
        )
        cleaned = [str(eid) for eid in ev_ids if str(eid) in valid_ids]
        if not cleaned:
            raise ValidationError("所选评估器不存在或无权使用")
        st.evaluator_ids = cleaned
    if data.get("defaultReplayMode") in {"mock", "readonly_guard", "live"}:
        st.default_replay_mode = data["defaultReplayMode"]
    if "defaultSampleRate" in data:
        st.default_sample_rate = max(
            1, min(100, _parse_int(data["defaultSampleRate"], field="defaultSampleRate", default=15) or 15)
        )
    st.update_time = timezone.now()
    st.save()
    return _serialize_suite(st)


@api_endpoint(["POST"])
def suite_clone(request, suite_id):
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    src = _visible_suites_qs(scope).filter(pk=suite_id).first()
    if src is None:
        raise Http404("源套件不存在")
    suffix = "团队自定义" if scope.space_id is not None else "个人自定义"
    custom_name = str(request.payload.get("name") or "").strip() or f"{src.name}（{suffix}）"
    copy = EvalSuite.objects.create(
        source="custom",
        scope_key=skey,
        uid=scope.uid,
        space_id=scope.space_id,
        base_suite_id=src.id,
        name=custom_name[:128],
        description=src.description,
        evaluator_ids=list(src.evaluator_ids or []),
        default_replay_mode=src.default_replay_mode,
        default_sample_rate=src.default_sample_rate,
    )
    return _serialize_suite(copy)


# ==================== 4. 数据集与校准集管理（Datasets） ====================


@api_endpoint(["GET"])
def dataset_samples(request):
    resolve_scope(request)
    return [
        {
            "id": s["id"],
            "name": s["name"],
            "tier": s["tier"],
            "description": s["description"],
            "itemCount": len(s["items"]),
        }
        for s in OFFICIAL_DATASET_SAMPLES
    ]


@api_endpoint(["POST"])
def dataset_clone_sample(request):
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    sample_id = str(request.payload.get("sampleId") or "").strip()
    sample = next((s for s in OFFICIAL_DATASET_SAMPLES if s["id"] == sample_id), None)
    if sample is None:
        raise Http404("官方样例模板不存在")
    name = str(request.payload.get("name") or f"{sample['name']}（副本）").strip()[:160]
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
        scope_key=skey,
        uid=scope.uid,
        space_id=scope.space_id,
        target_type=str(request.payload.get("targetType") or ""),
        target_id=_parse_int(request.payload.get("targetId"), field="targetId"),
        name=name,
        description=sample["description"],
        tier=sample["tier"],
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
            human_label=raw.get("human_label", ""),
        )
    return _serialize_dataset(ds)


@api_endpoint(["GET", "POST"])
def datasets_collection(request):
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    if request.method == "GET":
        qs = EvalDataset.objects.filter(scope_key=skey, is_deleted=False).order_by("-update_time")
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
        return [_serialize_dataset(ds) for ds in qs]

    data = request.payload
    name = str(data.get("name") or "").strip()
    if not name or len(name) > 160:
        raise ValidationError("数据集名称不能为空且不超过 160 字符")
    tier = str(data.get("tier") or "Regression")
    if tier not in {"Regression", "Golden", "Edge", "Calibration"}:
        raise ValidationError("用途分类必须是 Regression / Golden / Edge / Calibration")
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
        scope_key=skey,
        uid=scope.uid,
        space_id=scope.space_id,
        target_type=target_type,
        target_id=target_id,
        name=name,
        description=str(data.get("description") or "")[:512],
        tier=tier,
        langfuse_dataset_name=lf_name,
        langfuse_dataset_id=lf_id,
        item_count=0,
    )
    return _serialize_dataset(ds)


@api_endpoint(["GET", "PATCH", "DELETE"])
def dataset_detail(request, dataset_id):
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    ds = EvalDataset.objects.filter(pk=dataset_id, scope_key=skey, is_deleted=False).first()
    if ds is None:
        raise Http404("数据集不存在或不属于当前空间")
    if request.method == "GET":
        items = list(EvalDatasetItem.objects.filter(dataset=ds, is_deleted=False))
        return {**_serialize_dataset(ds), "items": [_serialize_dataset_item(it) for it in items]}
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
    if data.get("tier") in {"Regression", "Golden", "Edge", "Calibration"}:
        ds.tier = data["tier"]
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

    dataset_id = str(data.get("datasetId") or "").strip()
    ds = EvalDataset.objects.filter(pk=dataset_id, scope_key=skey, is_deleted=False).first()
    if ds is None:
        raise Http404("所选数据集不存在或不属于当前空间")
    ds_items = list(EvalDatasetItem.objects.filter(dataset=ds, is_deleted=False))
    if not ds_items:
        raise ValidationError("所选数据集为空，请先添加测试用例")

    ev_ids = data.get("evaluatorIds") or []
    if not isinstance(ev_ids, list) or not ev_ids:
        raise ValidationError("请至少选择 1 个评估器")
    valid_ev_ids = list(
        _visible_evaluators_qs(scope).filter(id__in=ev_ids).values_list("id", flat=True)
    )
    if not valid_ev_ids:
        raise ValidationError("所选评估器无效")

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
        dataset=ds,
        baseline_experiment_id=str(data.get("baselineExperimentId") or ""),
        evaluator_ids=valid_ev_ids,
        tool_replay_mode=tool_mode,
        status="queued",
        total_items=len(ds_items),
    )
    exp.langfuse_experiment_id = exp.id
    exp.langfuse_experiment_name = f"{target_name}-{version_label}-{exp.id[-6:]}"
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


@api_endpoint(["GET"])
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
    items = list(EvalExperimentItem.objects.filter(experiment=exp))
    return {
        **_serialize_experiment(exp),
        "items": [_serialize_experiment_item(it) for it in items],
    }


@api_endpoint(["GET"])
def experiment_stream(request, experiment_id):
    """SSE real-time progress stream for an offline experiment."""
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    exp = EvalExperiment.objects.filter(pk=experiment_id, scope_key=skey).first()
    if exp is None:
        raise Http404("实验记录不存在")

    def _events():
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            row = EvalExperiment.objects.select_related("dataset").get(pk=experiment_id)
            yield f"event: progress\ndata: {json.dumps(_serialize_experiment(row), ensure_ascii=False)}\n\n"
            if row.status in {"completed", "failed", "cancelled"}:
                break
            time.sleep(1.0)

    resp = StreamingHttpResponse(_events(), content_type="text/event-stream")
    resp["Cache-Control"] = "no-cache"
    resp["X-Accel-Buffering"] = "no"
    return resp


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


@api_endpoint(["GET", "POST"])
def rules_collection(request):
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    if request.method == "GET":
        qs = EvalOnlineRule.objects.filter(scope_key=skey, is_deleted=False).order_by("-create_time")
        target_type = request.GET.get("targetType")
        target_id = _parse_int(request.GET.get("targetId"), field="targetId")
        if target_type and target_id is not None:
            qs = qs.filter(target_type=target_type, target_id=target_id)
        return [_serialize_rule(r) for r in qs]

    data = request.payload
    target_type = str(data.get("targetType") or "agent")
    target_id = _parse_int(data.get("targetId"), field="targetId")
    if target_id is None:
        raise ValidationError("缺少 targetId")
    _verify_target_access(scope, target_type, target_id)

    name = str(data.get("name") or "").strip()
    if not name or len(name) > 160:
        raise ValidationError("规则名称不能为空且不超过 160 字符")
    ev_ids = data.get("evaluatorIds") or []
    if not isinstance(ev_ids, list) or not ev_ids:
        raise ValidationError("在线规则至少绑定 1 个无参考评估器")
    eval_rows = list(
        _visible_evaluators_qs(scope).filter(id__in=ev_ids, requires_reference=False)
    )
    if not eval_rows:
        raise ValidationError("所选评估器无效或包含仅离线评估器（依赖 expected_output）")

    lf_target = str(data.get("langfuseTarget") or "observation")
    if lf_target not in {"observation", "trace"}:
        lf_target = "observation"
    extra = str(data.get("extraCondition") or "all")
    if extra not in {"all", "tool_err", "feedback"}:
        extra = "all"
    sampling = max(1, min(100, _parse_int(data.get("samplingRate"), field="samplingRate", default=15) or 15))
    f_expr, f_cfg = _build_rule_filter(skey, target_type, target_id, extra)

    rule = EvalOnlineRule.objects.create(
        scope_key=skey,
        uid=scope.uid,
        space_id=scope.space_id,
        target_type=target_type,
        target_id=target_id,
        name=name,
        langfuse_target=lf_target,
        extra_condition=extra,
        filter_expression=f_expr,
        filter_config=f_cfg,
        sampling_rate=sampling,
        evaluator_ids=[ev.id for ev in eval_rows],
        variable_mapping_override=(
            data.get("variableMappingOverride")
            if isinstance(data.get("variableMappingOverride"), dict)
            else {}
        ),
        enabled=bool(data.get("enabled", True)),
    )
    lf_ev_ids = [ev.langfuse_evaluator_id for ev in eval_rows if ev.langfuse_evaluator_id]
    if lf_ev_ids:
        rule.langfuse_rule_id = get_langfuse_client().sync_evaluation_rule(
            rule, langfuse_evaluator_ids=lf_ev_ids
        )
        if rule.langfuse_rule_id:
            rule.save(update_fields=["langfuse_rule_id"])
    return _serialize_rule(rule)


@api_endpoint(["PATCH", "DELETE"])
def rule_detail(request, rule_id):
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    rule = EvalOnlineRule.objects.filter(pk=rule_id, scope_key=skey, is_deleted=False).first()
    if rule is None:
        raise Http404("在线评估规则不存在")
    if request.method == "DELETE":
        rule.is_deleted = True
        rule.enabled = False
        rule.save(update_fields=["is_deleted", "enabled"])
        get_langfuse_client().delete_evaluation_rule(rule.langfuse_rule_id)
        return {"deleted": True, "id": rule.id}

    data = request.payload
    if "name" in data:
        rule.name = str(data["name"] or rule.name).strip()[:160]
    if "enabled" in data:
        rule.enabled = bool(data["enabled"])
    if "samplingRate" in data:
        rule.sampling_rate = max(
            1, min(100, _parse_int(data["samplingRate"], field="samplingRate", default=rule.sampling_rate) or 15)
        )
    if data.get("extraCondition") in {"all", "tool_err", "feedback"}:
        rule.extra_condition = data["extraCondition"]
        f_expr, f_cfg = _build_rule_filter(
            skey, rule.target_type, rule.target_id, rule.extra_condition
        )
        rule.filter_expression = f_expr
        rule.filter_config = f_cfg
    if "evaluatorIds" in data and isinstance(data["evaluatorIds"], list):
        eval_rows = list(
            _visible_evaluators_qs(scope).filter(
                id__in=data["evaluatorIds"], requires_reference=False
            )
        )
        if not eval_rows:
            raise ValidationError("在线规则至少保留 1 个无参考评估器")
        rule.evaluator_ids = [ev.id for ev in eval_rows]
    rule.update_time = timezone.now()
    rule.save()

    eval_rows = list(_visible_evaluators_qs(scope).filter(id__in=rule.evaluator_ids))
    lf_ev_ids = [ev.langfuse_evaluator_id for ev in eval_rows if ev.langfuse_evaluator_id]
    if lf_ev_ids:
        rule.langfuse_rule_id = get_langfuse_client().sync_evaluation_rule(
            rule, langfuse_evaluator_ids=lf_ev_ids
        )
        if rule.langfuse_rule_id:
            rule.save(update_fields=["langfuse_rule_id"])
    return _serialize_rule(rule)


@api_endpoint(["POST"])
def batch_online_eval(request):
    """Retroactive batch evaluation on historical production traces without re-calling Agent."""
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    data = request.payload
    target_type = str(data.get("targetType") or "agent")
    target_id = _parse_int(data.get("targetId"), field="targetId")
    if target_id is None:
        raise ValidationError("缺少 targetId")
    _verify_target_access(scope, target_type, target_id)
    ev = _visible_evaluators_qs(scope).filter(
        pk=str(data.get("evaluatorId") or ""), requires_reference=False
    ).first()
    if ev is None:
        raise Http404("所选无参考评估器不存在")
    limit = max(1, min(100, _parse_int(data.get("limit"), field="limit", default=20) or 20))

    lf = get_langfuse_client()
    obs_list = lf.list_observations(environment="production", limit=limit) if lf.configured else []
    matched = [
        o
        for o in obs_list
        if (o.get("metadata") or {}).get("astron_scope_key") == skey
        and str((o.get("metadata") or {}).get("agent_id") or "") == str(target_id)
    ]
    evaluated = 0
    failed = 0
    for obs in matched:
        res = async_to_sync(run_evaluator_async)(
            ev,
            scope,
            input_text=str(obs.get("input") or ""),
            output_text=str(obs.get("output") or ""),
        )
        trace_id = str(obs.get("traceId") or "")
        if trace_id and lf.configured:
            try:
                lf.create_score(
                    trace_id=trace_id,
                    observation_id=obs.get("id"),
                    name=ev.name,
                    value=res["value"],
                    data_type=ev.data_type,
                    comment=res.get("comment", ""),
                    metadata={"source": "batch_eval", "evaluator_id": ev.id},
                )
            except Exception:
                pass
        evaluated += 1
        if not res.get("passed"):
            failed += 1
    return {"matchedObservations": len(matched), "evaluated": evaluated, "failed": failed}


# ==================== 7. 审查队列与数据飞轮（Review Queue + Trace Proxy） ====================


@api_endpoint(["GET"])
def reviews_collection(request):
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    qs = EvalReviewItem.objects.filter(scope_key=skey)
    status = request.GET.get("status")
    if status and status != "all":
        qs = qs.filter(status=status)
    target_type = request.GET.get("targetType")
    target_id = _parse_int(request.GET.get("targetId"), field="targetId")
    if target_type and target_id is not None:
        qs = qs.filter(target_type=target_type, target_id=target_id)
    return [_serialize_review(rv) for rv in qs[:200]]


@api_endpoint(["POST"])
def review_resolve(request, review_id):
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    rv = EvalReviewItem.objects.filter(pk=review_id, scope_key=skey).first()
    if rv is None:
        raise Http404("审查记录不存在")
    data = request.payload
    label = str(data.get("humanLabel") or "fail").lower()
    if label not in {"pass", "fail"}:
        raise ValidationError("humanLabel 必须是 pass 或 fail")
    rv.human_label = label
    rv.human_comment = str(data.get("humanComment") or "")[:2000]
    rv.failure_category = str(data.get("failureCategory") or "")[:64]
    rv.status = "resolved"
    rv.assignee_uid = scope.uid
    rv.update_time = timezone.now()
    rv.save()

    lf = get_langfuse_client()
    if rv.langfuse_trace_id and lf.configured:
        try:
            lf.create_score(
                trace_id=rv.langfuse_trace_id,
                name="human_review",
                value=1 if label == "pass" else 0,
                data_type="BOOLEAN",
                comment=rv.human_comment or rv.failure_category,
                metadata={"reviewer_uid": scope.uid, "failure_category": rv.failure_category},
            )
        except Exception as exc:
            logger.warning("Langfuse human review score writeback skipped: %s", exc)
    return _serialize_review(rv)


@api_endpoint(["POST"])
def review_add_to_dataset(request, review_id):
    """Data Flywheel closure: convert a reviewed badcase into a Dataset Item (and optional Calibration item)."""
    scope = resolve_scope(request)
    skey = scope_key_for(scope)
    rv = EvalReviewItem.objects.filter(pk=review_id, scope_key=skey).first()
    if rv is None:
        raise Http404("审查记录不存在")
    data = request.payload
    dataset_id = str(data.get("datasetId") or "").strip()
    ds = EvalDataset.objects.filter(pk=dataset_id, scope_key=skey, is_deleted=False).first()
    if ds is None:
        raise Http404("目标数据集不存在或不属于当前空间")

    apply_redact = bool(data.get("redactPii", True))
    input_text = str(data.get("input") or rv.input_text).strip()
    expected = str(data.get("expectedOutput") or rv.expected_output).strip()
    if apply_redact:
        input_text = redact_pii(input_text)
        expected = redact_pii(expected)
    mock_resp = data.get("mockToolResponses") or {}
    if isinstance(mock_resp, str):
        try:
            mock_resp = json.loads(mock_resp) if mock_resp.strip() else {}
        except ValueError as exc:
            raise ValidationError("mockToolResponses 必须是合法 JSON") from exc

    deduplicate = bool(data.get("deduplicate", True))
    existing_item = (
        EvalDatasetItem.objects.filter(
            dataset=ds, is_deleted=False, input_text=input_text
        )
        .order_by("-update_time")
        .first()
        if deduplicate
        else None
    )
    if existing_item is not None:
        if expected:
            existing_item.expected_output = expected
        if isinstance(mock_resp, dict) and mock_resp:
            existing_item.mock_tool_responses = mock_resp
        if rv.langfuse_trace_id:
            existing_item.source_trace_id = rv.langfuse_trace_id
        existing_item.human_label = str(
            data.get("humanLabel") or ("1" if rv.human_label == "pass" else "0")
        )
        existing_item.update_time = timezone.now()
        existing_item.save()
        item = existing_item
        action = "updated"
    else:
        item = EvalDatasetItem.objects.create(
            dataset=ds,
            input_text=input_text,
            expected_output=expected,
            mock_tool_responses=mock_resp if isinstance(mock_resp, dict) else {},
            source_trace_id=rv.langfuse_trace_id,
            human_label=str(
                data.get("humanLabel") or ("1" if rv.human_label == "pass" else "0")
            ),
            tags=(
                ["from_flywheel", rv.failure_category]
                if rv.failure_category
                else ["from_flywheel"]
            ),
        )
        action = "created"
    ds.item_count = EvalDatasetItem.objects.filter(dataset=ds, is_deleted=False).count()
    ds.save(update_fields=["item_count"])

    calib_item = None
    calib_ds_id = str(data.get("calibrationDatasetId") or "").strip()
    if calib_ds_id:
        calib_ds = EvalDataset.objects.filter(
            pk=calib_ds_id, scope_key=skey, tier="Calibration", is_deleted=False
        ).first()
        if calib_ds is not None:
            calib_item = EvalDatasetItem.objects.create(
                dataset=calib_ds,
                input_text=input_text,
                expected_output=expected,
                source_trace_id=rv.langfuse_trace_id,
                human_label="1" if rv.human_label == "pass" else "0",
                metadata={"sample_output": redact_pii(rv.actual_output) if apply_redact else rv.actual_output},
            )
            calib_ds.item_count = EvalDatasetItem.objects.filter(
                dataset=calib_ds, is_deleted=False
            ).count()
            calib_ds.save(update_fields=["item_count"])

    rv.status = "added_to_dataset"
    rv.added_dataset_id = ds.id
    rv.update_time = timezone.now()
    rv.save(update_fields=["status", "added_dataset_id", "update_time"])
    return {
        "action": action,
        "deduplicated": action == "updated",
        "review": _serialize_review(rv),
        "datasetItem": _serialize_dataset_item(item),
        "calibrationItem": _serialize_dataset_item(calib_item) if calib_item else None,
    }


@api_endpoint(["GET"])
def target_traces(request, target_type, target_id):
    """List recent Langfuse traces/observations & scores for a single Agent/Workflow."""
    scope = resolve_scope(request)
    target_pk = _parse_int(target_id, field="targetId")
    _verify_target_access(scope, target_type, target_pk)
    skey = scope_key_for(scope)
    env_filter = str(request.GET.get("environment") or "").strip() or None
    lf = get_langfuse_client()
    if not lf.configured:
        return {"langfuseConfigured": False, "traces": []}

    try:
        observations = lf.list_observations(environment=env_filter, limit=100)
    except Exception as exc:
        logger.warning("List target traces failed target=%s:%s err=%s", target_type, target_pk, exc)
        return {"langfuseConfigured": True, "traces": []}

    grouped: dict[str, dict[str, Any]] = {}
    for obs in observations:
        meta = obs.get("metadata") or {}
        if meta.get("astron_scope_key") and meta.get("astron_scope_key") != skey:
            continue
        obs_target = str(
            meta.get("agent_id")
            or meta.get("bot_id")
            or meta.get("flow_id")
            or ""
        )
        if obs_target != str(target_pk):
            continue
        tid = str(obs.get("traceId") or "")
        if not tid:
            continue
        entry = grouped.setdefault(
            tid,
            {
                "traceId": tid,
                "environment": obs.get("environment") or "default",
                "version": meta.get("version_id") or obs.get("version") or "Draft",
                "startTime": obs.get("startTime") or "",
                "input": "",
                "output": "",
                "level": obs.get("level") or "DEFAULT",
                "observationCount": 0,
                "scores": [],
            },
        )
        entry["observationCount"] += 1
        if str(obs.get("level") or "").upper() == "ERROR":
            entry["level"] = "ERROR"
        if not entry["input"] and obs.get("input"):
            val = obs.get("input")
            entry["input"] = val if isinstance(val, str) else json.dumps(val, ensure_ascii=False)
        if obs.get("output") and (obs.get("name") in {"agent.run", "workflow.run"} or not entry["output"]):
            val = obs.get("output")
            entry["output"] = val if isinstance(val, str) else json.dumps(val, ensure_ascii=False)

    rows = sorted(grouped.values(), key=lambda x: str(x.get("startTime") or ""), reverse=True)[:30]
    for row in rows:
        try:
            row["scores"] = lf.list_scores(trace_id=row["traceId"], limit=20)
        except Exception:
            row["scores"] = []
    return {"langfuseConfigured": True, "traces": rows}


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
