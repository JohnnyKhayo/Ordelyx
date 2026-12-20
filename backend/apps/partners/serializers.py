from rest_framework import serializers
from apps.common.validators import normalize_email
from.models import Customer, Supplier

class BasePartnerSerializer(serializers.ModelSerializer):
    """
    Shared serializer for organization-scoped Supplier and Customer.
    """
    class Meta:
        fields = ["id", "name", "contact_person", "email", "phone", "website", "address", "tax_id", "notes", "is_active", "created_at", "updated_at",]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate_name(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Business name cannot be empty.") 
        return value

    def validate_contact_person(self, value):
        return value.strip()

    def validate_email(self, value):
        return normalize_email(value)

    def validate_phone(self, value):
        return value.strip()

    def validate_tax_id(self, value):
        return value.strip()

    def validate_address(self, value):
        return value.strip()

    def validate_website(self, value):
        return value.strip()

    def validate_notes(self, value):
        return value.strip()

class SupplierSerializer(BasePartnerSerializer):
    """
    Serializer for supplier records
    """

    class Meta(BasePartnerSerializer.Meta):
        model = Supplier

class CustomerSerializer(BasePartnerSerializer):
    """
    Serializer for customer records.
    """

    class Meta(BasePartnerSerializer.Meta):
        model = Customer

    