from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import exceptions, generics, permissions, status
from rest_framework.response import Response


from apps.organizations.models import Membership, Organization
from apps.organizations.permissions import IsOrganizationOwnerOrAdmin
from apps.organizations.serializers import (
    MembershipCreateSerializer,
    MembershipSerializer,
    MembershipUpdateSerializer,
    OrganizationCreateSerializer,
    OrganizationSerializer,)


class OrganizationListCreateView(generics.ListCreateAPIView):
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return Organization.objects.filter(memberships__user=self.request.user, memberships__is_active=True, is_active=True,).distinct()

    def get_serializer_class(self):
        if self.request.method == "POST":
            return OrganizationCreateSerializer
        return OrganizationSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        organization = serializer.save()

        output_serializer = OrganizationSerializer(organization)
        return Response(output_serializer.data, status=status.HTTP_201_CREATED)


class OrganizationDetailView(generics.RetrieveUpdateAPIView):
    serializer_class = OrganizationSerializer
    permission_classes = [
        permissions.IsAuthenticated,
        IsOrganizationOwnerOrAdmin,
    ]
    lookup_field = "slug"

    def get_queryset(self):
        return Organization.objects.filter(
            memberships__user=self.request.user,
            memberships__is_active=True,
            is_active=True,).distinct()


# Tenant & Role Verification Mixin
class OrganizationMemberMixin:
    def get_organization_and_membership(self):
        organization = get_object_or_404(Organization, slug=self.kwargs["slug"], is_active=True,)
        caller_membership = Membership.objects.filter(organization=organization, user=self.request.user, is_active=True,).first()

        # Tenant isolation: non-members get 404
        if not caller_membership:
            raise exceptions.NotFound("Organization not found.")

        # Write protection: STAFF cannot add, update, or remove members
        if self.request.method not in permissions.SAFE_METHODS:
            if caller_membership.role not in [
                Membership.Role.OWNER,
                Membership.Role.ADMIN,
            ]:
                raise exceptions.PermissionDenied("Only organization owners or admins can manage members.")

        return organization, caller_membership


# List & Add Organization Members
class OrganizationMemberListCreateView(OrganizationMemberMixin, generics.ListCreateAPIView):
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        organization, _ = self.get_organization_and_membership()
        return (Membership.objects.filter(organization=organization, is_active=True)
            .select_related("user")
            .order_by("joined_at"))

    def get_serializer_class(self):
        if self.request.method == "POST":
            return MembershipCreateSerializer
        return MembershipSerializer

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if getattr(self, "swagger_fake_view", False):
            return context
        organization, caller_membership = self.get_organization_and_membership()
        context["organization"] = organization
        context["caller_membership"] = caller_membership
        return context

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        membership = serializer.save()

        output = MembershipSerializer(membership)
        return Response(output.data, status=status.HTTP_201_CREATED)


# View, Update Role, or Soft-Delete Member
# RetrieveUpdateDestroyAPIView enables DELETE (soft deactivation)
class OrganizationMemberDetailView(OrganizationMemberMixin, generics.RetrieveUpdateDestroyAPIView):
    permission_classes = [permissions.IsAuthenticated]

    def get_serializer_class(self):
        if self.request.method in ["PUT", "PATCH"]:
            return MembershipUpdateSerializer
        return MembershipSerializer

    def get_queryset(self):
        organization, _ = self.get_organization_and_membership()
        return Membership.objects.filter(organization=organization, is_active=True).select_related("user")

    # Enforce Role Hierarchy before modifying or removing a target member
    def _validate_hierarchy(self, caller_membership, target_membership, new_role=None):
        # ADMIN cannot modify an OWNER or another ADMIN
        if caller_membership.role == Membership.Role.ADMIN:
            if target_membership.role in [Membership.Role.OWNER, Membership.Role.ADMIN]:
                raise exceptions.PermissionDenied(
                    "Admins can only manage Staff members.")
            if new_role == Membership.Role.ADMIN:
                raise exceptions.PermissionDenied(
                    "Only an organization owner can promote a member to Admin.")

    # Atomic row-locked last-owner check
    def _ensure_not_last_owner(self, target_membership):
        if target_membership.role == Membership.Role.OWNER:
            other_owners = (Membership.objects.select_for_update()
                .filter(organization=target_membership.organization, role=Membership.Role.OWNER, is_active=True,)
                .exclude(pk=target_membership.pk)
                .exists())
            if not other_owners:
                raise exceptions.ValidationError({"detail": "An organization must have at least one active owner."})

@transaction.atomic
def update(self, request, *args, **kwargs):
    partial = kwargs.pop("partial", False)
    org, caller_membership = self.get_organization_and_membership()
    
    # Safely gets the object with a row lock, returning 404 if missing
    queryset = self.filter_queryset(self.get_queryset()).select_for_update()
    instance = get_object_or_404(queryset, pk=self.kwargs["pk"])
    self.check_object_permissions(request, instance)

    serializer = self.get_serializer(instance, data=request.data, partial=partial)
    serializer.is_valid(raise_exception=True)

    new_role = serializer.validated_data.get("role", instance.role)
    new_active = serializer.validated_data.get("is_active", instance.is_active)

    self._validate_hierarchy(caller_membership, instance, new_role=new_role)

    if new_role != Membership.Role.OWNER or not new_active:
        # Tip: Ensure _ensure_not_last_owner also uses .select_for_update() 
        # when counting active owners for `org`
        self._ensure_not_last_owner(instance)

    updated_instance = serializer.save()
    return Response(MembershipSerializer(updated_instance).data)


    # Soft-delete on DELETE request instead of hard-deleting row
    @transaction.atomic
    def perform_destroy(self, instance):
        _, caller_membership = self.get_organization_and_membership()
        self._validate_hierarchy(caller_membership, instance)
        self._ensure_not_last_owner(instance)

        instance.is_active = False
        instance.save(update_fields=["is_active"])