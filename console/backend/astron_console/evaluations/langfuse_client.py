"""Langfuse v4 (4.103.0+) Public API client with strict graceful degradation."""

import base64
import logging
from typing import Any

import httpx
from django.conf import settings

logger = logging.getLogger(__name__)


class LangfuseAPIError(RuntimeError):
    """Raised when a Langfuse HTTP call fails."""

    def __init__(self, message: str, *, status_code: int = 0) -> None:
        super().__init__(message)
        self.status_code = status_code


class LangfuseClient:
    """Thin production HTTP client aligned with verified Langfuse 4.103.0 OpenAPI."""

    def __init__(
        self,
        *,
        host: str | None = None,
        public_key: str | None = None,
        secret_key: str | None = None,
        timeout: float | None = None,
        enabled: bool | None = None,
    ) -> None:
        self.host = (host if host is not None else getattr(settings, "LANGFUSE_HOST", "")).rstrip(
            "/"
        )
        self.public_key = (
            public_key
            if public_key is not None
            else getattr(settings, "LANGFUSE_PUBLIC_KEY", "")
        )
        self.secret_key = (
            secret_key
            if secret_key is not None
            else getattr(settings, "LANGFUSE_SECRET_KEY", "")
        )
        self.timeout = float(
            timeout if timeout is not None else getattr(settings, "LANGFUSE_TIMEOUT_SECONDS", 30.0)
        )
        self._enabled_flag = (
            enabled if enabled is not None else getattr(settings, "LANGFUSE_ENABLED", False)
        )

    @property
    def configured(self) -> bool:
        return bool(self._enabled_flag and self.host and self.public_key and self.secret_key)

    def _headers(self) -> dict[str, str]:
        token = base64.b64encode(f"{self.public_key}:{self.secret_key}".encode("utf-8")).decode(
            "ascii"
        )
        return {
            "Authorization": f"Basic {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        if not self.configured:
            return None
        url = f"{self.host}{path}"
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.request(
                    method,
                    url,
                    params=params,
                    json=json_body,
                    headers=self._headers(),
                )
        except httpx.HTTPError as exc:
            logger.warning("Langfuse request error method=%s path=%s err=%s", method, path, exc)
            raise LangfuseAPIError(f"Langfuse 连接失败: {type(exc).__name__}") from exc
        if resp.status_code >= 400:
            detail = resp.text[:300]
            logger.warning(
                "Langfuse API failed method=%s path=%s status=%s detail=%s",
                method,
                path,
                resp.status_code,
                detail,
            )
            raise LangfuseAPIError(
                f"Langfuse API 返回 {resp.status_code}: {detail}",
                status_code=resp.status_code,
            )
        if not resp.content:
            return {}
        try:
            return resp.json()
        except ValueError:
            return {"raw": resp.text}

    # ---------- Datasets ----------
    def create_dataset(
        self, *, name: str, description: str = "", metadata: dict[str, Any] | None = None
    ) -> dict[str, Any] | None:
        return self._request(
            "POST",
            "/api/public/v2/datasets",
            json_body={"name": name, "description": description, "metadata": metadata or {}},
        )

    def upsert_dataset_item(
        self,
        *,
        dataset_name: str,
        input_value: Any,
        expected_output: Any = None,
        metadata: dict[str, Any] | None = None,
        source_trace_id: str | None = None,
        item_id: str | None = None,
    ) -> dict[str, Any] | None:
        body: dict[str, Any] = {
            "datasetName": dataset_name,
            "input": input_value,
            "metadata": metadata or {},
        }
        if expected_output is not None and expected_output != "":
            body["expectedOutput"] = expected_output
        if source_trace_id:
            body["sourceTraceId"] = source_trace_id
        if item_id:
            body["id"] = item_id
        return self._request("POST", "/api/public/dataset-items", json_body=body)

    def delete_dataset_item(self, item_id: str) -> dict[str, Any] | None:
        return self._request("DELETE", f"/api/public/dataset-items/{item_id}")

    # ---------- Evaluators v2 (4.103.0) ----------
    def build_evaluator_payload(self, evaluator: Any, *, is_update: bool = False) -> dict[str, Any]:
        output_def: dict[str, Any] = {
            "dataType": evaluator.data_type,
        }
        if evaluator.data_type == "NUMERIC":
            output_def["minValue"] = evaluator.min_value
            output_def["maxValue"] = evaluator.max_value
        elif evaluator.data_type == "CATEGORICAL":
            output_def["categories"] = evaluator.categories or ["Pass", "Fail"]
        if evaluator.reasoning_instructions:
            output_def["scoreReasoningInstructions"] = evaluator.reasoning_instructions
        if evaluator.value_instructions:
            output_def["scoreValueInstructions"] = evaluator.value_instructions

        if evaluator.eval_type == "code":
            payload: dict[str, Any] = {
                "name": evaluator.name,
                "description": evaluator.description,
                "sourceCode": evaluator.source_code,
                "sourceCodeLanguage": evaluator.source_code_language or "python",
            }
            if not is_update:
                payload["type"] = "code"
            return payload

        payload = {
            "name": evaluator.name,
            "description": evaluator.description,
            "prompt": evaluator.prompt,
            "outputDefinition": output_def,
            "variableMapping": [
                {
                    "templateVariable": item.get("variable", ""),
                    "langfuseObject": item.get("source", "trace"),
                    "selectedColumnId": item.get("path", "output"),
                }
                for item in (evaluator.variable_mapping or [])
                if isinstance(item, dict) and item.get("variable")
            ],
        }
        if not is_update:
            payload["type"] = "llm_as_judge"
        return payload

    def sync_evaluator(self, evaluator: Any) -> str:
        if not self.configured:
            return evaluator.langfuse_evaluator_id or ""
        try:
            if evaluator.langfuse_evaluator_id:
                res = self._request(
                    "PATCH",
                    f"/api/public/v2/evaluators/{evaluator.langfuse_evaluator_id}",
                    json_body=self.build_evaluator_payload(evaluator, is_update=True),
                )
            else:
                res = self._request(
                    "POST",
                    "/api/public/v2/evaluators",
                    json_body=self.build_evaluator_payload(evaluator, is_update=False),
                )
            if isinstance(res, dict) and res.get("id"):
                return str(res["id"])
        except LangfuseAPIError as exc:
            logger.warning("Langfuse evaluator sync skipped eval=%s err=%s", evaluator.id, exc)
        return evaluator.langfuse_evaluator_id or ""

    def delete_evaluator(self, langfuse_evaluator_id: str) -> None:
        if not self.configured or not langfuse_evaluator_id:
            return
        try:
            self._request("DELETE", f"/api/public/v2/evaluators/{langfuse_evaluator_id}")
        except LangfuseAPIError as exc:
            logger.warning("Langfuse evaluator delete failed id=%s err=%s", langfuse_evaluator_id, exc)

    # ---------- Evaluation Rules v2 (4.103.0) ----------
    def sync_evaluation_rule(
        self,
        rule: Any,
        *,
        langfuse_evaluator_ids: list[str],
    ) -> str:
        if not self.configured or not langfuse_evaluator_ids:
            return rule.langfuse_rule_id or ""
        assignments = [
            {
                "evaluatorId": lf_ev_id,
                **(
                    {"variableMappingOverride": rule.variable_mapping_override}
                    if rule.variable_mapping_override
                    else {}
                ),
            }
            for lf_ev_id in langfuse_evaluator_ids
        ]
        try:
            if rule.langfuse_rule_id:
                res = self._request(
                    "PATCH",
                    f"/api/public/v2/evaluation-rules/{rule.langfuse_rule_id}",
                    json_body={
                        "name": rule.name,
                        "enabled": bool(rule.enabled),
                        "sampling": round(max(0.01, min(1.0, rule.sampling_rate / 100.0)), 4),
                        "filter": rule.filter_config or [],
                        "evaluatorAssignments": assignments,
                    },
                )
            else:
                res = self._request(
                    "POST",
                    "/api/public/v2/evaluation-rules",
                    json_body={
                        "name": rule.name,
                        "target": rule.langfuse_target or "observation",
                        "enabled": bool(rule.enabled),
                        "sampling": round(max(0.01, min(1.0, rule.sampling_rate / 100.0)), 4),
                        "filter": rule.filter_config or [],
                        "evaluatorAssignments": assignments,
                    },
                )
            if isinstance(res, dict) and res.get("id"):
                return str(res["id"])
        except LangfuseAPIError as exc:
            logger.warning("Langfuse rule sync skipped rule=%s err=%s", rule.id, exc)
        return rule.langfuse_rule_id or ""

    def delete_evaluation_rule(self, langfuse_rule_id: str) -> None:
        if not self.configured or not langfuse_rule_id:
            return
        try:
            self._request("DELETE", f"/api/public/v2/evaluation-rules/{langfuse_rule_id}")
        except LangfuseAPIError as exc:
            logger.warning("Langfuse rule delete failed id=%s err=%s", langfuse_rule_id, exc)

    # ---------- Scores & Observations & Experiments ----------
    def create_score(
        self,
        *,
        trace_id: str,
        name: str,
        value: Any,
        data_type: str = "BOOLEAN",
        comment: str = "",
        observation_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        if not self.configured or not trace_id:
            return None
        body: dict[str, Any] = {
            "traceId": trace_id,
            "name": name,
            "value": value,
            "dataType": data_type,
        }
        if comment:
            body["comment"] = comment[:4000]
        if observation_id:
            body["observationId"] = observation_id
        if metadata:
            body["metadata"] = metadata
        return self._request("POST", "/api/public/scores", json_body=body)

    def list_observations(
        self,
        *,
        trace_id: str | None = None,
        environment: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        if not self.configured:
            return []
        params: dict[str, Any] = {"limit": min(max(1, limit), 100)}
        if trace_id:
            params["traceId"] = trace_id
        if environment:
            params["environment"] = environment
        res = self._request("GET", "/api/public/v2/observations", params=params)
        if isinstance(res, dict) and isinstance(res.get("data"), list):
            return res["data"]
        return []

    def list_scores(
        self, *, trace_id: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        if not self.configured:
            return []
        params: dict[str, Any] = {"limit": min(max(1, limit), 100)}
        if trace_id:
            params["traceId"] = trace_id
        res = self._request("GET", "/api/public/v3/scores", params=params)
        if isinstance(res, dict) and isinstance(res.get("data"), list):
            return res["data"]
        return []

    def list_experiments(self, *, dataset_id: str | None = None, limit: int = 20) -> list[dict]:
        if not self.configured:
            return []
        params: dict[str, Any] = {"limit": min(max(1, limit), 100)}
        if dataset_id:
            params["datasetId"] = dataset_id
        res = self._request("GET", "/api/public/experiments", params=params)
        if isinstance(res, dict) and isinstance(res.get("data"), list):
            return res["data"]
        return []

    def upsert_llm_connection(
        self,
        *,
        provider: str,
        adapter: str,
        secret_key: str,
        base_url: str | None = None,
        custom_models: list[str] | None = None,
    ) -> dict[str, Any] | None:
        if not self.configured or not secret_key:
            return None
        body: dict[str, Any] = {
            "provider": provider,
            "adapter": adapter,
            "secretKey": secret_key,
            "withDefaultModels": False,
            "customModels": custom_models or [],
        }
        if base_url:
            body["baseURL"] = base_url
        return self._request("PUT", "/api/public/llm-connections", json_body=body)


def get_langfuse_client() -> LangfuseClient:
    return LangfuseClient()
