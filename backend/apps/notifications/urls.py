from django.urls import path

from apps.notifications.views import (
    NotificationArchiveView,
    NotificationListView,
    NotificationMarkAllReadView,
    NotificationMarkReadView,
    NotificationMarkUnreadView,
    NotificationUnarchiveView,
    NotificationUnreadCountView,)

app_name = "notifications"

urlpatterns = [
    path("<slug:slug>/notifications/",NotificationListView.as_view(),name="notification-list",),
    path("<slug:slug>/notifications/unread-count/",NotificationUnreadCountView.as_view(),name="notification-unread-count",),
    path("<slug:slug>/notifications/mark-all-read/",NotificationMarkAllReadView.as_view(),name="notification-mark-all-read",),
    path("<slug:slug>/notifications/<int:pk>/read/",NotificationMarkReadView.as_view(),name="notification-mark-read",),
    path("<slug:slug>/notifications/<int:pk>/unread/",NotificationMarkUnreadView.as_view(),name="notification-mark-unread",),
    path("<slug:slug>/notifications/<int:pk>/archive/",NotificationArchiveView.as_view(),name="notification-archive",),
    path("<slug:slug>/notifications/<int:pk>/unarchive/",NotificationUnarchiveView.as_view(),name="notification-unarchive",),]