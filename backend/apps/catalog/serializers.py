from rest_framework import serializers
from .models import Product, ProductCategory

class ProductCategorySerializer(serializers.ModelSerializer):
    """
    Serializer for organization-scoped product categories.
    """

    class Meta:
        model = ProductCategory
        fields = ["id","name","description","is_active","created_at", "updated_at",]
        read_only_fields = ["id", "created_at", "updated_at",]

    def validate_name(self, value):
        cleaned = value.strip()

        if not cleaned:
            raise serializers.ValidationError("Category name cannot be empty.")

        organization = self.context.get("organization")

        if organization:
            queryset = ProductCategory.objects.filter(organization=organization,name__iexact=cleaned,)

            if self.instance:
                queryset = queryset.exclude(pk=self.instance.pk)

            if queryset.exists():
                raise serializers.ValidationError(
                    "A category with this name already exists "
                    "in this organization.")

        return cleaned

    def validate_description(self, value):
        return value.strip()


class ProductSerializer(serializers.ModelSerializer):
    """
    Serializer for organization-scoped products and industrial parts.
    """
    category_name = serializers.CharField(source="category.name",read_only=True,allow_null=True,)

    class Meta:
        model = Product
        fields = ["id","category","category_name","sku","name","description","specifications","unit_of_measure","is_active","created_at","updated_at",]
        read_only_fields = ["id","category_name","created_at", "updated_at",]

    def validate_category(self, value):
        if value is None:
            return None

        organization = self.context.get("organization")

        if organization and value.organization_id != organization.id:
            raise serializers.ValidationError(
                "The selected category does not belong "
                "to this organization.")

        # Prevent assigning inactive categories to new products
        # or changing an existing product to an inactive category.
        if not value.is_active:
            existing_category_id = (self.instance.category_id
                if self.instance
                else None)

            if existing_category_id != value.id:
                raise serializers.ValidationError("Cannot assign an inactive category to a product.")

        return value

    def validate_sku(self, value):
        cleaned = value.strip().upper()

        if not cleaned:
            return ""

        organization = self.context.get("organization")

        if organization:
            queryset = Product.objects.filter(organization=organization,sku__iexact=cleaned,)

            if self.instance:
                queryset = queryset.exclude(pk=self.instance.pk)

            if queryset.exists():
                raise serializers.ValidationError(
                    "A product with this SKU or part number "
                    "already exists in this organization.")

        return cleaned

    def validate_name(self, value):
        cleaned = value.strip()

        if not cleaned:
            raise serializers.ValidationError("Product name cannot be empty.")

        return cleaned

    def validate_unit_of_measure(self, value):
        cleaned = value.strip()

        if not cleaned:
            raise serializers.ValidationError("Unit of measure cannot be empty.")

        return cleaned

    def validate_description(self, value):
        return value.strip()

    def validate_specifications(self, value):
        return value.strip()