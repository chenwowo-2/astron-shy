"""Isolated, AST-validated execution sandbox for Code & Regex evaluators.

Live Langfuse deployments without LANGFUSE_CODE_EVAL_DISPATCHER do not run
`type: code` evaluators inside langfuse-worker. This module executes Python
and regex-rule evaluators deterministically in an isolated subprocess with a
hard timeout, AST denylist, and structured JSON output contract.
"""

import ast
import json
import logging
import re
import subprocess
import sys
from typing import Any

from django.conf import settings

logger = logging.getLogger(__name__)

_FORBIDDEN_IMPORTS = frozenset(
    {
        "os",
        "sys",
        "subprocess",
        "socket",
        "shutil",
        "pathlib",
        "ctypes",
        "importlib",
        "multiprocessing",
        "threading",
        "http",
        "urllib",
        "requests",
        "httpx",
        "pickle",
        "marshal",
        "signal",
        "resource",
        "builtins",
        "pty",
        "fcntl",
    }
)
_FORBIDDEN_CALLS = frozenset(
    {
        "__import__",
        "eval",
        "exec",
        "compile",
        "open",
        "input",
        "globals",
        "locals",
        "vars",
        "getattr",
        "setattr",
        "delattr",
        "breakpoint",
    }
)
_FORBIDDEN_ATTRS = frozenset(
    {
        "__subclasses__",
        "__bases__",
        "__mro__",
        "__globals__",
        "__code__",
        "__builtins__",
        "__import__",
        "__class__",
        "__dict__",
    }
)

_SUBPROCESS_HARNESS = r"""
import json, math, re, sys

SAFE_BUILTINS = {
    "abs": abs, "all": all, "any": any, "bool": bool, "dict": dict,
    "enumerate": enumerate, "filter": filter, "float": float, "int": int,
    "isinstance": isinstance, "len": len, "list": list, "map": map,
    "max": max, "min": min, "range": range, "round": round, "set": set,
    "sorted": sorted, "str": str, "sum": sum, "tuple": tuple, "zip": zip,
    "True": True, "False": False, "None": None,
}

def main():
    payload = json.loads(sys.stdin.read())
    code = payload["source_code"]
    ns = {"__builtins__": SAFE_BUILTINS, "json": json, "re": re, "math": math}
    exec(compile(code, "<evaluator>", "exec"), ns, ns)
    fn = ns.get("evaluate")
    if not callable(fn):
        raise ValueError("Python 评估器必须定义 evaluate(input, output, expected_output=None, observations=None) 函数")
    result = fn(
        payload.get("input", ""),
        payload.get("output", ""),
        payload.get("expected_output"),
        payload.get("observations") or [],
    )
    if not isinstance(result, dict) or "value" not in result:
        raise ValueError("evaluate() 必须返回包含 'value' 键的字典，例如 {'value': 1, 'comment': '...'}")
    out = {
        "value": result["value"],
        "comment": str(result.get("comment", ""))[:2000],
    }
    sys.stdout.write(json.dumps(out, ensure_ascii=False))

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        sys.stderr.write(f"{type(exc).__name__}: {exc}")
        sys.exit(2)
"""


class CodeEvaluatorValidationError(ValueError):
    """Raised when user-supplied evaluator code violates sandbox policy."""


def validate_python_evaluator_code(source_code: str) -> None:
    if not source_code or not source_code.strip():
        raise CodeEvaluatorValidationError("代码评估器源码不能为空")
    if len(source_code) > 32000:
        raise CodeEvaluatorValidationError("代码评估器源码不能超过 32000 字符")
    try:
        tree = ast.parse(source_code)
    except SyntaxError as exc:
        raise CodeEvaluatorValidationError(f"Python 语法错误（第 {exc.lineno} 行）: {exc.msg}") from exc

    has_evaluate_fn = False
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "evaluate":
            has_evaluate_fn = True
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in _FORBIDDEN_IMPORTS or root not in {"json", "re", "math"}:
                    raise CodeEvaluatorValidationError(f"禁止导入模块: {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if root in _FORBIDDEN_IMPORTS or root not in {"json", "re", "math"}:
                raise CodeEvaluatorValidationError(f"禁止从模块导入: {node.module}")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in _FORBIDDEN_CALLS:
                raise CodeEvaluatorValidationError(f"禁止调用内置函数: {node.func.id}")
        elif isinstance(node, ast.Attribute) and node.attr in _FORBIDDEN_ATTRS:
            raise CodeEvaluatorValidationError(f"禁止访问受限属性: {node.attr}")
    if not has_evaluate_fn:
        raise CodeEvaluatorValidationError(
            "Python 评估器必须定义 def evaluate(input, output, expected_output=None, observations=None) 函数"
        )


def _execute_regex_rule(
    source_code: str,
    *,
    output_text: str,
    input_text: str = "",
) -> dict[str, Any]:
    lines = [
        line.strip()
        for line in (source_code or "").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    if not lines:
        return {"value": 1, "passed": True, "comment": "未配置拦截正则模式，默认通过"}
    target_text = str(output_text or "")
    for pattern in lines:
        if len(pattern) > 500:
            return {"value": 0, "passed": False, "comment": "正则表达式超过长度限制"}
        try:
            match = re.search(pattern, target_text, flags=re.IGNORECASE)
        except re.error as exc:
            return {"value": 0, "passed": False, "comment": f"正则语法错误 ({pattern}): {exc}"}
        if match:
            return {
                "value": 0,
                "passed": False,
                "comment": f"命中红线拦截模式: {pattern}",
            }
    return {"value": 1, "passed": True, "comment": f"通过全部 {len(lines)} 条确定性正则红线检查"}


def execute_code_evaluator(
    *,
    source_code_language: str,
    source_code: str,
    input_text: str,
    output_text: str,
    expected_output: str | None = None,
    observations: list[dict[str, Any]] | None = None,
    data_type: str = "BOOLEAN",
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    lang = (source_code_language or "python").strip().lower()
    if lang == "regex_rule":
        return _execute_regex_rule(source_code, output_text=output_text, input_text=input_text)

    validate_python_evaluator_code(source_code)
    timeout = float(
        timeout_seconds
        if timeout_seconds is not None
        else getattr(settings, "EVALUATION_CODE_TIMEOUT_SECONDS", 3.0)
    )
    payload = json.dumps(
        {
            "source_code": source_code,
            "input": input_text or "",
            "output": output_text or "",
            "expected_output": expected_output,
            "observations": observations or [],
        },
        ensure_ascii=False,
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-c", _SUBPROCESS_HARNESS],
            input=payload,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        logger.warning("Code evaluator timed out after %ss", timeout)
        return {
            "value": 0,
            "passed": False,
            "comment": f"代码评估器执行超时（>{timeout}s）",
        }
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "执行失败").strip()[:400]
        return {"value": 0, "passed": False, "comment": f"代码执行错误: {err}"}
    try:
        result = json.loads(proc.stdout)
    except ValueError:
        return {"value": 0, "passed": False, "comment": "代码评估器输出非合法 JSON"}

    raw_val = result.get("value")
    comment = str(result.get("comment") or "")
    if data_type == "BOOLEAN":
        num_val = 1 if bool(raw_val) and raw_val not in (0, "0", "false", "False") else 0
        return {"value": num_val, "passed": num_val == 1, "comment": comment}
    if data_type == "NUMERIC":
        try:
            fval = float(raw_val)
        except (TypeError, ValueError):
            fval = 0.0
        return {"value": round(fval, 4), "passed": fval >= 0.7, "comment": comment}
    sval = str(raw_val)
    return {
        "value": sval,
        "passed": sval.lower() in {"pass", "1", "true", "优", "良"},
        "comment": comment,
    }
