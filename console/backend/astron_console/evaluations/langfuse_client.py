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

    # ---------- LLM Connections (4.103.0) ----------
    def upsert_llm_connection(
        self,
        *,
        provider: str,
        adapter: str = "openai",
        secret_key: str,
        base_url: str = "",
        custom_models: list[str] | None = None,
    ) -> dict[str, Any] | None:
        if not self.configured:
            return None
        clean_base = (base_url or "").strip().rstrip("/")
        if clean_base.endswith("/chat/completions"):
            clean_base = clean_base[: -len("/chat/completions")].rstrip("/")
        body: dict[str, Any] = {
            "provider": provider,
            "adapter": adapter or "openai",
            "secretKey": secret_key or "sk-astron-local",
            "customModels": [m for m in (custom_models or []) if m],
            "withDefaultModels": False,
        }
        if clean_base:
            body["baseURL"] = clean_base
        try:
            return self._request("PUT", "/api/public/llm-connections", json_body=body)
        except LangfuseAPIError as exc:
            logger.warning("Langfuse llm-connection upsert failed provider=%s err=%s", provider, exc)
            return None

    # ---------- Evaluators v2 (4.103.0) ----------
    def _map_prompt_variables(self, evaluator: Any) -> list[dict[str, Any]]:
        source_map = {
            "input": "input",
            "output": "output",
            "tool_calls": "tool_calls",
            "expected_output": "expected_output",
            "context": "metadata",
        }
        mapped = []
        seen: set[str] = set()
        for item in (evaluator.variable_mapping or []):
            if not isinstance(item, dict):
                continue
            var = str(item.get("variable") or "").strip()
            if not var or var in seen:
                continue
            seen.add(var)
            mapped.append(
                {
                    "variable": var,
                    "source": source_map.get(var, "metadata"),
                }
            )
        return mapped

    def build_evaluator_payload(
        self,
        evaluator: Any,
        *,
        is_update: bool = False,
        model_config: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        output_def: dict[str, Any] = {
            "dataType": evaluator.data_type,
        }
        if evaluator.data_type == "NUMERIC":
            output_def["minValue"] = evaluator.min_value
            output_def["maxValue"] = evaluator.max_value
        elif evaluator.data_type == "CATEGORICAL":
            output_def["categories"] = evaluator.categories or ["Pass", "Fail"]
            output_def["shouldAllowMultipleMatches"] = False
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
            "variableMapping": self._map_prompt_variables(evaluator) or None,
        }
        if model_config and model_config.get("provider") and model_config.get("model"):
            payload["modelConfig"] = {
                "provider": model_config["provider"],
                "model": model_config["model"],
            }
        if not is_update:
            payload["type"] = "llm_as_judge"
        return payload

    def sync_evaluator(
        self,
        evaluator: Any,
        *,
        model_config: dict[str, str] | None = None,
    ) -> str:
        if not self.configured:
            return evaluator.langfuse_evaluator_id or ""
        if evaluator.eval_type == "code":
            return evaluator.langfuse_evaluator_id or ""
        try:
            if evaluator.langfuse_evaluator_id:
                self._request(
                    "PATCH",
                    f"/api/public/v2/evaluators/{evaluator.langfuse_evaluator_id}",
                    json_body={
                        "name": evaluator.name,
                        "description": evaluator.description,
                    },
                )
                version_body = self.build_evaluator_payload(
                    evaluator, is_update=True, model_config=model_config
                )
                version_body.pop("name", None)
                version_body.pop("description", None)
                try:
                    self._request(
                        "POST",
                        f"/api/public/v2/evaluators/{evaluator.langfuse_evaluator_id}/versions",
                        json_body=version_body,
                    )
                except LangfuseAPIError:
                    pass
                return evaluator.langfuse_evaluator_id
            res = self._request(
                "POST",
                "/api/public/v2/evaluators",
                json_body=self.build_evaluator_payload(
                    evaluator, is_update=False, model_config=model_config
                ),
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


def get_langfuse_client() -> LangfuseClient:
    return LangfuseClient()
