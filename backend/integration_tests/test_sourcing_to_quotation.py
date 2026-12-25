from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from apps.catalog.models import Product
from apps.organizations.models import Membership, Organization
from apps.partners.models import Customer, Supplier
from apps.quotations.models import CostBreakdown, CostItem, Quotation
from apps.quotations.services import (
    approve_quotation,
    create_cost_breakdown,
    create_quotation,
    create_quotation_revision,
    record_quotation_outcome,
    send_quotation,
    submit_quotation_for_approval,)
from apps.sourcing.models import (CustomerEnquiry,SourcingRequest,SupplierOffer,)

from apps.sourcing.services import (
    close_sourcing_request,
    convert_enquiry_to_sourcing_request,
    record_supplier_offer,
    select_supplier_offer,
    shortlist_supplier_offer,)

User = get_user_model()


class SourcingToQuotationIntegrationTests(TestCase):
    """
    Cross-app integration tests covering:

        CustomerEnquiry
            -> SourcingRequest
            -> SupplierOffer
            -> CostBreakdown
            -> Quotation
            -> Approval
            -> Revision
            -> Acceptance

    Also verifies cross-organization isolation and
    important commercial workflow restrictions.
    """

    def setUp(self):
        self.org = Organization.objects.create(name="Nairobi Industrial Supply",slug="nairobi-supply",)
        
        self.other_org = Organization.objects.create(name="Mombasa Traders",slug="mombasa-traders",)

        self.owner = User.objects.create_user(email="owner@nairobi.co.ke",password="Password123!",)
        self.buyer = User.objects.create_user(email="buyer@nairobi.co.ke",password="Password123!",)
        self.outsider = User.objects.create_user(email="owner@mombasa.co.ke",password="Password123!",)

        Membership.objects.create(organization=self.org,user=self.owner,role=Membership.Role.OWNER,)
        Membership.objects.create(organization=self.org,user=self.buyer,role=Membership.Role.STAFF,)
        Membership.objects.create(organization=self.other_org,user=self.outsider,role=Membership.Role.OWNER,)

        self.customer = Customer.objects.create(organization=self.org,name="Kariobangi Engineering Ltd",email="procurement@kariobangi-eng.co.ke",)
        self.other_customer = Customer.objects.create(organization=self.other_org,name="Kilindini Marine Works",email="ops@kilindini.co.ke",)
        self.supplier_best = Supplier.objects.create(organization=self.org,name="Shenzhen Hydraulic Co.",email="sales@sz-hydraulic.cn",)
        self.supplier_alt = Supplier.objects.create(organization=self.org,name="Dubai Industrial Parts",email="quotes@dubai-parts.ae",)
        self.product = Product.objects.create(
            organization=self.org,
            name="Heavy Duty Hydraulic Valve",
            sku="HDV-500",
            specifications="350 bar rated, stainless steel body",
            unit_of_measure="pcs",)
        
        self.other_product = Product.objects.create(
            organization=self.other_org,
            name="Marine Hydraulic Valve",
            sku="MHV-100",
            specifications="Marine-grade hydraulic valve",
            unit_of_measure="pcs",)

    def test_full_enquiry_to_quotation_approval_and_revision_lifecycle(self):
        needed_date = timezone.localdate() + timedelta(days=21)

        # 1. Create customer enquiry.
        enquiry = CustomerEnquiry.objects.create(
            organization=self.org,
            customer=self.customer,
            product=self.product,
            part_name=self.product.name,
            part_number=self.product.sku,
            specifications=self.product.specifications,
            quantity=Decimal("10.000"),
            unit_of_measure="pcs",
            needed_by=needed_date,
            created_by=self.buyer,)

        self.assertEqual(enquiry.status,CustomerEnquiry.Status.NEW,)

        # 2. Convert enquiry into a sourcing request.
        sourcing_req = convert_enquiry_to_sourcing_request(enquiry=enquiry,created_by=self.buyer,assigned_to=self.buyer,)

        enquiry.refresh_from_db()

        self.assertEqual(enquiry.status,CustomerEnquiry.Status.IN_SOURCING,)
        self.assertEqual(sourcing_req.organization, self.org)
        self.assertEqual(sourcing_req.enquiry_id, enquiry.id)
        self.assertEqual(sourcing_req.quantity,Decimal("10.000"),)

        # Verify conversion is idempotent for an authorized member.
        existing_request = convert_enquiry_to_sourcing_request(enquiry=enquiry,created_by=self.buyer,assigned_to=self.buyer,)

        self.assertEqual(existing_request.pk, sourcing_req.pk)
        self.assertEqual(SourcingRequest.objects.filter(enquiry=enquiry).count(),1,)

        # 3. Record competing supplier offers.
        offer_winning = record_supplier_offer(
            sourcing_request=sourcing_req,
            supplier=self.supplier_best,
            created_by=self.buyer,
            unit_price=Decimal("120.00"),
            currency="USD",
            available_quantity=Decimal("15.000"),
            valid_until=timezone.localdate() + timedelta(days=14),)

        offer_competing = record_supplier_offer(
            sourcing_request=sourcing_req,
            supplier=self.supplier_alt,
            created_by=self.buyer,
            unit_price=Decimal("145.00"),
            currency="USD",
            available_quantity=Decimal("20.000"),
            valid_until=timezone.localdate() + timedelta(days=14),)

        self.assertEqual(offer_winning.sourcing_request_id,sourcing_req.id,)
        self.assertEqual(offer_competing.sourcing_request_id,sourcing_req.id,)

        # Shortlist and select the winning offer.
        shortlist_supplier_offer(offer=offer_winning)
        select_supplier_offer(offer=offer_winning)

        offer_winning.refresh_from_db()
        offer_competing.refresh_from_db()
        sourcing_req.refresh_from_db()

        self.assertEqual(offer_winning.status,SupplierOffer.Status.SELECTED,)
        self.assertEqual(offer_competing.status,SupplierOffer.Status.REJECTED,)
        self.assertEqual(sourcing_req.status,SourcingRequest.Status.SELECTED,)

        # 4. Close sourcing after selecting the supplier.
        close_sourcing_request(sourcing_request=sourcing_req)
        sourcing_req.refresh_from_db()
        self.assertEqual(sourcing_req.status,SourcingRequest.Status.CLOSED,)

        # 5. Calculate landed cost in KES.
        breakdown = create_cost_breakdown(
            organization=self.org,
            title="Landed Cost - HDV-500 (10 pcs)",
            sourcing_request=sourcing_req,
            supplier_offer=offer_winning,
            source_currency="USD",
            target_currency="KES",
            exchange_rate=Decimal("130.00000000"),
            quantity=Decimal("10.000"),
            base_unit_cost=offer_winning.unit_price,
            pricing_method=CostBreakdown.PricingMethod.MARKUP,
            pricing_percentage=Decimal("25.000"),
            tax_percentage=Decimal("16.000"),
            created_by=self.buyer,
            items=[
                {
                    "cost_type": CostItem.CostType.FREIGHT,
                    "description": "Air freight Shenzhen to NBO",
                    "amount": Decimal("200.00"),
                    "currency": "USD",
                    "exchange_rate_to_target": Decimal(
                        "130.00000000"),},
                {
                    "cost_type": CostItem.CostType.OTHER,
                    "description": "KRA Import Duty and IDF",
                    "amount": Decimal("18000.00"),
                    "currency": "KES",
                    "exchange_rate_to_target": Decimal("1.00000000"),},],)

        self.assertEqual(breakdown.total_landed_cost,Decimal("200000.00"),)
        self.assertEqual(breakdown.unit_landed_cost,Decimal("20000.0000"),)
        self.assertEqual(breakdown.recommended_unit_price,Decimal("25000.0000"),)

        # 6. Generate the first customer quotation.
        quote_v1 = create_quotation(
            organization=self.org,
            customer=self.customer,
            enquiry=enquiry,
            cost_breakdown=breakdown,
            currency="KES",
            valid_until=timezone.localdate() + timedelta(days=10),
            payment_terms="50% deposit, 50% on delivery",
            created_by=self.buyer,
            items=[
                {
                    "product": self.product,
                    "quantity": breakdown.quantity,
                    "unit_price": breakdown.recommended_unit_price,
                    "tax_percentage": Decimal("16.000"),}],)

        self.assertEqual(quote_v1.status,Quotation.Status.DRAFT,)
        self.assertEqual(quote_v1.subtotal_amount,Decimal("250000.00"),)
        self.assertEqual( quote_v1.tax_amount,Decimal("40000.00"),)
        self.assertEqual(quote_v1.total_amount, Decimal("290000.00"),)

        # 7. Submit, approve and send quotation.
        submit_quotation_for_approval(quotation=quote_v1)
        approve_quotation(quotation=quote_v1,approver=self.owner,)
        send_quotation(quotation=quote_v1)

        quote_v1.refresh_from_db()
        enquiry.refresh_from_db()

        self.assertEqual(quote_v1.status,Quotation.Status.SENT,)
        self.assertEqual(quote_v1.approved_by, self.owner)
        self.assertEqual(enquiry.status,CustomerEnquiry.Status.QUOTED,)

        # 8. Customer rejects the first version.
        record_quotation_outcome(quotation=quote_v1,accepted=False,)

        quote_v1.refresh_from_db()

        self.assertEqual(quote_v1.status,Quotation.Status.REJECTED,)

        # 9. Create revision two.
        quote_v2 = create_quotation_revision(quotation=quote_v1,created_by=self.buyer,)

        quote_v1.refresh_from_db()

        self.assertEqual(quote_v1.status,Quotation.Status.SUPERSEDED,)
        self.assertEqual(quote_v2.status,Quotation.Status.DRAFT,)
        
        self.assertEqual(quote_v2.version, 2)
        self.assertEqual(quote_v2.reference, quote_v1.reference)
        self.assertEqual(quote_v2.previous_version, quote_v1)
        self.assertEqual(quote_v2.total_amount,Decimal("290000.00"),)

        # Confirm revision items were copied.
        self.assertEqual(quote_v2.items.count(),quote_v1.items.count(),)

        # 10. Approve, send and accept the revised quotation.
        submit_quotation_for_approval(quotation=quote_v2)
        approve_quotation(quotation=quote_v2,approver=self.owner,)
        send_quotation(quotation=quote_v2)
        record_quotation_outcome(quotation=quote_v2,accepted=True,)

        quote_v2.refresh_from_db()

        self.assertEqual(quote_v2.status,Quotation.Status.ACCEPTED,)

        self.assertIsNotNone(quote_v2.responded_at)

    def test_cross_organization_references_and_unselected_offers_are_blocked(self):
        # Create an enquiry in the primary organization.
        enquiry = CustomerEnquiry.objects.create(
            organization=self.org,
            customer=self.customer,
            part_name="Custom Gasket",
            quantity=Decimal("5.000"),
            created_by=self.buyer,)

        sourcing_req = convert_enquiry_to_sourcing_request(enquiry=enquiry,created_by=self.buyer,)

        # 1. Record an offer but do not select it.
        unselected_offer = record_supplier_offer(
            sourcing_request=sourcing_req,
            supplier=self.supplier_best,
            created_by=self.buyer,
            unit_price=Decimal("50.00"),
            currency="USD",
            available_quantity=Decimal("10.000"),
            valid_until=timezone.localdate() + timedelta(days=14),)

        # An unselected offer must not be accepted for costing.
        with self.assertRaises(ValidationError):
            create_cost_breakdown(
                organization=self.org,
                title="Invalid Unselected Costing",
                sourcing_request=sourcing_req,
                supplier_offer=unselected_offer,
                source_currency="USD",
                target_currency="KES",
                exchange_rate=Decimal("130.00000000"),
                quantity=Decimal("5.000"),
                base_unit_cost=Decimal("50.00"),
                created_by=self.buyer,)

        # 2. An outsider cannot retrieve an existing sourcing request
        # by retrying conversion of an already-converted enquiry.
        with self.assertRaises(ValidationError):
            convert_enquiry_to_sourcing_request(enquiry=enquiry,created_by=self.outsider,)

        enquiry.refresh_from_db()

        self.assertEqual(enquiry.status,CustomerEnquiry.Status.IN_SOURCING,)

        self.assertEqual(SourcingRequest.objects.filter(enquiry=enquiry).count(),1,)

        # 3. Select the offer using the actual service workflow.
        shortlist_supplier_offer(offer=unselected_offer)
        select_supplier_offer(offer=unselected_offer)

        unselected_offer.refresh_from_db()
        sourcing_req.refresh_from_db()

        self.assertEqual(unselected_offer.status,SupplierOffer.Status.SELECTED,)
        
        self.assertEqual(sourcing_req.status,SourcingRequest.Status.SELECTED,)

        # 4. Cross-organization sourcing/costing references are rejected.
        with self.assertRaises(ValidationError):
            create_cost_breakdown(
                organization=self.other_org,
                title="Cross-Tenant Costing",
                sourcing_request=sourcing_req,
                supplier_offer=unselected_offer,
                source_currency="USD",
                target_currency="KES",
                exchange_rate=Decimal("130.00000000"),
                quantity=Decimal("5.000"),
                base_unit_cost=Decimal("50.00"),
                created_by=self.outsider,)

        # Create a valid breakdown in the primary organization.
        valid_breakdown = create_cost_breakdown(
            organization=self.org,
            title="Valid Organization Costing",
            sourcing_request=sourcing_req,
            supplier_offer=unselected_offer,
            source_currency="USD",
            target_currency="KES",
            exchange_rate=Decimal("130.00000000"),
            quantity=Decimal("5.000"),
            base_unit_cost=Decimal("50.00"),
            created_by=self.buyer,)

        valid_items = [
            {
                "product": self.product,
                "quantity": Decimal("5.000"),
                "unit_price": Decimal("8000.00"),
                "tax_percentage": Decimal("16.000"),}]

        other_org_items = [
            {
                "product": self.other_product,
                "quantity": Decimal("5.000"),
                "unit_price": Decimal("8000.00"),
                "tax_percentage": Decimal("16.000"),}]

        quotation_count = Quotation.objects.count()

        # 5. A customer from another organization is rejected.
        with self.assertRaises(ValidationError):
            create_quotation(organization=self.org,customer=self.other_customer,currency="KES",valid_until=timezone.localdate() + timedelta(days=10),created_by=self.buyer,items=valid_items,)

        self.assertEqual(Quotation.objects.count(),quotation_count,)

        # 6. An enquiry from another organization is rejected.
        with self.assertRaises(ValidationError):
            create_quotation(
                organization=self.other_org,
                customer=self.other_customer,
                enquiry=enquiry,
                currency="KES",
                valid_until=timezone.localdate() + timedelta(days=10),
                created_by=self.outsider,
                items=other_org_items,)

        self.assertEqual(Quotation.objects.count(),quotation_count,)

        # 7. A cost breakdown from another organization is rejected.
        with self.assertRaises(ValidationError):
            create_quotation(
                organization=self.other_org,
                customer=self.other_customer,
                cost_breakdown=valid_breakdown,
                currency="KES",
                valid_until=timezone.localdate() + timedelta(days=10),
                created_by=self.outsider,
                items=other_org_items,)

        self.assertEqual(Quotation.objects.count(),quotation_count,)