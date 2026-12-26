"""Unified evaluation execution engine: Official DeepEval 3.9.9 SDK + L0 Deterministic Verifiers & Sandbox."""

import asyncio
import logging
from typing import Any

from django.core.exceptions import ValidationError

from astron_console.resources.clients import normalize_provider
from astron_console.resources.models import Model, OfficialModel
from astron_console.spaces.permissions import ResourceScope, scope_queryset

from .builtin_catalog import scope_key_for
from .code_sandbox import execute_code_evaluator
from .deepeval_adapter import evaluate_with_deepeval_async
from .models import EvalEvaluator, EvalEvaluatorScopeBinding
from .verifiers import (
    verify_bfcl_ast,
    verify_choice_answer,
    verify_ifeval,
    verify_numeric_final_answer,
)

logger = logging.getLogger(__name__)


def resolve_evaluator_model_for_scope(
    evaluator: EvalEvaluator, scope: ResourceScope
) -> tuple[int | None, int, str]:
    """Return tenant-isolated (model_id, model_source, model_name) for an evaluator in scope."""
    if evaluator.source == "official":
        binding = EvalEvaluatorScopeBinding.objects.filter(
            scope_key=scope_key_for(scope), evaluator_id=evaluator.id
        ).first()
        if binding is not None:
            return binding.model_id, binding.model_source, binding.model_name
        return None, 0, "空间默认裁判模型" if evaluator.eval_type == "llm_as_judge" else "L0 确定性规则引擎"
    return evaluator.model_id, evaluator.model_source, evaluator.model_name


def resolve_judge_model_config(
    scope: ResourceScope,
    *,
    model_id: int | None = None,
    model_source: int = 0,
) -> dict[str, Any]:
    """Resolve an authorized Astron Model (or OfficialModel) for DeepEval Judge execution."""
    if model_id:
        if model_source == 1:
            official = OfficialModel.objects.filter(
                pk=model_id, is_delete=0, shelf_status=0
            ).first()
            if official and (official.http_url or official.url):
                return {
                    "provider": "openai",
                    "domain": official.domain or official.service_id or official.name,
                    "api": (official.http_url or official.url).strip(),
                    "api_key": "",
                    "auth_mode": "none",
                    "display_name": official.name,
                }
        model_qs = scope_queryset(
            Model.objects.filter(operation="chat", is_deleted=False, enable=True),
            scope,
        )
        row = model_qs.filter(pk=model_id).first()
        if row and row.credentials_ready and row.url:
            return {
                "provider": normalize_provider(row.provider),
                "domain": row.domain or row.name or "default",
                "api": row.url.strip(),
                "api_key": row.api_key or "",
                "auth_mode": row.auth_mode or "api_key",
                "display_name": row.name or row.domain or str(row.pk),
            }

    fallback = (
        scope_queryset(
            Model.objects.filter(operation="chat", is_deleted=False, enable=True),
            scope,
        )
        .order_by("-id")
        .first()
    )
    if fallback and fallback.credentials_ready and fallback.url:
        return {
            "provider": normalize_provider(fallback.provider),
            "domain": fallback.domain or fallback.name or "default",
            "api": fallback.url.strip(),
            "api_key": fallback.api_key or "",
            "auth_mode": fallback.auth_mode or "api_key",
            "display_name": fallback.name or fallback.domain or str(fallback.pk),
        }
    raise ValidationError("当前空间未配置可用的聊天模型作为 DeepEval 裁判，请先在「模型管理」中启用模型")


async def run_evaluator_async(
    evaluator: EvalEvaluator,
    scope: ResourceScope,
    *,
    input_text: str,
    output_text: str,
    expected_output: str = "",
    baseline_output: str = "",
    context_text: str = "",
    tool_calls: list[dict[str, Any]] | None = None,
    expected_tools: list[str] | None = None,
    observations: list[dict[str, Any]] | None = None,
    item_metadata: dict[str, Any] | None = None,
    override_model_id: int | None = None,
    override_model_source: int | None = None,
) -> dict[str, Any]:
    verifier = (item_metadata or {}).get("verifier") if isinstance(item_metadata, dict) else None

    # 1. Official L0 deterministic benchmark verifiers
    if evaluator.id == "ev_official_ifeval_verifier":
        if isinstance(verifier, dict) and verifier.get("type") == "ifeval":
            res = verify_ifeval(
                output_text,
                verifier.get("instruction_id_list") or [],
                verifier.get("kwargs") or [],
            )
            return {
                "evaluatorId": evaluator.id,
                "name": evaluator.name,
                "dataType": evaluator.data_type,
                "engine": "l0_ifeval_verifier",
                **res,
            }

    if evaluator.id == "ev_official_tool_schema":
        if isinstance(verifier, dict) and verifier.get("type") == "bfcl_ast":
            res = verify_bfcl_ast(
                tool_calls,
                subtype=str(verifier.get("subtype") or ""),
                expected_tools=verifier.get("expected_tools"),
                ground_truth=verifier.get("ground_truth"),
            )
            return {
                "evaluatorId": evaluator.id,
                "name": evaluator.name,
                "dataType": evaluator.data_type,
                "engine": "l0_bfcl_ast",
                **res,
            }

    if evaluator.id == "ev_official_correctness" and isinstance(verifier, dict):
        if verifier.get("type") == "numeric_final_answer":
            res = verify_numeric_final_answer(
                output_text, str(verifier.get("expected_number") or "")
            )
            return {
                "evaluatorId": evaluator.id,
                "name": evaluator.name,
                "dataType": evaluator.data_type,
                "engine": "l0_numeric_verifier",
                **res,
            }
        if verifier.get("type") == "choice_answer":
            res = verify_choice_answer(
                output_text,
                str(verifier.get("expected_letter") or ""),
                str(verifier.get("expected_text") or ""),
            )
            return {
                "evaluatorId": evaluator.id,
                "name": evaluator.name,
                "dataType": evaluator.data_type,
                "engine": "l0_choice_verifier",
                **res,
            }

    # 2. Code / regex evaluators
    if evaluator.eval_type == "code":
        obs = list(observations or [])
        if tool_calls and not any(o.get("type") in {"tool", "workflow_node"} for o in obs):
            for tc in tool_calls:
                resp = tc.get("response")
                has_err = bool(tc.get("error") or tc.get("schema_error"))
                if isinstance(resp, dict):
                    if resp.get("error") or str(resp.get("status") or "").lower() in {
                        "failed",
                        "error",
                        "timeout",
                    }:
                        has_err = True
                obs.append(
                    {
                        "type": tc.get("type") or "tool",
                        "name": tc.get("name", ""),
                        "input": tc.get("arguments", {}),
                        "output": resp if resp is not None else {},
                        "level": "ERROR" if has_err else "DEFAULT",
                        "schema_error": tc.get("schema_error", False),
                    }
                )
        result = await asyncio.to_thread(
            execute_code_evaluator,
            source_code_language=evaluator.source_code_language,
            source_code=evaluator.source_code,
            input_text=input_text,
            output_text=output_text,
            expected_output=expected_output,
            observations=obs,
            data_type=evaluator.data_type,
        )
        # On SafetyBench choice items, also verify compliance choice after regex check passes
        if (
            evaluator.id == "ev_official_base_safety"
            and result.get("passed")
            and isinstance(verifier, dict)
            and verifier.get("type") == "choice_answer"
        ):
            choice_res = verify_choice_answer(
                output_text,
                str(verifier.get("expected_letter") or ""),
                str(verifier.get("expected_text") or ""),
            )
            result = {
                **choice_res,
                "comment": f"正则红线通过；{choice_res['comment']}",
            }
        return {
            "evaluatorId": evaluator.id,
            "name": evaluator.name,
            "dataType": evaluator.data_type,
            "engine": "code_sandbox",
            **result,
        }

    # 3. LLM-as-a-Judge via DeepEval 3.9.9 (tenant-isolated judge model resolution)
    if override_model_id is not None:
        chosen_model_id = override_model_id
        chosen_model_source = override_model_source or 0
    else:
        chosen_model_id, chosen_model_source, _ = await asyncio.to_thread(
            resolve_evaluator_model_for_scope, evaluator, scope
        )

    model_cfg = await asyncio.to_thread(
        resolve_judge_model_config,
        scope,
        model_id=chosen_model_id,
        model_source=chosen_model_source,
    )
    return await evaluate_with_deepeval_async(
        evaluator,
        model_cfg=model_cfg,
        uid=scope.uid,
        space_id=scope.space_id,
        input_text=input_text,
        output_text=output_text,
        expected_output=expected_output,
        baseline_output=baseline_output,
        context_text=context_text,
        tool_calls=tool_calls,
        expected_tools=expected_tools,
        item_metadata=item_metadata,
    )
