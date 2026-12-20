from django.shortcuts import render

from rest_framework import filters, viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated

from apps.organizations.models import Membership
from .models import Customer, Supplier
from .permissions import PartnerPermission
from .serializers import CustomerSerializer, SupplierSerializer

# Create your views here.
class BasePartnerViewSet(viewsets.ModelViewSet):
    """
    Shared organization-scoped ViewSet for Suppliers and Customers.
    """

    permission_classes = [IsAuthenticated, PartnerPermission]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["name", "contact_person", "email", "phone", "tax_id"]
    ordering_fields = ["name", "created_at", "updated_at"]
    ordering = ["name"]

    def get_queryset(self):
                # Guard for drf-spectacular OpenAPI schema generation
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
            # Lists show active partners by default; STAFF never sees inactive records
            queryset = queryset.filter(is_active=True)

        return queryset.select_related("organization")


    def perform_create(self, serializer):
        serializer.save(organization=self.organization)

    def perform_destroy(self, instance):
        """
        Idempotent soft-deactivation to preserve historical sourcing and quote records.
        """
        if instance.is_active:
            instance.is_active = False
            instance.save(update_fields=["is_active", "updated_at"])

class SupplierViewSet(BasePartnerViewSet):
    queryset = Supplier.objects.all()
    serializer_class = SupplierSerializer

class CustomerViewSet(BasePartnerViewSet):
    queryset = Customer.objects.all()
    serializer_class = CustomerSerializer