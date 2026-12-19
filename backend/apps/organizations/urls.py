from django.urls import path

from apps.organizations.views import (
    OrganizationDetailView,
    OrganizationListCreateView,
    OrganizationMemberDetailView,
    OrganizationMemberListCreateView,)

app_name = "organizations"

urlpatterns = [
    path("", OrganizationListCreateView.as_view(), name="organization-list-create"),
    path("<slug:slug>/", OrganizationDetailView.as_view(), name="organization-detail"),
    # Team Membership Routes
    path("<slug:slug>/members/", OrganizationMemberListCreateView.as_view(), name="organization-member-list-create",),
    path("<slug:slug>/members/<int:pk>/", OrganizationMemberDetailView.as_view(), name="organization-member-detail",),
]

