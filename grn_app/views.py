import logging
from datetime import date

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action, api_view
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response

from .integrations import send_grn_to_external_api
from .models import GRN
from .serializers import GRNSerializer, normalize_grn_payload

logger = logging.getLogger(__name__)


class GRNPagination(PageNumberPagination):
    page_size_query_param = 'page_size'
    max_page_size = 200


@api_view(['GET'])
def health_check(request):
    try:
        connection.ensure_connection()
    except Exception as exc:
        return Response({'status': 'error', 'database': str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
    return Response({'status': 'ok'})


def frontend_app(request):
    index_path = settings.FRONTEND_DIST_DIR / 'index.html'
    if not index_path.exists():
        return HttpResponse('Frontend build not found. Run the frontend build first.', status=503)
    return render(request, 'index.html')


class GRNViewSet(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    pagination_class = GRNPagination
    queryset = (
        GRN.objects.select_related('supplier', 'document_requirement_details', 'value_details')
        .prefetch_related('items', 'api_logs')
        .order_by('-created_at')
    )
    serializer_class = GRNSerializer

    @staticmethod
    def _parse_grn_date(raw_value):
        if isinstance(raw_value, date):
            return raw_value
        if raw_value:
            return date.fromisoformat(str(raw_value))
        return timezone.localdate()

    @classmethod
    def _build_grn_number(cls, grn_date):
        prefix = f"GRN-{grn_date.strftime('%y%m')}-"
        highest_serial = 0

        for grn_no in GRN.objects.filter(grn_no__startswith=prefix).values_list('grn_no', flat=True):
            try:
                highest_serial = max(highest_serial, int(str(grn_no).rsplit('-', 1)[-1]))
            except (TypeError, ValueError):
                continue

        return f"{prefix}{highest_serial + 1:03d}"

    @staticmethod
    def _submitted_grn_number(payload):
        grn_no = payload.get('grn_no')
        if not grn_no and isinstance(payload.get('document_details'), dict):
            grn_no = payload['document_details'].get('grn_no')
        grn_no = str(grn_no or '').strip()
        return grn_no or None

    @action(detail=True, methods=['post'], url_path='retry-send')
    def retry_send(self, request, pk=None):
        """Retry sending GRN to external receiver if it previously failed or is pending."""
        try:
            grn = self.get_object()
        except GRN.DoesNotExist:
            return Response({'message': 'GRN not found.'}, status=status.HTTP_404_NOT_FOUND)
        
        if grn.api_status not in {'failed', 'pending'}:
            return Response(
                {'message': f'Cannot retry GRN with status: {grn.api_status}. Only failed or pending can be retried.'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        result = send_grn_to_external_api(grn.id)
        grn.refresh_from_db()
        
        response_serializer = self.get_serializer(grn)
        return Response({
            'message': 'GRN retry send initiated.',
            'data': response_serializer.data,
            'retry_result': result
        }, status=status.HTTP_200_OK)

    @action(detail=False, methods=['get'], url_path='next-grn-no')
    def next_grn_no(self, request, *args, **kwargs):
        try:
            grn_date = self._parse_grn_date(request.query_params.get('date'))
        except ValueError:
            return Response({'message': 'Invalid date. Use YYYY-MM-DD.'}, status=status.HTTP_400_BAD_REQUEST)

        return Response({'grn_no': self._build_grn_number(grn_date), 'grn_date': grn_date.isoformat()})

    def create(self, request, *args, **kwargs):
        normalized_payload = normalize_grn_payload(request.data)
        try:
            grn_date = self._parse_grn_date(
                normalized_payload.get('grn_date')
                or normalized_payload.get('document_details', {}).get('grn_date')
            )
        except ValueError:
            return Response({'message': 'GRN date is invalid. Use YYYY-MM-DD.'}, status=status.HTTP_400_BAD_REQUEST)

        last_error = None
        grn = None
        submitted_grn_no = self._submitted_grn_number(normalized_payload)
        max_attempts = 1 if submitted_grn_no else 3

        for _ in range(max_attempts):
            candidate_grn_no = submitted_grn_no or self._build_grn_number(grn_date)
            candidate_payload = normalize_grn_payload(normalized_payload)
            candidate_payload['grn_no'] = candidate_grn_no
            candidate_payload.setdefault('document_details', {})
            if isinstance(candidate_payload['document_details'], dict):
                candidate_payload['document_details']['grn_no'] = candidate_grn_no

            serializer = self.get_serializer(data=candidate_payload)
            serializer.is_valid(raise_exception=True)

            try:
                with transaction.atomic():
                    grn = serializer.save(
                        grn_no=candidate_grn_no,
                        raw_payload=candidate_payload,
                        api_source=(request.headers.get('Origin') or request.headers.get('Referer') or 'api')[:100],
                    )
                break
            except IntegrityError as exc:
                last_error = exc
                if submitted_grn_no:
                    return Response(
                        {'message': 'GRN number already exists. Refresh the GRN number before submitting again.'},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

        if grn is None:
            raise last_error or IntegrityError('Unable to create GRN number')

        grn.refresh_from_db()
        send_grn_to_external_api(grn.id)
        grn.refresh_from_db()

        response_serializer = self.get_serializer(grn)
        headers = self.get_success_headers(response_serializer.data)
        return Response(response_serializer.data, status=status.HTTP_201_CREATED, headers=headers)
