from collections.abc import Iterable

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from apps.notifications.models import Notification
from apps.organizations.models import Membership, Organization

COMPARABLE_DEDUPE_FIELDS = ("actor_id","event_type","priority","title","body","action_url","data","expires_at",)

# 1. Validation & Deduplication Helpers

def _validate_organization(organization):
    if organization is None or organization.pk is None:
        raise ValidationError({"organization": "A saved organization is required."})

    if not Organization.objects.filter(pk=organization.pk, is_active=True).exists():
        raise ValidationError({"organization": "The organization must be active."})


def _validate_active_member(*, organization, user, field: str):
    if user is None or user.pk is None:
        raise ValidationError({field: "A saved user is required."})

    is_member = Membership.objects.filter(organization=organization,user=user,is_active=True,user__is_active=True,).exists()

    if not is_member:
        raise ValidationError(
            {field: "The user must have an active membership in this organization."})


def _validate_expiry(expires_at):
    if expires_at is not None and expires_at <= timezone.now():
        raise ValidationError({"expires_at": "Expiry must be in the future."})


def _validate_dedupe_key(dedupe_key):
    if dedupe_key is None:
        return None
    if not isinstance(dedupe_key, str):
        raise ValidationError({"dedupe_key": "Deduplication key must be a string."})

    dedupe_key = dedupe_key.strip()
    if not dedupe_key:
        raise ValidationError({"dedupe_key": "Deduplication key cannot be empty."})
    if len(dedupe_key) > 128:
        raise ValidationError({"dedupe_key": "Deduplication key cannot exceed 128 characters."})

    return dedupe_key


def _return_existing_or_raise(existing: Notification, values: dict) -> Notification:
    """
    Reusing a key for the same event is idempotent.
    Reusing it for a different event is an error.
    """
    for field in COMPARABLE_DEDUPE_FIELDS:
        if getattr(existing, field) != values[field]:
            raise ValidationError(
                {"dedupe_key": "This key has already been used for a different notification."})
    return existing


def _create_notification(
    *,
    organization,
    recipient,
    event_type,
    title,
    body,
    actor,
    priority,
    action_url,
    data,
    expires_at,
    dedupe_key,) -> Notification:

    _validate_organization(organization)
    _validate_active_member(organization=organization, user=recipient, field="recipient")

    if actor is not None:
        _validate_active_member(organization=organization, user=actor, field="actor")

    _validate_expiry(expires_at)

    values = {
        "actor_id": actor.pk if actor else None,
        "event_type": event_type,
        "priority": priority,
        "title": title,
        "body": body,
        "action_url": action_url,
        "data": data,
        "expires_at": expires_at,}

    if dedupe_key is not None:
        existing = Notification.objects.filter(organization=organization,recipient=recipient,dedupe_key=dedupe_key,).first()
        if existing is not None:
            return _return_existing_or_raise(existing, values)

    notification = Notification(
        organization=organization,
        recipient=recipient,
        actor=actor,
        event_type=event_type,
        priority=priority,
        title=title,
        body=body,
        action_url=action_url,
        data=data,
        expires_at=expires_at,
        dedupe_key=dedupe_key,)
    
    notification.full_clean()

    try:
        # A nested transaction creates a savepoint so a concurrent
        # duplicate insert can be caught and resolved safely.
        with transaction.atomic():
            notification.save()
    except IntegrityError:
        if dedupe_key is None:
            raise

        existing = Notification.objects.filter(organization=organization,recipient=recipient,dedupe_key=dedupe_key,).first()
        if existing is None:
            raise

        return _return_existing_or_raise(existing, values)

    return notification


# 2. Creation & Fan-Out Services

@transaction.atomic
def create_notification(
    *,
    organization: Organization,
    recipient,
    event_type: str,
    title: str,
    body: str,
    actor=None,
    priority: str = Notification.Priority.NORMAL,
    action_url: str = "",
    data: dict | None = None,
    expires_at=None,
    dedupe_key: str | None = None,) -> Notification:

    """Create one notification for an active organization member."""
    return _create_notification(
        organization=organization,
        recipient=recipient,
        event_type=event_type,
        title=title.strip() if isinstance(title, str) else title,
        body=body.strip() if isinstance(body, str) else body,
        actor=actor,
        priority=priority,
        action_url=action_url.strip() if isinstance(action_url, str) else action_url,
        data={} if data is None else data,
        expires_at=expires_at,
        dedupe_key=_validate_dedupe_key(dedupe_key),)


@transaction.atomic
def notify_users(
    *,
    organization: Organization,
    recipients: Iterable,
    event_type: str,
    title: str,
    body: str,
    actor=None,
    exclude_actor: bool = True,
    priority: str = Notification.Priority.NORMAL,
    action_url: str = "",
    data: dict | None = None,
    expires_at=None,
    dedupe_key: str | None = None,) -> list[Notification]:
    """
    Create one notification per distinct recipient.
    Invalid recipients cause the operation to fail and roll back.
    Duplicate user IDs are collapsed.
    """
    recipient_map = {}
    for user in recipients:
        if user is None or user.pk is None:
            raise ValidationError({"recipients": "Every recipient must be a saved user."})
        recipient_map[user.pk] = user

    if not recipient_map:
        raise ValidationError({"recipients": "At least one recipient is required."})

    notifications = []
    for user in recipient_map.values():
        if exclude_actor and actor is not None and user.pk == actor.pk:
            continue

        notifications.append(
            create_notification(
                organization=organization,
                recipient=user,
                event_type=event_type,
                title=title,
                body=body,
                actor=actor,
                priority=priority,
                action_url=action_url,
                data=data,
                expires_at=expires_at,
                dedupe_key=dedupe_key,))

    return notifications

@transaction.atomic
def notify_organization_roles(
    *,
    organization: Organization,
    roles: Iterable[str],
    event_type: str,
    title: str,
    body: str,
    actor=None,
    exclude_actor: bool = True,
    priority: str = Notification.Priority.NORMAL,
    action_url: str = "",
    data: dict | None = None,
    expires_at=None,
    dedupe_key: str | None = None,) -> list[Notification]:

    """Notify all active members holding any of the supplied roles."""
    role_values = list(dict.fromkeys(roles))
    if not role_values:
        raise ValidationError({"roles": "At least one membership role is required."})

    valid_roles = {value for value, _label in Membership.Role.choices}
    invalid_roles = set(role_values) - valid_roles
    if invalid_roles:
        raise ValidationError({"roles": f"Invalid membership role(s): {sorted(invalid_roles)}"})

    memberships = (
        Membership.objects.select_related("user")
        .filter(organization=organization,role__in=role_values,is_active=True,user__is_active=True,)

        .order_by("user_id"))

    recipients = [membership.user for membership in memberships]
    if exclude_actor and actor is not None:
        recipients = [user for user in recipients if user.pk != actor.pk]

    if not recipients:
        return []

    return notify_users(
        organization=organization,
        recipients=recipients,
        event_type=event_type,
        title=title,
        body=body,
        actor=actor,
        exclude_actor=exclude_actor,
        priority=priority,
        action_url=action_url,
        data=data,
        expires_at=expires_at,
        dedupe_key=dedupe_key,)

# 3. State Transition Services

def _get_recipient_notification(*, notification_id, organization, recipient) -> Notification:
    return Notification.objects.select_for_update().get(pk=notification_id,organization=organization,recipient=recipient,)

@transaction.atomic
def mark_notification_read(*, notification_id, organization, recipient) -> Notification:
    notification = _get_recipient_notification(notification_id=notification_id,organization=organization,recipient=recipient,)
    
    notification.mark_read()
    return notification

@transaction.atomic
def mark_notification_unread(*, notification_id, organization, recipient) -> Notification:
    notification = _get_recipient_notification(notification_id=notification_id,organization=organization,recipient=recipient,)
    
    notification.mark_unread()
    return notification

@transaction.atomic
def archive_notification(*, notification_id, organization, recipient) -> Notification:
    notification = _get_recipient_notification(notification_id=notification_id,organization=organization,recipient=recipient,)
    
    notification.archive()
    return notification


@transaction.atomic
def unarchive_notification(*, notification_id, organization, recipient) -> Notification:
    notification = _get_recipient_notification(
        notification_id=notification_id,
        organization=organization,
        recipient=recipient,)
    
    notification.unarchive()
    return notification


@transaction.atomic
def mark_all_notifications_read(*, organization: Organization, recipient) -> int:
    """Mark all unread, unarchived, non-expired notifications as read."""
    now = timezone.now()

    return (Notification.objects.filter(
            organization=organization,
            recipient=recipient,
            read_at__isnull=True,
            archived_at__isnull=True,)

        .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))
        .update(read_at=now, updated_at=now))