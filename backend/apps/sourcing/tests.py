
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.test import TestCase
from django.utils import timezone

from apps.catalog.models import Product
from apps.organizations.models import Membership, Organization
from apps.partners.models import Customer, Supplier
from apps.sourcing.models import (
    CustomerEnquiry,
    SourcingRequest,
    SupplierOffer,)
from apps.sourcing.services import (
    cancel_enquiry,
    cancel_sourcing_request,
    close_sourcing_request,
    convert_enquiry_to_sourcing_request,
    record_supplier_offer,
    reject_supplier_offer,
    select_supplier_offer,
    shortlist_supplier_offer,)


User = get_user_model()


class SourcingWorkflowServicesTests(TestCase):
    """
    Tests for sourcing workflow services, tenant isolation,
    status transitions, model validation and database constraints.
    """

    @classmethod
    def setUpTestData(cls):
        cls.staff = User.objects.create_user(
            email="buyer@ordelyx.com",password="TestPassword123!",first_name="Procurement",last_name="Officer",)

        cls.second_staff = User.objects.create_user(
            email="second@ordelyx.com",password="TestPassword123!",first_name="Second",last_name="Officer",)

        cls.inactive_staff = User.objects.create_user(
            email="former@ordelyx.com",password="TestPassword123!",first_name="Former",last_name="Staff",)

        cls.outsider = User.objects.create_user(
            email="outsider@ordelyx.com",password="TestPassword123!",first_name="External",last_name="User",)
        
        cls.org = Organization.objects.create(name="Apex Industrial",slug="apex-industrial",)
        cls.other_org = Organization.objects.create(name="Beta Motors",slug="beta-motors",)

        Membership.objects.create(user=cls.staff,organization=cls.org,role=Membership.Role.STAFF,)
        Membership.objects.create(user=cls.second_staff,organization=cls.org,role=Membership.Role.STAFF,)

        Membership.objects.create(
            user=cls.inactive_staff,organization=cls.org,role=Membership.Role.STAFF,is_active=False,)
        cls.customer = Customer.objects.create(organization=cls.org,name="Nairobi Hauliers Ltd",)
        cls.other_customer = Customer.objects.create(organization=cls.other_org,name="Beta Fleet Ltd",)
        cls.supplier_a = Supplier.objects.create( organization=cls.org,name="Kirinyaga Auto Spares",)
        cls.supplier_b = Supplier.objects.create(organization=cls.org,name="Industrial Area Bearings",)
        cls.inactive_supplier = Supplier.objects.create(organization=cls.org,name="Closed Vendor Ltd",is_active=False,)
        cls.other_supplier = Supplier.objects.create(organization=cls.other_org,name="Other Org Supplier",)
        cls.product = Product.objects.create(
            organization=cls.org,sku="SKF-6308",name="Heavy Duty Ball Bearing",specifications="40x90x23mm",unit_of_measure="pcs",)
        cls.other_product = Product.objects.create(organization=cls.other_org,sku="BETA-999",name="Beta Gearbox",)

    def setUp(self):
        self.enquiry = CustomerEnquiry.objects.create(
            organization=self.org,
            customer=self.customer,
            product=self.product,
            created_by=self.staff,
            part_name=self.product.name,
            part_number=self.product.sku,
            specifications=self.product.specifications,
            quantity=Decimal("20.00"),
            unit_of_measure="pcs",
            needed_by=timezone.localdate() + timedelta(days=7),)

    # 1. CUSTOMER ENQUIRY CONVERSION

    def test_convert_enquiry_creates_sourcing_request_and_snapshots_details(self):
        request = convert_enquiry_to_sourcing_request( enquiry=self.enquiry,created_by=self.staff,assigned_to=self.staff,)

        self.enquiry.refresh_from_db()

        self.assertEqual(self.enquiry.status,CustomerEnquiry.Status.IN_SOURCING,)

        self.assertEqual(request.enquiry, self.enquiry)
        self.assertEqual(request.organization, self.org)
        self.assertEqual(request.product, self.product)
        self.assertEqual(request.part_name, self.product.name)
        self.assertEqual(request.part_number, self.product.sku)
        self.assertEqual(request.quantity, Decimal("20.00"))
        self.assertEqual(request.created_by, self.staff)
        self.assertEqual(request.assigned_to, self.staff)
        self.assertTrue(request.reference.startswith("SRC-"))

    def test_convert_enquiry_is_idempotent(self):
        first_request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,created_by=self.staff,)

        second_request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        self.assertEqual(first_request.pk, second_request.pk)
        self.assertEqual(SourcingRequest.objects.filter(enquiry=self.enquiry).count(),1,)

    def test_convert_custom_enquiry_without_catalog_product(self):
        custom_enquiry = CustomerEnquiry.objects.create(
            organization=self.org,
            customer=self.customer,
            product=None,
            created_by=self.staff,
            part_name="Custom Machined Flange",
            part_number="CUSTOM-FLG-01",
            specifications="316 Stainless Steel, 150mm OD",
            quantity=Decimal("5.00"),
            unit_of_measure="pcs",)

        request = convert_enquiry_to_sourcing_request(enquiry=custom_enquiry,created_by=self.staff,)

        self.assertIsNone(request.product)
        self.assertEqual(request.part_name, "Custom Machined Flange")
        self.assertEqual(request.part_number, "CUSTOM-FLG-01")
        self.assertEqual(request.quantity, Decimal("5.00"))

    def test_convert_enquiry_rejects_outsider_as_creator_or_assignee(self):
        with self.assertRaises(ValidationError):
            convert_enquiry_to_sourcing_request(enquiry=self.enquiry,created_by=self.outsider,)

        with self.assertRaises(ValidationError):
            convert_enquiry_to_sourcing_request(enquiry=self.enquiry,assigned_to=self.outsider,)

    def test_convert_enquiry_rejects_inactive_member(self):
        with self.assertRaises(ValidationError):
            convert_enquiry_to_sourcing_request(enquiry=self.enquiry,created_by=self.inactive_staff,)

        with self.assertRaises(ValidationError):
            convert_enquiry_to_sourcing_request(enquiry=self.enquiry,assigned_to=self.inactive_staff,)

    def test_convert_enquiry_rejects_closed_or_cancelled_enquiry(self):
        self.enquiry.status = CustomerEnquiry.Status.CLOSED
        self.enquiry.save(update_fields=["status"])

        with self.assertRaises(ValidationError):
            convert_enquiry_to_sourcing_request(enquiry=self.enquiry)

        cancelled_enquiry = CustomerEnquiry.objects.create(
            organization=self.org,customer=self.customer,part_name="Cancelled Part",quantity=Decimal("2.00"),)

        cancelled_enquiry.status = CustomerEnquiry.Status.CANCELLED
        cancelled_enquiry.save(update_fields=["status"])

        with self.assertRaises(ValidationError):
            convert_enquiry_to_sourcing_request(enquiry=cancelled_enquiry)

    def test_convert_enquiry_rejects_cross_tenant_enquiry(self):
        other_enquiry = CustomerEnquiry.objects.create(
            organization=self.other_org,
            customer=self.other_customer,
            product=self.other_product,
            part_name=self.other_product.name,
            quantity=Decimal("5.00"),)

        with self.assertRaises(ValidationError):
            convert_enquiry_to_sourcing_request(enquiry=other_enquiry,created_by=self.staff,)


    # 2. ENQUIRY AND SOURCING REQUEST CANCELLATION

    def test_cannot_cancel_enquiry_while_linked_request_is_active(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        with self.assertRaises(ValidationError):
            cancel_enquiry(enquiry=self.enquiry)

        self.assertEqual(request.status, SourcingRequest.Status.OPEN)

    def test_cancel_sourcing_request_is_idempotent(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        first_result = cancel_sourcing_request(sourcing_request=request,)
        second_result = cancel_sourcing_request(sourcing_request=request,)

        self.assertEqual(first_result.status,SourcingRequest.Status.CANCELLED,)
        self.assertEqual(second_result.status,SourcingRequest.Status.CANCELLED,)

    def test_cancel_enquiry_is_idempotent_after_request_cancellation(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        cancel_sourcing_request(sourcing_request=request)

        first_result = cancel_enquiry(enquiry=self.enquiry)
        second_result = cancel_enquiry(enquiry=self.enquiry)

        self.assertEqual(first_result.status,CustomerEnquiry.Status.CANCELLED,)

        self.assertEqual(second_result.status,CustomerEnquiry.Status.CANCELLED,)

    def test_cannot_cancel_selected_sourcing_request(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        offer = record_supplier_offer(
            sourcing_request=request,supplier=self.supplier_a,unit_price=Decimal("1500.00"),available_quantity=Decimal("20.00"),)

        select_supplier_offer(offer=offer)

        request.refresh_from_db()

        with self.assertRaises(ValidationError):
            cancel_sourcing_request(sourcing_request=request)

    # 3. SUPPLIER OFFER CREATION AND REVISION

    def test_record_offer_advances_request_status(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        offer = record_supplier_offer(
            sourcing_request=request,
            supplier=self.supplier_a,
            created_by=self.staff,
            unit_price=Decimal("1500.00"),
            currency="KES",
            available_quantity=Decimal("25.00"),
            lead_time_days=3,)

        request.refresh_from_db()

        self.assertEqual(request.status,SourcingRequest.Status.OFFERS_RECEIVED,)

        self.assertEqual(offer.supplier, self.supplier_a)
        self.assertEqual(offer.unit_price, Decimal("1500.00"))
        self.assertEqual(offer.available_quantity, Decimal("25.00"))

    def test_multiple_offers_from_same_supplier_are_allowed(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        first_offer = record_supplier_offer(
            sourcing_request=request,supplier=self.supplier_a,unit_price=Decimal("1500.00"),available_quantity=Decimal("25.00"),)
        second_offer = record_supplier_offer(
            sourcing_request=request,supplier=self.supplier_a,unit_price=Decimal("1450.00"),available_quantity=Decimal("25.00"),)

        self.assertNotEqual(first_offer.pk, second_offer.pk)

        self.assertEqual(SupplierOffer.objects.filter(sourcing_request=request,supplier=self.supplier_a,).count(),2,)

    def test_superseding_offer_preserves_previous_revision(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        first_offer = record_supplier_offer(
            sourcing_request=request,supplier=self.supplier_a,created_by=self.staff,unit_price=Decimal("1500.00"),available_quantity=Decimal("25.00"),)
        second_offer = record_supplier_offer(
            sourcing_request=request,supplier=self.supplier_a,created_by=self.staff,unit_price=Decimal("1450.00"),available_quantity=Decimal("25.00"),)
        third_offer = record_supplier_offer(
            sourcing_request=request,supplier=self.supplier_a,created_by=self.staff,supersede_previous=True,unit_price=Decimal("1400.00"), available_quantity=Decimal("25.00"),)

        first_offer.refresh_from_db()
        second_offer.refresh_from_db()

        self.assertEqual(first_offer.status,SupplierOffer.Status.SUPERSEDED,)
        self.assertEqual(second_offer.status,SupplierOffer.Status.SUPERSEDED,)
        self.assertEqual(third_offer.status,SupplierOffer.Status.SUBMITTED,)

    def test_superseding_does_not_change_rejected_offer(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        rejected_offer = record_supplier_offer(
            sourcing_request=request,supplier=self.supplier_a,unit_price=Decimal("1500.00"),available_quantity=Decimal("25.00"),)

        reject_supplier_offer(offer=rejected_offer)

        record_supplier_offer(
            sourcing_request=request,supplier=self.supplier_a,supersede_previous=True,unit_price=Decimal("1400.00"),available_quantity=Decimal("25.00"),)

        rejected_offer.refresh_from_db()

        self.assertEqual(rejected_offer.status,SupplierOffer.Status.REJECTED,)

    def test_record_offer_rejects_inactive_supplier(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        with self.assertRaises(ValidationError):
            record_supplier_offer(
                sourcing_request=request,supplier=self.inactive_supplier,unit_price=Decimal("1200.00"),available_quantity=Decimal("20.00"),)

    def test_record_offer_rejects_cross_tenant_supplier(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        with self.assertRaises(ValidationError):
            record_supplier_offer(
                sourcing_request=request,supplier=self.other_supplier,unit_price=Decimal("1200.00"),available_quantity=Decimal("20.00"),)

    def test_record_offer_rejects_outsider_creator(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        with self.assertRaises(ValidationError):
            record_supplier_offer(
                sourcing_request=request,supplier=self.supplier_a,created_by=self.outsider,unit_price=Decimal("1200.00"),available_quantity=Decimal("20.00"),)

    def test_record_offer_rejects_cancelled_request(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        cancel_sourcing_request(sourcing_request=request)

        with self.assertRaises(ValidationError):
            record_supplier_offer(
                sourcing_request=request,supplier=self.supplier_a,unit_price=Decimal("1200.00"),available_quantity=Decimal("20.00"),)

    def test_record_offer_rejects_selected_request(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        offer = record_supplier_offer(
            sourcing_request=request,supplier=self.supplier_a,unit_price=Decimal("1200.00"),available_quantity=Decimal("20.00"),)

        select_supplier_offer(offer=offer)

        request.refresh_from_db()

        with self.assertRaises(ValidationError):
            record_supplier_offer(
                sourcing_request=request,supplier=self.supplier_b, unit_price=Decimal("1100.00"),available_quantity=Decimal("20.00"),)

    # 4. OFFER SHORTLISTING AND REJECTION

    def test_shortlist_offer_changes_status(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        offer = record_supplier_offer(
            sourcing_request=request,supplier=self.supplier_a,unit_price=Decimal("1400.00"),available_quantity=Decimal("20.00"),)

        shortlisted = shortlist_supplier_offer(offer=offer)

        self.assertEqual(shortlisted.status,SupplierOffer.Status.SHORTLISTED,)

    def test_reject_offer_changes_status(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        offer = record_supplier_offer(
            sourcing_request=request,supplier=self.supplier_a,unit_price=Decimal("1400.00"),available_quantity=Decimal("20.00"),)
        rejected = reject_supplier_offer(offer=offer)

        self.assertEqual(rejected.status,SupplierOffer.Status.REJECTED,)

    def test_rejected_offer_cannot_be_shortlisted_or_selected(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        offer = record_supplier_offer(
            sourcing_request=request,supplier=self.supplier_a,unit_price=Decimal("1400.00"),available_quantity=Decimal("20.00"),)

        reject_supplier_offer(offer=offer)

        with self.assertRaises(ValidationError):
            shortlist_supplier_offer(offer=offer)

        with self.assertRaises(ValidationError):
            select_supplier_offer(offer=offer)

    def test_superseded_offer_cannot_be_selected(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        old_offer = record_supplier_offer(
            sourcing_request=request,supplier=self.supplier_a,unit_price=Decimal("1500.00"),available_quantity=Decimal("20.00"),)

        record_supplier_offer(
            sourcing_request=request,supplier=self.supplier_a,supersede_previous=True,unit_price=Decimal("1400.00"),available_quantity=Decimal("20.00"),)

        old_offer.refresh_from_db()

        self.assertEqual(old_offer.status,SupplierOffer.Status.SUPERSEDED,)

        with self.assertRaises(ValidationError):
            select_supplier_offer(offer=old_offer)

    # 5. OFFER SELECTION, EXPIRY AND QUANTITY

    def test_select_offer_rejects_competitors_and_updates_request(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        offer_a = record_supplier_offer(
            sourcing_request=request,
            supplier=self.supplier_a,
            unit_price=Decimal("1450.00"),
            available_quantity=Decimal("20.00"),
            valid_until=timezone.localdate() + timedelta(days=5),)

        offer_b = record_supplier_offer(
            sourcing_request=request,
            supplier=self.supplier_b,
            unit_price=Decimal("1380.00"),
            available_quantity=Decimal("30.00"),
            valid_until=timezone.localdate() + timedelta(days=5),)

        selected = select_supplier_offer(offer=offer_b)

        offer_a.refresh_from_db()
        request.refresh_from_db()

        self.assertEqual(selected.status,SupplierOffer.Status.SELECTED,)
        self.assertEqual(offer_a.status,SupplierOffer.Status.REJECTED,)
        self.assertEqual(request.status,SourcingRequest.Status.SELECTED,)

    def test_selecting_same_offer_again_is_idempotent(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        offer = record_supplier_offer(sourcing_request=request, supplier=self.supplier_a,unit_price=Decimal("1400.00"),available_quantity=Decimal("20.00"),)

        first_result = select_supplier_offer(offer=offer)
        second_result = select_supplier_offer(offer=offer)

        self.assertEqual(first_result.pk, second_result.pk)

        self.assertEqual(second_result.status,SupplierOffer.Status.SELECTED,)

    def test_cannot_select_a_different_offer_after_selection(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        offer_a = record_supplier_offer(
            sourcing_request=request,supplier=self.supplier_a,unit_price=Decimal("1450.00"),available_quantity=Decimal("20.00"),)

        offer_b = record_supplier_offer(
            sourcing_request=request,supplier=self.supplier_b, unit_price=Decimal("1380.00"),available_quantity=Decimal("20.00"),)

        select_supplier_offer(offer=offer_a)

        with self.assertRaises(ValidationError):
            select_supplier_offer(offer=offer_b)

    def test_offer_expiring_today_is_still_valid(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        offer = record_supplier_offer(
            sourcing_request=request,supplier=self.supplier_a,unit_price=Decimal("1400.00"),available_quantity=Decimal("20.00"),valid_until=timezone.localdate(),)

        selected = select_supplier_offer(offer=offer)

        self.assertEqual(selected.status,SupplierOffer.Status.SELECTED,)

    def test_offer_expired_yesterday_cannot_be_selected(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        expired_offer = SupplierOffer.objects.create(
            organization=self.org,
            sourcing_request=request,
            supplier=self.supplier_a,
            unit_price=Decimal("1400.00"),
            available_quantity=Decimal("20.00"),
            valid_until=timezone.localdate() - timedelta(days=1),)

        with self.assertRaises(ValidationError):
            select_supplier_offer(offer=expired_offer)

    def test_offer_with_insufficient_quantity_cannot_be_selected(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        offer = record_supplier_offer(
            sourcing_request=request,supplier=self.supplier_a,unit_price=Decimal("1400.00"),available_quantity=Decimal("10.00"),)

        with self.assertRaises(ValidationError):
            select_supplier_offer(offer=offer)

    def test_offer_with_exact_requested_quantity_can_be_selected(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        offer = record_supplier_offer(
            sourcing_request=request,supplier=self.supplier_a,unit_price=Decimal("1400.00"),available_quantity=Decimal("20.00"),)

        selected = select_supplier_offer(offer=offer)

        self.assertEqual(selected.status,SupplierOffer.Status.SELECTED,)

    # 6. SOURCING REQUEST CLOSURE

    def test_cannot_close_request_before_offer_selection(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        with self.assertRaises(ValidationError):
            close_sourcing_request(sourcing_request=request)

    def test_close_selected_request_is_idempotent(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        offer = record_supplier_offer(sourcing_request=request,supplier=self.supplier_a,unit_price=Decimal("1400.00"),available_quantity=Decimal("20.00"),)

        select_supplier_offer(offer=offer)

        first_result = close_sourcing_request(sourcing_request=request,)
        second_result = close_sourcing_request(sourcing_request=request,)
        self.assertEqual(first_result.status,SourcingRequest.Status.CLOSED,)
        self.assertEqual(second_result.status,SourcingRequest.Status.CLOSED,)

    def test_closed_request_cannot_receive_new_offers(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        offer = record_supplier_offer(sourcing_request=request,supplier=self.supplier_a,unit_price=Decimal("1400.00"),available_quantity=Decimal("20.00"),)

        select_supplier_offer(offer=offer)
        close_sourcing_request(sourcing_request=request)

        with self.assertRaises(ValidationError):
            record_supplier_offer(sourcing_request=request,supplier=self.supplier_b,unit_price=Decimal("1300.00"),available_quantity=Decimal("20.00"),)

    # 7. MODEL-LEVEL CROSS-TENANT VALIDATION

    def test_enquiry_rejects_customer_from_another_organization(self):
        enquiry = CustomerEnquiry(
            organization=self.org,customer=self.other_customer,part_name="Cross-Tenant Part",quantity=Decimal("5.00"),)

        with self.assertRaises(ValidationError) as context:
            enquiry.full_clean()

        self.assertIn("customer", context.exception.message_dict)

    def test_enquiry_rejects_product_from_another_organization(self):
        enquiry = CustomerEnquiry(
            organization=self.org,customer=self.customer,product=self.other_product,part_name="Cross-Tenant Part",quantity=Decimal("5.00"),)

        with self.assertRaises(ValidationError) as context:
            enquiry.full_clean()

        self.assertIn("product", context.exception.message_dict)

    def test_sourcing_request_rejects_cross_tenant_enquiry_and_product(self):
        other_enquiry = CustomerEnquiry.objects.create(
            organization=self.other_org,customer=self.other_customer,product=self.other_product,part_name="Other Organization Part",quantity=Decimal("5.00"),)

        request = SourcingRequest(
            organization=self.org,enquiry=other_enquiry,product=self.other_product,part_name="Cross-Tenant Part",quantity=Decimal("5.00"),)

        with self.assertRaises(ValidationError) as context:
            request.full_clean()

        self.assertIn("enquiry", context.exception.message_dict)
        self.assertIn("product", context.exception.message_dict)

    def test_supplier_offer_rejects_organization_mismatches(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        offer = SupplierOffer(organization=self.other_org,sourcing_request=request,supplier=self.supplier_a,unit_price=Decimal("100.00"),available_quantity=Decimal("20.00"),)

        with self.assertRaises(ValidationError) as context:
            offer.full_clean()

        self.assertIn("sourcing_request",context.exception.message_dict,)
        self.assertIn("supplier",context.exception.message_dict,)

    
    # 8. FINANCIAL AND QUANTITY VALIDATION

    def test_zero_price_is_allowed_for_free_or_warranty_parts(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        offer = record_supplier_offer(sourcing_request=request,supplier=self.supplier_a,unit_price=Decimal("0.00"),available_quantity=Decimal("20.00"),)

        self.assertEqual(offer.unit_price, Decimal("0.00"))

    def test_negative_price_fails_model_validation(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        offer = SupplierOffer(
            organization=self.org, sourcing_request=request,supplier=self.supplier_a,unit_price=Decimal("-1.00"),available_quantity=Decimal("20.00"),)

        with self.assertRaises(ValidationError):
            offer.full_clean()

    def test_zero_offer_quantity_fails_model_validation(self):
        request = convert_enquiry_to_sourcing_request( enquiry=self.enquiry,)

        offer = SupplierOffer(
            organization=self.org,sourcing_request=request,supplier=self.supplier_a, unit_price=Decimal("100.00"),available_quantity=Decimal("0.00"),)

        with self.assertRaises(ValidationError):
            offer.full_clean()

    def test_negative_enquiry_quantity_fails_model_validation(self):
        enquiry = CustomerEnquiry(organization=self.org,customer=self.customer, part_name="Invalid Quantity Part",quantity=Decimal("-1.00"),)

        with self.assertRaises(ValidationError):
            enquiry.full_clean()


    # 9. DATABASE CONSTRAINTS AND DELETION PROTECTION

    def test_database_rejects_negative_supplier_offer_price(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                SupplierOffer.objects.create(organization=self.org,sourcing_request=request,supplier=self.supplier_a,unit_price=Decimal("-1.00"),available_quantity=Decimal("20.00"),)

    def test_database_rejects_zero_supplier_offer_quantity(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                SupplierOffer.objects.create(organization=self.org, sourcing_request=request,supplier=self.supplier_a,unit_price=Decimal("100.00"), available_quantity=Decimal("0.00"),)

    def test_database_rejects_two_selected_offers_for_one_request(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        offer_a = record_supplier_offer(sourcing_request=request, supplier=self.supplier_a,unit_price=Decimal("1400.00"),available_quantity=Decimal("20.00"),)
        offer_b = record_supplier_offer(sourcing_request=request,supplier=self.supplier_b, unit_price=Decimal("1450.00"),available_quantity=Decimal("20.00"),)

        offer_a.status = SupplierOffer.Status.SELECTED
        offer_a.save(update_fields=["status"])

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                offer_b.status = SupplierOffer.Status.SELECTED
                offer_b.save(update_fields=["status"])

    def test_duplicate_sourcing_request_reference_is_rejected(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                SourcingRequest.objects.create(organization=self.org,reference=request.reference,part_name="Duplicate Reference Part",quantity=Decimal("5.00"),)

    def test_enquiry_with_sourcing_request_cannot_be_deleted(self):
        convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        with self.assertRaises(ProtectedError):
            self.enquiry.delete()

    def test_sourcing_request_with_supplier_offers_cannot_be_deleted(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        record_supplier_offer(sourcing_request=request,supplier=self.supplier_a,unit_price=Decimal("1400.00"),available_quantity=Decimal("20.00"),)

        with self.assertRaises(ProtectedError):
            request.delete()

    def test_supplier_with_historical_offer_cannot_be_deleted(self):
        request = convert_enquiry_to_sourcing_request(enquiry=self.enquiry,)

        record_supplier_offer(sourcing_request=request,supplier=self.supplier_a,unit_price=Decimal("1400.00"),available_quantity=Decimal("20.00"),)

        with self.assertRaises(ProtectedError):
            self.supplier_a.delete()