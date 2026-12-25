from rest_framework import serializers
from apps.notifications.models import Notification

class NotificationSerializer(serializers.ModelSerializer):
    """
    Read-only representation of an in-app notification.

    Notification creation and state transitions are handled exclusively
    through application services and dedicated API actions.
    """

    actor_email = serializers.EmailField(source="actor.email",read_only=True,default="",)

    is_read = serializers.BooleanField(read_only=True)
    is_archived = serializers.BooleanField(read_only=True)
    is_expired = serializers.BooleanField(read_only=True)

    class Meta:
        model = Notification

        fields = [
            "id",
            "event_type",
            "priority",
            "title",
            "body",
            "action_url",
            "data",
            "actor",
            "actor_email",
            "is_read",
            "read_at",
            "is_archived",
            "archived_at",
            "is_expired",
            "expires_at",
            "created_at",
            "updated_at",]

        read_only_fields = fields


class UnreadCountSerializer(serializers.Serializer):
    """
    Response contract for the unread notification count endpoint.
    """
    
    unread_count = serializers.IntegerField(min_value=0,read_only=True,)


class MarkAllReadResponseSerializer(serializers.Serializer):
    """
    Response contract for the mark-all-notifications-read endpoint.
    """

    marked_read = serializers.IntegerField(min_value=0,read_only=True,)