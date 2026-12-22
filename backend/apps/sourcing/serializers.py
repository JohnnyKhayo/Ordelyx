
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework import serializers

from apps.catalog.models import Product
from apps.organizations.models import Membership
from apps.partners.models import Customer, Supplier
from apps.sourcing.models import (CustomerEnquiry,SourcingRequest,SupplierOffer,)
from apps.sourcing.services import (convert_enquiry_to_sourcing_request,create_internal_sourcing_request,record_supplier_offer,)

User = get_user_model()

SUPPORTED_CURRENCIES = {"KES","USD","EUR","GBP","UGX","TZS",}


# Shared tenant validation

class TenantValidationMixin:
    """
    Shared organization-scoping and membership validation.

    Views must provide the resolved organization through:
    serializer context = {"organization": organization}
    """

    def get_organization(self):
        organization = self.context.get("organization")

        if organization is None:
            raise serializers.ValidationError("Organization context is missing.")

        return organization

    def get_active_membership_queryset(self):
        organization = self.get_organization()

        return Membership.objects.filter(organization=organization,is_active=True,user__is_active=True,)

    def validate_organization_membership(self, user, field_name):
        if user is None:
            return None

        if not self.get_active_membership_queryset().filter(
            user=user).exists():
            raise serializers.ValidationError({
                field_name: (
                    "The selected user must be an active member "
                    "of this organization.")})

        return user

    def restrict_related_querysets(self):
        """
        Restrict relationship fields to the current organization.

        During schema generation, serializer context may not contain
        an organization. In that situation, leave querysets unchanged
        so OpenAPI schema generation does not fail.
        """
        organization = self.context.get("organization")

        if organization is None:
            return

        related_models = (
            ("customer", Customer),
            ("product", Product),
            ("supplier", Supplier),
            ("enquiry", CustomerEnquiry),
            ("sourcing_request", SourcingRequest),)

        for field_name, model in related_models:
            field = self.fields.get(field_name)

            if field is not None:
                field.queryset = model.objects.filter(organization=organization)


# 1. Customer Enquiry

class CustomerEnquirySerializer(TenantValidationMixin,serializers.ModelSerializer,):
    customer_name = serializers.CharField(source="customer.name",read_only=True,)

    product_sku = serializers.CharField(source="product.sku",read_only=True,default="",)

    created_by_email = serializers.EmailField(source="created_by.email",read_only=True,default="",)

    part_name = serializers.CharField(max_length=255,required=False,allow_blank=True,)

    class Meta:
        model = CustomerEnquiry

        fields = [
            "id",
            "reference",
            "customer",
            "customer_name",
            "product",
            "product_sku",
            "part_name",
            "part_number",
            "specifications",
            "quantity",
            "unit_of_measure",
            "needed_by",
            "status",
            "notes",
            "created_by",
            "created_by_email",
            "created_at",
            "updated_at",
        ]

        read_only_fields = ["id","reference","customer_name","product_sku","status","created_by","created_by_email","created_at","updated_at",]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.restrict_related_querysets()

    def validate_customer(self, value):
        if not value.is_active:
            raise serializers.ValidationError("Cannot create an enquiry for an inactive customer.")

        return value

    def validate_product(self, value):
        if value is None:
            return None

        if not value.is_active:
            is_existing_product = (
                self.instance is not None
                and self.instance.product_id == value.pk)

            if not is_existing_product:
                raise serializers.ValidationError("Cannot link an inactive catalog product.")

        return value

    def validate(self, attrs):
        if (
            self.instance is not None
            and self.instance.status in {
                CustomerEnquiry.Status.CLOSED,
                CustomerEnquiry.Status.CANCELLED,
            }):
            raise serializers.ValidationError("Closed or cancelled enquiries cannot be modified.")

        product = attrs.get("product",getattr(self.instance, "product", None),)

        part_name = attrs.get("part_name",getattr(self.instance, "part_name", ""),)

        part_name = (part_name or "").strip()

        if product is not None:
            attrs["part_name"] = part_name or product.name

            part_number = attrs.get("part_number",getattr(self.instance, "part_number", ""),)

            specifications = attrs.get("specifications",getattr(self.instance, "specifications", ""),)

            if not part_number:
                attrs["part_number"] = product.sku

            if not specifications:
                attrs["specifications"] = product.specifications

            if (
                self.instance is None
                and "unit_of_measure" not in attrs):
                attrs["unit_of_measure"] = product.unit_of_measure

        else:
            if not part_name:
                raise serializers.ValidationError({
                    "part_name": (
                        "Part name is required when no catalog "
                        "product is selected.")})

            attrs["part_name"] = part_name

        return attrs

    def create(self, validated_data):
        validated_data["organization"] = self.get_organization()

        request = self.context.get("request")

        if request and request.user.is_authenticated:
            validated_data["created_by"] = request.user

        return super().create(validated_data)


# 2. Enquiry Conversion

class EnquiryConvertSerializer(TenantValidationMixin,serializers.Serializer,):
    """
    Validates data required to convert an enquiry into
    an operational sourcing request.
    """

    assigned_to = serializers.PrimaryKeyRelatedField(queryset=User.objects.filter(is_active=True),required=False,allow_null=True,)

    target_date = serializers.DateField(required=False,allow_null=True,)

    notes = serializers.CharField(required=False,allow_blank=True,default="",)

    def validate_assigned_to(self, value):
        return self.validate_organization_membership(value,"assigned_to",)

    def convert(self, enquiry):
        """
        Execute conversion through the business service.

        Call is_valid() before calling this method.
        """
        if not hasattr(self, "validated_data"):
            raise AssertionError("Call is_valid() before converting an enquiry.")

        request = self.context.get("request")
        created_by = request.user if request and request.user.is_authenticated else None

        return convert_enquiry_to_sourcing_request(
            enquiry=enquiry,
            created_by=created_by,
            assigned_to=self.validated_data.get("assigned_to"),
            target_date=self.validated_data.get("target_date"),
            notes=self.validated_data.get("notes", ""),)

# 3. Sourcing Request Representation

class SourcingRequestSerializer(TenantValidationMixin,serializers.ModelSerializer,):
    """
    Read-only representation of sourcing requests.

    Workflow changes are handled through dedicated services
    and API actions.
    """

    enquiry_reference = serializers.CharField(source="enquiry.reference",read_only=True,default="",)

    product_sku = serializers.CharField(source="product.sku",read_only=True,default="",)

    assigned_to_email = serializers.EmailField(source="assigned_to.email",read_only=True,default="",)

    offers_count = serializers.IntegerField(source="offers.count",read_only=True,)

    class Meta:
        model = SourcingRequest

        fields = [
            "id",
            "reference",
            "enquiry",
            "enquiry_reference",
            "product",
            "product_sku",
            "assigned_to",
            "assigned_to_email",
            "part_name",
            "part_number",
            "specifications",
            "quantity",
            "unit_of_measure",
            "target_date",
            "status",
            "offers_count",
            "notes",
            "created_at",
            "updated_at",
        ]

        read_only_fields = fields

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.restrict_related_querysets()


# 4. Standalone Internal Sourcing Request Creation

class SourcingRequestCreateSerializer(TenantValidationMixin,serializers.ModelSerializer,):
    """
    Creates an internal sourcing request without requiring
    a customer enquiry.

    Enquiry-driven requests must use EnquiryConvertSerializer.
    """

    part_name = serializers.CharField(max_length=255,required=False,allow_blank=True,)

    class Meta:
        model = SourcingRequest

        fields = ["product","assigned_to","part_name","part_number","specifications","quantity","unit_of_measure","target_date","notes",]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.restrict_related_querysets()

    def validate_product(self, value):
        if value is not None and not value.is_active:
            raise serializers.ValidationError("Cannot link an inactive catalog product.")

        return value

    def validate_assigned_to(self, value):
        return self.validate_organization_membership(value,"assigned_to",)

    def validate(self, attrs):
        product = attrs.get("product")
        part_name = (attrs.get("part_name") or "").strip()

        if product is not None:
            attrs["part_name"] = part_name or product.name

            if not attrs.get("part_number"):
                attrs["part_number"] = product.sku

            if not attrs.get("specifications"):
                attrs["specifications"] = product.specifications

            if "unit_of_measure" not in attrs:
                attrs["unit_of_measure"] = product.unit_of_measure

        else:
            if not part_name:
                raise serializers.ValidationError({
                    "part_name": (
                        "Part name is required when no catalog "
                        "product is selected.")})

            attrs["part_name"] = part_name

        return attrs

    def create(self, validated_data):
        request = self.context.get("request")
        created_by = request.user if request and request.user.is_authenticated else None

        return create_internal_sourcing_request(organization=self.get_organization(),created_by=created_by,**validated_data,)



# 5. Supplier Offer Representation

class SupplierOfferSerializer(TenantValidationMixin,serializers.ModelSerializer,):
    """
    Read-only representation of supplier offers.

    Offers are preserved as commercial records.
    Revisions should be recorded as new offers.
    """

    supplier_name = serializers.CharField(source="supplier.name",read_only=True,)

    sourcing_reference = serializers.CharField(source="sourcing_request.reference",read_only=True,)

    class Meta:
        model = SupplierOffer

        fields = [
            "id",
            "sourcing_request",
            "sourcing_reference",
            "supplier",
            "supplier_name",
            "item_description",
            "unit_price",
            "currency",
            "available_quantity",
            "lead_time_days",
            "valid_until",
            "commercial_terms",
            "status",
            "notes",
            "created_at",
            "updated_at",
        ]

        read_only_fields = fields

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.restrict_related_querysets()


# 6. Supplier Offer Creation

class SupplierOfferCreateSerializer(TenantValidationMixin, serializers.Serializer,):
    """
    Validates and records a supplier offer through the
    record_supplier_offer() business service.
    """

    sourcing_request = serializers.PrimaryKeyRelatedField(queryset=SourcingRequest.objects.none(),)

    supplier = serializers.PrimaryKeyRelatedField( queryset=Supplier.objects.none(),)

    item_description = serializers.CharField(max_length=255,required=False,allow_blank=True,default="",)

    unit_price = serializers.DecimalField(max_digits=14,decimal_places=2,min_value=Decimal("0.00"),)

    currency = serializers.CharField(max_length=3,default="KES",)

    available_quantity = serializers.DecimalField(max_digits=12,decimal_places=2, min_value=Decimal("0.01"),)

    lead_time_days = serializers.IntegerField(min_value=0,required=False,allow_null=True,)

    valid_until = serializers.DateField(required=False,allow_null=True,)

    commercial_terms = serializers.CharField(required=False,allow_blank=True,default="",)

    notes = serializers.CharField(required=False,allow_blank=True,default="",)

    supersede_previous = serializers.BooleanField(required=False,default=False,write_only=True,)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        organization = self.context.get("organization")

        # Do not raise errors during OpenAPI schema generation.
        if organization is not None:
            self.fields["sourcing_request"].queryset = (SourcingRequest.objects.filter(organization=organization,))

            self.fields["supplier"].queryset = (Supplier.objects.filter(organization=organization,is_active=True,))

    def validate_sourcing_request(self, value):
        allowed_statuses = {
            SourcingRequest.Status.OPEN,
            SourcingRequest.Status.OFFERS_RECEIVED,}

        if value.status not in allowed_statuses:
            raise serializers.ValidationError(
                "Offers can only be recorded against open "
                "sourcing requests.")

        return value

    def validate_supplier(self, value):
        if not value.is_active:
            raise serializers.ValidationError("Cannot record an offer from an inactive supplier.")

        return value

    def validate_currency(self, value):
        currency = value.strip().upper()

        if currency not in SUPPORTED_CURRENCIES:
            raise serializers.ValidationError("Unsupported currency. Supported currencies: "+ ", ".join(sorted(SUPPORTED_CURRENCIES)))

        return currency

    def validate_valid_until(self, value):
        if (value is not None and value < timezone.localdate()):
            raise serializers.ValidationError("The offer validity date cannot be in the past.")

        return value

    def validate(self, attrs):
        sourcing_request = attrs["sourcing_request"]
        supplier = attrs["supplier"]

        if (sourcing_request.organization_id
            != supplier.organization_id):
            raise serializers.ValidationError("Supplier and sourcing request must belong "
                "to the same organization.")

        return attrs


    def create(self, validated_data):
        data = validated_data.copy()

        supersede_previous = data.pop("supersede_previous", False)
        sourcing_request = data.pop("sourcing_request")
        supplier = data.pop("supplier")

        request = self.context.get("request")
        created_by = request.user if request and request.user.is_authenticated else None

        return record_supplier_offer(sourcing_request=sourcing_request,supplier=supplier,created_by=created_by,supersede_previous=supersede_previous,**data,)


# 7. Offer Comparison Response Schema

class OfferComparisonItemSerializer(SupplierOfferSerializer):
    is_sufficient_quantity = serializers.BooleanField(read_only=True)
    is_expired = serializers.BooleanField(read_only=True)

    class Meta(SupplierOfferSerializer.Meta):
        fields = SupplierOfferSerializer.Meta.fields + ["is_sufficient_quantity","is_expired",]


class CurrencyOfferGroupSerializer(serializers.Serializer):
    currency = serializers.CharField()
    offers = OfferComparisonItemSerializer(many=True)


class OfferComparisonResponseSerializer(serializers.Serializer):
    sourcing_request = SourcingRequestSerializer()
    offers_by_currency = CurrencyOfferGroupSerializer(many=True)
