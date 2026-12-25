from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from apps.catalog.models import Product
from apps.common.financial import normalize_and_validate_currency
from apps.partners.models import Customer
from apps.quotations.models import CostBreakdown, CostItem, Quotation, QuotationItem
from apps.quotations.services import (add_cost_item,create_cost_breakdown,create_quotation,update_cost_item,)
from apps.sourcing.models import CustomerEnquiry, SourcingRequest, SupplierOffer

RATE_ONE = Decimal("1.00000000")


class TenantScopedSerializerMixin:
    """
    Provides organization-scoped FK querysets and ISO 4217 currency validation
    for both costing and quotation serializers.
    """

    def get_organization(self):
        organization = self.context.get("organization")
        if organization is None:
            raise serializers.ValidationError("Organization context is missing.")
        return organization

    def restrict_related_querysets(self):
        """
        Scopes FK fields to the resolved organization.
        Safely no-ops during OpenAPI schema generation when context is absent.
        """
        organization = self.context.get("organization")
        if organization is None:
            return

        for field_name, model in (
            ("sourcing_request", SourcingRequest),
            ("supplier_offer", SupplierOffer),
            ("customer", Customer),
            ("enquiry", CustomerEnquiry),
            ("cost_breakdown", CostBreakdown),
            ("product", Product),):

            field = self.fields.get(field_name)
            if field is not None:
                field.queryset = model.objects.filter(organization=organization)

    @staticmethod
    def _validate_iso_currency(value: str) -> str:
        try:
            return normalize_and_validate_currency(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.messages[0]) from exc


# 1. Costing Serializers

class CostItemSerializer(TenantScopedSerializerMixin, serializers.ModelSerializer):
    class Meta:
        model = CostItem
        fields = ["id","cost_type","description","amount","currency","exchange_rate_to_target","created_at","updated_at",]
        read_only_fields = ["id", "created_at", "updated_at"]


class CostItemWriteSerializer(TenantScopedSerializerMixin, serializers.Serializer):
    cost_type = serializers.ChoiceField(choices=CostItem.CostType.choices,default=CostItem.CostType.OTHER,)
    description = serializers.CharField(max_length=255)
    amount = serializers.DecimalField(max_digits=16,decimal_places=2,min_value=Decimal("0.00"),)
    currency = serializers.CharField(max_length=3)
    exchange_rate_to_target = serializers.DecimalField(max_digits=20,decimal_places=8,min_value=Decimal("0.00000001"),)

    def validate_currency(self, value: str) -> str:
        return self._validate_iso_currency(value)

    def create(self, validated_data):
        breakdown = self.context["cost_breakdown"]
        return add_cost_item(cost_breakdown=breakdown, **validated_data)

    def update(self, instance: CostItem, validated_data):
        return update_cost_item(cost_item=instance, **validated_data)


class CostBreakdownSerializer(TenantScopedSerializerMixin, serializers.ModelSerializer):
    items = CostItemSerializer(many=True, read_only=True)
    sourcing_reference = serializers.CharField(source="sourcing_request.reference",read_only=True,default="",)
    created_by_email = serializers.EmailField(source="created_by.email",read_only=True,default="",)

    class Meta:
        model = CostBreakdown
        fields = [
            "id",
            "title",
            "sourcing_request",
            "sourcing_reference",
            "supplier_offer",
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
            "items",
            "created_by",
            "created_by_email",
            "created_at",
            "updated_at",]
        read_only_fields = fields


class CostBreakdownCreateSerializer(TenantScopedSerializerMixin, serializers.Serializer):
    title = serializers.CharField(max_length=255)
    sourcing_request = serializers.PrimaryKeyRelatedField(queryset=SourcingRequest.objects.none(),required=False,allow_null=True,)
    supplier_offer = serializers.PrimaryKeyRelatedField(queryset=SupplierOffer.objects.none(),required=False,allow_null=True,)
    source_currency = serializers.CharField(max_length=3)
    target_currency = serializers.CharField(max_length=3)
    exchange_rate = serializers.DecimalField(max_digits=20,decimal_places=8,min_value=Decimal("0.00000001"),)
    quantity = serializers.DecimalField(max_digits=14,decimal_places=3,min_value=Decimal("0.001"),)
    base_unit_cost = serializers.DecimalField(max_digits=16,decimal_places=4,min_value=Decimal("0.00"),)
    pricing_method = serializers.ChoiceField(choices=CostBreakdown.PricingMethod.choices,default=CostBreakdown.PricingMethod.MARKUP,)
    pricing_percentage = serializers.DecimalField(max_digits=7,decimal_places=3,default=Decimal("0.000"),min_value=Decimal("0.000"),)
    tax_percentage = serializers.DecimalField(max_digits=7,decimal_places=3,default=Decimal("0.000"),min_value=Decimal("0.000"),)
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    items = CostItemWriteSerializer(many=True, required=False, default=list)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.restrict_related_querysets()

    def validate_source_currency(self, value: str) -> str:
        return self._validate_iso_currency(value)

    def validate_target_currency(self, value: str) -> str:
        return self._validate_iso_currency(value)

    def validate(self, attrs):
        source_currency = attrs["source_currency"]
        target_currency = attrs["target_currency"]
        exchange_rate = attrs["exchange_rate"]
        sourcing_request = attrs.get("sourcing_request")
        supplier_offer = attrs.get("supplier_offer")

        if source_currency == target_currency and exchange_rate != RATE_ONE:
            raise serializers.ValidationError(
                {"exchange_rate": "Exchange rate must be 1.00000000 when source and target currencies match."})

        if supplier_offer is not None:
            if sourcing_request is None:
                raise serializers.ValidationError(
                    {"sourcing_request": "Sourcing request is required when linking a supplier offer."})
            if supplier_offer.sourcing_request_id != sourcing_request.id:
                raise serializers.ValidationError({"supplier_offer": "Supplier offer does not belong to the selected sourcing request."})
            if supplier_offer.currency != source_currency:
                raise serializers.ValidationError({"source_currency": f"Source currency must match supplier offer currency ({supplier_offer.currency})."})

        if (
            attrs["pricing_method"] == CostBreakdown.PricingMethod.MARGIN
            and attrs["pricing_percentage"] >= Decimal("100.000")):
            raise serializers.ValidationError({"pricing_percentage": "Target gross margin must be strictly below 100%."})

        for item in attrs.get("items", []):
            if item["currency"] == target_currency and item["exchange_rate_to_target"] != RATE_ONE:
                raise serializers.ValidationError(
                    {"items": f"Item exchange rate must be 1.00000000 when currency matches {target_currency}."})

        return attrs

    def create(self, validated_data):
        request = self.context.get("request")
        created_by = request.user if request and request.user.is_authenticated else None

        return create_cost_breakdown(organization=self.get_organization(),created_by=created_by,**validated_data,)

# 2. Quotation Serializers

class QuotationItemSerializer(serializers.ModelSerializer):
    """
    Read-only line-item snapshot. Deliberately exposes snapshotted `part_number`
    rather than dynamically reading live `product.sku` so issued quotes remain immutable.
    """

    class Meta:
        model = QuotationItem
        fields = [
            "id",
            "product",
            "part_name",
            "part_number",
            "specifications",
            "unit_of_measure",
            "quantity",
            "unit_price",
            "tax_percentage",
            "line_subtotal",
            "line_tax",
            "line_total",]
        read_only_fields = fields


class QuotationItemInputSerializer(TenantScopedSerializerMixin, serializers.Serializer):
    product = serializers.PrimaryKeyRelatedField(queryset=Product.objects.none(),required=False,allow_null=True,)
    part_name = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    part_number = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    specifications = serializers.CharField(required=False, allow_blank=True, default="")
    unit_of_measure = serializers.CharField(max_length=50, required=False, allow_blank=True, default="")
    quantity = serializers.DecimalField(max_digits=14,decimal_places=3,min_value=Decimal("0.001"),)
    unit_price = serializers.DecimalField(max_digits=16,decimal_places=4,min_value=Decimal("0.00"),)
    tax_percentage = serializers.DecimalField(max_digits=7,decimal_places=3,default=Decimal("0.000"),min_value=Decimal("0.000"),)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.restrict_related_querysets()

    def validate(self, attrs):
        if attrs.get("product") is None and not (attrs.get("part_name") or "").strip():
            raise serializers.ValidationError({"part_name": "Part name is required when no catalog product is selected."})
        return attrs


class QuotationSerializer(serializers.ModelSerializer):
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    enquiry_reference = serializers.CharField(source="enquiry.reference",read_only=True,default="",)
    created_by_email = serializers.EmailField(source="created_by.email",read_only=True,default="",)
    approved_by_email = serializers.EmailField(source="approved_by.email",read_only=True,default="",)
    items = QuotationItemSerializer(many=True, read_only=True)

    class Meta:
        model = Quotation
        fields = [
            "id",
            "reference",
            "version",
            "previous_version",
            "customer",
            "customer_name",
            "enquiry",
            "enquiry_reference",
            "cost_breakdown",
            "currency",
            "subtotal_amount",
            "tax_amount",
            "total_amount",
            "valid_until",
            "payment_terms",
            "delivery_terms",
            "notes",
            "status",
            "items",
            "created_by",
            "created_by_email",
            "approved_by",
            "approved_by_email",
            "approved_at",
            "sent_at",
            "responded_at",
            "created_at",
            "updated_at",]
        read_only_fields = fields


class QuotationCreateSerializer(TenantScopedSerializerMixin, serializers.Serializer):
    customer = serializers.PrimaryKeyRelatedField(queryset=Customer.objects.none())
    enquiry = serializers.PrimaryKeyRelatedField(queryset=CustomerEnquiry.objects.none(),required=False,allow_null=True,)
    
    cost_breakdown = serializers.PrimaryKeyRelatedField(queryset=CostBreakdown.objects.none(),required=False,allow_null=True,)
    currency = serializers.CharField(max_length=3)
    valid_until = serializers.DateField(required=False, allow_null=True)
    payment_terms = serializers.CharField(required=False, allow_blank=True, default="")
    delivery_terms = serializers.CharField(required=False, allow_blank=True, default="")
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    items = QuotationItemInputSerializer(many=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.restrict_related_querysets()
        organization = self.context.get("organization")
        if organization is not None:
            self.fields["items"].child.fields["product"].queryset = Product.objects.filter(
                organization=organization)

    def validate_currency(self, value: str) -> str:
        return self._validate_iso_currency(value)

    def validate_items(self, value):
        if not value:
            raise serializers.ValidationError("A quotation must contain at least one line item.")
        return value

    def validate(self, attrs):
        customer = attrs["customer"]
        enquiry = attrs.get("enquiry")
        cost_breakdown = attrs.get("cost_breakdown")
        currency = attrs["currency"]

        if enquiry is not None and enquiry.customer_id != customer.id:
            raise serializers.ValidationError({"enquiry": "Customer must match the customer on the linked enquiry."})

        if cost_breakdown is not None and cost_breakdown.target_currency != currency:
            raise serializers.ValidationError(
                {"currency": f"Quotation currency must match the costing target currency ({cost_breakdown.target_currency})."})

        return attrs

    def create(self, validated_data):
        request = self.context.get("request")
        created_by = request.user if request and request.user.is_authenticated else None

        return create_quotation(organization=self.get_organization(),created_by=created_by,**validated_data,)


class QuotationOutcomeSerializer(serializers.Serializer):
    accepted = serializers.BooleanField()