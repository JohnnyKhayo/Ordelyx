from django.shortcuts import get_object_or_404
from rest_framework.exceptions import NotFound
from rest_framework.permissions import SAFE_METHODS, BasePermission

from apps.organizations.models import Membership, Organization


class SourcingPermission(BasePermission):
    """
    Resolves tenant context and enforces action-level RBAC for Sourcing:
    - Non-members, inactive users/memberships, or inactive orgs -> 404 (prevents tenant enumeration).
    - OWNER & ADMIN -> full access except DELETE (preserves commercial history).
    - STAFF -> read access + explicitly whitelisted operational actions (`STAFF_ALLOWED_ACTIONS`
      plus any `staff_allowed_actions` defined on the specific ViewSet).
    - Raw HTTP DELETE is blocked for all roles.
    """

    PRIVILEGED_ROLES = {
        Membership.Role.OWNER,
        Membership.Role.ADMIN,}
    
    ALLOWED_ROLES = {
        Membership.Role.OWNER,
        Membership.Role.ADMIN,
        Membership.Role.STAFF,}
    
    PRIVILEGED_ACTIONS = {"select","close","cancel",}
    STAFF_ALLOWED_ACTIONS = {"list","retrieve","create","convert","shortlist","reject","compare_offers",}

    def has_permission(self, request, view):
        if getattr(view, "swagger_fake_view", False):
            return True
        
        # 1. Require an authenticated, active user
        if not request.user or not request.user.is_authenticated or not request.user.is_active:
            return False

        # 2. Resolve active organization from URL slug
        organization = get_object_or_404(Organization,slug=view.kwargs.get("slug"),is_active=True,)

        # 3. Verify active membership (404 hides tenant existence from outsiders)
        membership = (
            Membership.objects.select_related("organization")
            .filter(organization=organization,user=request.user,is_active=True,)
            .first())
        if membership is None:
            raise NotFound("Organization not found.")

        # 4. Attach resolved tenant context to the ViewSet
        view.organization = organization
        view.caller_membership = membership

        if membership.role not in self.ALLOWED_ROLES:
            return False

        # 5. Block raw HTTP DELETE for all roles to preserve commercial history
        if request.method == "DELETE":
            return False

        # 6. Allow safe read requests for all active members
        if request.method in SAFE_METHODS:
            return True

        # 7. Restrict high-stakes commercial decisions to OWNER and ADMIN
        action = getattr(view, "action", None)
        if action in self.PRIVILEGED_ACTIONS:
            return membership.role in self.PRIVILEGED_ROLES

        # 8. OWNER and ADMIN can perform all other non-DELETE operations
        if membership.role in self.PRIVILEGED_ROLES:
            return True

        # 9. STAFF can only perform explicitly whitelisted actions
        allowed_staff_actions = self.STAFF_ALLOWED_ACTIONS | getattr(view, "staff_allowed_actions", set())
        return action in allowed_staff_actions

    def has_object_permission(self, request, view, obj):
        organization = getattr(view, "organization", None)
        if organization is None:
            raise NotFound("Sourcing resource not found.")

        if getattr(obj, "organization_id", None) != organization.id:
            raise NotFound("Sourcing resource not found.")

        if request.method == "DELETE":
            return False

        if request.method in SAFE_METHODS:
            return True

        membership = getattr(view, "caller_membership", None)
        if membership is None:
            raise NotFound("Sourcing resource not found.")

        if membership.role in self.PRIVILEGED_ROLES:
            return True

        action = getattr(view, "action", None)
        allowed_staff_actions = self.STAFF_ALLOWED_ACTIONS | getattr(view, "staff_allowed_actions", set())
        return membership.role == Membership.Role.STAFF and action in allowed_staff_actions