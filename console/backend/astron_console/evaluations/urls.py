from django.urls import path

from . import views

urlpatterns = [
    path("evaluations/targets", views.targets_catalog),
    path(
        "evaluations/targets/<str:target_type>/<int:target_id>/profile",
        views.target_profile,
    ),
    path(
        "evaluations/targets/<str:target_type>/<int:target_id>/history-runs",
        views.target_history_candidates,
    ),
    path("evaluations/models", views.judge_models),
    path("evaluations/evaluators", views.evaluators_collection),
    path("evaluations/evaluators/<str:evaluator_id>", views.evaluator_detail),
    path("evaluations/evaluators/<str:evaluator_id>/dry-run", views.evaluator_dry_run),
    path("evaluations/datasets/clone-sample", views.dataset_clone_sample),
    path("evaluations/datasets", views.datasets_collection),
    path("evaluations/datasets/<str:dataset_id>", views.dataset_detail),
    path("evaluations/datasets/<str:dataset_id>/items", views.dataset_items_collection),
    path("evaluations/datasets/<str:dataset_id>/import", views.dataset_import_items),
    path(
        "evaluations/datasets/<str:dataset_id>/items/<str:item_id>",
        views.dataset_item_detail,
    ),
    path("evaluations/combos", views.combos_collection),
    path("evaluations/combos/<str:combo_id>", views.combo_detail),
    path("evaluations/experiments/compare", views.experiments_compare),
    path("evaluations/experiments", views.experiments_collection),
    path("evaluations/experiments/<str:experiment_id>", views.experiment_detail),
    path(
        "evaluations/experiments/<str:experiment_id>/items/<str:item_id>/rerun",
        views.experiment_item_rerun,
    ),
    path("evaluations/history-evals", views.history_evals_collection),
    path("evaluations/history-evals/<str:history_run_id>", views.history_eval_detail),
    path("evaluations/history-sample", views.history_sample_to_dataset),
    path("evaluations/history-unsample", views.history_unsample_from_dataset),
    path("evaluations/traces/<str:trace_id>", views.trace_detail),
]
