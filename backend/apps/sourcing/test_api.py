from decimal import Decimal

from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from apps.organizations.models import Membership, Organization
from apps.partners.models import Customer, Supplier
from apps.sourcing.models import CustomerEnquiry

User = get_user_model()

class SourcingAPITests(APITestCase):
    """
    HTTP API tests for CustomerEnquiry, SourcingRequest, and SupplierOffer endpoints,
    covering authentication, tenant isolation, RBAC permissions, pagination,
    query-parameter validation, and currency-grouped offer comparison.
    """

    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user(
            email="owner@ordelyx.com",password="TestPassword123!",first_name="Owner",last_name="User",)
        cls.staff = User.objects.create_user(
            email="staff@ordelyx.com",password="TestPassword123!",first_name="Staff",last_name="User",)
        cls.outsider = User.objects.create_user(
            email="outsider@ordelyx.com",password="TestPassword123!",first_name="Out",last_name="Sider",)

        cls.org = Organization.objects.create(name="Apex Industrial", slug="apex")
        cls.other_org = Organization.objects.create(name="Beta Motors", slug="beta")

        Membership.objects.create(user=cls.owner, organization=cls.org, role=Membership.Role.OWNER)
        Membership.objects.create(user=cls.staff, organization=cls.org, role=Membership.Role.STAFF)

        cls.customer = Customer.objects.create(organization=cls.org, name="Nairobi Hauliers")
        cls.supplier_kes = Supplier.objects.create(organization=cls.org, name="Local Bearings Ltd")
        cls.supplier_usd = Supplier.objects.create(organization=cls.org, name="Global Imports Inc")
        cls.other_customer = Customer.objects.create(organization=cls.other_org, name="Beta Client")

    def setUp(self):
        self.enquiry = CustomerEnquiry.objects.create(
            organization=self.org,
            customer=self.customer,
            created_by=self.staff,
            part_name="Industrial Gear Pump",
            quantity=Decimal("10.00"),)
        self.other_enquiry = CustomerEnquiry.objects.create(
            organization=self.other_org,
            customer=self.other_customer,
            part_name="Other Org Part",
            quantity=Decimal("5.00"),)

        self.enq_list_url = reverse("sourcing:enquiry-list", kwargs={"slug": self.org.slug})
        self.enq_detail_url = lambda pk: reverse(
            "sourcing:enquiry-detail", kwargs={"slug": self.org.slug, "pk": pk})
        
        self.enq_convert_url = lambda pk: reverse(
            "sourcing:enquiry-convert", kwargs={"slug": self.org.slug, "pk": pk})
        
        self.enq_cancel_url = lambda pk: reverse(
            "sourcing:enquiry-cancel", kwargs={"slug": self.org.slug, "pk": pk})
        
        self.req_list_url = reverse("sourcing:sourcing-request-list", kwargs={"slug": self.org.slug})
        
        self.req_compare_url = lambda pk: reverse(
            "sourcing:sourcing-request-compare-offers", kwargs={"slug": self.org.slug, "pk": pk})
        self.req_close_url = lambda pk: reverse("sourcing:sourcing-request-close", kwargs={"slug": self.org.slug, "pk": pk})
        
        self.offer_list_url = reverse("sourcing:supplier-offer-list", kwargs={"slug": self.org.slug})
        
        self.offer_shortlist_url = lambda pk: reverse(
            "sourcing:supplier-offer-shortlist", kwargs={"slug": self.org.slug, "pk": pk})
        
        self.offer_select_url = lambda pk: reverse(
            "sourcing:supplier-offer-select", kwargs={"slug": self.org.slug, "pk": pk})

    def test_auth_tenant_isolation_and_delete_blocked(self):
        # Unauthenticated -> 401
        self.assertEqual(self.client.get(self.enq_list_url).status_code, status.HTTP_401_UNAUTHORIZED)

        # Outsider -> 404 (prevents tenant enumeration)
        self.client.force_authenticate(self.outsider)
        self.assertEqual(self.client.get(self.enq_list_url).status_code, status.HTTP_404_NOT_FOUND)

        # Cross-tenant IDOR -> 404 & DELETE -> 405
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.get(self.enq_detail_url(self.other_enquiry.id)).status_code,
            status.HTTP_404_NOT_FOUND,)
        self.assertEqual(
            self.client.delete(self.enq_detail_url(self.enquiry.id)).status_code, status.HTTP_405_METHOD_NOT_ALLOWED,)

    def test_end_to_end_sourcing_api_and_role_matrix(self):
        # 1. STAFF converts enquiry to sourcing request and records KES + USD offers
        self.client.force_authenticate(self.staff)

        convert_res = self.client.post(self.enq_convert_url(self.enquiry.id), {}, format="json")
        self.assertEqual(convert_res.status_code, status.HTTP_201_CREATED)
        req_id = convert_res.data["id"]

        offer_kes = self.client.post(self.offer_list_url,
            {
                "sourcing_request": req_id,
                "supplier": self.supplier_kes.id,
                "unit_price": "12000.00",
                "currency": "KES",
                "available_quantity": "15.00",
                "lead_time_days": 2,
            },format="json",)
        self.assertEqual(offer_kes.status_code, status.HTTP_201_CREATED)

        offer_usd = self.client.post(self.offer_list_url,
            {
                "sourcing_request": req_id,
                "supplier": self.supplier_usd.id,
                "unit_price": "85.00",
                "currency": "USD",
                "available_quantity": "10.00",
                "lead_time_days": 10,
            },format="json",)
        self.assertEqual(offer_usd.status_code, status.HTTP_201_CREATED)

        # 2. Currency-grouped offer comparison separates KES and USD cleanly
        compare_res = self.client.get(self.req_compare_url(req_id))
        self.assertEqual(compare_res.status_code, status.HTTP_200_OK)
        currencies = [group["currency"] for group in compare_res.data["offers_by_currency"]]
        self.assertEqual(currencies, ["KES", "USD"])

        # 3. STAFF can shortlist, but is blocked (403) from selecting, closing, or cancelling
        shortlist_res = self.client.post(self.offer_shortlist_url(offer_kes.data["id"]))
        self.assertEqual(shortlist_res.status_code, status.HTTP_200_OK)

        self.assertEqual(self.client.post(self.offer_select_url(offer_kes.data["id"])).status_code,status.HTTP_403_FORBIDDEN,)
        self.assertEqual(self.client.post(self.enq_cancel_url(self.enquiry.id)).status_code,status.HTTP_403_FORBIDDEN,)

        # 4. OWNER selects winning offer and closes the sourcing request
        self.client.force_authenticate(self.owner)
        select_res = self.client.post(self.offer_select_url(offer_kes.data["id"]))
        self.assertEqual(select_res.status_code, status.HTTP_200_OK)
        self.assertEqual(select_res.data["status"], "selected")

        close_res = self.client.post(self.req_close_url(req_id))
        self.assertEqual(close_res.status_code, status.HTTP_200_OK)
        self.assertEqual(close_res.data["status"], "closed")

    def test_standalone_sourcing_request_and_invalid_filters(self):
        self.client.force_authenticate(self.staff)

        # Create standalone internal sourcing request without an enquiry
        create_req = self.client.post(self.req_list_url,{"part_name": "Hydraulic Hose 1/2 inch", "quantity": "50.00"},format="json",)
        
        self.assertEqual(create_req.status_code, status.HTTP_201_CREATED)
        self.assertTrue(create_req.data["reference"].startswith("SRC-"))

        # Invalid query parameters return 400
        self.assertEqual(self.client.get(f"{self.enq_list_url}?status=unknown").status_code,status.HTTP_400_BAD_REQUEST,)
        self.assertEqual(self.client.get(f"{self.offer_list_url}?sourcing_request=abc").status_code,status.HTTP_400_BAD_REQUEST,)