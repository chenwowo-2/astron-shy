"""Durable control-plane models for Agent/Workflow evaluation and data flywheel."""

import uuid

from django.db import models
from django.utils import timezone


def new_uid(prefix: str = "") -> str:
    token = uuid.uuid4().hex[:24]
    return f"{prefix}{token}" if prefix else token


def evaluator_uid() -> str:
    return new_uid("ev_")


def suite_uid() -> str:
    return new_uid("st_")


def dataset_uid() -> str:
    return new_uid("ds_")


def dataset_item_uid() -> str:
    return new_uid("di_")


def experiment_uid() -> str:
    return new_uid("exp_")


def experiment_item_uid() -> str:
    return new_uid("ei_")


def rule_uid() -> str:
    return new_uid("rl_")


def review_uid() -> str:
    return new_uid("rv_")


class EvalEvaluator(models.Model):
    """Individual evaluator aligned 1:1 with Langfuse v4 /api/public/v2/evaluators."""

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
    # llm_as_judge | code (aligned with Langfuse 4.103.0 EvaluatorType)
    eval_type = models.CharField(max_length=24, default="llm_as_judge")
    # BOOLEAN | NUMERIC | CATEGORICAL (aligned with Langfuse outputDefinition.dataType)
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
    # Model binding reusing Astron Model Management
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


class EvalSuite(models.Model):
    """Curated bundle of individual evaluators + default replay & sampling policy."""

    id = models.CharField(primary_key=True, max_length=64, default=suite_uid)
    source = models.CharField(max_length=16, default="custom", db_index=True)
    scope_key = models.CharField(max_length=128, default="global", db_index=True)
    uid = models.CharField(max_length=128, default="")
    space_id = models.BigIntegerField(null=True, db_index=True)
    base_suite_id = models.CharField(max_length=64, default="")
    name = models.CharField(max_length=128)
    description = models.CharField(max_length=512, default="")
    evaluator_ids = models.JSONField(default=list)
    default_replay_mode = models.CharField(max_length=24, default="mock")
    default_sample_rate = models.PositiveSmallIntegerField(default=15)
    is_deleted = models.BooleanField(default=False, db_index=True)
    create_time = models.DateTimeField(default=timezone.now)
    update_time = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "console_eval_suite"
        indexes = [
            models.Index(fields=["scope_key", "is_deleted"], name="eval_st_scope_del"),
        ]


class EvalAgentProfile(models.Model):
    """Per-Agent or per-Workflow evaluation configuration & quality gate."""

    id = models.BigAutoField(primary_key=True)
    scope_key = models.CharField(max_length=128, db_index=True)
    uid = models.CharField(max_length=128)
    space_id = models.BigIntegerField(null=True, db_index=True)
    target_type = models.CharField(max_length=16, default="agent")  # agent | workflow
    target_id = models.BigIntegerField(db_index=True)
    initialized = models.BooleanField(default=False)
    suite_id = models.CharField(max_length=64, default="")
    suite_name = models.CharField(max_length=255, default="")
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
    """Scoped evaluation dataset mirrored to Langfuse /api/public/v2/datasets."""

    id = models.CharField(primary_key=True, max_length=64, default=dataset_uid)
    scope_key = models.CharField(max_length=128, db_index=True)
    uid = models.CharField(max_length=128)
    space_id = models.BigIntegerField(null=True, db_index=True)
    target_type = models.CharField(max_length=16, default="")  # empty = shared across scope
    target_id = models.BigIntegerField(null=True, db_index=True)
    name = models.CharField(max_length=160)
    description = models.CharField(max_length=512, default="")
    # Regression | Golden | Edge | Calibration
    tier = models.CharField(max_length=24, default="Regression", db_index=True)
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
        ]


class EvalDatasetItem(models.Model):
    """Individual test case or calibration ground-truth item."""

    id = models.CharField(primary_key=True, max_length=64, default=dataset_item_uid)
    dataset = models.ForeignKey(EvalDataset, on_delete=models.CASCADE, related_name="items")
    langfuse_item_id = models.CharField(max_length=128, default="", db_index=True)
    input_text = models.TextField()
    expected_output = models.TextField(default="")
    expected_tools = models.JSONField(default=list)
    mock_tool_responses = models.JSONField(default=dict)
    source_trace_id = models.CharField(max_length=64, default="")
    # For Calibration tier: human ground-truth label (1=Pass, 0=Fail, or numeric/category)
    human_label = models.CharField(max_length=32, default="")
    tags = models.JSONField(default=list)
    metadata = models.JSONField(default=dict)
    is_deleted = models.BooleanField(default=False, db_index=True)
    create_time = models.DateTimeField(default=timezone.now)
    update_time = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "console_eval_dataset_item"
        ordering = ["create_time", "id"]


class EvalExperiment(models.Model):
    """Durable offline evaluation run backed by Langfuse v4 OTLP Experiments."""

    id = models.CharField(primary_key=True, max_length=64, default=experiment_uid)
    scope_key = models.CharField(max_length=128, db_index=True)
    uid = models.CharField(max_length=128)
    space_id = models.BigIntegerField(null=True, db_index=True)
    target_type = models.CharField(max_length=16, default="agent")
    target_id = models.BigIntegerField(db_index=True)
    target_name = models.CharField(max_length=160, default="")
    target_version_id = models.BigIntegerField(null=True)
    target_version_label = models.CharField(max_length=64, default="Draft")
    dataset = models.ForeignKey(EvalDataset, on_delete=models.PROTECT)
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
    """Per-item execution result and score breakdown inside an offline Experiment."""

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


class EvalOnlineRule(models.Model):
    """Online evaluation rule synced with Langfuse v4 /api/public/v2/evaluation-rules."""

    id = models.CharField(primary_key=True, max_length=64, default=rule_uid)
    scope_key = models.CharField(max_length=128, db_index=True)
    uid = models.CharField(max_length=128)
    space_id = models.BigIntegerField(null=True, db_index=True)
    target_type = models.CharField(max_length=16, default="agent")
    target_id = models.BigIntegerField(db_index=True)
    name = models.CharField(max_length=160)
    langfuse_target = models.CharField(max_length=24, default="observation")  # observation|trace
    extra_condition = models.CharField(max_length=32, default="all")  # all|tool_err|feedback
    filter_expression = models.CharField(max_length=512, default="")
    filter_config = models.JSONField(default=list)
    sampling_rate = models.PositiveSmallIntegerField(default=15)  # 1..100
    evaluator_ids = models.JSONField(default=list)
    variable_mapping_override = models.JSONField(default=dict)
    enabled = models.BooleanField(default=True, db_index=True)
    langfuse_rule_id = models.CharField(max_length=128, default="", db_index=True)
    last_polled_at = models.DateTimeField(null=True)
    is_deleted = models.BooleanField(default=False, db_index=True)
    create_time = models.DateTimeField(default=timezone.now)
    update_time = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "console_eval_online_rule"
        indexes = [
            models.Index(
                fields=["scope_key", "target_type", "target_id", "is_deleted"],
                name="eval_rule_scope_target",
            ),
        ]


class EvalReviewItem(models.Model):
    """Human review queue item powering the badcase -> dataset/calibration flywheel."""

    id = models.CharField(primary_key=True, max_length=64, default=review_uid)
    scope_key = models.CharField(max_length=128, db_index=True)
    uid = models.CharField(max_length=128)
    space_id = models.BigIntegerField(null=True, db_index=True)
    target_type = models.CharField(max_length=16, default="agent")
    target_id = models.BigIntegerField(db_index=True)
    source = models.CharField(max_length=24, default="offline")  # offline|online|feedback
    experiment_id = models.CharField(max_length=64, default="")
    experiment_item_id = models.CharField(max_length=64, default="")
    langfuse_trace_id = models.CharField(max_length=64, default="", db_index=True)
    langfuse_queue_item_id = models.CharField(max_length=128, default="")
    input_text = models.TextField(default="")
    actual_output = models.TextField(default="")
    expected_output = models.TextField(default="")
    scores_snapshot = models.JSONField(default=dict)
    human_label = models.CharField(max_length=24, default="pending")  # pending|pass|fail
    human_comment = models.TextField(default="")
    failure_category = models.CharField(max_length=64, default="")
    status = models.CharField(max_length=32, default="pending", db_index=True)
    hit_count = models.PositiveIntegerField(default=1)
    assignee_uid = models.CharField(max_length=128, default="")
    added_dataset_id = models.CharField(max_length=64, default="")
    create_time = models.DateTimeField(default=timezone.now)
    update_time = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "console_eval_review_item"
        ordering = ["-create_time", "-id"]
        indexes = [
            models.Index(fields=["scope_key", "status"], name="eval_rev_scope_status"),
        ]
