from django.contrib import admin

from .models import DocumentRequirementDetail, GRN, GRNApiSyncLog, Item, Supplier, ValueDetail


class ItemInline(admin.TabularInline):
    model = Item
    extra = 0


class DocumentRequirementDetailInline(admin.StackedInline):
    model = DocumentRequirementDetail
    extra = 0


class ValueDetailInline(admin.StackedInline):
    model = ValueDetail
    extra = 0


@admin.register(Supplier)
class SupplierAdmin(admin.ModelAdmin):
    list_display = ('supplier_id', 'contact_name', 'trade_name', 'phone_number', 'email', 'country')
    search_fields = ('supplier_id', 'contact_name', 'trade_name', 'phone_number', 'email')


@admin.register(GRN)
class GRNAdmin(admin.ModelAdmin):
    list_display = ('grn_no', 'po_no', 'supplier', 'grn_date', 'api_status', 'api_sent_at', 'created_at')
    list_filter = ('api_status', 'grn_date', 'created_at')
    search_fields = ('grn_no', 'po_no', 'supplier__contact_name', 'supplier_invoice_no')
    inlines = [DocumentRequirementDetailInline, ValueDetailInline, ItemInline]


@admin.register(GRNApiSyncLog)
class GRNApiSyncLogAdmin(admin.ModelAdmin):
    list_display = ('grn', 'api_status', 'http_status_code', 'api_sent_at', 'created_at')
    list_filter = ('api_status', 'created_at', 'api_sent_at')
    search_fields = ('grn__grn_no', 'grn__po_no', 'api_response')
    readonly_fields = ('request_payload', 'receiver_response')
