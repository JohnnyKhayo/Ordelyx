from django.shortcuts import get_object_or_404
from rest_framework.exceptions import NotFound
from rest_framework.permissions import BasePermission
from apps.organizations.models import Membership, Organization

class CatalogPermission(BasePermission):
    """
    Resolves tenant context and enforces role-based access for Catalog:
    - OWNER & ADMIN: full CRUD, view inactive (?is_active=false), deactivate, reactivate, soft-delete.
    - STAFF: view active, create, and edit details; cannot deactivate, reactivate, or soft-delete.
    - Non-members / inactive memberships: receive 404 to prevent tenant enumeration.
    """

    PRIVILEGED_ROLES = {
        Membership.Role.OWNER,
        Membership.Role.ADMIN,
    }
    ALLOWED_ROLES = {
        Membership.Role.OWNER,
        Membership.Role.ADMIN,
        Membership.Role.STAFF,
    }

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False

        organization = get_object_or_404( Organization, slug=view.kwargs.get("slug"), is_active=True,)

        membership = (Membership.objects.select_related("organization")
            .filter(organization=organization,user=request.user, is_active=True,)
            .first())

        # Do not reveal whether an organization exists to outsiders.
        if membership is None:
            raise NotFound("Organization not found.")

        # Make tenant context available to the ViewSet.
        view.organization = organization
        view.caller_membership = membership

        # Reject unsupported membership roles.
        if membership.role not in self.ALLOWED_ROLES:
            return False

        # STAFF cannot create inactive records.
        if request.method == "POST":
            if self._requests_deactivation(request):
                return membership.role in self.PRIVILEGED_ROLES

        # Only OWNER and ADMIN can change activation status.
        if request.method in {"PUT", "PATCH"}:
            if "is_active" in request.data:
                return membership.role in self.PRIVILEGED_ROLES

        # Only OWNER and ADMIN can delete records.
        if request.method == "DELETE":
            return membership.role in self.PRIVILEGED_ROLES

        return True

    def has_object_permission(self, request, view, obj):
        # Ensure the object belongs to the resolved organization.
        if obj.organization_id != view.organization.id:
            raise NotFound("Catalog resource not found.")
        return True

    @staticmethod
    def _requests_deactivation(request):
        """
        Detect an explicit request to create an inactive record.
        """
        value = request.data.get("is_active")
        if value is False or value == 0:
            return True
        if isinstance(value, str):
            return value.strip().lower() in {"false", "0"}
        return False