from django.shortcuts import render

from django.db import IntegrityError
from rest_framework import filters, viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated

from apps.organizations.models import Membership
from .models import Product, ProductCategory
from .permissions import CatalogPermission
from .serializers import ProductCategorySerializer, ProductSerializer

# Create your views here.
class BaseCatalogViewSet(viewsets.ModelViewSet):
    """
    Shared organization-scoped ViewSet for ProductCategory and Product.
    """

    permission_classes = [IsAuthenticated, CatalogPermission]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if hasattr(self, "organization"):
            context["organization"] = self.organization
        return context

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return super().get_queryset().none()

        queryset = super().get_queryset().filter(organization=self.organization)
        is_privileged = self.caller_membership.role in {
            Membership.Role.OWNER,
            Membership.Role.ADMIN,
        }

        is_active = self.request.query_params.get("is_active")
        if is_active is not None:
            if is_active.lower() == "true":
                queryset = queryset.filter(is_active=True)
            elif is_active.lower() == "false":
                if not is_privileged:
                    return queryset.none()
                queryset = queryset.filter(is_active=False)
            else:
                raise ValidationError({"is_active": "Use either true or false."})
        elif self.action == "list" or not is_privileged:
            queryset = queryset.filter(is_active=True)

        return queryset

    def perform_create(self, serializer):
        try:
            serializer.save(organization=self.organization)
        except IntegrityError:
            raise ValidationError({"detail": "A record with this unique identifier already exists in this organization."})

    def perform_update(self, serializer):
        try:
            serializer.save()
        except IntegrityError:
            raise ValidationError({"detail": "A record with this unique identifier already exists in this organization."})

    def perform_destroy(self, instance):
        if instance.is_active:
            instance.is_active = False
            instance.save(update_fields=["is_active", "updated_at"])


class ProductCategoryViewSet(BaseCatalogViewSet):
    """
    API endpoints for organization-scoped product categories.
    """

    queryset = ProductCategory.objects.all()
    serializer_class = ProductCategorySerializer
    search_fields = ["name", "description"]
    ordering_fields = ["name", "created_at", "updated_at"]
    ordering = ["name"]

    def get_queryset(self):
        return super().get_queryset().select_related("organization")


class ProductViewSet(BaseCatalogViewSet):
    """
    API endpoints for organization-scoped products and parts.
    """

    queryset = Product.objects.all()
    serializer_class = ProductSerializer
    search_fields = ["name", "sku", "description", "specifications"]
    ordering_fields = ["name", "sku", "created_at", "updated_at"]
    ordering = ["name"]

    def get_queryset(self):
        queryset = super().get_queryset().select_related("organization", "category")
        category_id = self.request.query_params.get("category")
        if category_id is not None:
            if not category_id.isdigit():
                raise ValidationError({"category": "Category ID must be a valid integer."})
            queryset = queryset.filter(category_id=int(category_id))
        return queryset