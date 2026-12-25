from rest_framework.exceptions import NotFound
from rest_framework.permissions import SAFE_METHODS, BasePermission
from apps.organizations.models import Membership, Organization


class QuotationPermission(BasePermission):
    """
    Resolves tenant context from URL slug and enforces action-level RBAC for Costing & Quotations:
    - Non-members, inactive users/memberships, or inactive orgs -> 404 (prevents tenant enumeration).
    - OWNER & ADMIN -> full access across all workflow actions (except raw HTTP DELETE).
    - STAFF -> read access + explicitly whitelisted operational actions (`STAFF_ALLOWED_ACTIONS`);
      cannot approve, send, record final customer outcomes, or cancel quotations.
    - Raw HTTP DELETE is blocked for all roles to preserve financial and commercial audit history.
    """

    PRIVILEGED_ROLES = {
        Membership.Role.OWNER,
        Membership.Role.ADMIN,}
    ALLOWED_ROLES = {
        Membership.Role.OWNER,
        Membership.Role.ADMIN,
        Membership.Role.STAFF,}
    PRIVILEGED_ACTIONS = {"approve","send","record_outcome","cancel",}
    STAFF_ALLOWED_ACTIONS = {"list","retrieve","create","add_item","update_item","remove_item","submit","revise",}

    def has_permission(self, request, view):
        if getattr(view, "swagger_fake_view", False):
            return True

        # 1. Require an authenticated, active user
        if not request.user or not request.user.is_authenticated or not request.user.is_active:
            return False

        # 2. Resolve active organization from URL slug explicitly
        slug = view.kwargs.get("slug")
        if not slug:
            raise NotFound("Organization not found.")

        organization = Organization.objects.filter(slug=slug,is_active=True,).first()
        if organization is None:
            raise NotFound("Organization not found.")

        # 3. Verify active membership (404 hides tenant existence from outsiders)
        membership = (
            Membership.objects.select_related("organization")
            .filter(organization=organization,user=request.user,is_active=True,).first())
        if membership is None:
            raise NotFound("Organization not found.")

        # 4. Validate role before attaching tenant context
        if membership.role not in self.ALLOWED_ROLES:
            return False

        view.organization = organization
        view.caller_membership = membership

        # 5. Block raw HTTP DELETE for all roles to preserve financial/commercial history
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
        return action in self.STAFF_ALLOWED_ACTIONS

    def has_object_permission(self, request, view, obj):
        organization = getattr(view, "organization", None)
        if organization is None:
            raise NotFound("Quotation resource not found.")

        if getattr(obj, "organization_id", None) != organization.id:
            raise NotFound("Quotation resource not found.")

        if request.method == "DELETE":
            return False

        if request.method in SAFE_METHODS:
            return True

        membership = getattr(view, "caller_membership", None)
        if membership is None or membership.role not in self.ALLOWED_ROLES:
            raise NotFound("Quotation resource not found.")

        if membership.role in self.PRIVILEGED_ROLES:
            return True

        action = getattr(view, "action", None)
        return membership.role == Membership.Role.STAFF and action in self.STAFF_ALLOWED_ACTIONS