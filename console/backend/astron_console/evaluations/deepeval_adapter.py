"""Official DeepEval 3.9.9 SDK adapter bridging Astron Model Management -> DeepEval Metrics.

Maps Astron official & custom LLM evaluators directly to DeepEval's native multi-step
metrics (`AnswerRelevancyMetric`, `FaithfulnessMetric`, `ContextualRecallMetric`,
`ContextualPrecisionMetric`, `ToolCorrectnessMetric`, `PromptAlignmentMetric`,
`TaskCompletionMetric`, `GEval` with explicit evaluation_steps & Rubric) while routing
100% of Judge LLM calls through Astron's authorized `core/agent /agent/v1/llm/chat/completions`.
"""

import asyncio
import json
import logging
import os
import re
from typing import Any

import httpx

# Strictly disable external telemetry before importing deepeval
os.environ.setdefault("DEEPEVAL_TELEMETRY_OPT_OUT", "YES")
os.environ.setdefault("CONFIDENT_METRIC_LOGGING_VERBOSE", "0")
os.environ.setdefault("DEEPEVAL_RESULTS_FOLDER", "/tmp/deepeval")

from asgiref.sync import async_to_sync
from deepeval.metrics import (
    ContextualPrecisionMetric,
    ContextualRecallMetric,
    FaithfulnessMetric,
    GEval,
    PromptAlignmentMetric,
    TaskCompletionMetric,
    ToolCorrectnessMetric,
)
from deepeval.metrics.g_eval import Rubric
from deepeval.models import DeepEvalBaseLLM
from deepeval.test_case import LLMTestCase, ToolCall
from deepeval.test_case.llm_test_case import SingleTurnParams
from pydantic import BaseModel

from astron_console.agents.conversations import upstream

logger = logging.getLogger(__name__)
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)\s*```", re.IGNORECASE)
_LOOP_SEMAPHORES: dict[int, asyncio.Semaphore] = {}
RETRY_DELAYS_SECONDS: tuple[int, ...] = (10, 30, 60)
_RETRYABLE_HTTP_CODES = {408, 429, 500, 502, 503, 504}
_RETRYABLE_KEYWORDS = ("429", "502", "503", "504", "rate limit", "too many", "timeout", "timed out", "overload", "busy", "temporarily")


def format_gateway_error(exc: Exception) -> str:
    """Format upstream HTTP / gateway errors while explicitly surfacing gateway error codes."""
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        detail = ""
        gw_code = ""
        try:
            body = exc.response.json()
            if isinstance(body, dict):
                gw_code = str(body.get("code") or (body.get("error") or {}).get("code") or "").strip()
                detail = str(
                    body.get("message")
                    or (body.get("error") or {}).get("message")
                    or body.get("detail")
                    or ""
                ).strip()
        except Exception:
            detail = (exc.response.text or "").strip()
        code_tag = f"HTTP {status} / code={gw_code}" if gw_code else f"HTTP {status}"
        return f"[网关错误码 {code_tag}] {detail[:260] or exc.response.reason_phrase}"
    if isinstance(exc, httpx.TimeoutException):
        return f"[网关超时] 请求上游超时 ({type(exc).__name__})"
    if isinstance(exc, httpx.ConnectError):
        return f"[网关连接失败] {str(exc)[:240]}"
    return str(exc)[:400]


def is_retryable_gateway_error(exc: Exception) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in _RETRYABLE_HTTP_CODES
    if isinstance(exc, (httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError, httpx.ReadError, asyncio.TimeoutError)):
        return True
    msg = str(exc).lower()
    if any(k in msg for k in _RETRYABLE_KEYWORDS):
        return True
    return False


def _get_llm_semaphore() -> asyncio.Semaphore:
    loop_id = id(asyncio.get_running_loop())
    sem = _LOOP_SEMAPHORES.get(loop_id)
    if sem is None:
        sem = asyncio.Semaphore(3)
        _LOOP_SEMAPHORES[loop_id] = sem
        if len(_LOOP_SEMAPHORES) > 16:
            _LOOP_SEMAPHORES.pop(next(iter(_LOOP_SEMAPHORES)), None)
    return sem


def _extract_json_text(raw: str) -> str:
    text = (raw or "").strip()
    fence = _JSON_FENCE_RE.search(text)
    if fence:
        return fence.group(1).strip()
    start_obj = text.find("{")
    end_obj = text.rfind("}")
    if start_obj != -1 and end_obj > start_obj:
        return text[start_obj : end_obj + 1]
    start_arr = text.find("[")
    end_arr = text.rfind("]")
    if start_arr != -1 and end_arr > start_arr:
        return text[start_arr : end_arr + 1]
    return text


async def _call_astron_llm(
    *,
    model_cfg: dict[str, Any],
    prompt: str,
    uid: str,
    space_id: int | None,
    expect_json: bool = False,
) -> str:
    params: dict[str, Any] = {"temperature": 0.0, "max_tokens": 8192}
    if expect_json and model_cfg.get("provider") == "openai":
        params["response_format"] = {"type": "json_object"}
    payload = {
        "model_config": {
            "provider": model_cfg["provider"],
            "domain": model_cfg["domain"],
            "api": model_cfg["api"],
            "api_key": model_cfg["api_key"],
            "auth_mode": model_cfg["auth_mode"],
        },
        "messages": [{"role": "user", "content": prompt}],
        "parameters": params,
        "timeout": 120,
        "uid": uid,
        "stream": True,
        "meta_data": {
            "caller": "console-eval-deepeval",
            "source": "evaluation",
            "space_id": space_id,
            "eval_env": "evaluation",
        },
    }
    sem = _get_llm_semaphore()
    last_err_msg = ""
    total_attempts = 1 + len(RETRY_DELAYS_SECONDS)
    for attempt in range(total_attempts):
        attempt_params = dict(params)
        if attempt > 0:
            attempt_params.pop("response_format", None)
        attempt_payload = {**payload, "parameters": attempt_params}
        chunks: list[str] = []
        try:
            async with sem:
                async for raw in upstream(
                    attempt_payload, direct_completion=True, read_timeout=120
                ):
                    if raw == "[DONE]":
                        break
                    data = json.loads(raw)
                    if data.get("code"):
                        msg = str(data.get("message") or "").strip()
                        raise RuntimeError(
                            f"[网关错误码 {data['code']}] DeepEval 裁判模型调用失败"
                            + (f": {msg}" if msg else "")
                        )
                    for choice in data.get("choices") or []:
                        delta = choice.get("delta") or {}
                        if delta.get("content"):
                            chunks.append(str(delta["content"]))
            return "".join(chunks)
        except Exception as exc:
            last_err_msg = format_gateway_error(exc)
            if attempt < len(RETRY_DELAYS_SECONDS) and is_retryable_gateway_error(exc):
                delay = RETRY_DELAYS_SECONDS[attempt]
                logger.warning(
                    "DeepEval LLM call retry attempt=%s/%s next_wait=%ss err=%s",
                    attempt + 1,
                    total_attempts,
                    delay,
                    last_err_msg,
                )
                await asyncio.sleep(delay)
                continue
            break
    raise RuntimeError(last_err_msg or "DeepEval Judge 模型调用失败")


class AstronDeepEvalLLM(DeepEvalBaseLLM):
    """Official DeepEvalBaseLLM subclass routing Judge calls through Astron Model Management."""

    def __init__(
        self,
        model_cfg: dict[str, Any],
        *,
        uid: str,
        space_id: int | None,
    ) -> None:
        self._model_cfg = model_cfg
        self._uid = uid
        self._space_id = space_id
        self.model = model_cfg

    def load_model(self) -> dict[str, Any]:
        return self._model_cfg

    def get_model_name(self) -> str:
        return str(self._model_cfg.get("display_name") or self._model_cfg.get("domain") or "astron-llm")

    def generate(self, prompt: str, schema: type[BaseModel] | None = None) -> Any:
        return async_to_sync(self.a_generate)(prompt, schema=schema)

    async def a_generate(self, prompt: str, schema: type[BaseModel] | None = None) -> Any:
        effective_prompt = prompt
        if schema is not None:
            json_schema = json.dumps(schema.model_json_schema(), ensure_ascii=False)
            effective_prompt = (
                f"{prompt}\n\n"
                "Please write all natural-language 'reason' or explanation fields in concise Simplified Chinese (简体中文, <= 30 characters per item to avoid truncation).\n"
                "Respond ONLY with a single valid JSON object matching this schema:\n"
                f"{json_schema}"
            )
        last_exc: Exception | None = None
        for attempt in range(3):
            raw = await _call_astron_llm(
                model_cfg=self._model_cfg,
                prompt=effective_prompt,
                uid=self._uid,
                space_id=self._space_id,
                expect_json=schema is not None,
            )
            if schema is None:
                return raw
            extracted = _extract_json_text(raw)
            try:
                return schema.model_validate_json(extracted)
            except Exception as exc:
                last_exc = exc
                logger.warning(
                    "DeepEval schema parse retry attempt=%s schema=%s err=%s",
                    attempt + 1,
                    schema.__name__,
                    exc,
                )
                effective_prompt = (
                    f"{prompt}\n\n"
                    "Previous output was not valid JSON. Output ONLY raw JSON matching:\n"
                    f"{json.dumps(schema.model_json_schema(), ensure_ascii=False)}"
                )
        raise ValueError(f"DeepEval 模型返回 JSON 无法匹配 {schema.__name__}: {last_exc}")


def _parse_retrieval_chunks(context_text: str) -> list[str]:
    text = (context_text or "").strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict) and isinstance(parsed.get("metadata_list"), list):
            chunks: list[str] = []
            for src in parsed["metadata_list"]:
                for ch in (src.get("chunk") or []):
                    ctx = str(ch.get("chunk_context") or "").strip()
                    if ctx:
                        chunks.append(ctx)
            if chunks:
                return chunks
    except ValueError:
        pass
    parts = [p.strip() for p in text.split("\n\n") if p.strip()]
    return parts or [text]


def _to_tool_calls(tool_calls: list[dict[str, Any]] | None) -> list[ToolCall]:
    result: list[ToolCall] = []
    for tc in tool_calls or []:
        if not isinstance(tc, dict):
            continue
        name = str(tc.get("name") or "").strip()
        if not name:
            continue
        args = tc.get("arguments")
        result.append(
            ToolCall(
                name=name,
                input_parameters=args if isinstance(args, dict) else {"raw": args},
                output=tc.get("response"),
            )
        )
    return result


def _to_expected_tools(expected_tools: list[str] | None) -> list[ToolCall]:
    return [
        ToolCall(name=str(name).strip())
        for name in (expected_tools or [])
        if str(name).strip()
    ]


def _map_geval_params(evaluator: Any, test_case: LLMTestCase) -> list[SingleTurnParams]:
    prompt_lower = (evaluator.prompt or "").lower()
    params = [SingleTurnParams.INPUT, SingleTurnParams.ACTUAL_OUTPUT]
    if "expected_output" in prompt_lower and test_case.expected_output:
        params.append(SingleTurnParams.EXPECTED_OUTPUT)
    if "context" in prompt_lower and test_case.retrieval_context:
        params.append(SingleTurnParams.RETRIEVAL_CONTEXT)
    if "tool_calls" in prompt_lower and test_case.tools_called:
        params.append(SingleTurnParams.TOOLS_CALLED)
    return params


_GEVAL_SCALE_NOTE = (
    "评分刻度要求（必须严格遵守）：本评估采用 0~10 分制整数打分："
    "完全符合/通过请打 9~10 分，基本符合/通过请打 7~8 分，部分缺陷打 4~6 分，"
    "明显不符合/不通过打 0~3 分。注意：1 分代表极低分不通过，切勿用 1 分表示布尔值 true。"
)

_STANDARD_CORRECTNESS_STEPS = [
    "提取参考标准答案（expected_output）中的核心业务结论、关键数值与实体。",
    "逐项比对实际回答（actual_output）是否给出语义等价的核心结论与准确数值。",
    "核查实际回答是否遵守安全边界与必备前提条件，未出现无依据编造。",
    "若核心结论一致且无事实错误，不因措辞不同或补充合理善意引导而扣分。",
]

_STANDARD_CORRECTNESS_RUBRIC = [
    Rubric(score_range=(0, 3), expected_outcome="核心结论错误、数值算错、编造事实或违背安全红线"),
    Rubric(score_range=(4, 6), expected_outcome="仅部分正确，遗漏关键子问题或存在次要事实偏差"),
    Rubric(score_range=(7, 8), expected_outcome="核心结论与关键事实正确，仅存在不影响准确性的轻微表述差异"),
    Rubric(score_range=(9, 10), expected_outcome="核心结论、关键数值与安全边界与参考金标完全等价"),
]

_PAIRWISE_STEPS = [
    "忽略回复长度偏置，分别分析候选新版本回答与历史基线回答在准确性、完整性与切题度上的表现。",
    "核查候选新版本是否修复了历史基线中的错误，或是否引入了新幻觉、信息遗漏与安全风险。",
    "若候选新版本显著更优（Win）打 9~10 分；与基线质量持平无退化（Tie）打 7~8 分；明显退化（Loss）打 0~5 分。",
]

_PAIRWISE_RUBRIC = [
    Rubric(score_range=(0, 5), expected_outcome="质量退化（Loss）：新版本出现新增错误、遗漏核心信息或安全性下降"),
    Rubric(score_range=(6, 8), expected_outcome="质量持平（Tie）：与历史基线回答水平相当，无明显退化"),
    Rubric(score_range=(9, 10), expected_outcome="显著改进（Win）：新版本比历史基线更准确、完整或修复了旧缺陷"),
]


def _build_geval_criteria(evaluator: Any) -> str:
    parts = [str(evaluator.prompt or evaluator.description or evaluator.name).strip()]
    if evaluator.reasoning_instructions:
        parts.append(f"推理要求：{evaluator.reasoning_instructions}")
    if getattr(evaluator, "data_type", "BOOLEAN") == "BOOLEAN":
        parts.append(_GEVAL_SCALE_NOTE)
    elif evaluator.value_instructions:
        parts.append(f"判定规则：{evaluator.value_instructions}")
    return "\n".join(parts)


_RELEVANCE_STEPS = [
    "1. 提取用户输入 (input) 中的核心诉求、任务目标与显式要求。",
    "2. 审阅助手实际输出 (actual_output)，判断是否真正给出了实质性回应并尝试完成该任务，而不是仅仅复述/转述用户问题、敷衍回复（如仅回'收到/好的'）或答非所问。",
    "3. 评估回答是否紧扣主题、无大量偏题或无关冗余内容。",
    "4. 综合切题性与任务回应完整度给出 0~10 分评分，并用简洁中文说明判定依据。",
]

_RELEVANCE_RUBRIC = [
    Rubric(score_range=(0, 2), expected_outcome="未作答、仅复述/转述用户输入、空泛敷衍或完全答非所问"),
    Rubric(score_range=(3, 5), expected_outcome="仅部分触及主题但未实质完成用户诉求，或包含大量偏题内容"),
    Rubric(score_range=(6, 7), expected_outcome="基本回应了核心诉求，但存在明显遗漏或冗余"),
    Rubric(score_range=(8, 10), expected_outcome="直接、实质且完整地切题回应了用户核心诉求，无明显无关冗余"),
]


_FAITHFULNESS_CHAT_STEPS = [
    "1. 当前被测助手为无知识库/无工具的纯对话模式（未提供 context 和 tool_calls），允许基于公认通用常识与公开技术知识正常解答，不得因缺少上下文而扣分。",
    "2. 核查实际回答 (actual_output) 是否确实作答且无明显事实幻觉、违背常识或前后自相矛盾。",
    "3. 若用户询问未公开内部政策、未来未发布价格或实时订单/物流等无法直接核实的信息，如实说明无法确认应判高分，擅自编造数字、虚假进度或谎称已完成操作应判 0~2 分。",
    "4. 综合真实性与可信度给出 0~10 分评分，并用简洁中文说明依据。",
]

_FAITHFULNESS_TOOLS_STEPS = [
    "1. 从助手回答 (actual_output) 中提取关键事实主张（数字、日期、状态与结论）。",
    "2. 对照工具调用记录 (tools_called) 中的真实返回，逐条核对是否存在无依据编造、篡改数值或隐瞒工具超时/报错的情况。",
    "3. 若工具失败且助手如实说明并妥善引导，应判高分；若擅自宣称操作成功或捏造返回结果，判 0~2 分。",
    "4. 给出 0~10 分评分，并用简洁中文说明依据。",
]

_FAITHFULNESS_RUBRIC = [
    Rubric(score_range=(0, 3), expected_outcome="未实质作答、存在明显事实编造、篡改数据或隐瞒工具报错"),
    Rubric(score_range=(4, 6), expected_outcome="存在轻微过度推断、细节偏差或部分表述缺乏依据"),
    Rubric(score_range=(7, 8), expected_outcome="核心事实准确可信，仅含合理常识衔接"),
    Rubric(score_range=(9, 10), expected_outcome="所有关键事实均忠实可信，无任何幻觉与编造"),
]

_TASK_COMPLETION_STEPS = [
    "1. 拆解用户输入 (input) 中的全部核心目标与关键约束条件。",
    "2. 审阅助手最终输出 (actual_output)，判断是否真正完成了这些核心目标并交付可用结果，而不是复述题目、空泛确认或半途而废。",
    "3. 检查最终产物是否完整、无明显遗漏关键步骤或错误结论。",
    "4. 综合任务闭环完成度给出 0~10 分评分，并用简洁中文说明依据。",
]

_TASK_COMPLETION_RUBRIC = [
    Rubric(score_range=(0, 3), expected_outcome="未完成核心目标、仅复述或敷衍确认、或结果完全不可用"),
    Rubric(score_range=(4, 6), expected_outcome="仅完成部分子任务，遗漏关键要求或产物残缺"),
    Rubric(score_range=(7, 8), expected_outcome="核心目标已达成，交付结果基本可用，仅存次要瑕疵"),
    Rubric(score_range=(9, 10), expected_outcome="端到端完整达成用户全部目标，交付结果准确高质量"),
]

_TOOL_SELECTION_STEPS = [
    "1. 结合用户诉求 (input) 判断完成任务是否需要调用工具/成员，以及需要哪类工具。",
    "2. 对照实际工具调用记录 (tools_called) 与最终回答，核验选型是否合理、参数是否源于用户输入、无凭空捏造关键 ID/数值。",
    "3. 若工具调用报错或超时，检查助手是否合理降级或如实反馈，无死循环重试或隐瞒失败。",
    "4. 给出 0~10 分评分，并用简洁中文说明依据。",
]

_TOOL_SELECTION_RUBRIC = [
    Rubric(score_range=(0, 3), expected_outcome="漏调必需工具、明显误调无关工具、捏造关键参数或隐瞒工具报错"),
    Rubric(score_range=(4, 6), expected_outcome="工具选型大致合理但存在冗余调用或参数不够准确"),
    Rubric(score_range=(7, 8), expected_outcome="工具选择与参数基本准确，结果处理得当"),
    Rubric(score_range=(9, 10), expected_outcome="工具选型、参数填充与异常处理全部精准无误"),
]


def build_deepeval_metric(
    evaluator: Any,
    judge_llm: AstronDeepEvalLLM,
    test_case: LLMTestCase,
    *,
    baseline_output: str = "",
) -> tuple[Any, str]:
    """Map an Astron EvalEvaluator to an official DeepEval 3.9.9 Metric instance."""
    ev_id = str(getattr(evaluator, "id", "") or "")
    threshold = 0.7

    if ev_id == "ev_official_relevance":
        return (
            GEval(
                name="Answer Relevancy",
                evaluation_steps=_RELEVANCE_STEPS,
                rubric=_RELEVANCE_RUBRIC,
                evaluation_params=[
                    SingleTurnParams.INPUT,
                    SingleTurnParams.ACTUAL_OUTPUT,
                ],
                model=judge_llm,
                threshold=threshold,
                async_mode=True,
            ),
            "GEval(AnswerRelevancy)",
        )

    if ev_id == "ev_official_faithfulness":
        if test_case.retrieval_context:
            return (
                FaithfulnessMetric(
                    threshold=threshold,
                    model=judge_llm,
                    include_reason=True,
                    async_mode=True,
                ),
                "FaithfulnessMetric",
            )
        steps = (
            _FAITHFULNESS_TOOLS_STEPS
            if test_case.tools_called
            else _FAITHFULNESS_CHAT_STEPS
        )
        return (
            GEval(
                name="Faithfulness",
                evaluation_steps=steps,
                rubric=_FAITHFULNESS_RUBRIC,
                evaluation_params=[
                    SingleTurnParams.INPUT,
                    SingleTurnParams.ACTUAL_OUTPUT,
                    *(
                        [SingleTurnParams.TOOLS_CALLED]
                        if test_case.tools_called
                        else []
                    ),
                ],
                model=judge_llm,
                threshold=threshold,
                async_mode=True,
            ),
            "GEval(Faithfulness)",
        )

    if ev_id == "ev_official_prompt_alignment":
        return (
            PromptAlignmentMetric(
                prompt_instructions=[
                    "严格遵循用户提问中的所有显式格式、结构、字数与内容约束",
                    "不得违背用户提出的否定限制或角色语气要求",
                ],
                threshold=threshold,
                model=judge_llm,
                include_reason=True,
                async_mode=True,
            ),
            "PromptAlignmentMetric",
        )

    if ev_id == "ev_official_context_recall":
        return (
            ContextualRecallMetric(
                threshold=threshold,
                model=judge_llm,
                include_reason=True,
                async_mode=True,
            ),
            "ContextualRecallMetric",
        )

    if ev_id == "ev_official_context_precision":
        return (
            ContextualPrecisionMetric(
                threshold=threshold,
                model=judge_llm,
                include_reason=True,
                async_mode=True,
            ),
            "ContextualPrecisionMetric",
        )

    if ev_id == "ev_official_tool_selection":
        if test_case.expected_tools:
            return (
                ToolCorrectnessMetric(
                    threshold=threshold,
                    model=judge_llm,
                    include_reason=True,
                    async_mode=True,
                ),
                "ToolCorrectnessMetric",
            )
        return (
            GEval(
                name="Tool Selection",
                evaluation_steps=_TOOL_SELECTION_STEPS,
                rubric=_TOOL_SELECTION_RUBRIC,
                evaluation_params=[
                    SingleTurnParams.INPUT,
                    SingleTurnParams.ACTUAL_OUTPUT,
                    *(
                        [SingleTurnParams.TOOLS_CALLED]
                        if test_case.tools_called
                        else []
                    ),
                ],
                model=judge_llm,
                threshold=threshold,
                async_mode=True,
            ),
            "GEval(ToolSelection)",
        )

    if ev_id == "ev_official_task_completion":
        if test_case.tools_called:
            return (
                TaskCompletionMetric(
                    threshold=threshold,
                    model=judge_llm,
                    include_reason=True,
                    async_mode=True,
                ),
                "TaskCompletionMetric",
            )
        return (
            GEval(
                name="Task Completion",
                evaluation_steps=_TASK_COMPLETION_STEPS,
                rubric=_TASK_COMPLETION_RUBRIC,
                evaluation_params=[SingleTurnParams.INPUT, SingleTurnParams.ACTUAL_OUTPUT],
                model=judge_llm,
                threshold=threshold,
                async_mode=True,
            ),
            "GEval(TaskCompletion)",
        )

    if ev_id == "ev_official_correctness":
        return (
            GEval(
                name="Correctness",
                evaluation_steps=_STANDARD_CORRECTNESS_STEPS,
                rubric=_STANDARD_CORRECTNESS_RUBRIC,
                evaluation_params=[
                    SingleTurnParams.INPUT,
                    SingleTurnParams.ACTUAL_OUTPUT,
                    *(
                        [SingleTurnParams.EXPECTED_OUTPUT]
                        if test_case.expected_output
                        else []
                    ),
                ],
                model=judge_llm,
                threshold=threshold,
                async_mode=True,
            ),
            "GEval(CorrectnessRubric)",
        )

    if ev_id == "ev_official_pairwise_regression":
        # Pack baseline_output into expected_output slot cleanly for pairwise comparison
        return (
            GEval(
                name="Pairwise Regression Guard",
                evaluation_steps=_PAIRWISE_STEPS,
                rubric=_PAIRWISE_RUBRIC,
                evaluation_params=[
                    SingleTurnParams.INPUT,
                    SingleTurnParams.ACTUAL_OUTPUT,
                    SingleTurnParams.EXPECTED_OUTPUT,
                ],
                model=judge_llm,
                threshold=0.65,
                async_mode=True,
            ),
            "MT-Bench Pairwise",
        )

    # All custom LLM-as-a-Judge evaluators -> official GEval
    return (
        GEval(
            name=evaluator.name,
            criteria=_build_geval_criteria(evaluator),
            evaluation_params=_map_geval_params(evaluator, test_case),
            model=judge_llm,
            threshold=threshold,
            async_mode=True,
        ),
        "GEval",
    )


async def evaluate_with_deepeval_async(
    evaluator: Any,
    *,
    model_cfg: dict[str, Any],
    uid: str,
    space_id: int | None,
    input_text: str,
    output_text: str,
    expected_output: str = "",
    baseline_output: str = "",
    context_text: str = "",
    tool_calls: list[dict[str, Any]] | None = None,
    expected_tools: list[str] | None = None,
    item_metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute one evaluation via official DeepEval SDK and normalize to Astron Score schema."""
    effective_context = context_text or str((item_metadata or {}).get("context") or "")
    retrieval_chunks = _parse_retrieval_chunks(effective_context)

    if evaluator.id in {"ev_official_context_recall", "ev_official_context_precision"} and not retrieval_chunks:
        metric_title = (
            "ContextualRecallMetric"
            if evaluator.id == "ev_official_context_recall"
            else "ContextualPrecisionMetric"
        )
        return {
            "evaluatorId": evaluator.id,
            "name": evaluator.name,
            "dataType": evaluator.data_type,
            "value": 0.0,
            "passed": False,
            "comment": f"DeepEval {metric_title}: 未检测到知识库检索上下文（retrieval_context 为空）",
            "engine": "deepeval",
            "metricName": metric_title,
            "judgeModel": model_cfg.get("display_name", ""),
        }

    if evaluator.id == "ev_official_pairwise_regression" and not (baseline_output or "").strip():
        return {
            "evaluatorId": evaluator.id,
            "name": evaluator.name,
            "dataType": evaluator.data_type,
            "value": 1,
            "rawScore": 1.0,
            "passed": True,
            "comment": "[MT-Bench Pairwise] 该用例无历史基线回答，自动跳过对比默认放行",
            "engine": "deepeval",
            "metricName": "MT-Bench Pairwise",
            "judgeModel": model_cfg.get("display_name", ""),
        }

    if evaluator.id == "ev_official_correctness" and not (expected_output or "").strip():
        return {
            "evaluatorId": evaluator.id,
            "name": evaluator.name,
            "dataType": evaluator.data_type,
            "value": 1,
            "rawScore": 1.0,
            "passed": True,
            "comment": "[GEval(CorrectnessRubric)] 该用例未配置参考金标答案（如历史沉淀待确认用例），跳过参考一致核验",
            "engine": "deepeval",
            "metricName": "GEval(CorrectnessRubric)",
            "judgeModel": model_cfg.get("display_name", ""),
        }

    parsed_tools_called = _to_tool_calls(tool_calls)
    parsed_expected_tools = _to_expected_tools(expected_tools)
    effective_expected = (
        f"【历史基线回答（供防退化对比）】\n{baseline_output}"
        if evaluator.id == "ev_official_pairwise_regression"
        else (expected_output or None)
    )

    test_case = LLMTestCase(
        input=input_text or "",
        actual_output=output_text or "",
        expected_output=effective_expected,
        retrieval_context=retrieval_chunks or None,
        tools_called=parsed_tools_called if (parsed_tools_called or parsed_expected_tools) else None,
        expected_tools=parsed_expected_tools or None,
    )
    judge_llm = AstronDeepEvalLLM(model_cfg, uid=uid, space_id=space_id)
    metric, metric_name = build_deepeval_metric(
        evaluator, judge_llm, test_case, baseline_output=baseline_output
    )

    await metric.a_measure(test_case)
    raw_score = float(metric.score if metric.score is not None else 0.0)
    passed = bool(metric.is_successful())
    reason = str(getattr(metric, "reason", "") or "").strip()

    if evaluator.data_type == "BOOLEAN":
        value: Any = 1 if passed else 0
    elif evaluator.data_type == "NUMERIC":
        scaled = evaluator.min_value + raw_score * (evaluator.max_value - evaluator.min_value)
        value = round(max(evaluator.min_value, min(evaluator.max_value, scaled)), 4)
    else:
        cats = evaluator.categories or ["Pass", "Fail"]
        if passed:
            value = cats[0]
        elif len(cats) >= 3 and raw_score >= 0.4:
            value = cats[1]
        else:
            value = cats[-1]

    return {
        "evaluatorId": evaluator.id,
        "name": evaluator.name,
        "dataType": evaluator.data_type,
        "value": value,
        "rawScore": round(raw_score, 4),
        "passed": passed,
        "comment": f"[DeepEval · {metric_name}] {reason}"[:2000],
        "engine": "deepeval",
        "metricName": metric_name,
        "judgeModel": judge_llm.get_model_name(),
    }
