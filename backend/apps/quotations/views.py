from django.core.exceptions import ValidationError as DjangoValidationError
from django.shortcuts import get_object_or_404

from drf_spectacular.utils import extend_schema
from rest_framework import filters, mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.quotations.models import CostBreakdown, CostItem, Quotation
from apps.quotations.permissions import QuotationPermission
from apps.quotations.serializers import (
    CostBreakdownCreateSerializer,
    CostBreakdownSerializer,
    CostItemWriteSerializer,
    QuotationCreateSerializer,
    QuotationOutcomeSerializer,
    QuotationSerializer,)
from apps.quotations.services import (approve_quotation,cancel_quotation,create_quotation_revision,record_quotation_outcome,remove_cost_item,send_quotation, submit_quotation_for_approval,)


def _call_service(func, **kwargs):
    """
    Execute a service function and translate Django validation
    errors into DRF validation errors.
    """
    try:
        return func(**kwargs)
    except DjangoValidationError as exc:
        if hasattr(exc, "message_dict"):
            raise ValidationError(exc.message_dict) from exc

        raise ValidationError(exc.messages) from exc


class BaseQuotationViewSet(viewsets.GenericViewSet):
    """
    Shared functionality for organization-scoped quotation endpoints.
    """

    permission_classes = [IsAuthenticated, QuotationPermission]

    filter_backends = [filters.SearchFilter,filters.OrderingFilter,]

    def get_serializer_context(self):
        context = super().get_serializer_context()

        if hasattr(self, "organization"):
            context["organization"] = self.organization

        return context

    def get_organization_queryset(self, queryset):
        """
        Restrict records to the organization established by
        QuotationPermission.
        """
        if getattr(self, "swagger_fake_view", False):
            return queryset.none()

        organization = getattr(self, "organization", None)

        if organization is None:
            return queryset.none()

        return queryset.filter(organization=organization)


class CostBreakdownViewSet(
    mixins.CreateModelMixin,
    mixins.RetrieveModelMixin,
    mixins.ListModelMixin,
    BaseQuotationViewSet,):
    """
    Manage organization-scoped cost breakdowns and their cost items.

    Cost breakdowns can be created, listed and retrieved.
    Cost items are managed through explicit custom actions.
    """

    http_method_names = ["get","post","patch","head","options",]

    search_fields = ["title","source_currency","target_currency",]

    ordering_fields = ["created_at","updated_at","title","total_landed_cost","unit_landed_cost",]

    ordering = ["-created_at"]

    def get_queryset(self):
        queryset = CostBreakdown.objects.select_related("organization","sourcing_request","supplier_offer","created_by",).prefetch_related("items")

        return self.get_organization_queryset(queryset)

    def get_serializer_class(self):
        if self.action == "create":
            return CostBreakdownCreateSerializer

        return CostBreakdownSerializer

    @extend_schema(
        request=CostBreakdownCreateSerializer,
        responses={201: CostBreakdownSerializer},)
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        breakdown = _call_service(serializer.save)

        response_serializer = CostBreakdownSerializer(breakdown,context=self.get_serializer_context(),)

        return Response(response_serializer.data,status=status.HTTP_201_CREATED,)
   
    @extend_schema(request=CostItemWriteSerializer,responses={201: CostBreakdownSerializer},)
    @action(detail=True,methods=["post"],url_path="items",url_name="add-item",)
    def add_item(self, request, *args, **kwargs):
        breakdown = self.get_object()
        context = self.get_serializer_context()
        context["cost_breakdown"] = breakdown

        serializer = CostItemWriteSerializer(data=request.data,context=context,)
        serializer.is_valid(raise_exception=True)
        updated_breakdown = _call_service(serializer.save)
        response_serializer = CostBreakdownSerializer(updated_breakdown,context=self.get_serializer_context(),)

        return Response(response_serializer.data,status=status.HTTP_201_CREATED,)


    @extend_schema(request=CostItemWriteSerializer,responses={200: CostBreakdownSerializer},)
    @action(detail=True,methods=["patch"],url_path=r"items/(?P<item_id>\d+)",url_name="update-item",)
    def update_item(self, request, item_id=None, *args, **kwargs):
        breakdown = self.get_object()

        cost_item = get_object_or_404(CostItem,pk=item_id,cost_breakdown=breakdown,)

        serializer = CostItemWriteSerializer(cost_item,data=request.data,partial=True,context=self.get_serializer_context(),)
        serializer.is_valid(raise_exception=True)
        updated_breakdown = _call_service(serializer.save)
        response_serializer = CostBreakdownSerializer(updated_breakdown,context=self.get_serializer_context(),)

        return Response(response_serializer.data)

    @extend_schema(request=None,responses={200: CostBreakdownSerializer},)
    @action(detail=True,methods=["post"],url_path=r"items/(?P<item_id>\d+)/remove",url_name="remove-item",)
    def remove_item(self, request, item_id=None, *args, **kwargs):
        breakdown = self.get_object()

        cost_item = get_object_or_404(CostItem,pk=item_id,cost_breakdown=breakdown,)
        updated_breakdown = _call_service(remove_cost_item,cost_item=cost_item,)
        response_serializer = CostBreakdownSerializer(updated_breakdown,context=self.get_serializer_context(),)

        return Response(response_serializer.data)


class QuotationViewSet(mixins.CreateModelMixin,mixins.RetrieveModelMixin,mixins.ListModelMixin,BaseQuotationViewSet,):
    """
    Manage organization-scoped customer quotations.

    State transitions are handled through explicit service-backed
    workflow actions rather than unrestricted update or delete endpoints.
    """

    http_method_names = ["get","post","head","options",]

    search_fields = ["reference","customer__name","currency","notes",]

    ordering_fields = ["created_at","updated_at","valid_until","total_amount","status","reference",]

    ordering = ["-created_at"]

    def get_queryset(self):
        queryset = Quotation.objects.select_related(
            "organization",
            "customer",
            "enquiry",
            "cost_breakdown",
            "previous_version",
            "created_by",
            "approved_by",).prefetch_related("items")

        queryset = self.get_organization_queryset(queryset)

        quotation_status = self.request.query_params.get("status")

        if quotation_status:
            if quotation_status not in Quotation.Status.values:
                raise ValidationError({"status": "Invalid quotation status."})

            queryset = queryset.filter(status=quotation_status)

        return queryset

    def get_serializer_class(self):
        if self.action == "create":
            return QuotationCreateSerializer

        return QuotationSerializer

    @extend_schema(
        request=QuotationCreateSerializer,
        responses={201: QuotationSerializer},)
    
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        quotation = _call_service(serializer.save)

        response_serializer = QuotationSerializer(quotation,context=self.get_serializer_context(),)

        return Response(response_serializer.data,status=status.HTTP_201_CREATED,)

    @extend_schema(request=None,responses={200: QuotationSerializer},)
    @action(detail=True,methods=["post"],url_path="submit",url_name="submit",)
    def submit(self, request, *args, **kwargs):
        quotation = self.get_object()

        updated_quotation = _call_service(submit_quotation_for_approval,quotation=quotation,)

        serializer = QuotationSerializer(updated_quotation,context=self.get_serializer_context(),)

        return Response(serializer.data)

    @extend_schema(request=None,responses={200: QuotationSerializer},)
    @action(detail=True,methods=["post"],url_path="approve",url_name="approve",)
    def approve(self, request, *args, **kwargs):
        quotation = self.get_object()

        updated_quotation = _call_service(approve_quotation,quotation=quotation,approver=request.user,)

        serializer = QuotationSerializer(updated_quotation,context=self.get_serializer_context(),)

        return Response(serializer.data)

    @extend_schema(request=None,responses={200: QuotationSerializer},)
    @action(detail=True,methods=["post"],url_path="send",url_name="send",)
    def send(self, request, *args, **kwargs):
        quotation = self.get_object()

        updated_quotation = _call_service(send_quotation,quotation=quotation,)

        serializer = QuotationSerializer(updated_quotation,context=self.get_serializer_context(),)

        return Response(serializer.data)

    @extend_schema(
        request=QuotationOutcomeSerializer,
        responses={200: QuotationSerializer},)
    
    @action(detail=True,methods=["post"],url_path="record-outcome",url_name="record-outcome",)
    def record_outcome(self, request, *args, **kwargs):
        quotation = self.get_object()

        outcome_serializer = QuotationOutcomeSerializer(data=request.data,)
        outcome_serializer.is_valid(raise_exception=True)

        updated_quotation = _call_service(record_quotation_outcome,quotation=quotation,**outcome_serializer.validated_data,)

        serializer = QuotationSerializer(updated_quotation,context=self.get_serializer_context(),)

        return Response(serializer.data)

    @extend_schema(request=None,responses={200: QuotationSerializer},)
    @action(detail=True,methods=["post"],url_path="cancel",url_name="cancel",)
    def cancel(self, request, *args, **kwargs):
        quotation = self.get_object()

        updated_quotation = _call_service(cancel_quotation,quotation=quotation,)

        serializer = QuotationSerializer(updated_quotation,context=self.get_serializer_context(),)

        return Response(serializer.data)

    @extend_schema(request=None,responses={201: QuotationSerializer},)
    @action(detail=True,methods=["post"],url_path="revise",url_name="revise",)
    def revise(self, request, *args, **kwargs):
        quotation = self.get_object()

        revised_quotation = _call_service(create_quotation_revision,quotation=quotation,created_by=request.user,)

        serializer = QuotationSerializer(revised_quotation,context=self.get_serializer_context(),)

        return Response(serializer.data,status=status.HTTP_201_CREATED,)