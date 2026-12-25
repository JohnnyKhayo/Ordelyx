from datetime import timedelta

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from apps.notifications.models import Notification
from apps.notifications.services import (archive_notification,create_notification,mark_notification_read,)
from apps.organizations.models import Membership, Organization


User = get_user_model()


class NotificationAPITests(APITestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Acme Corp",slug="acme-corp",)
        self.other_org = Organization.objects.create(name="Other Corp",slug="other-corp",)

        self.owner = User.objects.create_user(email="owner@acme.com",password="Password123!",)
        self.staff = User.objects.create_user(email="staff@acme.com",password="Password123!",)
        self.outsider = User.objects.create_user(email="outsider@other.com",password="Password123!",)

        Membership.objects.create(organization=self.org,user=self.owner,role=Membership.Role.OWNER,)
        
        Membership.objects.create(organization=self.org,user=self.staff,role=Membership.Role.STAFF,)
        
        Membership.objects.create(organization=self.other_org,user=self.outsider,role=Membership.Role.OWNER,)

        self.event_type = Notification.EventType.SYSTEM_ANNOUNCEMENT

        self.unread_notification = create_notification(
            organization=self.org,
            recipient=self.staff,
            actor=self.owner,
            event_type=self.event_type,
            title="Quote Approved",
            body="QT-001 approved.",)

        self.read_notification = create_notification(
            organization=self.org,
            recipient=self.staff,
            actor=self.owner,
            event_type=self.event_type,
            title="Quote Sent",
            body="QT-001 sent.",)

        mark_notification_read(notification_id=self.read_notification.pk,organization=self.org,recipient=self.staff,)

        self.archived_notification = create_notification(
            organization=self.org,
            recipient=self.staff,
            event_type=self.event_type,
            title="Archived Item",
            body="Old information.",)

        archive_notification(notification_id=self.archived_notification.pk,organization=self.org,recipient=self.staff,)

        self.expired_notification = create_notification(
            organization=self.org,
            recipient=self.staff,
            event_type=self.event_type,
            title="Expired Item",
            body="Expired information.",
            expires_at=timezone.now() + timedelta(minutes=10),)

        Notification.objects.filter(pk=self.expired_notification.pk,).update(expires_at=timezone.now() - timedelta(minutes=1),)

    # Helpers

    def list_url(self, organization=None):
        organization = organization or self.org

        return reverse("notifications:notification-list",kwargs={"slug": organization.slug},)

    def action_url(self, route_name, notification_id):
        return reverse(f"notifications:{route_name}",kwargs={"slug": self.org.slug,"pk": notification_id,},)

    def get_response_ids(self, response):
        data = response.data

        if isinstance(data, dict) and "results" in data:
            data = data["results"]

        return {item["id"] for item in data}

    # 1. Authentication and tenant isolation

    def test_unauthenticated_requests_return_401(self):
        for slug in (self.org.slug, "does-not-exist"):
            with self.subTest(slug=slug):
                response = self.client.get(
                    reverse("notifications:notification-list",kwargs={"slug": slug},))

                self.assertEqual(response.status_code,status.HTTP_401_UNAUTHORIZED,)

    def test_authenticated_nonexistent_organization_returns_404(self):
        self.client.force_authenticate(user=self.staff)

        response = self.client.get(reverse("notifications:notification-list",kwargs={"slug": "does-not-exist"},))

        self.assertEqual(response.status_code,status.HTTP_404_NOT_FOUND,)

    def test_non_member_receives_404_for_tenant_hiding(self):
        self.client.force_authenticate(user=self.outsider)

        response = self.client.get(self.list_url())

        self.assertEqual(response.status_code,status.HTTP_404_NOT_FOUND,)

    def test_same_user_has_isolated_inboxes_across_organizations(self):
        Membership.objects.create(organization=self.other_org,user=self.staff,role=Membership.Role.STAFF,)

        other_org_notification = create_notification(
            organization=self.other_org,
            recipient=self.staff,
            event_type=self.event_type,
            title="Other Organization Notice",
            body="This belongs to Other Corp.",)

        self.client.force_authenticate(user=self.staff)

        acme_response = self.client.get(self.list_url(self.org))
        other_response = self.client.get(self.list_url(self.other_org))

        self.assertEqual(acme_response.status_code,status.HTTP_200_OK,)
        self.assertEqual(other_response.status_code,status.HTTP_200_OK,)

        self.assertEqual(
            self.get_response_ids(acme_response),
            {self.unread_notification.pk,self.read_notification.pk,},)

        self.assertEqual(self.get_response_ids(other_response),{other_org_notification.pk},)

        # A notification belonging to Other Corp cannot be accessed
        # through the Acme Corp URL, even by a member of both.
        cross_organization_url = self.action_url("notification-mark-read",other_org_notification.pk,)

        response = self.client.post(cross_organization_url)

        self.assertEqual(response.status_code,status.HTTP_404_NOT_FOUND,)

    # 2. Inbox filtering and query validation

    def test_default_inbox_excludes_archived_and_expired_notifications(self):
        self.client.force_authenticate(user=self.staff)

        response = self.client.get(self.list_url())

        self.assertEqual(response.status_code,status.HTTP_200_OK,)

        self.assertEqual(self.get_response_ids(response),{self.unread_notification.pk,self.read_notification.pk,},)

    def test_unread_filter_returns_only_unread_notifications(self):
        self.client.force_authenticate(user=self.staff)

        response = self.client.get(self.list_url(),{"unread": "true"},)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(self.get_response_ids(response),{self.unread_notification.pk},)

    def test_read_filter_returns_only_read_notifications(self):
        self.client.force_authenticate(user=self.staff)

        response = self.client.get(self.list_url(),{"unread": "false"},)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(self.get_response_ids(response),{self.read_notification.pk},)

    def test_archived_filter_returns_archived_notifications(self):
        self.client.force_authenticate(user=self.staff)

        response = self.client.get(self.list_url(),{"archived": "true"},)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(self.get_response_ids(response),{self.archived_notification.pk},)

    def test_unarchived_filter_returns_unarchived_notifications(self):
        self.client.force_authenticate(user=self.staff)

        response = self.client.get(self.list_url(),{"archived": "false"},)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            self.get_response_ids(response),
            {
                self.unread_notification.pk,
                self.read_notification.pk,},)

    def test_include_expired_filter_includes_expired_unarchived_notifications(self):
        self.client.force_authenticate(user=self.staff)

        response = self.client.get(self.list_url(),{"include_expired": "true"},)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(self.get_response_ids(response),
            {
                self.unread_notification.pk,
                self.read_notification.pk,
                self.expired_notification.pk,},)

    def test_invalid_boolean_query_parameters_return_400(self):
        self.client.force_authenticate(user=self.staff)

        for parameter in ("unread","archived","include_expired",):
            with self.subTest(parameter=parameter):
                response = self.client.get(self.list_url(),{parameter: "maybe"},)

                self.assertEqual(
                    response.status_code,
                    status.HTTP_400_BAD_REQUEST,)

    # 3. Unread count and mark-all-read

    def test_unread_count_excludes_read_archived_and_expired_records(self):
        self.client.force_authenticate(user=self.staff)

        url = reverse("notifications:notification-unread-count",kwargs={"slug": self.org.slug},)

        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["unread_count"], 1)

    def test_mark_all_read_updates_only_eligible_notifications(self):
        self.client.force_authenticate(user=self.staff)

        url = reverse("notifications:notification-mark-all-read",kwargs={"slug": self.org.slug},)

        response = self.client.post(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["marked_read"], 1)

        self.unread_notification.refresh_from_db()
        self.read_notification.refresh_from_db()
        self.archived_notification.refresh_from_db()
        self.expired_notification.refresh_from_db()

        self.assertTrue(self.unread_notification.is_read)
        self.assertTrue(self.read_notification.is_read)
        self.assertFalse(self.archived_notification.is_read)
        self.assertFalse(self.expired_notification.is_read)

        # A second request should not count already-read records.
        second_response = self.client.post(url)

        self.assertEqual(second_response.status_code, status.HTTP_200_OK)
        self.assertEqual(second_response.data["marked_read"], 0)

    # 4. All four individual state-transition endpoints

    def test_mark_read_endpoint(self):
        self.client.force_authenticate(user=self.staff)

        url = self.action_url("notification-mark-read",self.unread_notification.pk,)

        response = self.client.post(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["is_read"])

        self.unread_notification.refresh_from_db()
        self.assertTrue(self.unread_notification.is_read)

        # Repeating the operation should remain successful.
        second_response = self.client.post(url)

        self.assertEqual(second_response.status_code,status.HTTP_200_OK,)
        self.assertTrue(second_response.data["is_read"])

    def test_mark_unread_endpoint(self):
        self.client.force_authenticate(user=self.staff)

        url = self.action_url("notification-mark-unread",self.read_notification.pk,)

        response = self.client.post(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.data["is_read"])

        self.read_notification.refresh_from_db()
        self.assertFalse(self.read_notification.is_read)
        self.assertIsNone(self.read_notification.read_at)

    def test_archive_endpoint(self):
        self.client.force_authenticate(user=self.staff)

        url = self.action_url("notification-archive",self.unread_notification.pk,)

        response = self.client.post(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["is_archived"])

        self.unread_notification.refresh_from_db()
        self.assertTrue(self.unread_notification.is_archived)

    def test_unarchive_endpoint(self):
        self.client.force_authenticate(user=self.staff)

        url = self.action_url("notification-unarchive",self.archived_notification.pk,)

        response = self.client.post(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.data["is_archived"])

        self.archived_notification.refresh_from_db()
        self.assertFalse(self.archived_notification.is_archived)

    # 5. Notification recipient and object isolation

    def test_nonexistent_notification_returns_404(self):
        self.client.force_authenticate(user=self.staff)

        url = self.action_url(
            "notification-mark-read",
            999999,)

        response = self.client.post(url)

        self.assertEqual(
            response.status_code,
            status.HTTP_404_NOT_FOUND,)

    def test_other_users_cannot_access_recipient_notifications(self):
        url_names = (
            "notification-mark-read",
            "notification-mark-unread",
            "notification-archive",
            "notification-unarchive",)

        for other_user in (self.owner, self.outsider):
            self.client.force_authenticate(user=other_user)

            for route_name in url_names:
                with self.subTest(
                    user=other_user.email,
                    route=route_name,):
                    url = self.action_url(route_name,self.unread_notification.pk,)

                    response = self.client.post(url)

                    self.assertEqual(response.status_code,status.HTTP_404_NOT_FOUND,)

    # 6. Unsupported HTTP methods

    def test_notification_list_rejects_unsupported_methods(self):
        self.client.force_authenticate(user=self.staff)

        url = self.list_url()

        post_response = self.client.post(url, {})
        delete_response = self.client.delete(url)

        self.assertEqual(
            post_response.status_code,
            status.HTTP_405_METHOD_NOT_ALLOWED,)
        self.assertEqual(
            delete_response.status_code,
            status.HTTP_405_METHOD_NOT_ALLOWED,)

    def test_mark_all_read_rejects_get(self):
        self.client.force_authenticate(user=self.staff)

        url = reverse(
            "notifications:notification-mark-all-read",
            kwargs={"slug": self.org.slug},)

        response = self.client.get(url)

        self.assertEqual(
            response.status_code,
            status.HTTP_405_METHOD_NOT_ALLOWED,)

    def test_individual_action_endpoints_reject_get_and_patch(self):
        self.client.force_authenticate(user=self.staff)

        url = self.action_url(
            "notification-mark-read",
            self.unread_notification.pk,)

        get_response = self.client.get(url)
        patch_response = self.client.patch(url, {})

        self.assertEqual(
            get_response.status_code,
            status.HTTP_405_METHOD_NOT_ALLOWED,)
        
        self.assertEqual(
            patch_response.status_code,
            status.HTTP_405_METHOD_NOT_ALLOWED,)