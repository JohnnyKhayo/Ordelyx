from django.db.models import Q
from django.http import Http404
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import generics, status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.mixins import OrganizationScopedMixin
from apps.notifications.models import Notification
from apps.notifications.permissions import (IsActiveOrganizationMember,IsNotificationRecipient,)
from apps.notifications.serializers import (MarkAllReadResponseSerializer,NotificationSerializer,UnreadCountSerializer,)

from apps.notifications.services import (
    archive_notification,
    mark_all_notifications_read,
    mark_notification_read,
    mark_notification_unread,
    unarchive_notification,)

# Create your views here.

def _parse_bool_param(value: str | None, *, param_name: str) -> bool | None:
    if value is None:
        return None

    normalized = value.strip().lower()
    if normalized in {"true", "1", "yes"}:
        return True
    if normalized in {"false", "0", "no"}:
        return False

    raise ValidationError({param_name: "Must be a valid boolean value (true/false, 1/0, yes/no)."})


class NotificationListView(OrganizationScopedMixin, generics.ListAPIView):
    """
    Lists notifications for the authenticated user within the active organization.
    Defaults to unarchived, non-expired notifications.
    """

    serializer_class = NotificationSerializer
    permission_classes = [IsActiveOrganizationMember]

    @extend_schema(
        parameters=[
            OpenApiParameter(name="unread", type=bool, required=False),
            OpenApiParameter(name="archived", type=bool, required=False),
            OpenApiParameter(name="include_expired", type=bool, required=False),])
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Notification.objects.none()

        queryset = (
            Notification.objects.select_related("actor")
            .filter(organization=self.request.organization,recipient=self.request.user,)

            .order_by("-created_at", "-pk"))

        unread = _parse_bool_param(self.request.query_params.get("unread"),param_name="unread",)
        
        if unread is True:
            queryset = queryset.filter(read_at__isnull=True)
        elif unread is False:
            queryset = queryset.filter(read_at__isnull=False)

        archived = _parse_bool_param(self.request.query_params.get("archived"),param_name="archived",)
        
        if archived is True:
            queryset = queryset.filter(archived_at__isnull=False)
        else:
            # Exclude archived notifications by default unless ?archived=true
            queryset = queryset.filter(archived_at__isnull=True)

        include_expired = _parse_bool_param(
            self.request.query_params.get("include_expired"),param_name="include_expired",)
        
        if include_expired is not True:
            now = timezone.now()
            queryset = queryset.filter(
                Q(expires_at__isnull=True) | Q(expires_at__gt=now))

        return queryset


class NotificationUnreadCountView(OrganizationScopedMixin, APIView):
    """Returns the count of unread, unarchived, non-expired notifications."""

    permission_classes = [IsActiveOrganizationMember]

    @extend_schema(responses=UnreadCountSerializer)
    def get(self, request, *args, **kwargs):
        now = timezone.now()
        count = (
            Notification.objects.filter(
                organization=request.organization,recipient=request.user,read_at__isnull=True,archived_at__isnull=True,)
            
            .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))
            .count())
        
        serializer = UnreadCountSerializer({"unread_count": count})
        return Response(serializer.data, status=status.HTTP_200_OK)


class NotificationMarkAllReadView(OrganizationScopedMixin, APIView):
    """Marks all unread, unarchived, non-expired notifications as read."""

    permission_classes = [IsActiveOrganizationMember]

    @extend_schema(request=None, responses=MarkAllReadResponseSerializer)
    def post(self, request, *args, **kwargs):
        updated = mark_all_notifications_read(organization=request.organization,recipient=request.user,)
        
        serializer = MarkAllReadResponseSerializer({"marked_read": updated})
        return Response(serializer.data, status=status.HTTP_200_OK)


class BaseNotificationActionView(OrganizationScopedMixin, APIView):
    """Base view for single-notification state transitions."""

    permission_classes = [IsNotificationRecipient]
    service_fn = None

    def get_notification(self, pk: int) -> Notification:
        try:
            notification = Notification.objects.select_related("actor").get(
                pk=pk,organization=self.request.organization,recipient=self.request.user,)
        except Notification.DoesNotExist as exc:
            raise Http404("Notification not found.") from exc

        self.check_object_permissions(self.request, notification)
        return notification

    @extend_schema(request=None, responses=NotificationSerializer)
    def post(self, request, pk: int, *args, **kwargs):
        self.get_notification(pk)
        updated = self.service_fn(notification_id=pk,organization=request.organization,recipient=request.user,)
        if not isinstance(updated, Notification):
            raise RuntimeError("Notification state service must return a Notification.")

        # Re-attach actor if needed or serialize directly
        updated = (
            Notification.objects.select_related("actor")
            .get(pk=updated.pk))
        
        return Response(NotificationSerializer(updated).data, status=status.HTTP_200_OK)


class NotificationMarkReadView(BaseNotificationActionView):
    service_fn = staticmethod(mark_notification_read)

class NotificationMarkUnreadView(BaseNotificationActionView):
    service_fn = staticmethod(mark_notification_unread)

class NotificationArchiveView(BaseNotificationActionView):
    service_fn = staticmethod(archive_notification)

class NotificationUnarchiveView(BaseNotificationActionView):
    service_fn = staticmethod(unarchive_notification)