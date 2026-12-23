import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models

import astron_console.evaluations.models as eval_models


class Migration(migrations.Migration):
    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="EvalEvaluator",
            fields=[
                (
                    "id",
                    models.CharField(
                        default=eval_models.evaluator_uid,
                        max_length=64,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("source", models.CharField(db_index=True, default="custom", max_length=16)),
                ("scope_key", models.CharField(db_index=True, default="global", max_length=128)),
                ("uid", models.CharField(default="", max_length=128)),
                ("space_id", models.BigIntegerField(db_index=True, null=True)),
                ("origin", models.CharField(default="", max_length=128)),
                ("name", models.CharField(max_length=128)),
                ("description", models.CharField(default="", max_length=512)),
                ("version", models.PositiveIntegerField(default=1)),
                ("eval_type", models.CharField(default="llm_as_judge", max_length=24)),
                ("data_type", models.CharField(default="BOOLEAN", max_length=24)),
                ("min_value", models.FloatField(default=0.0)),
                ("max_value", models.FloatField(default=1.0)),
                ("categories", models.JSONField(default=list)),
                ("reasoning_instructions", models.TextField(default="")),
                ("value_instructions", models.TextField(default="")),
                ("prompt", models.TextField(default="")),
                ("variable_mapping", models.JSONField(default=list)),
                ("source_code_language", models.CharField(default="python", max_length=24)),
                ("source_code", models.TextField(default="")),
                ("model_id", models.BigIntegerField(null=True)),
                ("model_source", models.SmallIntegerField(default=0)),
                ("model_name", models.CharField(default="", max_length=160)),
                ("requires_reference", models.BooleanField(default=False)),
                ("eval_scope", models.CharField(default="trace", max_length=32)),
                ("kappa", models.FloatField(default=1.0)),
                ("calibration_dataset_id", models.CharField(default="", max_length=64)),
                ("calibration_summary", models.JSONField(default=dict)),
                (
                    "langfuse_evaluator_id",
                    models.CharField(db_index=True, default="", max_length=128),
                ),
                ("is_deleted", models.BooleanField(db_index=True, default=False)),
                ("create_time", models.DateTimeField(default=django.utils.timezone.now)),
                ("update_time", models.DateTimeField(default=django.utils.timezone.now)),
            ],
            options={
                "db_table": "console_eval_evaluator",
                "indexes": [
                    models.Index(fields=["scope_key", "is_deleted"], name="eval_ev_scope_del"),
                    models.Index(fields=["source", "is_deleted"], name="eval_ev_src_del"),
                ],
            },
        ),
        migrations.CreateModel(
            name="EvalSuite",
            fields=[
                (
                    "id",
                    models.CharField(
                        default=eval_models.suite_uid,
                        max_length=64,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("source", models.CharField(db_index=True, default="custom", max_length=16)),
                ("scope_key", models.CharField(db_index=True, default="global", max_length=128)),
                ("uid", models.CharField(default="", max_length=128)),
                ("space_id", models.BigIntegerField(db_index=True, null=True)),
                ("base_suite_id", models.CharField(default="", max_length=64)),
                ("name", models.CharField(max_length=128)),
                ("description", models.CharField(default="", max_length=512)),
                ("evaluator_ids", models.JSONField(default=list)),
                ("default_replay_mode", models.CharField(default="mock", max_length=24)),
                ("default_sample_rate", models.PositiveSmallIntegerField(default=15)),
                ("is_deleted", models.BooleanField(db_index=True, default=False)),
                ("create_time", models.DateTimeField(default=django.utils.timezone.now)),
                ("update_time", models.DateTimeField(default=django.utils.timezone.now)),
            ],
            options={
                "db_table": "console_eval_suite",
                "indexes": [
                    models.Index(fields=["scope_key", "is_deleted"], name="eval_st_scope_del"),
                ],
            },
        ),
        migrations.CreateModel(
            name="EvalAgentProfile",
            fields=[
                ("id", models.BigAutoField(primary_key=True, serialize=False)),
                ("scope_key", models.CharField(db_index=True, max_length=128)),
                ("uid", models.CharField(max_length=128)),
                ("space_id", models.BigIntegerField(db_index=True, null=True)),
                ("target_type", models.CharField(default="agent", max_length=16)),
                ("target_id", models.BigIntegerField(db_index=True)),
                ("initialized", models.BooleanField(default=False)),
                ("suite_id", models.CharField(default="", max_length=64)),
                ("suite_name", models.CharField(default="", max_length=255)),
                ("enabled_offline_ids", models.JSONField(default=list)),
                ("enabled_online_ids", models.JSONField(default=list)),
                ("overridden_ids", models.JSONField(default=list)),
                ("replay_mode", models.CharField(default="mock", max_length=24)),
                ("gate_pass_rate", models.FloatField(default=90.0)),
                ("gate_safety_100", models.BooleanField(default=True)),
                ("create_time", models.DateTimeField(default=django.utils.timezone.now)),
                ("update_time", models.DateTimeField(default=django.utils.timezone.now)),
            ],
            options={
                "db_table": "console_eval_agent_profile",
                "constraints": [
                    models.UniqueConstraint(
                        fields=("scope_key", "target_type", "target_id"),
                        name="uniq_eval_profile_target",
                    )
                ],
            },
        ),
        migrations.CreateModel(
            name="EvalDataset",
            fields=[
                (
                    "id",
                    models.CharField(
                        default=eval_models.dataset_uid,
                        max_length=64,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("scope_key", models.CharField(db_index=True, max_length=128)),
                ("uid", models.CharField(max_length=128)),
                ("space_id", models.BigIntegerField(db_index=True, null=True)),
                ("target_type", models.CharField(default="", max_length=16)),
                ("target_id", models.BigIntegerField(db_index=True, null=True)),
                ("name", models.CharField(max_length=160)),
                ("description", models.CharField(default="", max_length=512)),
                ("tier", models.CharField(db_index=True, default="Regression", max_length=24)),
                ("langfuse_dataset_name", models.CharField(max_length=255, unique=True)),
                ("langfuse_dataset_id", models.CharField(default="", max_length=128)),
                ("item_count", models.PositiveIntegerField(default=0)),
                ("is_deleted", models.BooleanField(db_index=True, default=False)),
                ("create_time", models.DateTimeField(default=django.utils.timezone.now)),
                ("update_time", models.DateTimeField(default=django.utils.timezone.now)),
            ],
            options={
                "db_table": "console_eval_dataset",
                "indexes": [
                    models.Index(
                        fields=["scope_key", "tier", "is_deleted"], name="eval_ds_scope_tier"
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="EvalDatasetItem",
            fields=[
                (
                    "id",
                    models.CharField(
                        default=eval_models.dataset_item_uid,
                        max_length=64,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("langfuse_item_id", models.CharField(db_index=True, default="", max_length=128)),
                ("input_text", models.TextField()),
                ("expected_output", models.TextField(default="")),
                ("expected_tools", models.JSONField(default=list)),
                ("mock_tool_responses", models.JSONField(default=dict)),
                ("source_trace_id", models.CharField(default="", max_length=64)),
                ("human_label", models.CharField(default="", max_length=32)),
                ("tags", models.JSONField(default=list)),
                ("metadata", models.JSONField(default=dict)),
                ("is_deleted", models.BooleanField(db_index=True, default=False)),
                ("create_time", models.DateTimeField(default=django.utils.timezone.now)),
                ("update_time", models.DateTimeField(default=django.utils.timezone.now)),
                (
                    "dataset",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="items",
                        to="evaluations.evaldataset",
                    ),
                ),
            ],
            options={
                "db_table": "console_eval_dataset_item",
                "ordering": ["create_time", "id"],
            },
        ),
        migrations.CreateModel(
            name="EvalExperiment",
            fields=[
                (
                    "id",
                    models.CharField(
                        default=eval_models.experiment_uid,
                        max_length=64,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("scope_key", models.CharField(db_index=True, max_length=128)),
                ("uid", models.CharField(max_length=128)),
                ("space_id", models.BigIntegerField(db_index=True, null=True)),
                ("target_type", models.CharField(default="agent", max_length=16)),
                ("target_id", models.BigIntegerField(db_index=True)),
                ("target_name", models.CharField(default="", max_length=160)),
                ("target_version_id", models.BigIntegerField(null=True)),
                ("target_version_label", models.CharField(default="Draft", max_length=64)),
                ("baseline_experiment_id", models.CharField(default="", max_length=64)),
                ("evaluator_ids", models.JSONField(default=list)),
                ("tool_replay_mode", models.CharField(default="mock", max_length=24)),
                ("status", models.CharField(db_index=True, default="queued", max_length=24)),
                ("total_items", models.PositiveIntegerField(default=0)),
                ("completed_items", models.PositiveIntegerField(default=0)),
                ("passed_items", models.PositiveIntegerField(default=0)),
                ("failed_items", models.PositiveIntegerField(default=0)),
                ("pass_rate", models.FloatField(default=0.0)),
                ("avg_latency_ms", models.PositiveIntegerField(default=0)),
                ("summary_scores", models.JSONField(default=dict)),
                ("langfuse_experiment_id", models.CharField(default="", max_length=128)),
                ("langfuse_experiment_name", models.CharField(default="", max_length=255)),
                ("error_message", models.TextField(default="")),
                ("worker_claim_token", models.CharField(db_index=True, default="", max_length=64)),
                ("started_at", models.DateTimeField(null=True)),
                ("finished_at", models.DateTimeField(null=True)),
                ("create_time", models.DateTimeField(default=django.utils.timezone.now)),
                ("update_time", models.DateTimeField(default=django.utils.timezone.now)),
                (
                    "dataset",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        to="evaluations.evaldataset",
                    ),
                ),
            ],
            options={
                "db_table": "console_eval_experiment",
                "ordering": ["-create_time", "-id"],
                "indexes": [
                    models.Index(
                        fields=["scope_key", "target_type", "target_id", "create_time"],
                        name="eval_exp_scope_target",
                    ),
                    models.Index(fields=["status", "create_time"], name="eval_exp_status"),
                ],
            },
        ),
        migrations.CreateModel(
            name="EvalExperimentItem",
            fields=[
                (
                    "id",
                    models.CharField(
                        default=eval_models.experiment_item_uid,
                        max_length=64,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("input_text", models.TextField()),
                ("expected_output", models.TextField(default="")),
                ("actual_output", models.TextField(default="")),
                ("context_text", models.TextField(default="")),
                ("tool_calls", models.JSONField(default=list)),
                ("langfuse_trace_id", models.CharField(db_index=True, default="", max_length=64)),
                ("status", models.CharField(default="pending", max_length=24)),
                ("passed", models.BooleanField(default=False)),
                ("scores", models.JSONField(default=dict)),
                ("latency_ms", models.PositiveIntegerField(default=0)),
                ("error_message", models.TextField(default="")),
                ("create_time", models.DateTimeField(default=django.utils.timezone.now)),
                ("update_time", models.DateTimeField(default=django.utils.timezone.now)),
                (
                    "dataset_item",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        to="evaluations.evaldatasetitem",
                    ),
                ),
                (
                    "experiment",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="items",
                        to="evaluations.evalexperiment",
                    ),
                ),
            ],
            options={
                "db_table": "console_eval_experiment_item",
                "ordering": ["create_time", "id"],
            },
        ),
        migrations.CreateModel(
            name="EvalOnlineRule",
            fields=[
                (
                    "id",
                    models.CharField(
                        default=eval_models.rule_uid,
                        max_length=64,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("scope_key", models.CharField(db_index=True, max_length=128)),
                ("uid", models.CharField(max_length=128)),
                ("space_id", models.BigIntegerField(db_index=True, null=True)),
                ("target_type", models.CharField(default="agent", max_length=16)),
                ("target_id", models.BigIntegerField(db_index=True)),
                ("name", models.CharField(max_length=160)),
                ("langfuse_target", models.CharField(default="observation", max_length=24)),
                ("extra_condition", models.CharField(default="all", max_length=32)),
                ("filter_expression", models.CharField(default="", max_length=512)),
                ("filter_config", models.JSONField(default=list)),
                ("sampling_rate", models.PositiveSmallIntegerField(default=15)),
                ("evaluator_ids", models.JSONField(default=list)),
                ("variable_mapping_override", models.JSONField(default=dict)),
                ("enabled", models.BooleanField(db_index=True, default=True)),
                ("langfuse_rule_id", models.CharField(db_index=True, default="", max_length=128)),
                ("last_polled_at", models.DateTimeField(null=True)),
                ("is_deleted", models.BooleanField(db_index=True, default=False)),
                ("create_time", models.DateTimeField(default=django.utils.timezone.now)),
                ("update_time", models.DateTimeField(default=django.utils.timezone.now)),
            ],
            options={
                "db_table": "console_eval_online_rule",
                "indexes": [
                    models.Index(
                        fields=["scope_key", "target_type", "target_id", "is_deleted"],
                        name="eval_rule_scope_target",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="EvalReviewItem",
            fields=[
                (
                    "id",
                    models.CharField(
                        default=eval_models.review_uid,
                        max_length=64,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("scope_key", models.CharField(db_index=True, max_length=128)),
                ("uid", models.CharField(max_length=128)),
                ("space_id", models.BigIntegerField(db_index=True, null=True)),
                ("target_type", models.CharField(default="agent", max_length=16)),
                ("target_id", models.BigIntegerField(db_index=True)),
                ("source", models.CharField(default="offline", max_length=24)),
                ("experiment_id", models.CharField(default="", max_length=64)),
                ("experiment_item_id", models.CharField(default="", max_length=64)),
                ("langfuse_trace_id", models.CharField(db_index=True, default="", max_length=64)),
                ("langfuse_queue_item_id", models.CharField(default="", max_length=128)),
                ("input_text", models.TextField(default="")),
                ("actual_output", models.TextField(default="")),
                ("expected_output", models.TextField(default="")),
                ("scores_snapshot", models.JSONField(default=dict)),
                ("human_label", models.CharField(default="pending", max_length=24)),
                ("human_comment", models.TextField(default="")),
                ("failure_category", models.CharField(default="", max_length=64)),
                ("status", models.CharField(db_index=True, default="pending", max_length=32)),
                ("assignee_uid", models.CharField(default="", max_length=128)),
                ("added_dataset_id", models.CharField(default="", max_length=64)),
                ("create_time", models.DateTimeField(default=django.utils.timezone.now)),
                ("update_time", models.DateTimeField(default=django.utils.timezone.now)),
            ],
            options={
                "db_table": "console_eval_review_item",
                "ordering": ["-create_time", "-id"],
                "indexes": [
                    models.Index(fields=["scope_key", "status"], name="eval_rev_scope_status"),
                ],
            },
        ),
    ]
