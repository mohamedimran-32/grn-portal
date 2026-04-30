import random

from django.db import migrations


RESPONSE_CODE_LENGTH = 6


def _is_response_code(value):
    normalized = str(value or '').strip()
    return normalized.isdigit() and len(normalized) == RESPONSE_CODE_LENGTH


def _generate_response_code(grn_model, log_model):
    while True:
        code = str(random.randint(100000, 999999))
        if not log_model.objects.filter(api_response=code).exists() and not grn_model.objects.filter(api_response=code).exists():
            return code


def _derive_status_value(api_status):
    if api_status in {'sent', 'duplicate'}:
        return 'sent'
    if api_status == 'failed':
        return 'failed'
    return 'pending'


def normalize_api_response_codes(apps, schema_editor):
    GRN = apps.get_model('grn_app', 'GRN')
    GRNApiSyncLog = apps.get_model('grn_app', 'GRNApiSyncLog')

    for log in GRNApiSyncLog.objects.all().order_by('id'):
        if _is_response_code(log.api_response):
            continue

        GRNApiSyncLog.objects.filter(pk=log.pk).update(
            api_response=_generate_response_code(GRN, GRNApiSyncLog),
        )

    for grn in GRN.objects.all().order_by('id'):
        logs = list(
            GRNApiSyncLog.objects.filter(grn_id=grn.id).order_by('-api_sent_at', '-created_at', '-id')
        )

        if logs:
            latest_log = logs[0]
            update_fields = {
                'api_status': latest_log.api_status,
                'api_response': latest_log.api_response,
                'status': _derive_status_value(latest_log.api_status),
            }
            if latest_log.api_sent_at is not None:
                update_fields['api_sent_at'] = latest_log.api_sent_at

            GRN.objects.filter(pk=grn.pk).update(**update_fields)
            continue

        has_sync_history = bool(grn.api_response or grn.api_sent_at or grn.api_status != 'pending')
        if not has_sync_history:
            continue

        response_code = grn.api_response if _is_response_code(grn.api_response) else _generate_response_code(GRN, GRNApiSyncLog)
        api_sent_at = grn.api_sent_at or grn.updated_at or grn.created_at

        GRNApiSyncLog.objects.create(
            grn_id=grn.id,
            api_status=grn.api_status,
            request_payload=grn.raw_payload,
            api_response=response_code,
            api_sent_at=api_sent_at,
            receiver_url=None,
        )

        GRN.objects.filter(pk=grn.pk).update(
            api_response=response_code,
            api_sent_at=api_sent_at,
            status=_derive_status_value(grn.api_status),
        )


class Migration(migrations.Migration):

    dependencies = [
        ('grn_app', '0003_grn_api_status_grnapisynclog_and_more'),
    ]

    operations = [
        migrations.RunPython(normalize_api_response_codes, migrations.RunPython.noop),
    ]
