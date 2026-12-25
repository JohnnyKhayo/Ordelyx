
from collections import defaultdict

from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone

from drf_spectacular.utils import extend_schema
from rest_framework import filters, mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.sourcing.models import (CustomerEnquiry,SourcingRequest,SupplierOffer,)
from apps.sourcing.permissions import SourcingPermission
from apps.sourcing.serializers import (
    CustomerEnquirySerializer,
    EnquiryConvertSerializer,
    OfferComparisonResponseSerializer,
    SourcingRequestCreateSerializer,
    SourcingRequestSerializer,
    SupplierOfferCreateSerializer,
    SupplierOfferSerializer,)
from apps.sourcing.services import (cancel_enquiry,cancel_sourcing_request,close_sourcing_request,reject_supplier_offer,select_supplier_offer,shortlist_supplier_offer,)


def _call_service(func, **kwargs):
    """
    Execute a domain service and translate Django validation errors
    into DRF validation responses.

    DRF ValidationError exceptions are already handled by DRF and
    are intentionally allowed to propagate.
    """
    try:
        return func(**kwargs)
    except DjangoValidationError as exc:
        if hasattr(exc, "message_dict"):
            detail = exc.message_dict
        else:
            detail = exc.messages

        raise DRFValidationError(detail) from exc


class BaseSourcingViewSet(viewsets.GenericViewSet):
    """
    Shared configuration for sourcing API endpoints.

    SourcingPermission resolves the organization from the URL slug
    and attaches it to the view after validating membership.
    """

    permission_classes = [IsAuthenticated, SourcingPermission]

    filter_backends = [filters.SearchFilter,filters.OrderingFilter,]

    def get_serializer_context(self):
        context = super().get_serializer_context()

        organization = getattr(self, "organization", None)

        if organization is not None:
            context["organization"] = organization

        return context

    def get_organization_queryset(self, queryset):
        """
        Apply organization scoping to a queryset.

        During schema generation, return no records rather than
        attempting to resolve an organization from a fake request.
        """
        if getattr(self, "swagger_fake_view", False):
            return queryset.none()

        organization = getattr(self, "organization", None)

        if organization is None:
            return queryset.none()

        return queryset.filter(organization=organization)

    @staticmethod
    def validate_status_filter(queryset, model, request):
        """
        Validate an optional status query parameter before filtering.
        """
        status_param = request.query_params.get("status")

        if status_param is None:
            return queryset

        normalized_status = status_param.strip().lower()

        if not normalized_status:
            raise DRFValidationError(
                {"status": "This query parameter cannot be empty."})

        allowed_statuses = model.Status.values

        if normalized_status not in allowed_statuses:
            raise DRFValidationError(
                {"status": (
                        "Invalid status. Allowed values: "
                        f"{', '.join(allowed_statuses)}.")})

        return queryset.filter(status=normalized_status)


# 1. CUSTOMER ENQUIRIES

class CustomerEnquiryViewSet(mixins.CreateModelMixin,mixins.RetrieveModelMixin,mixins.UpdateModelMixin,mixins.ListModelMixin,BaseSourcingViewSet,):
    """
    Manage customer enquiries.

    Supported operations:
    - GET list
    - GET detail
    - POST create
    - PATCH update
    - POST convert
    - POST cancel

    PUT and DELETE are deliberately unavailable.
    """

    queryset = CustomerEnquiry.objects.all()
    serializer_class = CustomerEnquirySerializer

    http_method_names = ["get","post","patch","head","options",]
    staff_allowed_actions = {"create","update","partial_update",}
    search_fields = ["reference","part_name","part_number","customer__name",]
    ordering_fields = ["created_at","needed_by","status",]
    ordering = ["-created_at"]

    def get_queryset(self):
        queryset = self.get_organization_queryset(super().get_queryset())

        if getattr(self, "swagger_fake_view", False):
            return queryset

        queryset = queryset.select_related("organization","customer","product","created_by",)

        return self.validate_status_filter(queryset,CustomerEnquiry,self.request,)

    @extend_schema(
        request=EnquiryConvertSerializer,
        responses={201: SourcingRequestSerializer},)
    @action(detail=True,methods=["post"],url_path="convert",)
    def convert(self, request, slug=None, pk=None):
        """
        Convert a customer enquiry into a sourcing request.
        """
        enquiry = self.get_object()

        serializer = EnquiryConvertSerializer(data=request.data,context=self.get_serializer_context(),)
        serializer.is_valid(raise_exception=True)

        sourcing_request = _call_service(serializer.convert,enquiry=enquiry,)
        output = SourcingRequestSerializer(sourcing_request,context=self.get_serializer_context(),)

        return Response(output.data,status=status.HTTP_201_CREATED,)

    @extend_schema(request=None,responses={200: CustomerEnquirySerializer},)
    @action(detail=True,methods=["post"],url_path="cancel",)
    def cancel(self, request, slug=None, pk=None):
        """
        Cancel an enquiry through its domain service.
        """
        enquiry = self.get_object()
        updated_enquiry = _call_service(cancel_enquiry,enquiry=enquiry,)
        output = CustomerEnquirySerializer(updated_enquiry,context=self.get_serializer_context(),)
        return Response(output.data,status=status.HTTP_200_OK,)


# 2. SOURCING REQUESTS

class SourcingRequestViewSet(
    mixins.CreateModelMixin,
    mixins.RetrieveModelMixin,
    mixins.ListModelMixin,
    BaseSourcingViewSet,):
    """
    Manage sourcing requests.

    Supported operations:
    - GET list
    - GET detail
    - POST create internal sourcing request
    - GET compare offers
    - POST close
    - POST cancel

    Sourcing requests cannot be directly updated or deleted.
    """

    queryset = SourcingRequest.objects.all()

    http_method_names = ["get","post","head", "options",]
    staff_allowed_actions = {"create",}
    search_fields = ["reference","part_name","part_number","enquiry__reference",]
    ordering_fields = ["created_at","target_date","status",]
    ordering = ["-created_at"]

    def get_serializer_class(self):
        if self.action == "create":
            return SourcingRequestCreateSerializer

        return SourcingRequestSerializer

    def get_queryset(self):
        queryset = self.get_organization_queryset(super().get_queryset())

        if getattr(self, "swagger_fake_view", False):
            return queryset

        queryset = queryset.select_related("organization","enquiry","product","assigned_to","created_by",)

        return self.validate_status_filter(queryset,SourcingRequest,self.request,)

    def create(self, request, *args, **kwargs):
        """
        Create an internal sourcing request.

        The create serializer assigns the organization and creator
        from the validated request context.
        """
        serializer = self.get_serializer(data=request.data,)
        serializer.is_valid(raise_exception=True)

        instance = _call_service(serializer.save,)
        output = SourcingRequestSerializer(instance,context=self.get_serializer_context(),)

        return Response(output.data,status=status.HTTP_201_CREATED,)

    @extend_schema(responses={200: OfferComparisonResponseSerializer},)
    @action(detail=True,methods=["get"],url_path="compare-offers",)
    def compare_offers(self, request, slug=None, pk=None):
        """
        Compare eligible supplier offers for one sourcing request.

        Offers are grouped by currency. Prices in different currencies
        are never ranked against each other.
        """
        sourcing_request = self.get_object()
        today = timezone.localdate()

        offers = (SupplierOffer.objects.filter(organization=self.organization,sourcing_request=sourcing_request,)
            .exclude(
                status__in=[
                    SupplierOffer.Status.REJECTED,
                    SupplierOffer.Status.SUPERSEDED,])
            .select_related("organization","sourcing_request","supplier","created_by",)
            .order_by("currency","unit_price","lead_time_days","created_at",))

        serialized_offers = SupplierOfferSerializer(offers,many=True,context=self.get_serializer_context(),).data

        offers_by_id = {
            offer.pk: offer
            for offer in offers}

        grouped_offers = defaultdict(list)

        for serialized_offer in serialized_offers:
            offer = offers_by_id[serialized_offer["id"]]

            offer_data = dict(serialized_offer)

            offer_data["is_sufficient_quantity"] = (offer.available_quantity >= sourcing_request.quantity)

            offer_data["is_expired"] = bool(
                offer.valid_until
                and offer.valid_until < today)

            grouped_offers[offer.currency].append(offer_data)

        offers_by_currency = [
            {
                "currency": currency,
                "offers": currency_offers,
            }
            for currency, currency_offers in sorted(grouped_offers.items())]

        response_data = {
            "sourcing_request": SourcingRequestSerializer(
                sourcing_request,context=self.get_serializer_context(),).data,"offers_by_currency": offers_by_currency,}

        return Response(response_data,status=status.HTTP_200_OK,)

    @extend_schema(request=None, responses={200: SourcingRequestSerializer},)
    @action(detail=True, methods=["post"],url_path="close",)
    def close(self, request, slug=None, pk=None):
        """
        Close a sourcing request through its domain service.
        """
        sourcing_request = self.get_object()
        updated_request = _call_service(close_sourcing_request,sourcing_request=sourcing_request,)
        output = SourcingRequestSerializer(updated_request,context=self.get_serializer_context(),)
        return Response(output.data,status=status.HTTP_200_OK,)

    @extend_schema(request=None,responses={200: SourcingRequestSerializer},)
    @action(detail=True,methods=["post"],url_path="cancel",)
    def cancel(self, request, slug=None, pk=None):
        """
        Cancel a sourcing request through its domain service.
        """
        sourcing_request = self.get_object()
        updated_request = _call_service(cancel_sourcing_request, sourcing_request=sourcing_request,)
        output = SourcingRequestSerializer(updated_request,context=self.get_serializer_context(),)

        return Response( output.data,status=status.HTTP_200_OK,)


# 3. SUPPLIER OFFERS

class SupplierOfferViewSet(
    mixins.CreateModelMixin,
    mixins.RetrieveModelMixin,
    mixins.ListModelMixin,
    BaseSourcingViewSet,):
    """
    Manage supplier offers.

    Supported operations:
    - GET list
    - GET detail
    - POST create
    - POST shortlist
    - POST reject
    - POST select

    Supplier offers cannot be directly edited or deleted.
    A revised commercial offer should be recorded as a new offer.
    """

    queryset = SupplierOffer.objects.all()

    http_method_names = ["get","post","head","options",]

    staff_allowed_actions = {"create","shortlist","reject",}

    search_fields = ["supplier__name","item_description","sourcing_request__reference",]

    # Do not sort all currencies together by unit_price.
    ordering_fields = ["lead_time_days","created_at","currency",]

    ordering = ["-created_at"]

    def get_serializer_class(self):
        if self.action == "create":
            return SupplierOfferCreateSerializer

        return SupplierOfferSerializer

    def get_queryset(self):
        queryset = self.get_organization_queryset(super().get_queryset())

        if getattr(self, "swagger_fake_view", False):
            return queryset

        queryset = queryset.select_related("organization","sourcing_request","supplier","created_by",)

        sourcing_request_id = self.request.query_params.get("sourcing_request")

        if sourcing_request_id is not None:
            if (
                not sourcing_request_id.isdigit()
                or int(sourcing_request_id) <= 0):
                raise DRFValidationError({"sourcing_request": ("Must be a valid positive integer ID.")})

            queryset = queryset.filter(sourcing_request_id=int(sourcing_request_id))

        return self.validate_status_filter(queryset,SupplierOffer, self.request,)

    def create(self, request, *args, **kwargs):
        """
        Record a supplier offer through the create serializer.

        The serializer delegates the commercial operation to
        record_supplier_offer().
        """
        serializer = self.get_serializer(data=request.data,)
        serializer.is_valid(raise_exception=True)
        offer = _call_service(serializer.save,)
        output = SupplierOfferSerializer(offer,context=self.get_serializer_context(),)

        return Response(output.data,status=status.HTTP_201_CREATED,)

    @extend_schema(request=None,responses={200: SupplierOfferSerializer},)
    @action(detail=True, methods=["post"],url_path="shortlist",)
    def shortlist(self, request, slug=None, pk=None):
        """
        Shortlist a supplier offer.
        """
        offer = self.get_object()
        updated_offer = _call_service(shortlist_supplier_offer,offer=offer,)
        output = SupplierOfferSerializer(updated_offer,context=self.get_serializer_context(),)

        return Response(output.data,status=status.HTTP_200_OK,)

    @extend_schema(request=None,responses={200: SupplierOfferSerializer},)
    @action(detail=True,methods=["post"],url_path="reject",)
    def reject(self, request, slug=None, pk=None):
        """
        Reject a supplier offer.
        """
        offer = self.get_object()
        updated_offer = _call_service(reject_supplier_offer, offer=offer,)
        output = SupplierOfferSerializer(updated_offer,context=self.get_serializer_context(),)

        return Response(output.data,status=status.HTTP_200_OK,)
    
    @extend_schema(request=None, responses={200: SupplierOfferSerializer})
    @action(detail=True, methods=["post"], url_path="select")
    def select(self, request, slug=None, pk=None):
        """
        Select a supplier offer for a sourcing request.
        """
        offer = self.get_object()
        updated_offer = _call_service(select_supplier_offer,offer=offer, selected_by=request.user,)
        output = SupplierOfferSerializer(updated_offer,context=self.get_serializer_context(),)
        
        return Response(output.data, status=status.HTTP_200_OK)   