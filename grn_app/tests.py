import json
from copy import deepcopy
from unittest.mock import Mock, patch

from django.test import override_settings
import requests
from rest_framework import status
from rest_framework.test import APITestCase

from .models import DocumentRequirementDetail, GRN, GRNApiSyncLog, Item, Supplier, ValueDetail
from .tasks import build_external_grn_payload, dispatch_grn_sync, perform_grn_sync


@override_settings(
    EXTERNAL_API_URL='http://127.0.0.1:9000/api/grn/grncreate/',
    EXTERNAL_API_TIMEOUT=5,
)
class GRNApiTests(APITestCase):
    maxDiff = None

    def setUp(self):
        self.payload = {
            'document_details': {
                'po_no': 'PO-1001',
                'po_date': '2026-04-27',
                'grn_no': '',
                'grn_date': '2026-04-27',
                'supplier_invoice_no': 'INV-42',
                'supplier_invoice_date': '2026-04-27',
                'gateentry_bookno': 'GATE-1',
                'gateentry_bookdate': '2026-04-27',
                'tolerance': 'No',
            },
            'document_requirement_details': {
                'req_date': '2026-04-27',
                'req_person_name': 'Anita',
                'req_person_id': 'EMP-10',
                'req_department': 'Stores',
                'req_reason': 'Material intake',
            },
            'supplier_details': {
                'supplier_id': 'SUP-001',
                'gstin': '29ABCDE1234F2Z5',
                'contact_name': 'ACME Metals',
                'trade_name': 'ACME Metals Pvt Ltd',
                'contact_type': 'supplier',
                'address1': 'Industrial Area',
                'address2': '',
                'location': 'Bengaluru',
                'pincode': '560001',
                'state_name': 'Karnataka',
                'state_code': 'KA',
                'country': 'India',
                'person_name': 'Rahul',
                'phone_number': '9999999999',
                'email': 'ops@acme.test',
                'category': 'raw-material',
                'segment': '',
                'sub_segment': '',
                'sales_contact_id': '',
                'currency': 'INR',
            },
            'items': [
                {
                    'item_id': 'ITEM-001',
                    'item_serial_number': 1,
                    'product_description': 'Steel Coil',
                    'hsn_code': '7208',
                    'total_quantity': '10',
                    'quantity': '10',
                    'free_quantity': 0,
                    'accepted_qty': '10',
                    'rejected_qty': '0',
                    'unit': 'Nos',
                    'unit_price': '100.00',
                    'total_amount': '1000.00',
                    'discount': '',
                    'assessable_value': '1000.00',
                    'gst_rate': '18',
                    'igst_amount': '180.00',
                    'cgst_amount': '',
                    'sgst_amount': '',
                    'total_item_value': '1180.00',
                }
            ],
            'value_details': {
                'freight_charge': '50.00',
                'loading_unloading_charge': '25.00',
                'total_before_tax': '1000.00',
                'total_tax_amount': '180.00',
                'total_after_tax': '1255.00',
            },
            'additional_details': {
                'site_name': 'Main Site',
                'approval_type': 'Normal',
                'driver_name': 'Suresh',
            },
        }

    def _mock_response(self, *, payload, status_code=200, text=''):
        response = Mock()
        response.status_code = status_code
        response.json.return_value = payload
        response.text = text or json.dumps(payload)
        return response

    @patch('grn_app.integrations.requests.post')
    def test_create_grn_persists_records_from_json_payload(self, mock_post):
        mock_post.return_value = self._mock_response(
            payload={'status': 'sent', 'received': True, 'response_code': 'WPE-GRN-000123'},
            status_code=201,
        )

        response = self.client.post('/api/grns/', self.payload, format='json', HTTP_ORIGIN='https://portal.example.com')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(GRN.objects.count(), 1)
        self.assertEqual(Supplier.objects.count(), 1)
        self.assertEqual(DocumentRequirementDetail.objects.count(), 1)
        self.assertEqual(ValueDetail.objects.count(), 1)
        self.assertEqual(Item.objects.count(), 1)
        self.assertEqual(GRNApiSyncLog.objects.count(), 1)

        grn = GRN.objects.select_related('supplier', 'document_requirement_details', 'value_details').get()
        sync_log = GRNApiSyncLog.objects.get()
        self.assertTrue(grn.grn_no.startswith('GRN-2604-'))
        self.assertEqual(grn.po_no, 'PO-1001')
        self.assertEqual(grn.api_source, 'https://portal.example.com')
        self.assertEqual(grn.supplier.contact_name, 'ACME Metals')
        self.assertEqual(grn.document_requirement_details.req_person_name, 'Anita')
        self.assertEqual(grn.value_details.total_after_tax, 1255)
        self.assertEqual(grn.items.get().product_description, 'Steel Coil')
        self.assertEqual(grn.raw_payload['additional_details']['site_name'], 'Main Site')
        self.assertEqual(grn.api_status, 'sent')
        self.assertIsNotNone(grn.api_sent_at)
        self.assertEqual(grn.api_response, 'WPE-GRN-000123')
        self.assertEqual(sync_log.api_response, 'WPE-GRN-000123')
        self.assertEqual(sync_log.receiver_response, {'status': 'sent', 'received': True, 'response_code': 'WPE-GRN-000123'})
        self.assertEqual(response.data['api_status'], 'sent')
        self.assertEqual(response.data['latest_api_log']['api_status'], 'sent')
        self.assertEqual(response.data['api_response'], 'WPE-GRN-000123')
        self.assertEqual(response.data['latest_api_log']['api_response'], 'WPE-GRN-000123')
        self.assertEqual(
            response.data['latest_api_log']['receiver_response'],
            {'status': 'sent', 'received': True, 'response_code': 'WPE-GRN-000123'},
        )
        self.assertEqual(mock_post.call_args.args[0], 'http://127.0.0.1:9000/api/grn/grncreate/')
        self.assertEqual(mock_post.call_args.kwargs['json']['document_details']['grn_no'], grn.grn_no)
        self.assertEqual(mock_post.call_args.kwargs['headers']['Content-Type'], 'application/json')
        self.assertEqual(mock_post.call_args.kwargs['headers']['Idempotency-Key'], grn.grn_no)
        self.assertEqual(mock_post.call_args.kwargs['timeout'], 5)

    @patch('grn_app.integrations.requests.post')
    def test_create_preserves_submitted_grn_number_as_idempotency_key(self, mock_post):
        mock_post.return_value = self._mock_response(payload={'status': 'sent', 'received': True})
        payload = deepcopy(self.payload)
        payload['document_details']['grn_no'] = 'GRN-2604-099'

        response = self.client.post('/api/grns/', payload, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        grn = GRN.objects.get()
        self.assertEqual(grn.grn_no, 'GRN-2604-099')
        self.assertEqual(mock_post.call_args.kwargs['json']['document_details']['grn_no'], 'GRN-2604-099')
        self.assertEqual(mock_post.call_args.kwargs['headers']['Idempotency-Key'], 'GRN-2604-099')

    @patch('grn_app.integrations.requests.post')
    def test_supplier_id_is_not_unique(self, mock_post):
        mock_post.return_value = self._mock_response(payload={'status': 'sent', 'received': True})
        first_payload = deepcopy(self.payload)
        second_payload = deepcopy(self.payload)
        first_payload['document_details']['grn_no'] = 'GRN-2604-101'
        second_payload['document_details']['grn_no'] = 'GRN-2604-102'
        second_payload['document_details']['po_no'] = 'PO-1002'
        second_payload['supplier_details']['trade_name'] = 'ACME Metals Second Entry'

        first_response = self.client.post('/api/grns/', first_payload, format='json')
        second_response = self.client.post('/api/grns/', second_payload, format='json')

        self.assertEqual(first_response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(second_response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Supplier.objects.filter(supplier_id='SUP-001').count(), 2)
        self.assertEqual(GRN.objects.count(), 2)

    @patch('grn_app.integrations.requests.post')
    def test_create_grn_accepts_form_encoded_payload_from_other_site(self, mock_post):
        mock_post.return_value = self._mock_response(payload={'status': 'duplicate', 'message': 'GRN already exists'})

        form_payload = {
            'document_details[po_no]': 'PO-2002',
            'document_details[po_date]': '2026-04-27',
            'document_details[grn_date]': '2026-04-27',
            'document_details[supplier_invoice_no]': 'INV-2002',
            'document_details[supplier_invoice_date]': '2026-04-27',
            'supplier_details[contact_name]': 'Form Supplier',
            'supplier_details[phone_number]': '8888888888',
            'items[0][product_description]': 'Copper Wire',
            'items[0][quantity]': '5',
            'items[0][accepted_qty]': '5',
            'items[0][unit_price]': '50.00',
            'items[0][total_amount]': '250.00',
            'items[0][assessable_value]': '250.00',
            'items[0][gst_rate]': '18',
            'items[0][total_item_value]': '295.00',
            'value_details[total_before_tax]': '250.00',
            'value_details[total_tax_amount]': '45.00',
            'value_details[total_after_tax]': '295.00',
        }

        response = self.client.post('/api/grns/', form_payload, format='multipart', HTTP_ORIGIN='https://vendor.example.com')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        grn = GRN.objects.select_related('supplier').get(po_no='PO-2002')
        self.assertEqual(grn.supplier.contact_name, 'Form Supplier')
        self.assertEqual(grn.items.get().product_description, 'Copper Wire')
        self.assertEqual(grn.raw_payload['items'][0]['quantity'], '5')
        self.assertEqual(grn.api_status, 'duplicate')
        self.assertIsNone(grn.api_response)
        self.assertEqual(response.data['api_status'], 'duplicate')
        self.assertIsNone(response.data['api_response'])
        self.assertEqual(GRNApiSyncLog.objects.count(), 1)

    @patch('grn_app.integrations.requests.post')
    def test_patch_grn_updates_nested_fields_and_preserves_raw_payload_keys(self, mock_post):
        mock_post.return_value = self._mock_response(payload={'status': 'sent', 'received': True})

        create_response = self.client.post('/api/grns/', self.payload, format='json')
        self.assertEqual(create_response.status_code, status.HTTP_201_CREATED)

        grn_id = create_response.data['id']
        patch_payload = {
            'document_details': {
                'supplier_invoice_no': 'INV-99',
                'tolerance': 'Yes',
            },
            'document_requirement_details': {
                'req_reason': 'Updated after inward inspection',
            },
            'supplier_details': {
                'phone_number': '7777777777',
                'person_name': 'Sonal',
            },
            'additional_details': {
                'site_name': 'Expansion Site',
                'presales_ref_no': 'PS-0091',
            },
        }

        patch_response = self.client.patch(f'/api/grns/{grn_id}/', patch_payload, format='json')

        self.assertEqual(patch_response.status_code, status.HTTP_200_OK)

        grn = GRN.objects.select_related('supplier', 'document_requirement_details').get(id=grn_id)
        self.assertEqual(grn.supplier_invoice_no, 'INV-99')
        self.assertEqual(grn.tolerance, 'Yes')
        self.assertEqual(grn.document_requirement_details.req_reason, 'Updated after inward inspection')
        self.assertEqual(grn.supplier.phone_number, '7777777777')
        self.assertEqual(grn.supplier.person_name, 'Sonal')
        self.assertEqual(grn.raw_payload['additional_details']['site_name'], 'Expansion Site')
        self.assertEqual(grn.raw_payload['additional_details']['presales_ref_no'], 'PS-0091')
        self.assertEqual(grn.raw_payload['additional_details']['driver_name'], 'Suresh')
        self.assertEqual(grn.raw_payload['document_details']['supplier_invoice_no'], 'INV-99')
        self.assertEqual(patch_response.data['additional_details']['presales_ref_no'], 'PS-0091')
        self.assertEqual(GRNApiSyncLog.objects.count(), 1)

    @patch('grn_app.integrations.requests.post')
    def test_create_grn_normalizes_supported_unit_aliases(self, mock_post):
        mock_post.return_value = self._mock_response(payload={'status': 'sent', 'received': True})
        payload = deepcopy(self.payload)
        payload['items'][0]['unit'] = 'liter'

        response = self.client.post('/api/grns/', payload, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        grn = GRN.objects.get()
        self.assertEqual(grn.items.get().unit, 'Litre')
        self.assertEqual(response.data['items'][0]['unit'], 'Litre')
        self.assertEqual(mock_post.call_args.kwargs['json']['items'][0]['unit'], 'Litre')

    @patch('grn_app.integrations.requests.post')
    def test_create_grn_rejects_unknown_unit(self, mock_post):
        payload = deepcopy(self.payload)
        payload['items'][0]['unit'] = 'Bucket'

        response = self.client.post('/api/grns/', payload, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('unit', response.data['items'][0])
        self.assertEqual(GRN.objects.count(), 0)
        mock_post.assert_not_called()

    @patch('grn_app.integrations.requests.post')
    def test_receiver_duplicate_on_non_2xx_is_failed(self, mock_post):
        mock_post.return_value = self._mock_response(
            payload={'status': 'duplicate', 'message': 'GRN already exists'},
            status_code=409,
        )

        response = self.client.post('/api/grns/', self.payload, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        grn = GRN.objects.get()
        self.assertEqual(grn.api_status, 'failed')
        self.assertEqual(response.data['api_status'], 'failed')
        self.assertEqual(GRNApiSyncLog.objects.get().http_status_code, 409)

    @patch('grn_app.integrations.requests.post')
    def test_receiver_400_marks_failed_and_logs_invalid_payload_errors(self, mock_post):
        receiver_errors = {
            'status': 'error',
            'response_code': 'WPE-VAL-000045',
            'errors': {'po_no': ['This field is required.']},
        }
        mock_post.return_value = self._mock_response(payload=receiver_errors, status_code=400)

        response = self.client.post('/api/grns/', self.payload, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        grn = GRN.objects.get()
        sync_log = GRNApiSyncLog.objects.get()
        self.assertEqual(grn.api_status, 'failed')
        self.assertEqual(grn.api_response, 'WPE-VAL-000045')
        self.assertEqual(response.data['api_status'], 'failed')
        self.assertEqual(sync_log.http_status_code, 400)
        self.assertEqual(sync_log.api_response, 'WPE-VAL-000045')
        self.assertEqual(sync_log.receiver_response, receiver_errors)

    @patch('grn_app.integrations.requests.post')
    def test_next_grn_number_increments_for_same_month(self, mock_post):
        mock_post.return_value = self._mock_response(payload={'status': 'sent', 'received': True})

        self.client.post('/api/grns/', self.payload, format='json')
        response = self.client.get('/api/grns/next-grn-no/?date=2026-04-27')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['grn_no'], 'GRN-2604-002')

    @patch('grn_app.integrations.requests.post')
    def test_sync_grn_to_external_api_updates_status_and_response(self, mock_post):
        mock_post.return_value = self._mock_response(payload={'status': 'sent', 'received': True})

        self.client.post('/api/grns/', self.payload, format='json')

        grn = GRN.objects.get()
        payload = build_external_grn_payload(grn)
        self.assertEqual(payload['document_details']['po_no'], 'PO-1001')
        self.assertEqual(payload['items'][0]['product_description'], 'Steel Coil')
        self.assertNotIn('additional_details', payload)

        result = perform_grn_sync(grn.id)
        grn.refresh_from_db()

        self.assertEqual(result['api_status'], 'sent')
        self.assertEqual(grn.api_status, 'sent')
        self.assertIsNone(grn.api_response)
        self.assertIsNone(result['api_response'])
        self.assertEqual(GRNApiSyncLog.objects.count(), 2)
        mock_post.assert_called()

    @patch('grn_app.integrations.requests.post')
    def test_dispatch_grn_sync_marks_failed_when_request_errors(self, mock_post):
        mock_post.return_value = self._mock_response(payload={'status': 'sent', 'received': True})

        self.client.post('/api/grns/', self.payload, format='json')
        grn = GRN.objects.get()

        with patch('grn_app.integrations.requests.post', side_effect=requests.RequestException('timeout')):
            result = dispatch_grn_sync(grn.id)

        grn.refresh_from_db()
        self.assertEqual(result['api_status'], 'failed')
        self.assertEqual(grn.api_status, 'failed')
        self.assertIsNone(grn.api_response)
        self.assertIsNone(result['api_response'])
        self.assertEqual(GRNApiSyncLog.objects.count(), 2)
        self.assertIsNone(GRNApiSyncLog.objects.order_by('-id').first().receiver_response)

    @patch('grn_app.integrations.requests.post')
    def test_sync_validates_required_fields_before_posting_to_receiver(self, mock_post):
        mock_post.return_value = self._mock_response(payload={'status': 'sent', 'received': True})

        self.client.post('/api/grns/', self.payload, format='json')
        grn = GRN.objects.get()
        grn.items.all().delete()
        mock_post.reset_mock()

        result = perform_grn_sync(grn.id)
        grn.refresh_from_db()

        mock_post.assert_not_called()
        self.assertEqual(result['api_status'], 'failed')
        self.assertIsNone(result['api_response'])
        self.assertIn('items', result['errors'])
        self.assertEqual(grn.api_status, 'failed')
        self.assertIsNone(grn.api_response)
        self.assertEqual(GRNApiSyncLog.objects.count(), 2)
