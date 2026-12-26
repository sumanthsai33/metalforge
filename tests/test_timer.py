"""The operator's timer: how often it looks, and how soon it looks again after an error."""

import kopf

from app.controller import main


def timer() -> kopf.TimerHandler:
    handlers = kopf.get_default_registry()._spawning.get_all_handlers()
    return next(h for h in handlers if h.id == "tick")


def test_a_failed_tick_is_retried_at_the_normal_interval_not_kopfs_60_s() -> None:
    handler = timer()

    assert handler.interval == main.INTERVAL
    assert handler.backoff == main.INTERVAL  # left unset, Kopf waits 60 s after any error
    assert kopf.OperatorSettings().execution.default_backoff == 60  # what this setting avoids
