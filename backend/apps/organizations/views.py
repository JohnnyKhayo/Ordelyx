from rest_framework import generics, permissions, status
from rest_framework.response import Response

from .models import Organization
from .permissions import IsOrganizationOwnerOrAdmin
from .serializers import OrganizationCreateSerializer, OrganizationSerializer


class OrganizationListCreateView(generics.ListCreateAPIView):
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        return Organization.objects.filter(
            memberships__user=self.request.user,
            memberships__is_active=True,
            is_active=True,
        ).distinct()

    def get_serializer_class(self):
        if self.request.method == "POST":
            return OrganizationCreateSerializer
        return OrganizationSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        organization = serializer.save()

        output_serializer = OrganizationSerializer(organization)
        return Response(output_serializer.data, status=status.HTTP_201_CREATED)


class OrganizationDetailView(generics.RetrieveUpdateAPIView):
    serializer_class = OrganizationSerializer
    permission_classes = [
        permissions.IsAuthenticated,
        IsOrganizationOwnerOrAdmin,
    ]
    lookup_field = "slug"  # Required when using <slug:slug> in URLs

    def get_queryset(self):
        return Organization.objects.filter(
            memberships__user=self.request.user,
            memberships__is_active=True,
            is_active=True,
        ).distinct()
