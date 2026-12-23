"""Durable background worker executing queued offline experiments and online code rules."""

import logging
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from astron_console.evaluations.builtin_catalog import ensure_official_catalog
from astron_console.evaluations.replay_runner import (
    claim_queued_experiment,
    execute_experiment_sync,
    poll_online_code_rules,
)

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Execute queued Agent/Workflow evaluation experiments and online code-rule checks"

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Run a single polling pass and exit")

    def handle(self, *args, **options):
        ensure_official_catalog()
        next_online_poll = 0.0
        while True:
            close_old_connections()
            exp_id = claim_queued_experiment()
            if exp_id:
                logger.info("Evaluation worker claimed experiment=%s", exp_id)
                execute_experiment_sync(exp_id)
            if time.monotonic() >= next_online_poll:
                try:
                    poll_online_code_rules()
                except Exception as exc:
                    logger.warning("Online code-rule polling error: %s", exc)
                next_online_poll = time.monotonic() + 30.0
            if options["once"]:
                return
            if not exp_id:
                time.sleep(1.0)
