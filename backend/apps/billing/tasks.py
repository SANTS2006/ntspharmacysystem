from celery import shared_task

from . import plan_services


@shared_task
def apply_price_changes():
    """Beat task: put future-dated plan prices into effect on their day."""
    return plan_services.apply_due_price_changes()


@shared_task
def run_lifecycle():
    """Beat task (hourly): expire trials, invoice renewals, pause overdue pharmacies. Idempotent."""
    from . import lifecycle
    return lifecycle.run_all()
