import json
from copy import deepcopy
from collections.abc import Mapping

from django.http import QueryDict
from rest_framework import serializers

from .models import DocumentRequirementDetail, GRN, GRNApiSyncLog, Item, Supplier, ValueDetail


DOCUMENT_DETAIL_FIELDS = (
    'po_no',
    'po_date',
    'grn_no',
    'grn_date',
    'supplier_invoice_no',
    'supplier_invoice_date',
    'gateentry_bookno',
    'gateentry_bookdate',
    'tolerance',
)

def _parse_json_string(value):
    if not isinstance(value, str):
        return value

    trimmed = value.strip()
    if not trimmed:
        return value

    if trimmed[0] not in '{[' or trimmed[-1] not in '}]':
        return value

    try:
        return json.loads(trimmed)
    except json.JSONDecodeError:
        return value


def _coerce_data(value):
    if isinstance(value, QueryDict):
        return {
            key: _coerce_data(values if len(values) > 1 else values[0])
            for key, values in value.lists()
        }

    if isinstance(value, Mapping):
        return {key: _coerce_data(item) for key, item in value.items()}

    if isinstance(value, list):
        return [_coerce_data(item) for item in value]

    parsed = _parse_json_string(value)
    if parsed is not value:
        return _coerce_data(parsed)
    return value


def _split_key(key):
    return [part for part in key.replace(']', '').replace('[', '.').split('.') if part]


def _assign_nested(target, parts, value):
    current = target

    for index, part in enumerate(parts):
        is_last = index == len(parts) - 1
        next_part = parts[index + 1] if not is_last else None

        if part.isdigit():
            list_index = int(part)
            while len(current) <= list_index:
                current.append({} if not (next_part and next_part.isdigit()) else [])

            if is_last:
                current[list_index] = value
                return

            next_container = current[list_index]
            expected_type = list if next_part and next_part.isdigit() else dict
            if not isinstance(next_container, expected_type):
                next_container = expected_type()
                current[list_index] = next_container
            current = next_container
            continue

        if is_last:
            current[part] = value
            return

        expected_type = list if next_part and next_part.isdigit() else dict
        next_container = current.get(part)
        if not isinstance(next_container, expected_type):
            next_container = expected_type()
            current[part] = next_container
        current = next_container


def _normalize_structured_request(data):
    if not isinstance(data, Mapping):
        return data

    if not any('[' in key or '.' in key for key in data):
        return data

    nested = {}
    for key, value in data.items():
        _assign_nested(nested, _split_key(str(key)), value)
    return nested


def _deep_merge_payload(existing, incoming):
    if isinstance(existing, Mapping) and isinstance(incoming, Mapping):
        merged = {key: deepcopy(value) for key, value in existing.items()}
        for key, value in incoming.items():
            merged[key] = _deep_merge_payload(merged.get(key), value)
        return merged

    if isinstance(incoming, list):
        return [deepcopy(item) for item in incoming]

    return deepcopy(incoming)


def normalize_grn_payload(data):
    payload = _coerce_data(data)

    if isinstance(payload, Mapping) and set(payload.keys()) == {'payload'}:
        payload = _coerce_data(payload.get('payload'))

    if not isinstance(payload, Mapping):
        return payload

    payload = dict(_normalize_structured_request(payload))
    document_details = payload.pop('document_details', {}) or {}

    if isinstance(document_details, Mapping):
        for field in DOCUMENT_DETAIL_FIELDS:
            if field in document_details and field not in payload:
                payload[field] = document_details.get(field)

    supplier_details = payload.get('supplier_details')
    if isinstance(supplier_details, Mapping):
        supplier_details = dict(supplier_details)
        supplier_name = str(supplier_details.get('contact_name', '')).strip()
        supplier_id = str(supplier_details.get('supplier_id', '')).strip()
        if not supplier_id and supplier_name:
            supplier_details['supplier_id'] = supplier_name.upper().replace(' ', '-')[:50]
        supplier_details.setdefault('trade_name', supplier_details.get('contact_name', ''))
        supplier_details.setdefault('contact_type', 'supplier')
        supplier_details.setdefault('address1', '')
        supplier_details.setdefault('address2', '')
        supplier_details.setdefault('location', '')
        supplier_details.setdefault('pincode', '')
        supplier_details.setdefault('state_name', '')
        supplier_details.setdefault('state_code', '')
        supplier_details.setdefault('country', 'India')
        supplier_details.setdefault('category', 'general')
        supplier_details.setdefault('phone_number', '')
        payload['supplier_details'] = supplier_details

    items = payload.get('items')
    if isinstance(items, Mapping):
        items = list(items.values())

    if isinstance(items, list):
        normalized_items = []
        for index, item in enumerate(items, start=1):
            if not isinstance(item, Mapping):
                normalized_items.append(item)
                continue

            current_item = dict(item)
            current_item.setdefault('item_id', f'ITEM-{index:03d}')
            current_item.setdefault('item_serial_number', index)
            current_item.setdefault('hsn_code', '')
            current_item.setdefault('total_quantity', current_item.get('quantity', ''))
            current_item.setdefault('accepted_qty', current_item.get('quantity', ''))
            current_item.setdefault('rejected_qty', '0')
            current_item.setdefault('unit', 'Nos')
            current_item.setdefault('discount', '')
            current_item.setdefault('igst_amount', '')
            current_item.setdefault('cgst_amount', '')
            current_item.setdefault('sgst_amount', '')
            normalized_items.append(current_item)
        payload['items'] = normalized_items

    payload.setdefault('document_requirement_details', {})

    value_details = payload.get('value_details')
    if isinstance(value_details, Mapping):
        value_details = dict(value_details)
        value_details.setdefault('freight_charge', '0')
        value_details.setdefault('loading_unloading_charge', '')
        value_details.setdefault('total_before_tax', '0')
        value_details.setdefault('total_tax_amount', '0')
        value_details.setdefault('total_after_tax', '0')
        payload['value_details'] = value_details
    else:
        payload.setdefault(
            'value_details',
            {
                'freight_charge': '0',
                'loading_unloading_charge': '',
                'total_before_tax': '0',
                'total_tax_amount': '0',
                'total_after_tax': '0',
            },
        )

    additional_details = payload.get('additional_details')
    if isinstance(additional_details, Mapping):
        payload['additional_details'] = dict(additional_details)
    else:
        payload.setdefault('additional_details', {})

    return payload


class SupplierSerializer(serializers.ModelSerializer):
    class Meta:
        model = Supplier
        fields = '__all__'
        extra_kwargs = {
            'supplier_id': {'required': False, 'allow_blank': True},
            'gstin': {'required': False, 'allow_blank': True, 'allow_null': True},
            'trade_name': {'required': False, 'allow_blank': True},
            'contact_type': {'required': False, 'allow_blank': True},
            'address1': {'required': False, 'allow_blank': True},
            'address2': {'required': False, 'allow_blank': True, 'allow_null': True},
            'location': {'required': False, 'allow_blank': True},
            'pincode': {'required': False, 'allow_blank': True},
            'state_name': {'required': False, 'allow_blank': True},
            'state_code': {'required': False, 'allow_blank': True},
            'country': {'required': False, 'allow_blank': True},
            'person_name': {'required': False, 'allow_blank': True, 'allow_null': True},
            'phone_number': {'required': False, 'allow_blank': True},
            'email': {'required': False, 'allow_blank': True, 'allow_null': True},
            'category': {'required': False, 'allow_blank': True},
            'segment': {'required': False, 'allow_blank': True, 'allow_null': True},
            'sub_segment': {'required': False, 'allow_blank': True, 'allow_null': True},
            'sales_contact_id': {'required': False, 'allow_blank': True, 'allow_null': True},
            'currency': {'required': False, 'allow_blank': True, 'allow_null': True},
        }


class DocumentRequirementDetailSerializer(serializers.ModelSerializer):
    class Meta:
        model = DocumentRequirementDetail
        exclude = ('id', 'grn')


class ValueDetailSerializer(serializers.ModelSerializer):
    class Meta:
        model = ValueDetail
        exclude = ('id', 'grn')


class NormalizedUnitChoiceField(serializers.ChoiceField):
    def __init__(self, *args, aliases=None, **kwargs):
        self.aliases = aliases or {}
        super().__init__(*args, **kwargs)

    def to_internal_value(self, data):
        normalized = str(data or '').strip()
        if normalized:
            normalized = self.aliases.get(normalized.lower(), normalized)
        return super().to_internal_value(normalized)


class ItemSerializer(serializers.ModelSerializer):
    UNIT_ALIASES = {
        'kg': Item.UnitChoices.KG,
        'kgs': Item.UnitChoices.KG,
        'kilogram': Item.UnitChoices.KG,
        'kilograms': Item.UnitChoices.KG,
        'l': Item.UnitChoices.LITRE,
        'lt': Item.UnitChoices.LITRE,
        'ltr': Item.UnitChoices.LITRE,
        'litre': Item.UnitChoices.LITRE,
        'litres': Item.UnitChoices.LITRE,
        'liter': Item.UnitChoices.LITRE,
        'liters': Item.UnitChoices.LITRE,
        'no': Item.UnitChoices.NOS,
        'nos': Item.UnitChoices.NOS,
        'number': Item.UnitChoices.NOS,
        'numbers': Item.UnitChoices.NOS,
        'piece': Item.UnitChoices.NOS,
        'pieces': Item.UnitChoices.NOS,
    }

    unit = NormalizedUnitChoiceField(
        choices=Item.UnitChoices.choices,
        aliases=UNIT_ALIASES,
        default=Item.UnitChoices.NOS,
        required=False,
    )

    class Meta:
        model = Item
        exclude = ('id', 'grn')
        extra_kwargs = {
            'hsn_code': {'required': False, 'allow_blank': True},
            'total_quantity': {'required': False, 'allow_blank': True},
            'accepted_qty': {'required': False, 'allow_blank': True},
            'discount': {'required': False, 'allow_blank': True, 'allow_null': True},
            'igst_amount': {'required': False, 'allow_blank': True, 'allow_null': True},
            'cgst_amount': {'required': False, 'allow_blank': True, 'allow_null': True},
            'sgst_amount': {'required': False, 'allow_blank': True, 'allow_null': True},
        }


class GRNApiSyncLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = GRNApiSyncLog
        fields = [
            'id',
            'api_status',
            'api_response',
            'receiver_response',
            'api_sent_at',
            'http_status_code',
            'receiver_url',
            'created_at',
        ]


class GRNSerializer(serializers.ModelSerializer):
    supplier_details = SupplierSerializer(source='supplier')
    document_requirement_details = DocumentRequirementDetailSerializer(required=False)
    value_details = ValueDetailSerializer(required=False)
    items = ItemSerializer(many=True, allow_empty=False)
    additional_details = serializers.JSONField(required=False, write_only=True)
    latest_api_log = serializers.SerializerMethodField()

    class Meta:
        model = GRN
        fields = [
            'id',
            'po_no',
            'po_date',
            'grn_no',
            'grn_date',
            'supplier_invoice_no',
            'supplier_invoice_date',
            'gateentry_bookno',
            'gateentry_bookdate',
            'tolerance',
            'supplier_details',
            'document_requirement_details',
            'value_details',
            'items',
            'additional_details',
            'status',
            'api_status',
            'api_response',
            'api_sent_at',
            'latest_api_log',
            'raw_payload',
            'api_source',
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'status',
            'api_status',
            'api_response',
            'api_sent_at',
            'latest_api_log',
            'raw_payload',
            'api_source',
            'created_at',
            'updated_at',
        ]

    def to_internal_value(self, data):
        return super().to_internal_value(normalize_grn_payload(data))

    def validate_items(self, items):
        if not items:
            raise serializers.ValidationError('At least one GRN item is required.')
        return items

    def create(self, validated_data):
        supplier_data = validated_data.pop('supplier')
        doc_req_data = validated_data.pop('document_requirement_details', {})
        value_data = validated_data.pop('value_details', {})
        items_data = validated_data.pop('items', [])
        validated_data.pop('additional_details', None)

        supplier = Supplier.objects.create(**supplier_data)

        grn = GRN.objects.create(supplier=supplier, **validated_data)
        DocumentRequirementDetail.objects.create(grn=grn, **doc_req_data)
        ValueDetail.objects.create(grn=grn, **value_data)

        for item_data in items_data:
            Item.objects.create(grn=grn, **item_data)

        return grn

    def update(self, instance, validated_data):
        normalized_input = normalize_grn_payload(self.initial_data)

        supplier_data = validated_data.pop('supplier', None)
        doc_req_data = validated_data.pop('document_requirement_details', None)
        value_data = validated_data.pop('value_details', None)
        items_data = validated_data.pop('items', None)
        additional_details = validated_data.pop('additional_details', serializers.empty)

        for field, value in validated_data.items():
            setattr(instance, field, value)
        instance.save()

        if supplier_data is not None:
            supplier = instance.supplier
            for field, value in supplier_data.items():
                setattr(supplier, field, value)
            supplier.save()

        if doc_req_data is not None:
            document_requirement, _ = DocumentRequirementDetail.objects.get_or_create(grn=instance)
            for field, value in doc_req_data.items():
                setattr(document_requirement, field, value)
            document_requirement.save()

        if value_data is not None:
            value_detail, _ = ValueDetail.objects.get_or_create(grn=instance)
            for field, value in value_data.items():
                setattr(value_detail, field, value)
            value_detail.save()

        if items_data is not None:
            instance.items.all().delete()
            for item_data in items_data:
                Item.objects.create(grn=instance, **item_data)

        existing_payload = deepcopy(instance.raw_payload or {})
        incoming_payload = normalized_input if isinstance(normalized_input, Mapping) else {}
        merged_payload = _deep_merge_payload(existing_payload, incoming_payload)

        if additional_details is not serializers.empty:
            merged_payload['additional_details'] = _deep_merge_payload(
                merged_payload.get('additional_details', {}),
                additional_details,
            )

        document_requirement = getattr(instance, 'document_requirement_details', None)
        value_detail = getattr(instance, 'value_details', None)

        merged_payload['document_details'] = {
            'po_no': instance.po_no,
            'po_date': str(instance.po_date),
            'grn_no': instance.grn_no,
            'grn_date': str(instance.grn_date),
            'supplier_invoice_no': instance.supplier_invoice_no,
            'supplier_invoice_date': str(instance.supplier_invoice_date),
            'gateentry_bookno': instance.gateentry_bookno or '',
            'gateentry_bookdate': instance.gateentry_bookdate or '',
            'tolerance': instance.tolerance,
        }
        merged_payload['document_requirement_details'] = {
            'req_date': getattr(document_requirement, 'req_date', None) or '',
            'req_person_name': getattr(document_requirement, 'req_person_name', None) or '',
            'req_person_id': getattr(document_requirement, 'req_person_id', None) or '',
            'req_department': getattr(document_requirement, 'req_department', None) or '',
            'req_reason': getattr(document_requirement, 'req_reason', None) or '',
        }
        merged_payload['supplier_details'] = {
            'supplier_id': instance.supplier.supplier_id,
            'gstin': instance.supplier.gstin or '',
            'contact_name': instance.supplier.contact_name,
            'trade_name': instance.supplier.trade_name,
            'contact_type': instance.supplier.contact_type,
            'address1': instance.supplier.address1,
            'address2': instance.supplier.address2 or '',
            'location': instance.supplier.location,
            'pincode': instance.supplier.pincode,
            'state_name': instance.supplier.state_name,
            'state_code': instance.supplier.state_code,
            'country': instance.supplier.country,
            'person_name': instance.supplier.person_name or '',
            'phone_number': instance.supplier.phone_number,
            'email': instance.supplier.email or '',
            'category': instance.supplier.category,
            'segment': instance.supplier.segment or '',
            'sub_segment': instance.supplier.sub_segment or '',
            'sales_contact_id': instance.supplier.sales_contact_id or '',
            'currency': instance.supplier.currency or '',
        }
        merged_payload['items'] = [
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
                'total_amount': str(item.total_amount),
                'discount': item.discount or '',
                'assessable_value': str(item.assessable_value),
                'gst_rate': item.gst_rate,
                'igst_amount': item.igst_amount or '',
                'cgst_amount': item.cgst_amount or '',
                'sgst_amount': item.sgst_amount or '',
                'total_item_value': item.total_item_value,
            }
            for item in instance.items.all().order_by('item_serial_number', 'id')
        ]
        merged_payload['value_details'] = {
            'freight_charge': str(getattr(value_detail, 'freight_charge', '') or ''),
            'loading_unloading_charge': getattr(value_detail, 'loading_unloading_charge', None) or '',
            'total_before_tax': float(getattr(value_detail, 'total_before_tax', 0) or 0),
            'total_tax_amount': float(getattr(value_detail, 'total_tax_amount', 0) or 0),
            'total_after_tax': float(getattr(value_detail, 'total_after_tax', 0) or 0),
        }
        merged_payload.setdefault('additional_details', {})

        instance.raw_payload = merged_payload
        instance.save(update_fields=['raw_payload', 'updated_at'])

        return instance

    def get_latest_api_log(self, instance):
        latest_log = instance.api_logs.first()
        if latest_log is None:
            return None
        return GRNApiSyncLogSerializer(latest_log).data

    def to_representation(self, instance):
        data = super().to_representation(instance)

        return {
            'id': data['id'],
            'status': data['status'],
            'api_status': data['api_status'],
            'api_response': data['api_response'],
            'api_sent_at': data['api_sent_at'],
            'latest_api_log': data['latest_api_log'],
            'document_details': {
                'po_no': data['po_no'],
                'po_date': data['po_date'],
                'grn_no': data['grn_no'],
                'grn_date': data['grn_date'],
                'supplier_invoice_no': data['supplier_invoice_no'],
                'supplier_invoice_date': data['supplier_invoice_date'],
                'gateentry_bookno': data['gateentry_bookno'],
                'gateentry_bookdate': data['gateentry_bookdate'],
                'tolerance': data['tolerance'],
            },
            'document_requirement_details': data['document_requirement_details'],
            'supplier_details': data['supplier_details'],
            'items': data['items'],
            'value_details': data['value_details'],
            'additional_details': (instance.raw_payload or {}).get('additional_details', {}),
            'api_source': data['api_source'],
            'created_at': data['created_at'],
            'updated_at': data['updated_at'],
        }
