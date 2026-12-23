from django.urls import path

from . import views

urlpatterns = [
    path("evaluations/targets", views.targets_catalog),
    path(
        "evaluations/targets/<str:target_type>/<int:target_id>/init",
        views.init_target_evaluation,
    ),
    path(
        "evaluations/targets/<str:target_type>/<int:target_id>/profile",
        views.target_profile,
    ),
    path(
        "evaluations/targets/<str:target_type>/<int:target_id>/traces",
        views.target_traces,
    ),
    path("evaluations/models", views.judge_models),
    path("evaluations/evaluators", views.evaluators_collection),
    path("evaluations/evaluators/<str:evaluator_id>", views.evaluator_detail),
    path("evaluations/evaluators/<str:evaluator_id>/fork", views.evaluator_fork),
    path("evaluations/evaluators/<str:evaluator_id>/dry-run", views.evaluator_dry_run),
    path("evaluations/evaluators/<str:evaluator_id>/calibrate", views.evaluator_calibrate),
    path("evaluations/suites", views.suites_collection),
    path("evaluations/suites/<str:suite_id>", views.suite_detail),
    path("evaluations/suites/<str:suite_id>/clone", views.suite_clone),
    path("evaluations/datasets/samples", views.dataset_samples),
    path("evaluations/datasets/clone-sample", views.dataset_clone_sample),
    path("evaluations/datasets", views.datasets_collection),
    path("evaluations/datasets/<str:dataset_id>", views.dataset_detail),
    path("evaluations/datasets/<str:dataset_id>/items", views.dataset_items_collection),
    path(
        "evaluations/datasets/<str:dataset_id>/items/<str:item_id>",
        views.dataset_item_detail,
    ),
    path("evaluations/experiments/compare", views.experiments_compare),
    path("evaluations/experiments", views.experiments_collection),
    path("evaluations/experiments/<str:experiment_id>", views.experiment_detail),
    path("evaluations/experiments/<str:experiment_id>/stream", views.experiment_stream),
    path(
        "evaluations/experiments/<str:experiment_id>/items/<str:item_id>/rerun",
        views.experiment_item_rerun,
    ),
    path("evaluations/rules", views.rules_collection),
    path("evaluations/rules/<str:rule_id>", views.rule_detail),
    path("evaluations/batch-eval", views.batch_online_eval),
    path("evaluations/reviews", views.reviews_collection),
    path("evaluations/reviews/<str:review_id>/resolve", views.review_resolve),
    path("evaluations/reviews/<str:review_id>/add-to-dataset", views.review_add_to_dataset),
    path("evaluations/traces/<str:trace_id>", views.trace_detail),
]
