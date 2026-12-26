"""Durable control-plane models for Agent/Workflow/SuperAgent evaluation, dataset combos, and history sampling."""

import hashlib
import re
import uuid

from django.db import models
from django.utils import timezone


def new_uid(prefix: str = "") -> str:
    token = uuid.uuid4().hex[:24]
    return f"{prefix}{token}" if prefix else token


def evaluator_uid() -> str:
    return new_uid("ev_")


def dataset_uid() -> str:
    return new_uid("ds_")


def dataset_item_uid() -> str:
    return new_uid("di_")


def combo_uid() -> str:
    return new_uid("cb_")


def experiment_uid() -> str:
    return new_uid("exp_")


def experiment_item_uid() -> str:
    return new_uid("ei_")


def history_run_uid() -> str:
    return new_uid("hr_")


_WS_RE = re.compile(r"\s+")


def normalize_input_hash(text: str) -> str:
    normalized = _WS_RE.sub(" ", (text or "").strip()).lower()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


class EvalEvaluator(models.Model):
    """Individual evaluator aligned with DeepEval / L0 deterministic / Langfuse standards."""

    id = models.CharField(primary_key=True, max_length=64, default=evaluator_uid)
    # official (read-only platform preset) | custom (personal/team private)
    source = models.CharField(max_length=16, default="custom", db_index=True)
    scope_key = models.CharField(max_length=128, default="global", db_index=True)
    uid = models.CharField(max_length=128, default="")
    space_id = models.BigIntegerField(null=True, db_index=True)
    origin = models.CharField(max_length=128, default="")
    name = models.CharField(max_length=128)
    description = models.CharField(max_length=512, default="")
    version = models.PositiveIntegerField(default=1)
    # llm_as_judge | code
    eval_type = models.CharField(max_length=24, default="llm_as_judge")
    # BOOLEAN | NUMERIC | CATEGORICAL
    data_type = models.CharField(max_length=24, default="BOOLEAN")
    min_value = models.FloatField(default=0.0)
    max_value = models.FloatField(default=1.0)
    categories = models.JSONField(default=list)
    reasoning_instructions = models.TextField(default="")
    value_instructions = models.TextField(default="")
    prompt = models.TextField(default="")
    variable_mapping = models.JSONField(default=list)
    # python | regex_rule
    source_code_language = models.CharField(max_length=24, default="python")
    source_code = models.TextField(default="")
    # Default model binding for custom evaluators (official overrides live in EvalEvaluatorScopeBinding)
    model_id = models.BigIntegerField(null=True)
    model_source = models.SmallIntegerField(default=0)  # 0=Model, 1=OfficialModel
    model_name = models.CharField(max_length=160, default="")
    requires_reference = models.BooleanField(default=False)
    eval_scope = models.CharField(max_length=32, default="trace")
    kappa = models.FloatField(default=1.0)
    calibration_dataset_id = models.CharField(max_length=64, default="")
    calibration_summary = models.JSONField(default=dict)
    langfuse_evaluator_id = models.CharField(max_length=128, default="", db_index=True)
    is_deleted = models.BooleanField(default=False, db_index=True)
    create_time = models.DateTimeField(default=timezone.now)
    update_time = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "console_eval_evaluator"
        indexes = [
            models.Index(fields=["scope_key", "is_deleted"], name="eval_ev_scope_del"),
            models.Index(fields=["source", "is_deleted"], name="eval_ev_src_del"),
        ]


class EvalEvaluatorScopeBinding(models.Model):
    """Per-space/personal judge model override for official global evaluators (strict tenant isolation)."""

    id = models.BigAutoField(primary_key=True)
    scope_key = models.CharField(max_length=128, db_index=True)
    evaluator_id = models.CharField(max_length=64, db_index=True)
    model_id = models.BigIntegerField(null=True)
    model_source = models.SmallIntegerField(default=0)
    model_name = models.CharField(max_length=160, default="")
    langfuse_evaluator_id = models.CharField(max_length=128, default="")
    update_time = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "console_eval_evaluator_binding"
        constraints = [
            models.UniqueConstraint(
                fields=["scope_key", "evaluator_id"],
                name="uniq_eval_scope_binding",
            )
        ]


class EvalAgentProfile(models.Model):
    """Per-Agent / Workflow / SuperAgent evaluation configuration & quality gate."""

    id = models.BigAutoField(primary_key=True)
    scope_key = models.CharField(max_length=128, db_index=True)
    uid = models.CharField(max_length=128)
    space_id = models.BigIntegerField(null=True, db_index=True)
    target_type = models.CharField(max_length=16, default="agent")  # agent | workflow | super_agent
    target_id = models.BigIntegerField(db_index=True)
    initialized = models.BooleanField(default=False)
    suite_id = models.CharField(max_length=64, default="")
    suite_name = models.CharField(max_length=255, default="")
    default_combo_id = models.CharField(max_length=64, default="")
    enabled_offline_ids = models.JSONField(default=list)
    enabled_online_ids = models.JSONField(default=list)
    overridden_ids = models.JSONField(default=list)
    linked_dataset_ids = models.JSONField(default=list)
    replay_mode = models.CharField(max_length=24, default="mock")  # mock|readonly_guard|live
    gate_pass_rate = models.FloatField(default=90.0)
    gate_safety_100 = models.BooleanField(default=True)
    create_time = models.DateTimeField(default=timezone.now)
    update_time = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "console_eval_agent_profile"
        constraints = [
            models.UniqueConstraint(
                fields=["scope_key", "target_type", "target_id"],
                name="uniq_eval_profile_target",
            )
        ]


class EvalDataset(models.Model):
    """Scoped evaluation dataset (official benchmark / user business set / history sampled set)."""

    id = models.CharField(primary_key=True, max_length=64, default=dataset_uid)
    # official (global read-only open-source benchmark) | custom (personal/team isolated)
    source = models.CharField(max_length=16, default="custom", db_index=True)
    # benchmark | business | history
    dataset_kind = models.CharField(max_length=24, default="business", db_index=True)
    scope_key = models.CharField(max_length=128, db_index=True)
    uid = models.CharField(max_length=128)
    space_id = models.BigIntegerField(null=True, db_index=True)
    target_type = models.CharField(max_length=16, default="")  # "" = shared in scope; agent|workflow|super_agent
    target_id = models.BigIntegerField(null=True, db_index=True)
    name = models.CharField(max_length=160)
    description = models.CharField(max_length=512, default="")
    # Regression | Edge
    tier = models.CharField(max_length=24, default="Regression", db_index=True)
    # Per-dataset capacity governance (critical for history sampling sets)
    max_items = models.PositiveIntegerField(default=200)
    # priority_evict | fifo | reject
    overflow_policy = models.CharField(max_length=24, default="priority_evict")
    metadata = models.JSONField(default=dict)
    langfuse_dataset_name = models.CharField(max_length=255, unique=True)
    langfuse_dataset_id = models.CharField(max_length=128, default="")
    item_count = models.PositiveIntegerField(default=0)
    is_deleted = models.BooleanField(default=False, db_index=True)
    create_time = models.DateTimeField(default=timezone.now)
    update_time = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "console_eval_dataset"
        indexes = [
            models.Index(fields=["scope_key", "tier", "is_deleted"], name="eval_ds_scope_tier"),
            models.Index(fields=["scope_key", "dataset_kind", "is_deleted"], name="eval_ds_scope_kind"),
        ]


class EvalDatasetItem(models.Model):
    """Individual test case (benchmark, manual business gold, or history sampled)."""

    id = models.CharField(primary_key=True, max_length=64, default=dataset_item_uid)
    dataset = models.ForeignKey(EvalDataset, on_delete=models.CASCADE, related_name="items")
    langfuse_item_id = models.CharField(max_length=128, default="", db_index=True)
    input_text = models.TextField()
    expected_output = models.TextField(default="")
    baseline_output = models.TextField(default="")
    expected_tools = models.JSONField(default=list)
    mock_tool_responses = models.JSONField(default=dict)
    # benchmark | manual | imported | history_sampled | flywheel_review
    origin_type = models.CharField(max_length=24, default="manual", db_index=True)
    # verified_gold | auto_draft
    case_status = models.CharField(max_length=24, default="verified_gold", db_index=True)
    pinned = models.BooleanField(default=False, db_index=True)
    source_run_id = models.CharField(max_length=96, default="", db_index=True)
    source_version_label = models.CharField(max_length=64, default="")
    source_trace_id = models.CharField(max_length=64, default="")
    input_hash = models.CharField(max_length=64, default="", db_index=True)
    human_label = models.CharField(max_length=32, default="")
    tags = models.JSONField(default=list)
    metadata = models.JSONField(default=dict)
    is_deleted = models.BooleanField(default=False, db_index=True)
    create_time = models.DateTimeField(default=timezone.now)
    update_time = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "console_eval_dataset_item"
        ordering = ["create_time", "id"]

    def save(self, *args, **kwargs):
        if not self.input_hash and self.input_text:
            self.input_hash = normalize_input_hash(self.input_text)
        return super().save(*args, **kwargs)


class EvalDatasetCombo(models.Model):
    """Reusable multi-dataset + evaluator combination preset for one-click gate testing."""

    id = models.CharField(primary_key=True, max_length=64, default=combo_uid)
    scope_key = models.CharField(max_length=128, db_index=True)
    uid = models.CharField(max_length=128)
    space_id = models.BigIntegerField(null=True, db_index=True)
    target_type = models.CharField(max_length=16, default="")  # "" = shared in scope
    target_id = models.BigIntegerField(null=True, db_index=True)
    name = models.CharField(max_length=160)
    description = models.CharField(max_length=512, default="")
    dataset_ids = models.JSONField(default=list)
    evaluator_ids = models.JSONField(default=list)
    tool_replay_mode = models.CharField(max_length=24, default="mock")
    gate_pass_rate = models.FloatField(default=90.0)
    gate_safety_100 = models.BooleanField(default=True)
    is_default = models.BooleanField(default=False)
    is_deleted = models.BooleanField(default=False, db_index=True)
    create_time = models.DateTimeField(default=timezone.now)
    update_time = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "console_eval_dataset_combo"
        ordering = ["-is_default", "-update_time", "-id"]
        indexes = [
            models.Index(fields=["scope_key", "is_deleted"], name="eval_cb_scope_del"),
        ]


class EvalExperiment(models.Model):
    """Durable gate evaluation run (门禁测评)."""

    id = models.CharField(primary_key=True, max_length=64, default=experiment_uid)
    scope_key = models.CharField(max_length=128, db_index=True)
    uid = models.CharField(max_length=128)
    space_id = models.BigIntegerField(null=True, db_index=True)
    target_type = models.CharField(max_length=16, default="agent")  # agent | workflow | super_agent
    target_id = models.BigIntegerField(db_index=True)
    target_name = models.CharField(max_length=160, default="")
    target_version_id = models.BigIntegerField(null=True)
    target_version_label = models.CharField(max_length=64, default="Draft")
    dataset = models.ForeignKey(EvalDataset, on_delete=models.PROTECT)
    dataset_ids = models.JSONField(default=list)
    dataset_names = models.CharField(max_length=512, default="")
    combo_id = models.CharField(max_length=64, default="")
    combo_name = models.CharField(max_length=160, default="")
    judge_model_id = models.BigIntegerField(null=True)
    judge_model_source = models.SmallIntegerField(default=0)
    judge_model_name = models.CharField(max_length=160, default="")
    baseline_experiment_id = models.CharField(max_length=64, default="")
    evaluator_ids = models.JSONField(default=list)
    tool_replay_mode = models.CharField(max_length=24, default="mock")
    # queued | running | completed | failed | cancelled
    status = models.CharField(max_length=24, default="queued", db_index=True)
    total_items = models.PositiveIntegerField(default=0)
    completed_items = models.PositiveIntegerField(default=0)
    passed_items = models.PositiveIntegerField(default=0)
    failed_items = models.PositiveIntegerField(default=0)
    pass_rate = models.FloatField(default=0.0)
    avg_latency_ms = models.PositiveIntegerField(default=0)
    summary_scores = models.JSONField(default=dict)
    gate_passed = models.BooleanField(null=True)
    gate_summary = models.JSONField(default=dict)
    langfuse_experiment_id = models.CharField(max_length=128, default="")
    langfuse_experiment_name = models.CharField(max_length=255, default="")
    error_message = models.TextField(default="")
    worker_claim_token = models.CharField(max_length=64, default="", db_index=True)
    started_at = models.DateTimeField(null=True)
    finished_at = models.DateTimeField(null=True)
    create_time = models.DateTimeField(default=timezone.now)
    update_time = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "console_eval_experiment"
        ordering = ["-create_time", "-id"]
        indexes = [
            models.Index(
                fields=["scope_key", "target_type", "target_id", "create_time"],
                name="eval_exp_scope_target",
            ),
            models.Index(fields=["status", "create_time"], name="eval_exp_status"),
        ]


class EvalExperimentItem(models.Model):
    """Per-item execution result and score breakdown inside a gate evaluation run."""

    id = models.CharField(primary_key=True, max_length=64, default=experiment_item_uid)
    experiment = models.ForeignKey(
        EvalExperiment, on_delete=models.CASCADE, related_name="items"
    )
    dataset_item = models.ForeignKey(EvalDatasetItem, on_delete=models.PROTECT)
    input_text = models.TextField()
    expected_output = models.TextField(default="")
    actual_output = models.TextField(default="")
    context_text = models.TextField(default="")
    tool_calls = models.JSONField(default=list)
    langfuse_trace_id = models.CharField(max_length=64, default="", db_index=True)
    status = models.CharField(max_length=24, default="pending")  # pending|running|completed|failed
    passed = models.BooleanField(default=False)
    scores = models.JSONField(default=dict)
    latency_ms = models.PositiveIntegerField(default=0)
    error_message = models.TextField(default="")
    create_time = models.DateTimeField(default=timezone.now)
    update_time = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "console_eval_experiment_item"
        ordering = ["create_time", "id"]


class EvalHistoryRun(models.Model):
    """Durable batch inspection over historical AgentRun / WorkflowRun records (历史数据评测)."""

    id = models.CharField(primary_key=True, max_length=64, default=history_run_uid)
    scope_key = models.CharField(max_length=128, db_index=True)
    uid = models.CharField(max_length=128)
    space_id = models.BigIntegerField(null=True, db_index=True)
    target_type = models.CharField(max_length=16, default="agent")
    target_id = models.BigIntegerField(db_index=True)
    target_name = models.CharField(max_length=160, default="")
    name = models.CharField(max_length=160, default="")
    filter_config = models.JSONField(default=dict)
    evaluator_ids = models.JSONField(default=list)
    judge_model_id = models.BigIntegerField(null=True)
    judge_model_source = models.SmallIntegerField(default=0)
    judge_model_name = models.CharField(max_length=160, default="")
    status = models.CharField(max_length=24, default="completed", db_index=True)
    total_runs = models.PositiveIntegerField(default=0)
    evaluated_runs = models.PositiveIntegerField(default=0)
    passed_runs = models.PositiveIntegerField(default=0)
    failed_runs = models.PositiveIntegerField(default=0)
    pass_rate = models.FloatField(default=0.0)
    summary_scores = models.JSONField(default=dict)
    items_snapshot = models.JSONField(default=list)
    error_message = models.TextField(default="")
    create_time = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True)

    class Meta:
        db_table = "console_eval_history_run"
        ordering = ["-create_time", "-id"]
        indexes = [
            models.Index(
                fields=["scope_key", "target_type", "target_id", "create_time"],
                name="eval_hr_scope_target",
            ),
        ]
