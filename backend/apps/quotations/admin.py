from django.contrib import admin
from .models import CostBreakdown, CostItem, Quotation, QuotationItem

# Register your models here.
class ReadOnlyFinancialAdminMixin:
    """
    Restricts Django Admin to safe inspection of financial and commercial records
    so status transitions and Decimal totals cannot bypass domain services.
    """

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return request.user.is_active and request.user.is_staff

    def has_delete_permission(self, request, obj=None):
        return False


class CostItemInline(ReadOnlyFinancialAdminMixin, admin.TabularInline):
    model = CostItem
    extra = 0
    fields = ("cost_type", "description", "currency", "exchange_rate_to_target", "amount")
    readonly_fields = fields


@admin.register(CostBreakdown)
class CostBreakdownAdmin(ReadOnlyFinancialAdminMixin, admin.ModelAdmin):
    list_display = ("title","organization","source_currency","target_currency","quantity","total_landed_cost","recommended_total_price","created_at",)
    list_filter = ("source_currency", "target_currency", "pricing_method", "organization")
    search_fields = ("title", "sourcing_request__reference")
    readonly_fields = (
        "organization",
        "sourcing_request",
        "supplier_offer",
        "created_by",
        "title",
        "source_currency",
        "target_currency",
        "exchange_rate",
        "quantity",
        "base_unit_cost",
        "pricing_method",
        "pricing_percentage",
        "tax_percentage",
        "total_additional_costs",
        "total_landed_cost",
        "unit_landed_cost",
        "recommended_unit_price",
        "recommended_total_price",
        "notes",
        "created_at",
        "updated_at",)
    
    list_select_related = ("organization", "sourcing_request", "supplier_offer", "created_by")
    inlines = (CostItemInline,)
    date_hierarchy = "created_at"


class QuotationItemInline(ReadOnlyFinancialAdminMixin, admin.TabularInline):
    model = QuotationItem
    extra = 0
    fields = ("part_name","part_number","quantity","unit_of_measure","unit_price","tax_percentage","line_subtotal","line_tax","line_total",)
    readonly_fields = fields


@admin.register(Quotation)
class QuotationAdmin(ReadOnlyFinancialAdminMixin, admin.ModelAdmin):
    list_display = ("reference","version","customer","currency","total_amount","status","valid_until","organization","created_at",)
    
    list_filter = ("status", "currency", "organization", "created_at")
    search_fields = ("reference", "customer__name", "enquiry__reference")
    readonly_fields = (
        "organization",
        "customer",
        "enquiry",
        "cost_breakdown",
        "previous_version",
        "version",
        "reference",
        "currency",
        "subtotal_amount",
        "tax_amount",
        "total_amount",
        "valid_until",
        "payment_terms",
        "delivery_terms",
        "notes",
        "status",
        "created_by",
        "approved_by",
        "approved_at",
        "sent_at",
        "responded_at",
        "created_at",
        "updated_at",
)
    list_select_related = ("organization","customer","enquiry","cost_breakdown","created_by","approved_by","previous_version",)
    inlines = (QuotationItemInline,)
    date_hierarchy = "created_at"