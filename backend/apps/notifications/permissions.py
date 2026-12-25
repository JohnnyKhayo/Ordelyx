from django.http import Http404
from rest_framework.permissions import BasePermission

from apps.organizations.models import Membership


class IsActiveOrganizationMember(BasePermission):
    """
    Requires an authenticated, active user with active membership
    in the organization resolved by the view.
    """

    message = "You must be an active member of this organization."

    def has_permission(self, request, view):
        if getattr(view, "swagger_fake_view", False):
            return True

        user = request.user
        organization = getattr(request, "organization", None)

        if not user or not user.is_authenticated or not user.is_active:
            return False

        if organization is None or not organization.is_active:
            raise Http404("Organization not found.")

        is_member = Membership.objects.filter(organization=organization,user=user,is_active=True,user__is_active=True,).exists()

        if not is_member:
            raise Http404("Organization not found.")

        return True


class IsNotificationRecipient(IsActiveOrganizationMember):
    """
    Restricts notification access to its intended recipient
    within the currently resolved organization.
    """

    message = "You do not have permission to access this notification."

    def has_object_permission(self, request, view, obj):
        organization = getattr(request, "organization", None)

        if organization is None:
            return False

        return (
            obj.organization_id == organization.pk
            and obj.recipient_id == request.user.pk)