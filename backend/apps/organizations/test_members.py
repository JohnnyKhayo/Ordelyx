from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from apps.organizations.models import Membership, Organization

User = get_user_model()


class OrganizationMembershipTests(APITestCase):
    """
    Tests for organization team membership management.

    Expected permissions & rules:
    - OWNER: can manage ADMIN and STAFF members.
    - ADMIN: can manage STAFF members only.
    - STAFF: can view members but cannot manage them.
    - Non-members & deactivated members: receive 404 to prevent tenant enumeration.
    - Every organization must retain at least one active OWNER.
    """

    def setUp(self):
        self.owner = User.objects.create_user(email="owner@example.com", password="TestPassword123!", first_name="Owner",last_name="User",)

        self.admin = User.objects.create_user(email="admin@example.com", password="TestPassword123!", first_name="Admin",last_name="User",)

        self.other_admin = User.objects.create_user(email="otheradmin@example.com", password="TestPassword123!",first_name="Other", last_name="Admin",)

        self.staff = User.objects.create_user(email="staff@example.com", password="TestPassword123!", first_name="Staff",last_name="User",)

        self.outsider = User.objects.create_user(email="outsider@example.com", password="TestPassword123!", first_name="Out", last_name="Sider",)

        self.new_user = User.objects.create_user(email="newuser@example.com", password="TestPassword123!", first_name="New", last_name="User",)

        self.organization = Organization.objects.create(name="Test Organization", slug="test-organization",)

        self.owner_membership = Membership.objects.create(user=self.owner, organization=self.organization, role=Membership.Role.OWNER,)

        self.admin_membership = Membership.objects.create(user=self.admin, organization=self.organization, role=Membership.Role.ADMIN,)

        self.other_admin_membership = Membership.objects.create(user=self.other_admin, organization=self.organization,role=Membership.Role.ADMIN,)

        self.staff_membership = Membership.objects.create(user=self.staff, organization=self.organization,role=Membership.Role.STAFF,)

        self.members_url = reverse("organizations:organization-member-list-create", kwargs={"slug": self.organization.slug},)

        self.member_detail_url = lambda membership_id: reverse("organizations:organization-member-detail", kwargs={"slug": self.organization.slug, "pk": membership_id,},)

    # Helper methods
    def authenticate_as(self, user):
        self.client.force_authenticate(user=user)

    def get_response_members(self, response):
        """
        Supports both paginated and non-paginated DRF responses.
        """
        if isinstance(response.data, dict) and "results" in response.data:
            return response.data["results"]
        
        return response.data

    # Member listing
    def test_owner_can_list_organization_members(self):
        self.authenticate_as(self.owner)

        response = self.client.get(self.members_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        members = self.get_response_members(response)
        self.assertEqual(len(members), 4)

    def test_admin_can_list_organization_members(self):
        self.authenticate_as(self.admin)

        response = self.client.get(self.members_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_staff_can_list_organization_members(self):
        self.authenticate_as(self.staff)

        response = self.client.get(self.members_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_outsider_cannot_list_organization_members(self):
        self.authenticate_as(self.outsider)

        response = self.client.get(self.members_url)

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_member_list_only_contains_active_members(self):
        self.staff_membership.is_active = False
        self.staff_membership.save(update_fields=["is_active"])

        self.authenticate_as(self.owner)

        response = self.client.get(self.members_url)
        members = self.get_response_members(response)
        returned_ids = [member["id"] for member in members]

        self.assertNotIn(self.staff_membership.id, returned_ids)

    # Adding members
    def test_owner_can_add_staff_member(self):
        self.authenticate_as(self.owner)

        response = self.client.post(self.members_url, {"email": self.new_user.email, "role": Membership.Role.STAFF,}, format="json",)

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(Membership.objects.filter(user=self.new_user, organization=self.organization, role=Membership.Role.STAFF, is_active=True,).exists())

    def test_owner_can_add_admin_member(self):
        self.authenticate_as(self.owner)

        response = self.client.post(self.members_url,
            {"email": self.new_user.email, "role": Membership.Role.ADMIN,}, format="json",)

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_owner_cannot_add_another_owner_directly(self):
        self.authenticate_as(self.owner)

        response = self.client.post(self.members_url, {"email": self.new_user.email, "role": Membership.Role.OWNER,},format="json",)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_admin_can_add_staff_member(self):
        self.authenticate_as(self.admin)

        response = self.client.post(self.members_url,{"email": self.new_user.email, "role": Membership.Role.STAFF,}, format="json",)

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_admin_cannot_add_another_admin(self):
        self.authenticate_as(self.admin)

        response = self.client.post(self.members_url,{"email": self.new_user.email, "role": Membership.Role.ADMIN,},format="json",)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_admin_cannot_add_an_owner(self):
        self.authenticate_as(self.admin)

        response = self.client.post(self.members_url, {"email": self.new_user.email, "role": Membership.Role.OWNER,},format="json",)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_staff_cannot_add_members(self):
        self.authenticate_as(self.staff)

        response = self.client.post(self.members_url,{"email": self.new_user.email, "role": Membership.Role.STAFF,},format="json",)

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_outsider_cannot_add_members(self):
        self.authenticate_as(self.outsider)

        response = self.client.post(self.members_url, {"email": self.new_user.email,"role": Membership.Role.STAFF,}, format="json",)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_cannot_add_nonexistent_user(self):
        self.authenticate_as(self.owner)

        response = self.client.post(self.members_url, {"email": "unknown@example.com", "role": Membership.Role.STAFF,},format="json",)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_cannot_add_already_active_member(self):
        self.authenticate_as(self.owner)

        response = self.client.post(self.members_url, {"email": self.staff.email, "role": Membership.Role.STAFF,},format="json",)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # Updating member roles and status
    def test_owner_can_change_staff_role(self):
        self.authenticate_as(self.owner)