from rest_framework import permissions
from .models import Membership


class IsOrganizationOwnerOrAdmin(permissions.BasePermission):
    """
    Allow read access to any active member.
    Allow write access only to OWNER or ADMIN.
    """

    def has_object_permission(self, request, view, obj):
        if not request.user or not request.user.is_authenticated:
            return False

        membership = Membership.objects.filter(
            user=request.user,
            organization=obj,
            is_active=True,
        ).first()

        if not membership:
            return False

        if request.method in permissions.SAFE_METHODS:
            return True

        return membership.role in [
            Membership.Role.OWNER,
            Membership.Role.ADMIN,
        ]
