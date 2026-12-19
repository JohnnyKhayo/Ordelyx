from django.test import TestCase

from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from apps.organizations.models import Membership, Organization

# Create your tests here.
User = get_user_model()

class OrganizationAPITests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            email="owner@example.com",
            password="testpass123",
            first_name="Owner",
            last_name="User",
        )
        self.staff_user = User.objects.create_user(
            email="staff@example.com",
            password="testpass123",
            first_name="Staff",
            last_name="User",
        )
        self.client.force_authenticate(user=self.user)

    def test_create_organization_creates_owner_membership(self):
        url = reverse("organizations:organization-list-create")
        response = self.client.post(url, {"name": "Apex Supplies"}, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Organization.objects.count(), 1)

        org = Organization.objects.first()
        membership = Membership.objects.get(organization=org, user=self.user)
        self.assertEqual(membership.role, Membership.Role.OWNER)
        self.assertTrue(membership.is_active)

    def test_list_only_shows_user_organizations(self):
        org = Organization.objects.create(name="My Org")
        Membership.objects.create(
            user=self.user,
            organization=org,
            role=Membership.Role.OWNER,
        )

        # Create another org the user is not part of
        Organization.objects.create(name="Other Org")

        url = reverse("organizations:organization-list-create")
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        results = (
            response.data["results"]
            if isinstance(response.data, dict)
            else response.data)
        
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["name"], "My Org")

    def test_staff_cannot_update_organization(self):
        org = Organization.objects.create(name="Test Org", slug="test-org")
        Membership.objects.create(user=self.user, organization=org, role=Membership.Role.OWNER,)
        Membership.objects.create(user=self.staff_user, organization=org, role=Membership.Role.STAFF,)

        self.client.force_authenticate(user=self.staff_user)
        url = reverse("organizations:organization-detail", kwargs={"slug": org.slug})
        response = self.client.patch(url, {"name": "Hacked Name"}, format="json")

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_owner_can_update_organization(self):
        org = Organization.objects.create(name="Test Org", slug="test-org")
        Membership.objects.create(user=self.user, organization=org, role=Membership.Role.OWNER,)

        url = reverse("organizations:organization-detail", kwargs={"slug": org.slug})
        response = self.client.patch(url, {"name": "Updated Name"}, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        org.refresh_from_db()
        self.assertEqual(org.name, "Updated Name")