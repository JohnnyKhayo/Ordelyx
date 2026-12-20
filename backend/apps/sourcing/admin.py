from django.contrib import admin
from .models import CustomerEnquiry, SourcingRequest, SupplierOffer

# Register your models here.
class SupplierOfferInline(admin.TabularInline):
    model = SupplierOffer
    extra = 0
    fields = ("supplier","unit_price","currency","available_quantity","lead_time_days","valid_until","status",)
    readonly_fields = ("created_at", "updated_at")
    show_change_link = True


@admin.register(CustomerEnquiry)
class CustomerEnquiryAdmin(admin.ModelAdmin):
    list_display = ("reference", "part_name","customer","quantity", "unit_of_measure","status","organization","created_at",)
    list_filter = ("status", "organization", "created_at")
    search_fields = ("reference", "part_name", "part_number", "customer__name")
    readonly_fields = ("reference", "created_at", "updated_at")
    list_select_related = ("organization", "customer", "product", "created_by")
    ordering = ("-created_at",)

@admin.register(SourcingRequest)
class SourcingRequestAdmin(admin.ModelAdmin):
    list_display = ("reference","part_name", "enquiry","quantity", "unit_of_measure","status","assigned_to","organization","created_at",)
    list_filter = ("status", "organization", "created_at")
    search_fields = ("reference", "part_name", "part_number", "enquiry__reference")
    readonly_fields = ("reference", "created_at", "updated_at")
    list_select_related = ("organization", "enquiry", "product", "assigned_to")
    inlines = (SupplierOfferInline,)
    ordering = ("-created_at",)

@admin.register(SupplierOffer)
class SupplierOfferAdmin(admin.ModelAdmin):
    list_display = ("id", "sourcing_request", "supplier","unit_price", "currency", "available_quantity", "lead_time_days", "valid_until","status", "organization","created_at",)
    list_filter = ("status", "currency", "organization", "created_at")
    search_fields = ("supplier__name", "item_description","sourcing_request__reference","sourcing_request__part_name",)
    readonly_fields = ("created_at", "updated_at")
    list_select_related = ("organization", "supplier", "sourcing_request")
    ordering = ("-created_at",)