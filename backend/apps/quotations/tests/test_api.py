from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from apps.catalog.models import Product
from apps.organizations.models import Membership, Organization
from apps.partners.models import Customer
from apps.quotations.models import Quotation
from apps.quotations.services import create_quotation

User = get_user_model()


class QuotationsAPITests(APITestCase):
    """
    HTTP API tests for CostBreakdown and Quotation endpoints, covering
    authentication, tenant isolation, full RBAC matrix, costing item CRUD,
    DELETE protection, and the quotation approval and revision lifecycle.
    """

    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user(email="owner@ordelyx.com",password="TestPassword123!",first_name="Owner",last_name="User",)
        cls.staff = User.objects.create_user(email="staff@ordelyx.com",password="TestPassword123!",first_name="Staff",last_name="User",)
        
        cls.outsider = User.objects.create_user(email="outsider@ordelyx.com",password="TestPassword123!",)

        cls.org = Organization.objects.create(name="Apex Industrial", slug="apex")
        cls.other_org = Organization.objects.create(name="Beta Motors", slug="beta")

        Membership.objects.create(user=cls.owner, organization=cls.org, role=Membership.Role.OWNER)
        Membership.objects.create(user=cls.staff, organization=cls.org, role=Membership.Role.STAFF)

        cls.customer = Customer.objects.create(organization=cls.org, name="Nairobi Hauliers")
        cls.other_customer = Customer.objects.create(organization=cls.other_org, name="Beta Client")

        cls.product = Product.objects.create(organization=cls.org,sku="SKF-6308",name="Heavy Duty Ball Bearing",specifications="40x90x23mm",unit_of_measure="pcs",)

    def _cost_url(self, name: str, **kwargs) -> str:
        return reverse(f"quotations:cost-breakdown-{name}", kwargs={"slug": self.org.slug, **kwargs})

    def _quote_url(self, name: str, **kwargs) -> str:
        return reverse(f"quotations:quotation-{name}", kwargs={"slug": self.org.slug, **kwargs})

    def test_auth_tenant_isolation_and_delete_blocked(self):
        quote_list_url = self._quote_url("list")

        # 1. Unauthenticated -> 401
        self.assertEqual(self.client.get(quote_list_url).status_code, status.HTTP_401_UNAUTHORIZED)

        # 2. Outsider -> 404 (prevents tenant enumeration)
        self.client.force_authenticate(self.outsider)
        self.assertEqual(self.client.get(quote_list_url).status_code, status.HTTP_404_NOT_FOUND)

        # 3. Cross-tenant IDOR -> 404
        other_quote = create_quotation(
            organization=self.other_org,
            customer=self.other_customer,
            currency="USD",
            items=[{"part_name": "Beta Part", "quantity": Decimal("1.000"), "unit_price": Decimal("100.0000")}],)
       
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.get(self._quote_url("detail", pk=other_quote.id)).status_code,status.HTTP_404_NOT_FOUND,)

        # 4. Cross-tenant customer rejected when creating a quotation -> 400
        bad_create = self.client.post(
            quote_list_url,
            {
                "customer": self.other_customer.id,
                "currency": "USD",
                "items": [{"part_name": "Part", "quantity": "1.000", "unit_price": "10.0000"}],
            },format="json",)
        self.assertEqual(bad_create.status_code, status.HTTP_400_BAD_REQUEST)

        # 5. Raw HTTP DELETE is blocked (403 by QuotationPermission)
        own_quote = create_quotation(
            organization=self.org,
            customer=self.customer,
            currency="USD",
            items=[{"part_name": "Apex Part", "quantity": Decimal("1.000"), "unit_price": Decimal("50.0000")}],)
        
        self.assertEqual(self.client.delete(self._quote_url("detail", pk=own_quote.id)).status_code,status.HTTP_403_FORBIDDEN,)

    def test_end_to_end_costing_items_quotation_rbac_and_revision_api(self):
        # 1. STAFF creates CostBreakdown, adds, updates, and removes a CostItem
        self.client.force_authenticate(self.staff)
        cost_res = self.client.post(
            self._cost_url("list"),
            {
                "title": "Bearing Landed Costing",
                "source_currency": "USD",
                "target_currency": "USD",
                "exchange_rate": "1.00000000",
                "quantity": "10.000",
                "base_unit_cost": "50.0000",
                "pricing_method": "markup",
                "pricing_percentage": "20.000",
                "tax_percentage": "10.000",},
            format="json",)
        
        self.assertEqual(cost_res.status_code, status.HTTP_201_CREATED)
        cost_id = cost_res.data["id"]

        add_res = self.client.post(
            self._cost_url("add-item", pk=cost_id),
            {
                "cost_type": "freight",
                "description": "Air Cargo",
                "amount": "100.00",
                "currency": "USD",
                "exchange_rate_to_target": "1.00000000",
            },format="json",)
        
        self.assertEqual(add_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(add_res.data["total_landed_cost"], "600.00")
        item_id = add_res.data["items"][0]["id"]

        update_res = self.client.patch(
            self._cost_url("update-item", pk=cost_id, item_id=item_id),{"amount": "150.00"},format="json",)
        self.assertEqual(update_res.status_code, status.HTTP_200_OK)
        self.assertEqual(update_res.data["total_landed_cost"], "650.00")

        remove_res = self.client.post(self._cost_url("remove-item", pk=cost_id, item_id=item_id))
        self.assertEqual(remove_res.status_code, status.HTTP_200_OK)
        self.assertEqual(remove_res.data["total_landed_cost"], "500.00")

        # 2. STAFF creates Quotation and submits for approval
        quote_res = self.client.post(
            self._quote_url("list"),
            {
                "customer": self.customer.id,
                "cost_breakdown": cost_id,
                "currency": "USD",
                "valid_until": str(timezone.localdate() + timedelta(days=14)),
                "items": [{"product": self.product.id,"quantity": "10.000","unit_price": "60.0000","tax_percentage": "10.000",}],},format="json",)
        
        self.assertEqual(quote_res.status_code, status.HTTP_201_CREATED)
        quote_id = quote_res.data["id"]
        self.assertEqual(quote_res.data["total_amount"], "660.00")

        submit_res = self.client.post(self._quote_url("submit", pk=quote_id))
        self.assertEqual(submit_res.status_code, status.HTTP_200_OK)
        self.assertEqual(submit_res.data["status"], Quotation.Status.PENDING_APPROVAL)

        # 3. STAFF is blocked (403) from all 4 privileged actions: approve, send, record-outcome, cancel
        for action_name, payload in (("approve", {}),("send", {}),("record-outcome", {"accepted": True}),("cancel", {}),):
            res = self.client.post(self._quote_url(action_name, pk=quote_id), payload, format="json")
            self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)

        # 4. OWNER approves, sends, and records customer rejection
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.post(self._quote_url("approve", pk=quote_id)).status_code,status.HTTP_200_OK,)
        
        self.assertEqual(self.client.post(self._quote_url("send", pk=quote_id)).status_code,status.HTTP_200_OK,)
        
        outcome_res = self.client.post(self._quote_url("record-outcome", pk=quote_id),{"accepted": False},format="json",)

        self.assertEqual(outcome_res.data["status"], Quotation.Status.REJECTED)

        # 5. STAFF creates revision v2 retaining the exact same reference and copied item snapshot
        self.client.force_authenticate(self.staff)
        revise_res = self.client.post(self._quote_url("revise", pk=quote_id))
        self.assertEqual(revise_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(revise_res.data["version"], 2)
        self.assertEqual(revise_res.data["previous_version"], quote_id)
        self.assertEqual(revise_res.data["reference"], quote_res.data["reference"])
        self.assertEqual(revise_res.data["status"], Quotation.Status.DRAFT)
        self.assertEqual(len(revise_res.data["items"]), 1)