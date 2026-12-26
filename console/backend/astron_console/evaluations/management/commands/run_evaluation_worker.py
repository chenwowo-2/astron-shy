"""Durable background worker executing queued gate experiments and history inspection batches."""

import logging
import threading
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from astron_console.evaluations.builtin_catalog import ensure_official_catalog
from astron_console.evaluations.history_engine import (
    claim_queued_history_run,
    execute_history_run_sync,
    recover_orphaned_running_history_runs,
)
from astron_console.evaluations.replay_runner import (
    claim_queued_experiment,
    execute_experiment_sync,
    recover_orphaned_running_experiments,
)

logger = logging.getLogger(__name__)


def _experiment_loop(stop_event: threading.Event) -> None:
    while not stop_event.is_set():
        close_old_connections()
        try:
            exp_id = claim_queued_experiment()
            if exp_id:
                logger.info("Evaluation worker claimed experiment=%s", exp_id)
                execute_experiment_sync(exp_id)
                continue
        except Exception:
            logger.exception("Experiment worker loop error")
        stop_event.wait(1.0)


def _history_loop(stop_event: threading.Event) -> None:
    while not stop_event.is_set():
        close_old_connections()
        try:
            hr_id = claim_queued_history_run()
            if hr_id:
                logger.info("Evaluation worker claimed history_run=%s", hr_id)
                execute_history_run_sync(hr_id)
                continue
        except Exception:
            logger.exception("History worker loop error")
        stop_event.wait(1.0)


class Command(BaseCommand):
    help = "Execute queued gate evaluation experiments and historical data inspection runs"

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Run a single polling pass and exit")

    def handle(self, *args, **options):
        ensure_official_catalog()
        recovered_exp = recover_orphaned_running_experiments()
        recovered_hr = recover_orphaned_running_history_runs()
        if recovered_exp or recovered_hr:
            logger.warning(
                "Recovered orphaned running jobs on startup: experiments=%s history_runs=%s",
                recovered_exp,
                recovered_hr,
            )

        if options["once"]:
            close_old_connections()
            exp_id = claim_queued_experiment()
            if exp_id:
                execute_experiment_sync(exp_id)
            hr_id = claim_queued_history_run()
            if hr_id:
                execute_history_run_sync(hr_id)
            return

        stop_event = threading.Event()
        t_exp = threading.Thread(target=_experiment_loop, args=(stop_event,), name="eval-exp-worker", daemon=True)
        t_hist = threading.Thread(target=_history_loop, args=(stop_event,), name="eval-hist-worker", daemon=True)
        t_exp.start()
        t_hist.start()
        try:
            while t_exp.is_alive() and t_hist.is_alive():
                time.sleep(2.0)
        except KeyboardInterrupt:
            stop_event.set()
