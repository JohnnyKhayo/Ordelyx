from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from apps.notifications.models import Notification
from apps.notifications.services import (
    archive_notification,
    create_notification,
    mark_all_notifications_read,
    mark_notification_read,
    mark_notification_unread,
    notify_organization_roles,
    notify_users,
    unarchive_notification,)
from apps.organizations.models import Membership, Organization


User = get_user_model()


class NotificationServicesTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Acme Corp",slug="acme-corp",)
        self.other_org = Organization.objects.create(name="Other Corp",slug="other-corp",)

        self.owner = User.objects.create_user(email="owner@acme.com",password="Password123!",)
        self.staff_a = User.objects.create_user(email="staffa@acme.com",password="Password123!",)
        self.staff_b = User.objects.create_user(email="staffb@acme.com",password="Password123!",)
        self.outsider = User.objects.create_user(email="outsider@other.com",password="Password123!",)

        self.owner_membership = Membership.objects.create(organization=self.org,user=self.owner,role=Membership.Role.OWNER,)
        self.staff_a_membership = Membership.objects.create(organization=self.org,user=self.staff_a,role=Membership.Role.STAFF,)
        self.staff_b_membership = Membership.objects.create(organization=self.org,user=self.staff_b,role=Membership.Role.STAFF,)

        Membership.objects.create(organization=self.other_org,user=self.outsider,role=Membership.Role.OWNER,)

        self.default_event = Notification.EventType.SYSTEM_ANNOUNCEMENT
        self.alternate_event = Notification.EventType.QUOTATION_APPROVED

    def make_notification(self, **overrides):
        defaults = {
            "organization": self.org,
            "recipient": self.staff_a,
            "actor": self.owner,
            "event_type": self.default_event,
            "priority": Notification.Priority.NORMAL,
            "title": "Test Notification",
            "body": "Test notification body.",}
        
        defaults.update(overrides)

        return create_notification(**defaults)

    # 1. Notification creation and membership validation

    def test_create_notification_succeeds_for_active_member(self):
        notification = self.make_notification(action_url="/quotations/1",data={"quotation_id": 1},)

        self.assertEqual(Notification.objects.count(), 1)
        self.assertEqual(notification.organization, self.org)
        self.assertEqual(notification.recipient, self.staff_a)
        self.assertEqual(notification.actor, self.owner)
        self.assertFalse(notification.is_read)
        self.assertFalse(notification.is_archived)

    def test_create_notification_rejects_unsaved_organization(self):
        unsaved_org = Organization(name="Unsaved Corp",slug="unsaved-corp",)

        with self.assertRaises(ValidationError):
            self.make_notification(organization=unsaved_org)

        self.assertEqual(Notification.objects.count(), 0)

    def test_create_notification_rejects_inactive_organization(self):
        self.org.is_active = False
        self.org.save(update_fields=["is_active"])

        with self.assertRaises(ValidationError):
            self.make_notification()

        self.assertEqual(Notification.objects.count(), 0)

    def test_create_notification_rejects_cross_tenant_recipient(self):
        with self.assertRaises(ValidationError):
            self.make_notification(recipient=self.outsider)

        self.assertEqual(Notification.objects.count(), 0)

    def test_create_notification_rejects_cross_tenant_actor(self):
        with self.assertRaises(ValidationError):
            self.make_notification(actor=self.outsider)

        self.assertEqual(Notification.objects.count(), 0)

    def test_create_notification_rejects_inactive_recipient_membership(self):
        self.staff_a_membership.is_active = False
        self.staff_a_membership.save(update_fields=["is_active"])

        with self.assertRaises(ValidationError):
            self.make_notification()

        self.assertEqual(Notification.objects.count(), 0)

    def test_create_notification_rejects_inactive_actor_membership(self):
        self.owner_membership.is_active = False
        self.owner_membership.save(update_fields=["is_active"])

        with self.assertRaises(ValidationError):
            self.make_notification()

        self.assertEqual(Notification.objects.count(), 0)

    def test_create_notification_rejects_unsaved_recipient(self):
        unsaved_user = User(email="unsaved@acme.com")

        with self.assertRaises(ValidationError):
            self.make_notification(recipient=unsaved_user)

        self.assertEqual(Notification.objects.count(), 0)

    def test_create_notification_rejects_inactive_recipient_account(self):
        self.staff_a.is_active = False
        self.staff_a.save(update_fields=["is_active"])

        with self.assertRaises(ValidationError):
            self.make_notification()

        self.assertEqual(Notification.objects.count(), 0)

    def test_create_notification_rejects_inactive_actor_account(self):
        self.owner.is_active = False
        self.owner.save(update_fields=["is_active"])

        with self.assertRaises(ValidationError):
            self.make_notification()

        self.assertEqual(Notification.objects.count(), 0)

    # 2. Deduplication and idempotency

    def test_dedupe_returns_existing_notification_for_identical_payload(self):
        kwargs = {
            "organization": self.org,
            "recipient": self.staff_a,
            "actor": self.owner,
            "event_type": self.default_event,
            "priority": Notification.Priority.NORMAL,
            "title": "Quote Sent",
            "body": "QT-001 sent to customer.",
            "action_url": "/quotations/1",
            "data": {"quotation_id": 1},
            "dedupe_key": "quote-sent-1",}

        first = create_notification(**kwargs)
        second = create_notification(**kwargs)

        self.assertEqual(first.pk, second.pk)
        self.assertEqual(Notification.objects.count(), 1)

    def test_same_dedupe_key_is_allowed_for_different_recipient(self):
        kwargs = {
            "organization": self.org,
            "recipient": self.staff_a,
            "actor": self.owner,
            "event_type": self.default_event,
            "title": "Quote Sent",
            "body": "QT-001 sent.",
            "dedupe_key": "quote-sent-1",}

        first = create_notification(**kwargs)
        second = create_notification(**{**kwargs,"recipient": self.staff_b,})

        self.assertNotEqual(first.pk, second.pk)
        self.assertEqual(Notification.objects.count(), 2)

    def test_same_dedupe_key_is_allowed_in_different_organization(self):
        Membership.objects.create(organization=self.other_org,user=self.owner,role=Membership.Role.ADMIN,)
        
        Membership.objects.create(organization=self.other_org,user=self.staff_a,role=Membership.Role.STAFF,)

        kwargs = {
            "organization": self.org,
            "recipient": self.staff_a,
            "actor": self.owner,
            "event_type": self.default_event,
            "title": "Quote Sent",
            "body": "QT-001 sent.",
            "dedupe_key": "quote-sent-1",}

        first = create_notification(**kwargs)

        second = create_notification(**{**kwargs,"organization": self.other_org,})

        self.assertNotEqual(first.pk, second.pk)
        self.assertEqual(Notification.objects.count(), 2)

    def test_dedupe_rejects_conflicting_payloads(self):
        kwargs = {
            "organization": self.org,
            "recipient": self.staff_a,
            "actor": self.owner,
            "event_type": self.default_event,
            "priority": Notification.Priority.NORMAL,
            "title": "Quote Sent",
            "body": "QT-001 sent.",
            "action_url": "/quotations/1",
            "data": {"quotation_id": 1},
            "dedupe_key": "quote-sent-1",}

        create_notification(**kwargs)

        conflicts = [
            {"actor": self.staff_b},
            {"event_type": self.alternate_event},
            {"priority": Notification.Priority.HIGH},
            {"title": "Modified Title"},
            {"body": "Modified Body"},
            {"action_url": "/quotations/999"},
            {"data": {"quotation_id": 999}},]

        for override in conflicts:
            with self.subTest(override=override):
                with self.assertRaises(ValidationError):
                    create_notification(**{**kwargs,**override,})

        self.assertEqual(Notification.objects.count(), 1)

    def test_dedupe_rejects_empty_or_whitespace_only_key(self):
        kwargs = {
            "organization": self.org,
            "recipient": self.staff_a,
            "actor": self.owner,
            "event_type": self.default_event,
            "title": "Quote Sent",
            "body": "QT-001 sent.",}

        for bad_key in ("", "   "):
            with self.subTest(bad_key=bad_key):
                with self.assertRaises(ValidationError):
                    create_notification(
                        **{**kwargs,"dedupe_key": bad_key,})

        self.assertEqual(Notification.objects.count(), 0)

    # 3. Notification fan-out

    def test_notify_users_removes_duplicates_and_excludes_actor(self):
        notifications = notify_users(
            organization=self.org,
            recipients=[
                self.owner,self.staff_a,self.staff_a,self.staff_b,],

            actor=self.owner,exclude_actor=True,event_type=self.default_event,title="New Sourcing Request",body="SR-101 created.",)

        self.assertEqual(len(notifications), 2)

        recipient_ids = {
            notification.recipient_id
            for notification in notifications}

        self.assertEqual(recipient_ids,{self.staff_a.pk, self.staff_b.pk},)

    def test_notify_organization_roles_targets_only_matching_roles(self):
        notifications = notify_organization_roles(
            organization=self.org,
            roles=[Membership.Role.STAFF],
            actor=self.owner,
            event_type=self.default_event,
            title="Staff Notice",
            body="Updated pricing rules.",)

        self.assertEqual(len(notifications), 2)

        recipient_ids = {
            notification.recipient_id
            for notification in notifications}

        self.assertEqual(recipient_ids,{self.staff_a.pk, self.staff_b.pk},)

    def test_notify_organization_roles_excludes_inactive_memberships(self):
        self.staff_b_membership.is_active = False
        self.staff_b_membership.save(update_fields=["is_active"])

        notifications = notify_organization_roles(
            organization=self.org,
            roles=[Membership.Role.STAFF],
            actor=self.owner,
            event_type=self.default_event,
            title="Staff Notice",
            body="Updated pricing rules.",)

        self.assertEqual(len(notifications), 1)
        self.assertEqual(notifications[0].recipient_id, self.staff_a.pk)

    # 4. Notification state transitions

    def test_mark_read_is_idempotent_and_persists_state(self):
        notification = self.make_notification()

        first = mark_notification_read(notification_id=notification.pk,organization=self.org,recipient=self.staff_a,)
        second = mark_notification_read(notification_id=notification.pk,organization=self.org,recipient=self.staff_a,)
        notification.refresh_from_db()

        self.assertTrue(notification.is_read)
        self.assertIsNotNone(notification.read_at)
        self.assertEqual(notification.read_at, first.read_at)
        self.assertEqual(first.read_at, second.read_at)

    def test_mark_unread_is_idempotent_and_persists_state(self):
        notification = self.make_notification()

        mark_notification_read(notification_id=notification.pk,organization=self.org,recipient=self.staff_a,)
        mark_notification_unread(notification_id=notification.pk,organization=self.org,recipient=self.staff_a,)
        mark_notification_unread(notification_id=notification.pk,organization=self.org,recipient=self.staff_a,)

        notification.refresh_from_db()

        self.assertFalse(notification.is_read)
        self.assertIsNone(notification.read_at)

    def test_archive_is_idempotent_and_persists_state(self):
        notification = self.make_notification()

        first = archive_notification(notification_id=notification.pk,organization=self.org,recipient=self.staff_a,)
        second = archive_notification(notification_id=notification.pk,organization=self.org,recipient=self.staff_a,)

        notification.refresh_from_db()

        self.assertTrue(notification.is_archived)
        self.assertIsNotNone(notification.archived_at)
        self.assertEqual(notification.archived_at, first.archived_at)
        self.assertEqual(first.archived_at, second.archived_at)

    def test_unarchive_is_idempotent_and_persists_state(self):
        notification = self.make_notification()

        archive_notification(notification_id=notification.pk,organization=self.org,recipient=self.staff_a,)
        unarchive_notification(notification_id=notification.pk,organization=self.org,recipient=self.staff_a,)
        unarchive_notification(notification_id=notification.pk,organization=self.org,recipient=self.staff_a,)

        notification.refresh_from_db()

        self.assertFalse(notification.is_archived)
        self.assertIsNone(notification.archived_at)

    def test_mark_all_read_excludes_archived_and_expired_notifications(self):
        first = self.make_notification(title="First")
        second = self.make_notification(title="Second")

        archived = self.make_notification(title="Archived")
        archive_notification(notification_id=archived.pk,organization=self.org,recipient=self.staff_a,)

        expired = self.make_notification(title="Expired",expires_at=timezone.now() + timedelta(minutes=5),)

        Notification.objects.filter(pk=expired.pk).update(expires_at=timezone.now() - timedelta(minutes=1))

        marked_count = mark_all_notifications_read(organization=self.org,recipient=self.staff_a,)

        self.assertEqual(marked_count, 2)

        first.refresh_from_db()
        second.refresh_from_db()
        archived.refresh_from_db()
        expired.refresh_from_db()

        self.assertTrue(first.is_read)
        self.assertTrue(second.is_read)
        self.assertFalse(archived.is_read)
        self.assertFalse(expired.is_read)

        # A repeated operation must not count already-read records.
        second_count = mark_all_notifications_read(organization=self.org,recipient=self.staff_a,)

        self.assertEqual(second_count, 0)

    def test_expired_notification_can_still_be_marked_read_explicitly(self):
        notification = self.make_notification(expires_at=timezone.now() + timedelta(minutes=5),)

        Notification.objects.filter(pk=notification.pk).update(expires_at=timezone.now() - timedelta(minutes=1))

        updated = mark_notification_read(notification_id=notification.pk,organization=self.org,recipient=self.staff_a,)

        notification.refresh_from_db()

        self.assertTrue(notification.is_read)
        self.assertTrue(updated.is_read)

    # 5. State-transition tenant and recipient isolation

    def test_state_transition_rejects_wrong_recipient(self):
        notification = self.make_notification()

        with self.assertRaises(Notification.DoesNotExist):
            mark_notification_read(notification_id=notification.pk,organization=self.org,recipient=self.staff_b,)

    def test_state_transition_rejects_wrong_organization(self):
        notification = self.make_notification()

        with self.assertRaises(Notification.DoesNotExist):
            mark_notification_read(notification_id=notification.pk,organization=self.other_org,recipient=self.staff_a,)