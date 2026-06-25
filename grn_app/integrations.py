import json
import logging
from decimal import Decimal

import requests
from django.conf import settings
from django.utils import timezone

from .models import GRN, GRNApiSyncLog

logger = logging.getLogger(__name__)


class WPEPayloadValidationError(ValueError):
    def __init__(self, errors):
        self.errors = errors
        super().__init__('WPE GRN payload is missing required send fields.')


def _optional_text(value, default=''):
    if value in {None, ''}:
        return default
    return value


def _nullable_text(value):
    return _optional_text(value, default='NULL')


def _decimal_string(value, default='0.00'):
    if value in {None, ''}:
        return default
    try:
        return f'{Decimal(str(value)):.2f}'
    except Exception:
        return str(value)


def _numeric_value(value, default=0):
    if value in {None, ''}:
        return default
    try:
        return float(Decimal(str(value)))
    except Exception:
        return default


def _serialize_response_body(value):
    if value is None:
        return ''
    if isinstance(value, str):
        return value
    return json.dumps(value, default=str)


def _has_text(value):
    return value is not None and str(value).strip() != ''


def validate_wpe_grn_payload(payload):
    errors = {}
    document_details = payload.get('document_details') if isinstance(payload, dict) else None
    supplier_details = payload.get('supplier_details') if isinstance(payload, dict) else None
    items = payload.get('items') if isinstance(payload, dict) else None

    for field in ('grn_no', 'po_no', 'grn_date'):
        value = document_details.get(field) if isinstance(document_details, dict) else None
        if not _has_text(value):
            errors[f'document_details.{field}'] = ['This field is required before sending to WPE.']

    supplier_id = supplier_details.get('supplier_id') if isinstance(supplier_details, dict) else None
    if not _has_text(supplier_id):
        errors['supplier_details.supplier_id'] = ['This field is required before sending to WPE.']

    if not isinstance(items, list) or not items:
        errors['items'] = ['At least one item is required before sending to WPE.']

    if errors:
        raise WPEPayloadValidationError(errors)

    return payload


def build_external_grn_payload(grn):
    document_requirement = getattr(grn, 'document_requirement_details', None)
    value_details = getattr(grn, 'value_details', None)

    payload = {
        'document_details': {
            'po_no': grn.po_no,
            'po_date': str(grn.po_date),
            'grn_no': grn.grn_no,
            'grn_date': str(grn.grn_date),
            'supplier_invoice_no': grn.supplier_invoice_no,
            'supplier_invoice_date': str(grn.supplier_invoice_date),
            'gateentry_bookno': _optional_text(grn.gateentry_bookno),
            'gateentry_bookdate': _optional_text(grn.gateentry_bookdate),
            'tolerance': grn.tolerance,
        },
        'document_requirement_details': {
            'req_date': _nullable_text(getattr(document_requirement, 'req_date', None)),
            'req_person_name': _nullable_text(getattr(document_requirement, 'req_person_name', None)),
            'req_person_id': _nullable_text(getattr(document_requirement, 'req_person_id', None)),
            'req_department': _nullable_text(getattr(document_requirement, 'req_department', None)),
            'req_reason': _optional_text(getattr(document_requirement, 'req_reason', None)),
        },
        'supplier_details': {
            'supplier_id': grn.supplier.supplier_id,
            'gstin': _optional_text(grn.supplier.gstin),
            'contact_name': grn.supplier.contact_name,
            'trade_name': grn.supplier.trade_name,
            'contact_type': grn.supplier.contact_type,
            'address1': grn.supplier.address1,
            'address2': _optional_text(grn.supplier.address2),
            'location': grn.supplier.location,
            'pincode': grn.supplier.pincode,
            'state_name': grn.supplier.state_name,
            'state_code': grn.supplier.state_code,
            'country': grn.supplier.country,
            'person_name': _optional_text(grn.supplier.person_name),
            'phone_number': grn.supplier.phone_number,
            'email': _optional_text(grn.supplier.email),
            'category': grn.supplier.category,
            'segment': _optional_text(grn.supplier.segment),
            'sub_segment': _optional_text(grn.supplier.sub_segment),
            'sales_contact_id': _optional_text(grn.supplier.sales_contact_id),
            'currency': _optional_text(grn.supplier.currency),
        },
        'items': [],
        'value_details': {
            'freight_charge': _decimal_string(getattr(value_details, 'freight_charge', None)),
            'loading_unloading_charge': _optional_text(getattr(value_details, 'loading_unloading_charge', None)),
            'total_before_tax': _numeric_value(getattr(value_details, 'total_before_tax', None)),
            'total_tax_amount': _numeric_value(getattr(value_details, 'total_tax_amount', None)),
            'total_after_tax': _numeric_value(getattr(value_details, 'total_after_tax', None)),
        },
    }

    for item in grn.items.all().order_by('item_serial_number', 'id'):
        payload['items'].append(
            {
                'item_id': item.item_id,
                'item_serial_number': item.item_serial_number,
                'product_description': item.product_description,
                'hsn_code': item.hsn_code,
                'total_quantity': item.total_quantity,
                'quantity': item.quantity,
                'free_quantity': item.free_quantity,
                'accepted_qty': item.accepted_qty,
                'rejected_qty': item.rejected_qty,
                'unit': item.unit,
                'unit_price': item.unit_price,
                'total_amount': _numeric_value(item.total_amount),
                'discount': _optional_text(item.discount),
                'assessable_value': _numeric_value(item.assessable_value),
                'gst_rate': item.gst_rate,
                'igst_amount': _optional_text(item.igst_amount),
                'cgst_amount': _optional_text(item.cgst_amount),
                'sgst_amount': _optional_text(item.sgst_amount),
                'total_item_value': item.total_item_value,
            }
        )

    return payload


def _extract_receiver_response_code(response_data):
    """Extract response code from receiver's response, fallback to local generation."""
    if not isinstance(response_data, dict):
        return None
    for field in ('response_code', 'code', 'grn_code', 'ref_no', 'reference_no', 'id'):
        value = response_data.get(field)
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


def _map_receiver_status(response_data, http_status_code=None):
    if not isinstance(response_data, dict):
        return 'failed'

    receiver_status = str(response_data.get('status', '')).strip().lower()

    if http_status_code in {200, 201} and receiver_status == 'sent':
        return 'sent'
    if http_status_code == 200 and receiver_status == 'duplicate':
        return 'duplicate'

    return 'failed'


def _update_grn_sync_state(grn, *, api_status, api_response, api_sent_at):
    grn.api_status = api_status
    grn.api_response = api_response
    grn.api_sent_at = api_sent_at
    grn.status = 'sent' if api_status in {'sent', 'duplicate'} else 'failed'
    grn.save(update_fields=['api_status', 'api_response', 'api_sent_at', 'status', 'updated_at'])


def send_grn_to_external_api(grn):
    if not isinstance(grn, GRN):
        grn = (
            GRN.objects.select_related('supplier', 'document_requirement_details', 'value_details')
            .prefetch_related('items')
            .get(id=grn)
        )

    payload = build_external_grn_payload(grn)
    api_sent_at = timezone.now()
    receiver_url = settings.EXTERNAL_API_URL

    try:
        validate_wpe_grn_payload(payload)

        response = requests.post(
            receiver_url,
            json=payload,
            headers={
                'Content-Type': 'application/json',
                'Idempotency-Key': payload['document_details']['grn_no'],
            },
            timeout=settings.EXTERNAL_API_TIMEOUT,
        )
        try:
            response_data = response.json()
        except ValueError:
            response_data = {'response_text': response.text}

        api_status = _map_receiver_status(response_data, http_status_code=response.status_code)
        receiver_response = _serialize_response_body(response_data)
        response_code = _extract_receiver_response_code(response_data)

        if response.status_code == 400:
            logger.error(
                'WPE GRN sync rejected invalid payload',
                extra={
                    'grn_id': grn.id,
                    'grn_no': grn.grn_no,
                    'http_status_code': response.status_code,
                    'response_errors': response_data,
                    'response_code': response_code,
                },
            )
        elif api_status == 'failed':
            logger.error(
                'WPE GRN sync did not return a successful status',
                extra={
                    'grn_id': grn.id,
                    'grn_no': grn.grn_no,
                    'http_status_code': response.status_code,
                    'response_body': receiver_response,
                    'response_code': response_code,
                },
            )

        _update_grn_sync_state(
            grn,
            api_status=api_status,
            api_response=response_code,
            api_sent_at=api_sent_at,
        )
        GRNApiSyncLog.objects.create(
            grn=grn,
            api_status=api_status,
            request_payload=payload,
            api_response=response_code,
            receiver_response=response_data,
            api_sent_at=api_sent_at,
            http_status_code=response.status_code,
            receiver_url=receiver_url,
        )
        return {
            'api_status': api_status,
            'api_response': response_code,
            'api_sent_at': api_sent_at,
            'http_status_code': response.status_code,
            'errors': response_data if response.status_code == 400 else None,
        }
    except WPEPayloadValidationError as exc:
        logger.error(
            'WPE GRN payload validation failed before send',
            extra={
                'grn_id': grn.id,
                'grn_no': grn.grn_no,
                'validation_errors': exc.errors,
                'response_code': None,
            },
        )
        _update_grn_sync_state(
            grn,
            api_status='failed',
            api_response=None,
            api_sent_at=api_sent_at,
        )
        GRNApiSyncLog.objects.create(
            grn=grn,
            api_status='failed',
            request_payload=payload,
            api_response=None,
            receiver_response=None,
            api_sent_at=api_sent_at,
            receiver_url=receiver_url,
        )
        return {
            'api_status': 'failed',
            'api_response': None,
            'api_sent_at': api_sent_at,
            'http_status_code': None,
            'errors': exc.errors,
        }
    except Exception as exc:
        error_message = str(exc)
        logger.exception(
            'WPE GRN sync failed',
            extra={'grn_id': grn.id, 'grn_no': grn.grn_no, 'response_code': None},
        )
        _update_grn_sync_state(
            grn,
            api_status='failed',
            api_response=None,
            api_sent_at=api_sent_at,
        )
        GRNApiSyncLog.objects.create(
            grn=grn,
            api_status='failed',
            request_payload=payload,
            api_response=None,
            receiver_response=None,
            api_sent_at=api_sent_at,
            receiver_url=receiver_url,
        )
        logger.error(
            'WPE GRN sync failure details',
            extra={'grn_id': grn.id, 'grn_no': grn.grn_no, 'error_message': error_message},
        )
        return {
            'api_status': 'failed',
            'api_response': None,
            'api_sent_at': api_sent_at,
            'http_status_code': None,
            'errors': error_message,
        }
