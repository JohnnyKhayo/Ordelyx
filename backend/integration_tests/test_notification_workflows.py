
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from apps.catalog.models import Product
from apps.notifications.models import Notification
from apps.organizations.models import Membership, Organization
from apps.partners.models import Customer, Supplier
from apps.quotations.models import Quotation
from apps.quotations.services import (
    approve_quotation,
    create_quotation,
    create_quotation_revision,
    record_quotation_outcome,
    send_quotation,
    submit_quotation_for_approval,
)
from apps.sourcing.models import CustomerEnquiry, SourcingRequest
from apps.sourcing.services import (
    convert_enquiry_to_sourcing_request,
    create_internal_sourcing_request,
    record_supplier_offer,
    select_supplier_offer,
)

User = get_user_model()


class NotificationWorkflowIntegrationTests(TestCase):
    """
    Integration tests for notification delivery across sourcing and
    quotation workflows.

    These tests verify recipient routing, exclusion, deduplication,
    tenant isolation, idempotency, historical records, and rollback.
    """

    def setUp(self):
        self.org = Organization.objects.create(
            name="Nairobi Industrial Supply",
            slug="nairobi-supply",
        )
        self.other_org = Organization.objects.create(
            name="Mombasa Traders",
            slug="mombasa-traders",
        )

        self.owner = User.objects.create_user(
            email="owner@nairobi.co.ke",
            password="Password123!",
        )
        self.admin = User.objects.create_user(
            email="admin@nairobi.co.ke",
            password="Password123!",
        )
        self.buyer = User.objects.create_user(
            email="buyer@nairobi.co.ke",
            password="Password123!",
        )
        self.sourcer = User.objects.create_user(
            email="sourcer@nairobi.co.ke",
            password="Password123!",
        )
        self.inactive_staff = User.objects.create_user(
            email="former@nairobi.co.ke",
            password="Password123!",
        )
        self.deactivated_account = User.objects.create_user(
            email="deactivated@nairobi.co.ke",
            password="Password123!",
        )
        self.outsider = User.objects.create_user(
            email="owner@mombasa.co.ke",
            password="Password123!",
        )

        Membership.objects.create(
            organization=self.org,
            user=self.owner,
            role=Membership.Role.OWNER,
        )
        Membership.objects.create(
            organization=self.org,
            user=self.admin,
            role=Membership.Role.ADMIN,
        )
        self.buyer_membership = Membership.objects.create(
            organization=self.org,
            user=self.buyer,
            role=Membership.Role.STAFF,
        )
        Membership.objects.create(
            organization=self.org,
            user=self.sourcer,
            role=Membership.Role.STAFF,
        )
        Membership.objects.create(
            organization=self.org,
            user=self.inactive_staff,
            role=Membership.Role.ADMIN,
            is_active=False,
        )
        Membership.objects.create(
            organization=self.org,
            user=self.deactivated_account,
            role=Membership.Role.ADMIN,
        )
        Membership.objects.create(
            organization=self.other_org,
            user=self.outsider,
            role=Membership.Role.OWNER,
        )

        self.deactivated_account.is_active = False
        self.deactivated_account.save(update_fields=["is_active"])

        self.customer = Customer.objects.create(
            organization=self.org,
            name="Kariobangi Engineering Ltd",
            email="procurement@kariobangi-eng.co.ke",
        )
        self.supplier = Supplier.objects.create(
            organization=self.org,
            name="Shenzhen Hydraulic Co.",
            email="sales@sz-hydraulic.cn",
        )
        self.product = Product.objects.create(
            organization=self.org,
            name="Heavy Duty Hydraulic Valve",
            sku="HDV-500",
            unit_of_measure="pcs",
        )

    def _notifs_for(self, event_type, org=None):
        return list(
            Notification.objects.filter(
                organization=org or self.org,
                event_type=event_type,
            )
        )

    def _recipient_ids(self, notifications):
        return {notification.recipient_id for notification in notifications}

    def _quotation_items(self, quantity="2.00", unit_price="5000.00"):
        return [
            {
                "product": self.product,
                "quantity": Decimal(quantity),
                "unit_price": Decimal(unit_price),
            }
        ]

    def _create_quotation(self, created_by=None):
        return create_quotation(
            organization=self.org,
            customer=self.customer,
            currency="KES",
            valid_until=timezone.localdate() + timedelta(days=10),
            created_by=created_by or self.buyer,
            items=self._quotation_items(),
        )

    # ---------------------------------------------------------
    # 1. Sourcing workflow notifications
    # ---------------------------------------------------------

    def test_sourcing_workflow_notifications_and_fallback_routing(self):
        # A. Enquiry conversion with an assignee.
        enquiry_assigned = CustomerEnquiry.objects.create(
            organization=self.org,
            customer=self.customer,
            part_name="Hydraulic Pump",
            quantity=Decimal("5.00"),
            created_by=self.buyer,
        )

        req_assigned = convert_enquiry_to_sourcing_request(
            enquiry=enquiry_assigned,
            created_by=self.buyer,
            assigned_to=self.sourcer,
        )

        created_notifs = self._notifs_for(
            Notification.EventType.SOURCING_REQUEST_CREATED
        )

        self.assertEqual(
            self._recipient_ids(created_notifs),
            {self.sourcer.id},
        )
        self.assertEqual(len(created_notifs), 1)
        self.assertEqual(created_notifs[0].actor_id, self.buyer.id)

        self.assertEqual(
            created_notifs[0].action_url,
            f"/organizations/{self.org.slug}/sourcing/{req_assigned.pk}",
        )
        self.assertEqual(
            created_notifs[0].data["sourcing_request_id"],
            req_assigned.pk,
        )
        self.assertEqual(
            created_notifs[0].data["enquiry_id"],
            enquiry_assigned.pk,
        )

        # Retrying conversion must not duplicate notifications.
        convert_enquiry_to_sourcing_request(
            enquiry=enquiry_assigned,
            created_by=self.buyer,
            assigned_to=self.sourcer,
        )

        self.assertEqual(
            Notification.objects.filter(
                organization=self.org,
                event_type=Notification.EventType.SOURCING_REQUEST_CREATED,
            ).count(),
            1,
        )

        # B. Enquiry conversion without an assignee.
        # The creator is excluded; active OWNER/ADMIN members are notified.
        Notification.objects.all().delete()

        enquiry_unassigned = CustomerEnquiry.objects.create(
            organization=self.org,
            customer=self.customer,
            part_name="Pressure Gauge",
            quantity=Decimal("10.00"),
            created_by=self.owner,
        )

        convert_enquiry_to_sourcing_request(
            enquiry=enquiry_unassigned,
            created_by=self.owner,
            assigned_to=None,
        )

        fallback_notifs = self._notifs_for(
            Notification.EventType.SOURCING_REQUEST_CREATED
        )

        self.assertEqual(
            self._recipient_ids(fallback_notifs),
            {self.admin.id},
        )
        self.assertNotIn(
            self.owner.id,
            self._recipient_ids(fallback_notifs),
        )
        self.assertNotIn(
            self.inactive_staff.id,
            self._recipient_ids(fallback_notifs),
        )
        self.assertNotIn(
            self.deactivated_account.id,
            self._recipient_ids(fallback_notifs),
        )

        # C. Internal sourcing request with an assignee.
        Notification.objects.all().delete()

        create_internal_sourcing_request(
            organization=self.org,
            quantity=Decimal("20.00"),
            part_name="Steel Bolts M12",
            created_by=self.buyer,
            assigned_to=self.sourcer,
        )

        internal_notifs = self._notifs_for(
            Notification.EventType.SOURCING_REQUEST_CREATED
        )

        self.assertEqual(
            self._recipient_ids(internal_notifs),
            {self.sourcer.id},
        )
        self.assertNotIn(
            self.buyer.id,
            self._recipient_ids(internal_notifs),
        )

        # D. Recording an offer excludes the offer submitter.
        Notification.objects.all().delete()

        offer = record_supplier_offer(
            sourcing_request=req_assigned,
            supplier=self.supplier,
            created_by=self.sourcer,
            unit_price=Decimal("100.00"),
            currency="USD",
            available_quantity=Decimal("10.00"),
        )

        offer_notifs = self._notifs_for(
            Notification.EventType.SUPPLIER_OFFER_RECEIVED
        )

        self.assertEqual(
            self._recipient_ids(offer_notifs),
            {self.buyer.id},
        )
        self.assertNotIn(
            self.sourcer.id,
            self._recipient_ids(offer_notifs),
        )

        # E. Selecting an offer notifies the request creator and assignee.
        Notification.objects.all().delete()

        select_supplier_offer(offer=offer)

        selected_notifs = self._notifs_for(
            Notification.EventType.SUPPLIER_OFFER_SELECTED
        )

        self.assertEqual(
            self._recipient_ids(selected_notifs),
            {self.buyer.id, self.sourcer.id},
        )
        self.assertEqual(len(selected_notifs), 2)

    # ---------------------------------------------------------
    # 2. Quotation lifecycle notifications
    # ---------------------------------------------------------

    def test_quotation_lifecycle_notifications_and_recipient_deduplication(self):
        # A. Creating a quotation notifies active OWNER/ADMIN members.
        quote = self._create_quotation()

        created_notifs = self._notifs_for(
            Notification.EventType.QUOTATION_CREATED
        )

        self.assertEqual(
            self._recipient_ids(created_notifs),
            {self.owner.id, self.admin.id},
        )
        self.assertEqual(len(created_notifs), 2)

        self.assertNotIn(
            self.inactive_staff.id,
            self._recipient_ids(created_notifs),
        )
        self.assertNotIn(
            self.deactivated_account.id,
            self._recipient_ids(created_notifs),
        )
        self.assertNotIn(
            self.outsider.id,
            self._recipient_ids(created_notifs),
        )

        self.assertEqual(
            Notification.objects.filter(
                organization=self.other_org
            ).count(),
            0,
        )

        # B. Submitting for approval notifies OWNER/ADMIN.
        Notification.objects.all().delete()

        submit_quotation_for_approval(quotation=quote)
        submit_quotation_for_approval(quotation=quote)

        submitted_notifs = self._notifs_for(
            Notification.EventType.QUOTATION_SUBMITTED
        )

        self.assertEqual(
            self._recipient_ids(submitted_notifs),
            {self.owner.id, self.admin.id},
        )
        self.assertEqual(len(submitted_notifs), 2)

        self.assertTrue(
            all(
                notification.priority == Notification.Priority.HIGH
                for notification in submitted_notifs
            )
        )

        # C. Approval notifies the quotation creator.
        Notification.objects.all().delete()

        approve_quotation(
            quotation=quote,
            approver=self.owner,
        )
        approve_quotation(
            quotation=quote,
            approver=self.owner,
        )

        approved_notifs = self._notifs_for(
            Notification.EventType.QUOTATION_APPROVED
        )

        self.assertEqual(
            self._recipient_ids(approved_notifs),
            {self.buyer.id},
        )
        self.assertEqual(len(approved_notifs), 1)
        self.assertEqual(approved_notifs[0].actor_id, self.owner.id)

        # D. Sending notifies the creator and is idempotent.
        Notification.objects.all().delete()

        send_quotation(quotation=quote)
        send_quotation(quotation=quote)

        sent_notifs = self._notifs_for(
            Notification.EventType.QUOTATION_SENT
        )

        self.assertEqual(
            self._recipient_ids(sent_notifs),
            {self.buyer.id},
        )
        self.assertEqual(len(sent_notifs), 1)

        # E. Rejection notifies OWNER, ADMIN, and creator.
        Notification.objects.all().delete()

        record_quotation_outcome(
            quotation=quote,
            accepted=False,
        )

        rejected_notifs = self._notifs_for(
            Notification.EventType.QUOTATION_REJECTED
        )

        self.assertEqual(
            self._recipient_ids(rejected_notifs),
            {self.owner.id, self.admin.id, self.buyer.id},
        )
        self.assertEqual(len(rejected_notifs), 3)

        # F. Revision creation notifies OWNER/ADMIN.
        Notification.objects.all().delete()

        quote_v2 = create_quotation_revision(
            quotation=quote,
            created_by=self.buyer,
        )

        revised_notifs = self._notifs_for(
            Notification.EventType.QUOTATION_REVISED
        )

        self.assertEqual(
            self._recipient_ids(revised_notifs),
            {self.owner.id, self.admin.id},
        )
        self.assertEqual(len(revised_notifs), 2)

        # G. An OWNER who creates and accepts a quotation must receive
        # only one outcome notification, despite being both creator
        # and an OWNER recipient.
        Notification.objects.all().delete()

        quote_owner = self._create_quotation(created_by=self.owner)

        submit_quotation_for_approval(quotation=quote_owner)

        approve_quotation(
            quotation=quote_owner,
            approver=self.owner,
        )

        send_quotation(quotation=quote_owner)

        Notification.objects.all().delete()

        record_quotation_outcome(
            quotation=quote_owner,
            accepted=True,
        )

        accepted_notifs = self._notifs_for(
            Notification.EventType.QUOTATION_ACCEPTED
        )

        self.assertEqual(
            self._recipient_ids(accepted_notifs),
            {self.owner.id, self.admin.id},
        )
        self.assertEqual(len(accepted_notifs), 2)

        self.assertTrue(
            all(
                notification.priority == Notification.Priority.HIGH
                for notification in accepted_notifs))

    # 3. Historical deactivated creator

    def test_deactivated_historical_creator_does_not_block_quotation_transitions(self):
        quote = self._create_quotation()

        # The buyer leaves the organization after creating the quotation.
        self.buyer_membership.is_active = False
        self.buyer_membership.save(update_fields=["is_active"])

        # Historical creator status must not prevent subsequent
        # business workflow transitions.
        submit_quotation_for_approval(quotation=quote)

        approve_quotation(quotation=quote,approver=self.owner,)

        send_quotation(quotation=quote)

        record_quotation_outcome(quotation=quote,accepted=True,)

        quote.refresh_from_db()

        self.assertEqual(quote.status,Quotation.Status.ACCEPTED,)

        # The inactive former member must not receive new notifications.
        self.assertEqual(Notification.objects.filter(recipient=self.buyer,).count(),0,)


    # 4. Atomic rollback

    def test_quotation_notification_failure_rolls_back_business_transaction(self):
        quote = self._create_quotation()

        with patch(
            "apps.quotations.services.quotations.notify_users",
            side_effect=ValidationError("Simulated notification failure"),):
            with self.assertRaises(ValidationError):
                submit_quotation_for_approval(quotation=quote)

        quote.refresh_from_db()

        self.assertEqual(quote.status,Quotation.Status.DRAFT,)

        self.assertFalse(Notification.objects.filter(event_type=Notification.EventType.QUOTATION_SUBMITTED,organization=self.org,).exists())

    # 5. Tenant isolation

    def test_notifications_are_scoped_to_the_correct_organization(self):
        quote = self._create_quotation()

        notifications = self._notifs_for(Notification.EventType.QUOTATION_CREATED)

        self.assertTrue(notifications)

        for notification in notifications:
            self.assertEqual(notification.organization_id,self.org.id,)

        self.assertFalse(Notification.objects.filter(organization=self.other_org,).exists())

        self.assertNotIn(self.outsider.id,self._recipient_ids(notifications),)