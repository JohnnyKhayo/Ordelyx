from django.test import TestCase

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from apps.catalog.models import Product, ProductCategory
from apps.organizations.models import Membership, Organization

User = get_user_model()

# Create your tests here.
class CatalogAPITests(APITestCase):
    """
    Comprehensive test suite for organization-scoped ProductCategory and Product endpoints,
    covering multi-tenant isolation, RBAC permissions, soft-deletion/reactivation,
    filtering/search, validation, and PostgreSQL/ORM uniqueness constraints.
    """

    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user(email="owner@ordelyx.com", password="TestPassword123!", first_name="Owner", last_name="User")
        cls.admin = User.objects.create_user(email="admin@ordelyx.com", password="TestPassword123!", first_name="Admin", last_name="User")
        cls.staff = User.objects.create_user(email="staff@ordelyx.com", password="TestPassword123!", first_name="Staff", last_name="User")
        cls.outsider = User.objects.create_user(email="outsider@ordelyx.com", password="TestPassword123!", first_name="Out", last_name="Sider")

        cls.org = Organization.objects.create(name="Apex Industrial", slug="apex-industrial")
        cls.other_org = Organization.objects.create(name="Beta Motors", slug="beta-motors")
        cls.inactive_org = Organization.objects.create(name="Closed Corp", slug="closed-corp", is_active=False)

        Membership.objects.create(user=cls.owner, organization=cls.org, role=Membership.Role.OWNER)
        Membership.objects.create(user=cls.admin, organization=cls.org, role=Membership.Role.ADMIN)
        cls.staff_membership = Membership.objects.create(user=cls.staff, organization=cls.org, role=Membership.Role.STAFF)
        Membership.objects.create(user=cls.owner, organization=cls.inactive_org, role=Membership.Role.OWNER)

    def setUp(self):
        self.bearings = ProductCategory.objects.create(organization=self.org, name="Bearings & Seals", description="Industrial ball bearings")
        self.inactive_cat = ProductCategory.objects.create(organization=self.org, name="Legacy Hydraulics", is_active=False)
        
        self.other_cat = ProductCategory.objects.create( organization=self.other_org, name="Engine Blocks")

        self.bearing_prod = Product.objects.create(
            organization=self.org,
            category=self.bearings,
            sku="SKF-6205",
            name="Deep Groove Ball Bearing",
            specifications="25x52x15mm",
            unit_of_measure="pcs",)
        
        self.inactive_prod = Product.objects.create(
            organization=self.org,
            sku="OLD-999",
            name="Discontinued Valve",
            is_active=False,)
        
        self.other_prod = Product.objects.create(
            organization=self.other_org,
            category=self.other_cat,
            sku="BETA-101",
            name="Beta Piston Kit",)

        self.cat_list_url = reverse("catalog:category-list", kwargs={"slug": self.org.slug})
        self.cat_detail_url = lambda pk: reverse("catalog:category-detail", kwargs={"slug": self.org.slug, "pk": pk})
        self.prod_list_url = reverse("catalog:product-list", kwargs={"slug": self.org.slug})
        self.prod_detail_url = lambda pk: reverse("catalog:product-detail", kwargs={"slug": self.org.slug, "pk": pk})

    def get_results(self, response):
        if isinstance(response.data, dict) and "results" in response.data:
            return response.data["results"]
        return response.data

    # 1. Authentication & Multi-Tenant Isolation

    def test_authentication_and_tenant_access_boundaries(self):
        # Unauthenticated -> 401
        self.assertEqual(self.client.get(self.prod_list_url).status_code, status.HTTP_401_UNAUTHORIZED)

        # Outsider -> 404 (prevents tenant enumeration)
        self.client.force_authenticate(self.outsider)
        self.assertEqual(self.client.get(self.prod_list_url).status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(self.client.get(self.cat_list_url).status_code, status.HTTP_404_NOT_FOUND)

        # Inactive organization -> 404
        self.client.force_authenticate(self.owner)
        dead_url = reverse("catalog:product-list", kwargs={"slug": self.inactive_org.slug})
        self.assertEqual(self.client.get(dead_url).status_code, status.HTTP_404_NOT_FOUND)

        # Cross-tenant IDOR -> 404
        self.assertEqual(self.client.get(self.cat_detail_url(self.other_cat.id)).status_code,status.HTTP_404_NOT_FOUND,)
        
        self.assertEqual(self.client.patch(self.prod_detail_url(self.other_prod.id), {"name": "Hijacked"}, format="json").status_code, status.HTTP_404_NOT_FOUND,)

        # Deactivated membership -> 404
        self.staff_membership.is_active = False
        self.staff_membership.save(update_fields=["is_active"])
        self.client.force_authenticate(self.staff)
        self.assertEqual(self.client.get(self.prod_list_url).status_code, status.HTTP_404_NOT_FOUND)

    # 2. Validation, Normalization & Cross-Org Category Guards
    def test_category_and_product_validation_rules(self):
        self.client.force_authenticate(self.staff)

        # Case-insensitive duplicate category name -> 400
        dup_cat = self.client.post(self.cat_list_url, {"name": "  bearings & seals  "}, format="json")
        self.assertEqual(dup_cat.status_code, status.HTTP_400_BAD_REQUEST)

        # Case-insensitive duplicate SKU -> 400
        dup_sku = self.client.post(self.prod_list_url, {"name": "Clone Bearing", "sku": " skf-6205 "}, format="json")
        self.assertEqual(dup_sku.status_code, status.HTTP_400_BAD_REQUEST)

        # Cross-organization category assignment -> 400
        cross_cat = self.client.post(self.prod_list_url,{"name": "Cross-Tenant Part", "category": self.other_cat.id},format="json",)
        
        self.assertEqual(cross_cat.status_code, status.HTTP_400_BAD_REQUEST)

        # Inactive category assignment -> 400
        inactive_cat_res = self.client.post(self.prod_list_url, {"name": "Archived Cat Part", "category": self.inactive_cat.id}, format="json",)
        
        self.assertEqual(inactive_cat_res.status_code, status.HTTP_400_BAD_REQUEST)

        # Valid product normalizes SKU to uppercase and ignores spoofed organization
        valid_res = self.client.post(self.prod_list_url,
            {
                "name": "  Heavy Duty V-Belt  ",
                "sku": "  belt-bx52  ",
                "category": self.bearings.id,
                "organization": self.other_org.id,
            },format="json",)

        self.assertEqual(valid_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(valid_res.data["name"], "Heavy Duty V-Belt")
        self.assertEqual(valid_res.data["sku"], "BELT-BX52")
        self.assertEqual(valid_res.data["category_name"], "Bearings & Seals")
        self.assertEqual(Product.objects.get(pk=valid_res.data["id"]).organization_id, self.org.id)

    # 3. Role Matrix, Soft-Deletion & Reactivation
    def test_staff_role_restrictions(self):
        self.client.force_authenticate(self.staff)

        # STAFF can edit ordinary details
        edit_res = self.client.patch(self.prod_detail_url(self.bearing_prod.id), {"specifications": "25x52x15mm C3 Clearance"}, format="json",)
        self.assertEqual(edit_res.status_code, status.HTTP_200_OK)

        # STAFF cannot create inactive records
        self.assertEqual(self.client.post(self.prod_list_url, {"name": "Hidden Part", "is_active": False}, format="json").status_code, status.HTTP_403_FORBIDDEN,)

        # STAFF cannot deactivate via PATCH or DELETE
        self.assertEqual(self.client.patch(self.cat_detail_url(self.bearings.id), {"is_active": False}, format="json").status_code, status.HTTP_403_FORBIDDEN,)
        
        self.assertEqual(self.client.delete(self.prod_detail_url(self.bearing_prod.id)).status_code,status.HTTP_403_FORBIDDEN,)

        # STAFF cannot view inactive items via ?is_active=false or detail URL
        self.assertEqual(self.get_results(self.client.get(f"{self.prod_list_url}?is_active=false")), [])
        self.assertEqual(self.client.get(self.prod_detail_url(self.inactive_prod.id)).status_code, status.HTTP_404_NOT_FOUND,)

    def test_admin_and_owner_soft_delete_and_reactivate(self):
        self.client.force_authenticate(self.admin)

        # Soft-delete via DELETE preserves DB row
        del_res = self.client.delete(self.prod_detail_url(self.bearing_prod.id))
        self.assertEqual(del_res.status_code, status.HTTP_204_NO_CONTENT)
        self.bearing_prod.refresh_from_db()
        self.assertFalse(self.bearing_prod.is_active)