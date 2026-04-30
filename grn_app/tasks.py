from celery import shared_task

from .integrations import build_external_grn_payload, send_grn_to_external_api


@shared_task
def sync_grn_to_external_api(grn_id):
    return send_grn_to_external_api(grn_id)


def perform_grn_sync(grn_id):
    return send_grn_to_external_api(grn_id)


def dispatch_grn_sync(grn_id):
    return send_grn_to_external_api(grn_id)


__all__ = [
    'build_external_grn_payload',
    'dispatch_grn_sync',
    'perform_grn_sync',
    'send_grn_to_external_api',
    'sync_grn_to_external_api',
]
