from apps.organizations.models import Membership

def get_active_recipients(organization, users, exclude_users=None):
    """
    Return unique users who have an active membership in the organization
    and whose accounts are active.

    Optionally exclude specified users.
    """
    exclude_ids = {
        user.pk
        for user in (exclude_users or [])
        if user is not None and user.pk is not None}

    candidates = {}
    for user in users:
        if user is not None and user.pk is not None and user.pk not in exclude_ids:
            candidates[user.pk] = user

    if not candidates:
        return []

    active_ids = set(
        Membership.objects.filter(organization=organization,user_id__in=candidates.keys(),is_active=True,user__is_active=True,).values_list("user_id", flat=True))

    return [
        user
        for user_id, user in candidates.items()
        if user_id in active_ids]


def get_active_role_recipients(organization, roles, exclude_users=None):
    """
    Return unique active users holding any of the given roles in the organization,
    optionally excluding specified users.
    """
    exclude_ids = {
        user.pk
        for user in (exclude_users or [])
        if user is not None and user.pk is not None}

    memberships = (Membership.objects.select_related("user")
        .filter(organization=organization,role__in=list(roles),is_active=True,user__is_active=True,)
        .exclude(user_id__in=exclude_ids)
        .order_by("user_id"))

    seen = set()
    recipients = []
    for membership in memberships:
        if membership.user_id not in seen:
            seen.add(membership.user_id)
            recipients.append(membership.user)
    return recipients