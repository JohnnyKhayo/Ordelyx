
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.common.models import TimeStampedModel

# Create your models here.

class Notification(TimeStampedModel):
    """
    An organization-scoped in-app notification delivered to one user.

    Notifications are individual recipient records. A single business event
    can therefore produce separate notifications for multiple users.

    Notification content is stored as a snapshot so that changes to the
    original business object do not rewrite historical notifications.
    """

    class EventType(models.TextChoices):
        CUSTOMER_ENQUIRY_CREATED = (
            "customer_enquiry.created",
            "Customer enquiry created",)
        
        SOURCING_REQUEST_CREATED = (
            "sourcing_request.created",
            "Sourcing request created",)
        
        SUPPLIER_OFFER_RECEIVED = (
            "supplier_offer.received",
            "Supplier offer received",)
        
        SUPPLIER_OFFER_SELECTED = (
            "supplier_offer.selected",
            "Supplier offer selected",)
        
        QUOTATION_CREATED = (
            "quotation.created",
            "Quotation created",)
        
        QUOTATION_SUBMITTED = (
            "quotation.submitted",
            "Quotation submitted for approval",)
        
        QUOTATION_APPROVED = (
            "quotation.approved",
            "Quotation approved",)
        
        QUOTATION_SENT = (
            "quotation.sent",
            "Quotation sent",)
        
        QUOTATION_ACCEPTED = (
            "quotation.accepted",
            "Quotation accepted",)
        
        QUOTATION_REJECTED = (
            "quotation.rejected",
            "Quotation rejected",)
        
        QUOTATION_REVISED = (
            "quotation.revised",
            "Quotation revised",)
        
        SYSTEM_ANNOUNCEMENT = (
            "system.announcement",
            "System announcement",)

    class Priority(models.TextChoices):
        NORMAL = "normal", "Normal"
        HIGH = "high", "High"
        URGENT = "urgent", "Urgent"

    organization = models.ForeignKey("organizations.Organization",on_delete=models.CASCADE,related_name="notifications",)

    recipient = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.CASCADE,related_name="notifications_received",)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,on_delete=models.SET_NULL,related_name="notifications_sent",null=True,blank=True,)
    event_type = models.CharField(max_length=80,choices=EventType.choices,db_index=True,)
    priority = models.CharField(max_length=10,choices=Priority.choices,default=Priority.NORMAL,)
    title = models.CharField(max_length=180,)
    body = models.TextField()

    # Application-relative URL, never an arbitrary external redirect.
    action_url = models.CharField(max_length=500,blank=True,)

    # Structured event context for the frontend.
    # Example: {"quotation_id": 42, "reference": "QUO-123"}.
    # Do not store passwords, tokens, secrets or unnecessary personal data.
    data = models.JSONField(default=dict,blank=True,)

    # Null means unread. A timestamp records when the notification was read.
    read_at = models.DateTimeField(null=True,blank=True,)

    # Archiving hides a notification from the normal inbox without deleting it.
    archived_at = models.DateTimeField(null=True,blank=True,)

    # Optional expiry for temporary or time-sensitive notifications.
    expires_at = models.DateTimeField(null=True,blank=True,)

    # Allows a notification-producing service to safely retry an event
    # without creating duplicate notifications for the same recipient.
    dedupe_key = models.CharField(max_length=128,null=True,blank=True,)

    class Meta:
        ordering = ("-created_at", "-pk")

        indexes = [
            models.Index(fields=["recipient", "-created_at"],name="notif_recipient_date_idx",),
            models.Index(
                fields=["recipient", "-created_at"],
                condition=Q(read_at__isnull=True,archived_at__isnull=True,),name="notif_unread_feed_idx",),
            models.Index(fields=["organization", "recipient", "-created_at"],name="notif_org_recipient_idx",),]

        constraints = [
            models.UniqueConstraint(
                fields=["organization","recipient","dedupe_key",],
                condition=(Q(dedupe_key__isnull=False)
                    & ~Q(dedupe_key="")),
                name="notif_dedupe_recipient_uniq",),]

    def __str__(self):
        return f"{self.title} -> {self.recipient}"

    def clean(self):
        super().clean()

        errors = {}

        if not isinstance(self.data, dict):
            errors["data"] = "Notification data must be a JSON object."

        if self.dedupe_key is not None and not self.dedupe_key.strip():
            errors["dedupe_key"] = ("Dedupe key cannot contain only whitespace.")

        if self.action_url:
            parsed_url = urlsplit(self.action_url)

            if (
                not self.action_url.startswith("/")
                or self.action_url.startswith("//")
                or parsed_url.scheme
                or parsed_url.netloc
                or any(
                    character in self.action_url
                    for character in ("\r", "\n", "\\")
                )):
                errors["action_url"] = ("Action URL must be a valid application-relative path.")

        if (
            self.expires_at is not None
            and self.created_at is not None
            and self.expires_at <= self.created_at):
            errors["expires_at"] = ("Expiry must be later than notification creation.")

        if self.organization_id and self.recipient_id:
            from apps.organizations.models import Membership

            recipient_is_member = Membership.objects.filter(organization_id=self.organization_id,user_id=self.recipient_id,).exists()

            if not recipient_is_member:
                errors["recipient"] = ("The recipient must belong to this organization.")

        if self.organization_id and self.actor_id:
            from apps.organizations.models import Membership

            actor_is_member = Membership.objects.filter(organization_id=self.organization_id,user_id=self.actor_id,).exists()

            if not actor_is_member:
                errors["actor"] = ("The actor must belong to this organization.")

        if errors:
            raise ValidationError(errors)

    @property
    def is_read(self):
        return self.read_at is not None

    @property
    def is_archived(self):
        return self.archived_at is not None

    @property
    def is_expired(self):
        return (
            self.expires_at is not None
            and self.expires_at <= timezone.now())

    def mark_read(self):
        if self.read_at is not None:
            return False

        now = timezone.now()

        updated = self.__class__.objects.filter(pk=self.pk,read_at__isnull=True,).update(read_at=now,updated_at=now,)

        if updated:
            self.read_at = now
            self.updated_at = now

        return bool(updated)

    def mark_unread(self):
        if self.read_at is None:
            return False

        now = timezone.now()

        updated = self.__class__.objects.filter(pk=self.pk,read_at__isnull=False,).update(read_at=None,updated_at=now,)

        if updated:
            self.read_at = None
            self.updated_at = now

        return bool(updated)

    def archive(self):
        if self.archived_at is not None:
            return False

        now = timezone.now()

        updated = self.__class__.objects.filter(pk=self.pk,archived_at__isnull=True,).update(archived_at=now,updated_at=now,)

        if updated:
            self.archived_at = now
            self.updated_at = now

        return bool(updated)

    def unarchive(self):
        if self.archived_at is None:
            return False

        now = timezone.now()

        updated = self.__class__.objects.filter(pk=self.pk,archived_at__isnull=False,).update(archived_at=None,updated_at=now,)

        if updated:
            self.archived_at = None
            self.updated_at = now

        return bool(updated)