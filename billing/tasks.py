"""Celery tasks for billing maintenance."""

from __future__ import annotations

import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(name="billing.expire_subscriptions")
def expire_subscriptions_task() -> int:
    """Mark past-due ACTIVE subscriptions as EXPIRED."""
    from billing.services import expire_subscriptions

    count = expire_subscriptions()
    logger.info("expire_subscriptions updated=%s", count)
    return count
