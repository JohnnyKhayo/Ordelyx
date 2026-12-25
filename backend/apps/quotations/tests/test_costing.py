from decimal import Decimal
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from apps.organizations.models import Membership, Organization
from apps.partners.models import Customer, Supplier
from apps.quotations.models import CostBreakdown, CostItem
from apps.quotations.services.costing import (add_cost_item,create_cost_breakdown,remove_cost_item,update_cost_item,)
from apps.sourcing.models import CustomerEnquiry
from apps.sourcing.services import (convert_enquiry_to_sourcing_request,record_supplier_offer,select_supplier_offer,)

User = get_user_model()


class CostingServiceTests(TestCase):
    """
    Tests for multi-currency CostBreakdown calculations, markup vs. gross margin
    formulas, supplier offer validation, and atomic CostItem mutations.
    """

    @classmethod
    def setUpTestData(cls):
        cls.staff = User.objects.create_user(email="costing@ordelyx.com",password="TestPassword123!",first_name="Cost",last_name="Analyst",)
        cls.outsider = User.objects.create_user(email="outsider@ordelyx.com",password="TestPassword123!",)

        cls.org = Organization.objects.create(name="Global Parts Ltd", slug="global-parts")
        cls.other_org = Organization.objects.create(name="Other Corp", slug="other-corp")

        Membership.objects.create(user=cls.staff,organization=cls.org,role=Membership.Role.STAFF,)

        cls.customer = Customer.objects.create(organization=cls.org, name="Acme Fleet")
        cls.supplier = Supplier.objects.create(organization=cls.org, name="Euro Bearings GmbH")

    def setUp(self):
        enquiry = CustomerEnquiry.objects.create(
            organization=self.org,
            customer=self.customer,
            created_by=self.staff,
            part_name="Precision Spindle Bearing",
            quantity=Decimal("10.00"),)
        
        self.sourcing_request = convert_enquiry_to_sourcing_request(enquiry=enquiry)
        self.selected_offer = record_supplier_offer(
            sourcing_request=self.sourcing_request,
            supplier=self.supplier,
            unit_price=Decimal("50.00"),
            currency="USD",
            available_quantity=Decimal("20.00"),)
        select_supplier_offer(offer=self.selected_offer)
        self.selected_offer.refresh_from_db()

    def test_multi_currency_markup_calculation(self):
        # Supplier in USD (10 * 50.00 = 500.00 USD @ 130.00 = 65,000.00 KES)
        # Freight in EUR (100.00 EUR @ 140.00 = 14,000.00 KES)
        # Clearing in KES (5,000.00 KES @ 1.00 = 5,000.00 KES)
        # Total landed = 84,000.00 KES -> Unit landed = 8,400.0000 KES
        # 25% markup -> 8,400 * 1.25 = 10,500.0000 KES unit -> 105,000.00 subtotal + 16% VAT (16,800.00) = 121,800.00 KES
        breakdown = create_cost_breakdown(
            organization=self.org,
            title="Spindle Bearing Import Costing",
            sourcing_request=self.sourcing_request,
            supplier_offer=self.selected_offer,
            created_by=self.staff,
            source_currency="usd",
            target_currency="kes",
            exchange_rate=Decimal("130.00000000"),
            quantity=Decimal("10.000"),
            base_unit_cost=Decimal("50.00"),
            pricing_method=CostBreakdown.PricingMethod.MARKUP,
            pricing_percentage=Decimal("25.000"),
            tax_percentage=Decimal("16.000"),
            items=[
                {
                    "cost_type": CostItem.CostType.FREIGHT,
                    "description": "Air Freight Frankfurt-Nairobi",
                    "amount": Decimal("100.00"),
                    "currency": "EUR",
                    "exchange_rate_to_target": Decimal("140.00000000"),},
                {
                    "cost_type": CostItem.CostType.CUSTOMS,
                    "description": "Local Port Handling",
                    "amount": Decimal("5000.00"),
                    "currency": "KES",
                    "exchange_rate_to_target": Decimal("1.00000000"),},],)

        self.assertEqual(breakdown.source_currency, "USD")
        self.assertEqual(breakdown.target_currency, "KES")
        self.assertEqual(breakdown.total_additional_costs, Decimal("19000.00"))
        self.assertEqual(breakdown.total_landed_cost, Decimal("84000.00"))
        self.assertEqual(breakdown.unit_landed_cost, Decimal("8400.0000"))
        self.assertEqual(breakdown.recommended_unit_price, Decimal("10500.0000"))
        self.assertEqual(breakdown.recommended_total_price, Decimal("121800.00"))

    def test_target_gross_margin_formula(self):
        # Unit landed = 75.00 USD; Target Gross Margin = 25% -> 75 / (1 - 0.25) = 100.0000 USD
        breakdown = create_cost_breakdown(
            organization=self.org,
            title="US Domestic Margin Quote",
            source_currency="USD",
            target_currency="USD",
            exchange_rate=Decimal("1.00000000"),
            quantity=Decimal("4.000"),
            base_unit_cost=Decimal("75.00"),
            pricing_method=CostBreakdown.PricingMethod.MARGIN,
            pricing_percentage=Decimal("25.000"),
            tax_percentage=Decimal("0.000"),)

        self.assertEqual(breakdown.unit_landed_cost, Decimal("75.0000"))
        self.assertEqual(breakdown.recommended_unit_price, Decimal("100.0000"))
        self.assertEqual(breakdown.recommended_total_price, Decimal("400.00"))

    def test_cost_item_add_update_and_remove_recalculates_atomically(self):
        breakdown = create_cost_breakdown(
            organization=self.org,
            title="Dynamic Costing",
            source_currency="USD",
            target_currency="USD",
            exchange_rate=Decimal("1.00000000"),
            quantity=Decimal("2.000"),
            base_unit_cost=Decimal("100.00"),
            pricing_method=CostBreakdown.PricingMethod.MARKUP,
            pricing_percentage=Decimal("10.000"),)
        self.assertEqual(breakdown.total_landed_cost, Decimal("200.00"))

        breakdown = add_cost_item(
            cost_breakdown=breakdown,
            description="Packaging",
            amount=Decimal("20.00"),
            currency="USD",
            exchange_rate_to_target=Decimal("1.00000000"),)
        self.assertEqual(breakdown.total_landed_cost, Decimal("220.00"))
        self.assertEqual(breakdown.recommended_unit_price, Decimal("121.0000"))

        item = breakdown.items.first()
        breakdown = update_cost_item(cost_item=item, amount=Decimal("40.00"))
        self.assertEqual(breakdown.total_landed_cost, Decimal("240.00"))

        breakdown = remove_cost_item(cost_item=item)
        self.assertEqual(breakdown.total_landed_cost, Decimal("200.00"))

    def test_validation_guards_currency_rates_and_offer_rules(self):
        # Same currency with exchange_rate != 1 -> ValidationError
        with self.assertRaises(ValidationError):
            create_cost_breakdown(
                organization=self.org,
                title="Bad Rate",
                source_currency="USD",
                target_currency="USD",
                exchange_rate=Decimal("1.20000000"),
                quantity=Decimal("1.000"),
                base_unit_cost=Decimal("50.00"),)

        # Invalid ISO currency -> ValidationError
        with self.assertRaises(ValidationError):
            create_cost_breakdown(
                organization=self.org,
                title="Fake Currency",
                source_currency="ZZZ",
                target_currency="USD",
                exchange_rate=Decimal("1.00000000"),
                quantity=Decimal("1.000"),
                base_unit_cost=Decimal("50.00"),)

        # Supplier offer without sourcing_request -> ValidationError
        with self.assertRaises(ValidationError):
            create_cost_breakdown(
                organization=self.org,
                title="Missing Request",
                supplier_offer=self.selected_offer,
                source_currency="USD",
                target_currency="USD",
                exchange_rate=Decimal("1.00000000"),
                quantity=Decimal("5.000"),
                base_unit_cost=Decimal("50.00"),)

        # Quantity exceeding supplier offer available_quantity (25 > 20) -> ValidationError
        with self.assertRaises(ValidationError):
            create_cost_breakdown(
                organization=self.org,
                title="Over Quantity",
                sourcing_request=self.sourcing_request,
                supplier_offer=self.selected_offer,
                source_currency="USD",
                target_currency="USD",
                exchange_rate=Decimal("1.00000000"),
                quantity=Decimal("25.000"),
                base_unit_cost=Decimal("50.00"),)