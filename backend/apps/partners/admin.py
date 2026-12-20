from django.contrib import admin

from .models import Customer, Supplier


class PartnerAdmin(admin.ModelAdmin):
    list_display = ("name", "organization","contact_person", "email","phone", "is_active", "created_at",)
    
    list_filter = ("is_active", "organization")
    search_fields = ("name", "contact_person", "email", "phone", "tax_id")
    readonly_fields = ("created_at", "updated_at")
    fieldsets = (
        ("Organization & Status",{"fields": ("organization","name","is_active",)},),
        ("Contact Information",{"fields": ("contact_person", "email", "phone", "website",)},),
        ("Additional Details",{"fields": ("address", "tax_id", "notes",)},),
        ("Record Information",{"fields": ("created_at", "updated_at",), "classes": ("collapse",),},),)


@admin.register(Supplier)
class SupplierAdmin(PartnerAdmin):
    pass

@admin.register(Customer)
class CustomerAdmin(PartnerAdmin):
    pass

# CustomerEnquiry → SourcingRequest → SupplierOffer comparison → CostBreakdown (Decimal markup/margin math) → Quotation issuance (verifying historical prices stay frozen if supplier prices change later) → in-app Notification.