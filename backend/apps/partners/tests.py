from django.test import TestCase
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from apps.organizations.models import Membership, Organization
from apps.partners.models import Customer, Supplier

# Create your tests here.
User = get_user_model()


class BasePartnerMixin:
    """Shared test suite executed for both Supplier and Customer endpoints."""

    model = None
    basename = ""

    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user(email="owner@test.com", password="Pass123!", first_name="Owner", last_name="User",)
        
        cls.admin = User.objects.create_user(email="admin@test.com", password="Pass123!", first_name="Admin", last_name="User",)
        
        cls.staff = User.objects.create_user(email="staff@test.com", password="Pass123!", first_name="Staff", last_name="User",)
        
        cls.outsider = User.objects.create_user(email="out@test.com", password="Pass123!",first_name="Out", last_name="Sider",)

        cls.org = Organization.objects.create(name="Acme Ltd", slug="acme")
        cls.other_org = Organization.objects.create(name="Other Ltd", slug="other")
        cls.inactive_org = Organization.objects.create(name="Dead Ltd", slug="dead", is_active=False)

        Membership.objects.create(user=cls.owner, organization=cls.org, role=Membership.Role.OWNER)
        
        Membership.objects.create(user=cls.admin, organization=cls.org, role=Membership.Role.ADMIN)
        
        cls.staff_mem = Membership.objects.create(user=cls.staff, organization=cls.org, role=Membership.Role.STAFF)
        
        Membership.objects.create(user=cls.owner, organization=cls.inactive_org, role=Membership.Role.OWNER)

    def setUp(self):
        self.active_obj = self.model.objects.create( organization=self.org, name="Active Partner")
        
        self.inactive_obj = self.model.objects.create(organization=self.org, name="Inactive Partner", is_active=False)
        
        self.other_obj = self.model.objects.create(organization=self.other_org, name="Other Partner")

        self.list_url = reverse(f"partners:{self.basename}-list", kwargs={"slug": self.org.slug})
        
        self.detail_url = lambda pk: reverse(f"partners:{self.basename}-detail", kwargs={"slug": self.org.slug, "pk": pk},)

    def get_results(self, res):
        if isinstance(res.data, dict) and "results" in res.data:
            return res.data["results"]
        return res.data

    def test_access_and_tenant_isolation(self):
        # Unauthenticated -> 401
        self.assertEqual(self.client.get(self.list_url).status_code, status.HTTP_401_UNAUTHORIZED)

        # Outsider -> 404
        self.client.force_authenticate(self.outsider)
        self.assertEqual(self.client.get(self.list_url).status_code, status.HTTP_404_NOT_FOUND)

        # Inactive organization -> 404
        self.client.force_authenticate(self.owner)
        dead_url = reverse( f"partners:{self.basename}-list", kwargs={"slug": self.inactive_org.slug})

        self.assertEqual(self.client.get(dead_url).status_code, status.HTTP_404_NOT_FOUND)

        # Cross-tenant IDOR -> 404
        self.assertEqual(self.client.get(self.detail_url(self.other_obj.id)).status_code, status.HTTP_404_NOT_FOUND,)

        # Deactivated member -> 404
        self.staff_mem.is_active = False
        self.staff_mem.save(update_fields=["is_active"])
        self.client.force_authenticate(self.staff)

        self.assertEqual(self.client.get(self.list_url).status_code, status.HTTP_404_NOT_FOUND)

    def test_list_filtering(self):
        self.client.force_authenticate(self.staff)
        res = self.client.get(self.list_url)
        self.assertEqual([item["id"] for item in self.get_results(res)], [self.active_obj.id])
        
        self.assertEqual(self.get_results(self.client.get(f"{self.list_url}?is_active=false")), [])

        self.client.force_authenticate(self.admin)
        admin_res = self.client.get(f"{self.list_url}?is_active=false")

        self.assertEqual([item["id"] for item in self.get_results(admin_res)], [self.inactive_obj.id],)
        
        self.assertEqual(
            self.client.get(f"{self.list_url}?is_active=bad").status_code,
            status.HTTP_400_BAD_REQUEST,)

    def test_staff_permissions(self):
        self.client.force_authenticate(self.staff)

        # Create normalizes email & ignores spoofed organization
        res = self.client.post(self.list_url,{
                "name": "  New Co ",
                "email": " SALES@NewCo.COM ",
                "organization": self.other_org.id,}, format="json",)
        
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res.data["email"], "sales@newco.com")
        self.assertEqual(
            self.model.objects.get(pk=res.data["id"]).organization_id, self.org.id)

        # Cannot create inactive, deactivate, or delete
        self.assertEqual(
            self.client.post(self.list_url, {"name": "X", "is_active": False}, format="json").status_code, status.HTTP_403_FORBIDDEN,)
        
        self.assertEqual(
            self.client.patch(
                self.detail_url(self.active_obj.id), {"is_active": False}, format="json",).status_code, status.HTTP_403_FORBIDDEN,)
        
        self.assertEqual( self.client.delete(self.detail_url(self.active_obj.id)).status_code, status.HTTP_403_FORBIDDEN,)

        # Can edit ordinary fields
        edit = self.client.patch(self.detail_url(self.active_obj.id), {"contact_person": "Jane"}, format="json",)
        
        self.assertEqual(edit.status_code, status.HTTP_200_OK)

    def test_admin_soft_delete_and_reactivate(self):
        self.client.force_authenticate(self.admin)

        # Idempotent soft delete
        self.assertEqual(self.client.delete(self.detail_url(self.active_obj.id)).status_code, status.HTTP_204_NO_CONTENT,)
        
        self.assertEqual(self.client.delete(self.detail_url(self.active_obj.id)).status_code, status.HTTP_204_NO_CONTENT,)
        self.active_obj.refresh_from_db()
        self.assertFalse(self.active_obj.is_active)

        # Reactivate via PATCH
        res = self.client.patch(self.detail_url(self.active_obj.id), {"is_active": True}, format="json",)
        
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.active_obj.refresh_from_db()
        self.assertTrue(self.active_obj.is_active)


class SupplierAPITests(BasePartnerMixin, APITestCase):
    model = Supplier
    basename = "supplier"


class CustomerAPITests(BasePartnerMixin, APITestCase):
    model = Customer
    basename = "customer"