from django.contrib import admin
from django.utils import timezone

from .models import Notification

# Register your models here.

@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = (
        "title", "organization", "recipient", "event_type",
        "priority", "read_status", "archive_status", "created_at",)
    
    list_filter = ("event_type", "priority", "organization", "read_at", "archived_at", "created_at")

    search_fields = ("title", "body", "recipient__email", "actor__email", "organization__name", "dedupe_key")

    list_select_related = ("organization", "recipient", "actor")

    ordering = ("-created_at", "-pk")
    date_hierarchy = "created_at"
    list_per_page = 50
    actions = ("mark_as_read", "mark_as_unread", "archive_notifications", "unarchive_notifications")

    fieldsets = (
        ("Notification", {"fields": ("organization", "recipient", "actor", "event_type", "priority", "title", "body")}),
        ("Navigation and metadata", {"fields": ("action_url", "data", "dedupe_key")}),
        ("Inbox status", {"fields": ("read_at", "archived_at", "expires_at")}),
        ("Timestamps", {"fields": ("created_at", "updated_at")}),)

    def get_readonly_fields(self, request, obj=None):
        return [field.name for field in self.model._meta.fields]

    @admin.display(description="Read status")
    def read_status(self, obj):
        return "Read" if obj.is_read else "Unread"

    @admin.display(description="Archive status")
    def archive_status(self, obj):
        return "Archived" if obj.is_archived else "In inbox"

    def _bulk_timestamp_update(self, request, queryset, field: str, set_now: bool, label: str):
        now = timezone.now()
        updated = queryset.filter(**{f"{field}__isnull": set_now}).update(
            **{field: now if set_now else None, "updated_at": now})
        
        self.message_user(request, f"{updated} notification(s) {label}.")

    @admin.action(description="Mark selected notifications as read")
    def mark_as_read(self, request, queryset):
        self._bulk_timestamp_update(request, queryset, "read_at", True, "marked as read")

    @admin.action(description="Mark selected notifications as unread")
    def mark_as_unread(self, request, queryset):
        self._bulk_timestamp_update(request, queryset, "read_at", False, "marked as unread")

    @admin.action(description="Archive selected notifications")
    def archive_notifications(self, request, queryset):
        self._bulk_timestamp_update(request, queryset, "archived_at", True, "archived")

    @admin.action(description="Restore selected notifications")
    def unarchive_notifications(self, request, queryset):
        self._bulk_timestamp_update(request, queryset, "archived_at", False, "restored")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False