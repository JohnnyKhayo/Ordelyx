from django.shortcuts import get_object_or_404
from rest_framework.exceptions import NotFound
from rest_framework.permissions import BasePermission

from apps.organizations.models import Membership, Organization

class PartnerPermission(BasePermission):
    """
    Resolves tenant context and enforces role-based access for Partners:
    - OWNER & ADMIN: full access (view active/inactive, create, edit, deactivate, reactivate, soft-delete).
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

        organization = get_object_or_404(Organization, slug=view.kwargs.get("slug"), is_active=True,)

        membership = (Membership.objects.select_related("organization").filter(organization=organization, user=request.user, is_active=True,) .first())
        if membership is None:
            raise NotFound("Organization not found.")

        view.organization = organization
        view.caller_membership = membership

        if membership.role not in self.ALLOWED_ROLES:
            return False

        # Only OWNER and ADMIN may create an inactive partner
        if request.method == "POST" and "is_active" in request.data:
            if request.data["is_active"] in {False, "false", "False", 0, "0"}:
                return membership.role in self.PRIVILEGED_ROLES

        # Only OWNER and ADMIN may modify is_active (deactivate or reactivate)
        if request.method in {"PUT", "PATCH"} and "is_active" in request.data:
            return membership.role in self.PRIVILEGED_ROLES

        # Only OWNER and ADMIN may soft-delete
        if request.method == "DELETE":
            return membership.role in self.PRIVILEGED_ROLES

        return True

    def has_object_permission(self, request, view, obj):
        if obj.organization_id != view.organization.id:
            return False
        return self.has_permission(request, view)