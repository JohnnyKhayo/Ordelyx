from django.urls import path
from .views import OrganizationListCreateView, OrganizationDetailView

app_name = "organizations"

urlpatterns = [
    path("", OrganizationListCreateView.as_view(), name="organization-list-create"),
    path("<slug:slug>/", OrganizationDetailView.as_view(), name="organization-detail"),
]
