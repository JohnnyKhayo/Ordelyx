from django.contrib import admin
from .models import Product, ProductCategory

# Register your models here.
@admin.register(ProductCategory)
class ProductCategoryAdmin(admin.ModelAdmin):
    list_display = ("name", "organization", "is_active","created_at",)
    list_filter = ("is_active","organization",)
    search_fields = ("name","description","organization__name",)

    readonly_fields = ("created_at","updated_at",)

    list_select_related = ("organization",)
    ordering = ("name",)

    fieldsets = (
        ("Category Information",{"fields": ("organization","name","description","is_active",)},),
        ("Record Information", {"fields": ("created_at", "updated_at",), "classes": ("collapse",),},),)


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ("name", "sku","category", "organization","unit_of_measure", "is_active","created_at",)
    list_filter = ("is_active", "organization", "category",)
    search_fields = ("name","sku","description", "specifications", "organization__name",)

    readonly_fields = ("created_at","updated_at",)
    list_select_related = ("organization","category",)
    ordering = ("name",)
    date_hierarchy = "created_at"
    fieldsets = (("Organization & Classification",{"fields": ("organization","category","is_active",)},),
        ("Part Identification",{"fields": ("sku","name","unit_of_measure",)},),
        ("Details & Specifications",{"fields": ("description","specifications",)},),
        ("Record Information",{"fields": ("created_at","updated_at",), "classes": ("collapse",),},),)

