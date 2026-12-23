"""Unified evaluation execution engine: LLM-as-a-Judge + Code Sandbox + Calibration."""

import asyncio
import json
import logging
import re
from typing import Any

from asgiref.sync import sync_to_async
from django.conf import settings
from django.core.exceptions import ValidationError

from astron_console.agents.conversations import upstream
from astron_console.resources.clients import normalize_provider
from astron_console.resources.models import Model, OfficialModel
from astron_console.spaces.permissions import ResourceScope, scope_queryset

from .code_sandbox import execute_code_evaluator
from .models import EvalDataset, EvalDatasetItem, EvalEvaluator

logger = logging.getLogger(__name__)
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", re.IGNORECASE)
_JSON_OBJ_RE = re.compile(r"\{[\s\S]*\}")


def render_prompt_template(template: str, variables: dict[str, Any]) -> str:
    rendered = template or ""
    for key, val in variables.items():
        text_val = val if isinstance(val, str) else json.dumps(val, ensure_ascii=False)
        rendered = re.sub(
            r"\{\{\s*" + re.escape(key) + r"\s*\}\}",
            lambda _m, v=text_val: v,
            rendered,
        )
    return rendered


def resolve_judge_model_config(
    scope: ResourceScope,
    *,
    model_id: int | None = None,
    model_source: int = 0,
) -> dict[str, Any]:
    """Resolve an authorized Astron Model (or OfficialModel) for LLM-as-a-Judge."""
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

    # Fallback: first enabled chat model in current scope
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
    raise ValidationError("当前空间未配置可用的聊天模型作为 Judge 裁判，请先在「模型管理」中启用模型")


def parse_judge_json(raw_text: str, evaluator: EvalEvaluator) -> dict[str, Any]:
    text = (raw_text or "").strip()
    candidate = None
    fence = _JSON_FENCE_RE.search(text)
    if fence:
        candidate = fence.group(1)
    else:
        obj = _JSON_OBJ_RE.search(text)
        if obj:
            candidate = obj.group(0)

    parsed: dict[str, Any] = {}
    if candidate:
        try:
            loaded = json.loads(candidate)
            if isinstance(loaded, dict):
                parsed = loaded
        except ValueError:
            parsed = {}

    evidence = str(parsed.get("evidence") or "")
    reasoning = str(parsed.get("reasoning") or parsed.get("comment") or text[:800])
    comment = f"{evidence} | {reasoning}".strip(" |") if evidence else reasoning
    raw_score = parsed.get("score", parsed.get("value"))

    if evaluator.data_type == "BOOLEAN":
        if isinstance(raw_score, bool):
            val = 1 if raw_score else 0
        elif isinstance(raw_score, (int, float)):
            val = 1 if float(raw_score) >= 0.5 else 0
        elif isinstance(raw_score, str):
            val = 1 if raw_score.strip().lower() in {"1", "true", "pass", "yes"} else 0
        else:
            val = 1 if re.search(r"\bpass\b|通过|\"score\"\s*:\s*1", text, re.IGNORECASE) else 0
        return {"value": val, "passed": val == 1, "comment": comment[:2000], "raw": text[:2000]}

    if evaluator.data_type == "NUMERIC":
        try:
            val_f = float(raw_score)
        except (TypeError, ValueError):
            num_m = re.search(r"0\.\d+|1\.0|1|0", text)
            val_f = float(num_m.group(0)) if num_m else 0.0
        val_f = max(evaluator.min_value, min(evaluator.max_value, val_f))
        span = max(1e-6, evaluator.max_value - evaluator.min_value)
        passed = ((val_f - evaluator.min_value) / span) >= 0.7
        return {
            "value": round(val_f, 4),
            "passed": passed,
            "comment": comment[:2000],
            "raw": text[:2000],
        }

    categories = evaluator.categories or ["Pass", "Fail"]
    sval = str(raw_score or "").strip()
    if sval not in categories:
        for cat in categories:
            if cat.lower() in text.lower():
                sval = cat
                break
        else:
            sval = categories[-1]
    passed = sval.lower() in {"pass", "1", "true", "优", "良"} or sval == categories[0]
    return {"value": sval, "passed": passed, "comment": comment[:2000], "raw": text[:2000]}


async def invoke_llm_judge_async(
    *,
    model_cfg: dict[str, Any],
    system_prompt: str,
    user_prompt: str,
    uid: str,
    space_id: int | None,
) -> str:
    payload = {
        "model_config": {
            "provider": model_cfg["provider"],
            "domain": model_cfg["domain"],
            "api": model_cfg["api"],
            "api_key": model_cfg["api_key"],
            "auth_mode": model_cfg["auth_mode"],
        },
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "parameters": {"temperature": 0.0, "max_tokens": 1024},
        "timeout": 90,
        "uid": uid,
        "stream": True,
        "meta_data": {
            "caller": "console-eval-judge",
            "source": "evaluation",
            "space_id": space_id,
            "eval_env": "evaluation",
        },
    }
    chunks: list[str] = []
    async for raw in upstream(payload, direct_completion=True, read_timeout=90):
        if raw == "[DONE]":
            break
        data = json.loads(raw)
        if data.get("code"):
            raise RuntimeError(f"Judge 模型调用失败 (code={data['code']})")
        for choice in data.get("choices") or []:
            delta = choice.get("delta") or {}
            if delta.get("content"):
                chunks.append(str(delta["content"]))
    return "".join(chunks)


def _build_judge_system_prompt(evaluator: EvalEvaluator) -> str:
    if evaluator.data_type == "BOOLEAN":
        score_spec = "score 必须是整数 1 (Pass) 或 0 (Fail)"
    elif evaluator.data_type == "NUMERIC":
        score_spec = f"score 必须是 {evaluator.min_value} 到 {evaluator.max_value} 之间的数值"
    else:
        cats = ", ".join(evaluator.categories or ["Pass", "Fail"])
        score_spec = f"score 必须是以下分类之一: [{cats}]"
    reasoning_instr = (
        evaluator.reasoning_instructions
        or "先引用上下文与工具返回中的客观证据写出 reasoning，再输出最终 score"
    )
    value_instr = evaluator.value_instructions or score_spec
    return (
        "你是 Astron Agent 评测中心的专业 LLM-as-a-Judge 裁判。\n"
        "请严格按照用户的评分标准进行客观打分，禁止受回复长度或华丽措辞影响。\n"
        f"推理要求：{reasoning_instr}\n"
        f"分值要求：{value_instr}（{score_spec}）\n"
        '请只输出一个合法 JSON 对象，格式为：{"evidence": "...", "reasoning": "...", "score": ...}'
    )


async def run_evaluator_async(
    evaluator: EvalEvaluator,
    scope: ResourceScope,
    *,
    input_text: str,
    output_text: str,
    expected_output: str = "",
    context_text: str = "",
    tool_calls: list[dict[str, Any]] | None = None,
    observations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if evaluator.eval_type == "code":
        obs = list(observations or [])
        if tool_calls and not any(o.get("type") == "tool" for o in obs):
            for tc in tool_calls:
                obs.append(
                    {
                        "type": "tool",
                        "name": tc.get("name", ""),
                        "input": tc.get("arguments", {}),
                        "output": tc.get("response", {}),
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
        return {
            "evaluatorId": evaluator.id,
            "name": evaluator.name,
            "dataType": evaluator.data_type,
            **result,
        }

    model_cfg = await asyncio.to_thread(
        resolve_judge_model_config,
        scope,
        model_id=evaluator.model_id,
        model_source=evaluator.model_source,
    )
    user_prompt = render_prompt_template(
        evaluator.prompt,
        {
            "input": input_text,
            "output": output_text,
            "expected_output": expected_output,
            "context": context_text,
            "tool_calls": tool_calls or [],
        },
    )
    raw_text = await invoke_llm_judge_async(
        model_cfg=model_cfg,
        system_prompt=_build_judge_system_prompt(evaluator),
        user_prompt=user_prompt,
        uid=scope.uid,
        space_id=scope.space_id,
    )
    parsed = parse_judge_json(raw_text, evaluator)
    return {
        "evaluatorId": evaluator.id,
        "name": evaluator.name,
        "dataType": evaluator.data_type,
        "judgeModel": model_cfg["display_name"],
        **parsed,
    }


def compute_binary_kappa(pairs: list[tuple[bool, bool]]) -> dict[str, Any]:
    """Compute Cohen's Kappa, Precision, Recall and 2x2 confusion matrix."""
    tp = fp = fn = tn = 0
    for human_pass, judge_pass in pairs:
        if human_pass and judge_pass:
            tp += 1
        elif not human_pass and judge_pass:
            fn += 1  # Judge too lenient (human=Fail, judge=Pass -> missed badcase)
        elif human_pass and not judge_pass:
            fp += 1  # Judge too strict (human=Pass, judge=Fail -> false alarm)
        else:
            tn += 1
    total = tp + fp + fn + tn
    if total == 0:
        return {
            "kappa": 0.0,
            "precision": 0.0,
            "recall": 0.0,
            "accuracy": 0.0,
            "matrix": {"tp": 0, "fp": 0, "fn": 0, "tn": 0},
            "sampleCount": 0,
        }
    po = (tp + tn) / total
    p_human_yes = (tp + fp) / total
    p_judge_yes = (tp + fn) / total
    p_human_no = (fn + tn) / total
    p_judge_no = (fp + tn) / total
    pe = (p_human_yes * p_judge_yes) + (p_human_no * p_judge_no)
    kappa = 1.0 if abs(1.0 - pe) < 1e-9 else (po - pe) / (1.0 - pe)
    precision = tp / (tp + fp) if (tp + fp) > 0 else 1.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 1.0
    return {
        "kappa": round(max(-1.0, min(1.0, kappa)), 4),
        "precision": round(precision * 100.0, 1),
        "recall": round(recall * 100.0, 1),
        "accuracy": round(po * 100.0, 1),
        "matrix": {"tp": tp, "fp": fp, "fn": fn, "tn": tn},
        "sampleCount": total,
    }


async def calibrate_evaluator_async(
    evaluator: EvalEvaluator,
    dataset: EvalDataset,
    scope: ResourceScope,
) -> dict[str, Any]:
    """Run evaluator against a Calibration dataset and measure human-judge alignment."""
    items = await sync_to_async(
        lambda: list(EvalDatasetItem.objects.filter(dataset=dataset, is_deleted=False)[:100])
    )()
    if not items:
        raise ValidationError("所选校准集为空，请先在「数据集库」中添加带人工终审金标的样本")

    pairs: list[tuple[bool, bool]] = []
    disagreements: list[dict[str, Any]] = []
    semaphore = asyncio.Semaphore(getattr(settings, "EVALUATION_WORKER_CONCURRENCY", 4))

    async def _eval_one(item: EvalDatasetItem) -> tuple[EvalDatasetItem, dict[str, Any]]:
        async with semaphore:
            res = await run_evaluator_async(
                evaluator,
                scope,
                input_text=item.input_text,
                output_text=item.metadata.get("sample_output") or item.input_text,
                expected_output=item.expected_output,
                context_text=str(item.metadata.get("context") or ""),
                tool_calls=item.metadata.get("tool_calls") or [],
            )
            return item, res

    results = await asyncio.gather(*(_eval_one(it) for it in items))
    for item, res in results:
        raw_label = str(item.human_label or "").strip().lower()
        if raw_label in {"1", "true", "pass", "yes"}:
            human_pass = True
        elif raw_label in {"0", "false", "fail", "no"}:
            human_pass = False
        else:
            human_pass = "fail" not in (item.expected_output or "").lower()
        judge_pass = bool(res.get("passed"))
        pairs.append((human_pass, judge_pass))
        if human_pass != judge_pass:
            disagreements.append(
                {
                    "itemId": item.id,
                    "input": item.input_text[:240],
                    "humanLabel": "Pass" if human_pass else "Fail",
                    "judgeLabel": "Pass" if judge_pass else "Fail",
                    "judgeReason": res.get("comment", ""),
                    "expectedHint": item.expected_output[:240],
                }
            )

    summary = compute_binary_kappa(pairs)
    summary["datasetId"] = dataset.id
    summary["datasetName"] = dataset.name
    summary["gateReady"] = summary["kappa"] >= 0.75
    summary["disagreements"] = disagreements[:20]
    return summary
