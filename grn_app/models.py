import secrets

from django.db import models


RESPONSE_CODE_LENGTH = 6


def is_response_code(value):
    normalized = str(value or '').strip()
    return normalized.isdigit() and len(normalized) == RESPONSE_CODE_LENGTH

class Supplier(models.Model):
    supplier_id = models.CharField(max_length=50)
    gstin = models.CharField(max_length=50, blank=True, null=True)
    contact_name = models.CharField(max_length=100)
    trade_name = models.CharField(max_length=100)
    contact_type = models.CharField(max_length=50)
    address1 = models.CharField(max_length=255)
    address2 = models.CharField(max_length=255, blank=True, null=True)
    location = models.CharField(max_length=100)
    pincode = models.CharField(max_length=20)
    state_name = models.CharField(max_length=100)
    state_code = models.CharField(max_length=10)
    country = models.CharField(max_length=50)
    person_name = models.CharField(max_length=100, blank=True, null=True)
    phone_number = models.CharField(max_length=20)
    email = models.EmailField(blank=True, null=True)
    category = models.CharField(max_length=50)
    segment = models.CharField(max_length=50, blank=True, null=True)
    sub_segment = models.CharField(max_length=50, blank=True, null=True)
    sales_contact_id = models.CharField(max_length=50, blank=True, null=True)
    currency = models.CharField(max_length=10, blank=True, null=True)

    def __str__(self):
        return self.contact_name

class GRN(models.Model):
    STATUS_CHOICES = (
        ('pending', 'Pending'),
        ('sent', 'Sent'),
        ('failed', 'Failed'),
    )
    API_STATUS_CHOICES = (
        ('pending', 'Pending'),
        ('sent', 'Sent'),
        ('failed', 'Failed'),
        ('duplicate', 'Duplicate'),
    )

    # Document Details
    po_no = models.CharField(max_length=100)
    po_date = models.DateField()
    grn_no = models.CharField(max_length=100, unique=True)
    grn_date = models.DateField()
    supplier_invoice_no = models.CharField(max_length=100)
    supplier_invoice_date = models.DateField()
    gateentry_bookno = models.CharField(max_length=100, blank=True, null=True)
    gateentry_bookdate = models.CharField(max_length=100, blank=True, null=True)
    tolerance = models.CharField(max_length=20, default="No")
    
    supplier = models.ForeignKey(Supplier, on_delete=models.CASCADE, related_name='grns')
    
    # Tracking for background task
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    api_status = models.CharField(max_length=20, choices=API_STATUS_CHOICES, default='pending')
    api_response = models.TextField(blank=True, null=True)
    api_sent_at = models.DateTimeField(blank=True, null=True)
    
    # Traceability and re-processing
    raw_payload = models.JSONField(blank=True, null=True)
    api_source = models.CharField(max_length=100, blank=True, null=True, default='web_ui')
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.grn_no


class GRNApiSyncLog(models.Model):
    API_STATUS_CHOICES = GRN.API_STATUS_CHOICES

    grn = models.ForeignKey(GRN, on_delete=models.CASCADE, related_name='api_logs')
    api_status = models.CharField(max_length=20, choices=API_STATUS_CHOICES, default='pending')
    request_payload = models.JSONField(blank=True, null=True)
    api_response = models.TextField(blank=True, null=True)
    receiver_response = models.JSONField(blank=True, null=True)
    api_sent_at = models.DateTimeField(blank=True, null=True)
    http_status_code = models.PositiveIntegerField(blank=True, null=True)
    receiver_url = models.URLField(max_length=500, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at',)

    def __str__(self):
        return f'{self.grn.grn_no} - {self.api_status}'

    @classmethod
    def generate_response_code(cls):
        while True:
            code = f'{secrets.randbelow(900000) + 100000}'
            if not cls.objects.filter(api_response=code).exists() and not GRN.objects.filter(api_response=code).exists():
                return code

class DocumentRequirementDetail(models.Model):
    grn = models.OneToOneField(GRN, on_delete=models.CASCADE, related_name='document_requirement_details')
    req_date = models.CharField(max_length=50, blank=True, null=True)
    req_person_name = models.CharField(max_length=100, blank=True, null=True)
    req_person_id = models.CharField(max_length=50, blank=True, null=True)
    req_department = models.CharField(max_length=100, blank=True, null=True)
    req_reason = models.TextField(blank=True, null=True)

class ValueDetail(models.Model):
    grn = models.OneToOneField(GRN, on_delete=models.CASCADE, related_name='value_details')
    freight_charge = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    loading_unloading_charge = models.CharField(max_length=50, blank=True, null=True) # Following json format which is empty string sometimes
    total_before_tax = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total_tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    total_after_tax = models.DecimalField(max_digits=12, decimal_places=2, default=0)

class Item(models.Model):
    class UnitChoices(models.TextChoices):
        KG = 'KG', 'KG'
        LITRE = 'Litre', 'Litre'
        NOS = 'Nos', 'Nos'

    grn = models.ForeignKey(GRN, on_delete=models.CASCADE, related_name='items')
    item_id = models.CharField(max_length=50)
    item_serial_number = models.IntegerField()
    product_description = models.CharField(max_length=255)
    hsn_code = models.CharField(max_length=50)
    total_quantity = models.CharField(max_length=50)
    quantity = models.CharField(max_length=50)
    free_quantity = models.IntegerField(default=0)
    accepted_qty = models.CharField(max_length=50)
    rejected_qty = models.CharField(max_length=50, default="0")
    unit = models.CharField(max_length=20, choices=UnitChoices.choices, default=UnitChoices.NOS)
    unit_price = models.CharField(max_length=50)
    total_amount = models.DecimalField(max_digits=12, decimal_places=2)
    discount = models.CharField(max_length=50, blank=True, null=True)
    assessable_value = models.DecimalField(max_digits=12, decimal_places=2)
    gst_rate = models.CharField(max_length=20)
    igst_amount = models.CharField(max_length=50, blank=True, null=True)
    cgst_amount = models.CharField(max_length=50, blank=True, null=True)
    sgst_amount = models.CharField(max_length=50, blank=True, null=True)
    total_item_value = models.CharField(max_length=50)

    def __str__(self):
        return self.product_description
