from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from apps.catalog.models import Product
from apps.organizations.models import Membership, Organization
from apps.partners.models import Customer
from apps.quotations.models import Quotation
from apps.quotations.services import (
    approve_quotation,
    cancel_quotation,
    create_cost_breakdown,
    create_quotation,
    create_quotation_revision,
    record_quotation_outcome,
    send_quotation,
    submit_quotation_for_approval,)
from apps.sourcing.models import CustomerEnquiry

User = get_user_model()


class QuotationWorkflowTests(TestCase):
    """
    Tests for Quotation creation, multi-item Decimal rounding, large monetary values,
    snapshot immutability, approval RBAC, sending, cancellation, and revisions.
    """

    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create_user(email="owner@ordelyx.com",password="TestPassword123!",first_name="Org",last_name="Owner",)
        cls.staff = User.objects.create_user(email="sales@ordelyx.com",password="TestPassword123!",first_name="Sales",last_name="Rep",)
        cls.other_org_owner = User.objects.create_user(email="other-owner@ordelyx.com",password="TestPassword123!",first_name="Other",last_name="Owner",)

        cls.org = Organization.objects.create(name="Apex Industrial", slug="apex-industrial")
        cls.other_org = Organization.objects.create(name="Beta Corp", slug="beta-corp")

        Membership.objects.create(user=cls.owner, organization=cls.org, role=Membership.Role.OWNER)
        Membership.objects.create(user=cls.staff, organization=cls.org, role=Membership.Role.STAFF)
        Membership.objects.create(user=cls.other_org_owner, organization=cls.other_org, role=Membership.Role.OWNER)

        cls.customer = Customer.objects.create(organization=cls.org, name="Nairobi Hauliers")
        cls.other_customer = Customer.objects.create(organization=cls.other_org, name="Beta Client")

        cls.product = Product.objects.create(organization=cls.org,sku="SKF-6308",name="Heavy Duty Ball Bearing",specifications="40x90x23mm",unit_of_measure="pcs",)

    def setUp(self):
        self.enquiry = CustomerEnquiry.objects.create(
            organization=self.org,
            customer=self.customer,
            product=self.product,
            created_by=self.staff,
            part_name=self.product.name,
            part_number=self.product.sku,
            quantity=Decimal("5.00"),)
        
        self.cost_breakdown = create_cost_breakdown(
            organization=self.org,
            title="Bearing Landed Cost",
            source_currency="USD",
            target_currency="USD",
            exchange_rate=Decimal("1.00000000"),
            quantity=Decimal("5.000"),
            base_unit_cost=Decimal("80.00"),
            pricing_percentage=Decimal("25.000"),
            tax_percentage=Decimal("10.000"),)

    def _build_draft_quote(self) -> Quotation:
        return create_quotation(
            organization=self.org,
            customer=self.customer,
            enquiry=self.enquiry,
            cost_breakdown=self.cost_breakdown,
            currency="USD",
            valid_until=timezone.localdate() + timedelta(days=14),
            payment_terms="50% deposit, 50% on delivery",
            created_by=self.staff,
            items=[{"product": self.product,"quantity": Decimal("5.000"),"unit_price": Decimal("100.0000"),"tax_percentage": Decimal("10.000"),}],)


    # 1. Financial Calculations, Rounding, Large Values & Snapshots

    def test_multi_item_rounding_zero_tax_and_full_snapshot_immutability(self):
        quote = create_quotation(organization=self.org,customer=self.customer,currency="EUR",created_by=self.staff,
            items=[
                {
                    "product": self.product,
                    "quantity": Decimal("3.000"),
                    "unit_price": Decimal("33.3350"),  # 3 * 33.335 = 100.005 -> 100.01 (ROUND_HALF_UP)
                    "tax_percentage": Decimal("16.000"),}, # 100.01 * 0.16 = 16.0016 -> 16.00

                {
                    "part_name": "Custom Stainless Shaft",
                    "part_number": "SHF-001",
                    "specifications": "50mm x 1200mm",
                    "unit_of_measure": "lengths",
                    "quantity": Decimal("2.000"),
                    "unit_price": Decimal("250.0000"),
                    "tax_percentage": Decimal("0.000"),},],)

        self.assertEqual(quote.subtotal_amount, Decimal("600.01"))
        self.assertEqual(quote.tax_amount, Decimal("16.00"))
        self.assertEqual(quote.total_amount, Decimal("616.01"))

        # Mutating catalog product later must NOT alter any snapshotted fields
        self.product.name = "Renamed Bearing"
        self.product.sku = "CHANGED-999"
        self.product.specifications = "Changed Specs"
        self.product.unit_of_measure = "boxes"
        self.product.save()

        snap_item = quote.items.first()
        self.assertEqual(snap_item.part_name, "Heavy Duty Ball Bearing")
        self.assertEqual(snap_item.part_number, "SKF-6308")
        self.assertEqual(snap_item.specifications, "40x90x23mm")
        self.assertEqual(snap_item.unit_of_measure, "pcs")

    def test_large_monetary_values_preserve_precision(self):
        quote = create_quotation(organization=self.org, customer=self.customer,currency="KES",created_by=self.staff,
            items=[
                {
                    "part_name": "Industrial Turbine Assembly",
                    "quantity": Decimal("100.000"),
                    "unit_price": Decimal("125000.0000"),  # 12,500,000.00 subtotal
                    "tax_percentage": Decimal("16.000"), }],)  # 2,000,000.00 tax
                

        self.assertEqual(quote.subtotal_amount, Decimal("12500000.00"))
        self.assertEqual(quote.tax_amount, Decimal("2000000.00"))
        self.assertEqual(quote.total_amount, Decimal("14500000.00"))

    def test_create_quotation_blocks_invalid_inputs_and_cross_tenant_data(self):
        with self.assertRaises(ValidationError):
            create_quotation(organization=self.org, customer=self.customer, currency="USD", items=[])

        with self.assertRaises(ValidationError):
            create_quotation(
                organization=self.org,
                customer=self.customer,
                currency="USD",
                items=[{"part_name": "Part", "quantity": Decimal("-1.000"), "unit_price": Decimal("10.0000")}],)

        with self.assertRaises(ValidationError):
            create_quotation(
                organization=self.org,
                customer=self.customer,
                currency="USD",
                items=[{"part_name": "Part", "quantity": Decimal("1.000"), "unit_price": Decimal("-5.0000")}],)

        with self.assertRaises(ValidationError):
            create_quotation(
                organization=self.org,
                customer=self.other_customer,
                currency="USD",
                items=[{"part_name": "Part", "quantity": Decimal("1.000"), "unit_price": Decimal("10.0000")}],)

        with self.assertRaises(ValidationError):
            create_quotation(
                organization=self.org,
                customer=self.customer,
                currency="USD",
                created_by=self.other_org_owner,
                items=[{"part_name": "Part", "quantity": Decimal("1.000"), "unit_price": Decimal("10.0000")}],)

    # 2. Approval Security, Sending, Outcomes & Cancellation

    def test_full_approval_send_and_accept_lifecycle(self):
        quote = self._build_draft_quote()

        with self.assertRaises(ValidationError):
            send_quotation(quotation=quote)

        submit_quotation_for_approval(quotation=quote)
        self.assertEqual(quote.status, Quotation.Status.PENDING_APPROVAL)

        with self.assertRaises(ValidationError):
            approve_quotation(quotation=quote, approver=self.staff)

        with self.assertRaises(ValidationError):
            approve_quotation(quotation=quote, approver=self.other_org_owner)

        approve_quotation(quotation=quote, approver=self.owner)
        self.assertEqual(quote.status, Quotation.Status.APPROVED)
        self.assertEqual(quote.approved_by, self.owner)
        self.assertIsNotNone(quote.approved_at)

        send_quotation(quotation=quote)
        self.enquiry.refresh_from_db()
        self.assertEqual(quote.status, Quotation.Status.SENT)
        self.assertIsNotNone(quote.sent_at)
        self.assertEqual(self.enquiry.status, CustomerEnquiry.Status.QUOTED)

        record_quotation_outcome(quotation=quote, accepted=True)
        self.assertEqual(quote.status, Quotation.Status.ACCEPTED)
        self.assertIsNotNone(quote.responded_at)

        with self.assertRaises(ValidationError):
            cancel_quotation(quotation=quote)


    def test_cancellation_across_draft_and_sent_and_rejection_lifecycle(self):
        # 1. Draft quotation can be cancelled idempotently
        draft_quote = self._build_draft_quote()
        c1 = cancel_quotation(quotation=draft_quote)
        c2 = cancel_quotation(quotation=draft_quote)
        self.assertEqual(c1.status, Quotation.Status.CANCELLED)
        self.assertEqual(c2.status, Quotation.Status.CANCELLED)

        # 2. Sent quotation can be cancelled before customer acceptance
        sent_quote = self._build_draft_quote()
        submit_quotation_for_approval(quotation=sent_quote)
        approve_quotation(quotation=sent_quote, approver=self.owner)
        send_quotation(quotation=sent_quote)
        cancel_quotation(quotation=sent_quote)
        sent_quote.refresh_from_db()
        self.assertEqual(sent_quote.status, Quotation.Status.CANCELLED)

        # 3. Expired quotation cannot be sent
        expired_quote = self._build_draft_quote()
        expired_quote.valid_until = timezone.localdate() - timedelta(days=1)
        expired_quote.save(update_fields=["valid_until"])
        submit_quotation_for_approval(quotation=expired_quote)
        approve_quotation(quotation=expired_quote, approver=self.owner)
        with self.assertRaises(ValidationError):
            send_quotation(quotation=expired_quote)

        # 4. Rejected quotation cannot be accepted afterwards
        rejected_quote = self._build_draft_quote()
        submit_quotation_for_approval(quotation=rejected_quote)
        approve_quotation(quotation=rejected_quote, approver=self.owner)
        send_quotation(quotation=rejected_quote)
        record_quotation_outcome(quotation=rejected_quote, accepted=False)
        rejected_quote.refresh_from_db()
        self.assertEqual(rejected_quote.status, Quotation.Status.REJECTED)
        with self.assertRaises(ValidationError):
            record_quotation_outcome(quotation=rejected_quote, accepted=True)

    # 3. Versioned Revisions
    def test_create_revision_preserves_reference_and_blocks_duplicate_revisions(self):
        v1 = self._build_draft_quote()
        submit_quotation_for_approval(quotation=v1)
        approve_quotation(quotation=v1, approver=self.owner)
        send_quotation(quotation=v1)
        record_quotation_outcome(quotation=v1, accepted=False)

        v2 = create_quotation_revision(quotation=v1, created_by=self.staff)
        v1.refresh_from_db()

        self.assertEqual(v1.status, Quotation.Status.SUPERSEDED)
        self.assertEqual(v2.status, Quotation.Status.DRAFT)
        self.assertEqual(v2.reference, v1.reference)
        self.assertEqual(v2.version, 2)
        self.assertEqual(v2.previous_version, v1)
        self.assertEqual(v2.total_amount, v1.total_amount)
        self.assertEqual(v2.items.count(), 1)

        with self.assertRaises(ValidationError):
            create_quotation_revision(quotation=v1, created_by=self.staff)