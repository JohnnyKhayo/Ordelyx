from decimal import Decimal
from django.core.exceptions import ValidationError
from django.db import transaction

from apps.catalog.models import Product
from apps.notifications.models import Notification
from apps.notifications.recipients import get_active_recipients
from apps.notifications.services import (notify_organization_roles,notify_users,)

from apps.organizations.models import Membership, Organization
from apps.sourcing.models import CustomerEnquiry, SourcingRequest


def _validate_active_member(*, organization, user, field_name):
    """Validate that a user has an active account and membership."""
    if user is None:
        return

    if not Membership.objects.filter(organization=organization,user=user,user__is_active=True,is_active=True,).exists():
        raise ValidationError({field_name: "User must be an active member of this organization."})


def _notify_sourcing_request_created(*,sourcing_request,actor,assigned_to,enquiry=None,):
    """
    Notify the assigned user when available.
    Otherwise, notify active organization owners and administrators.
    """
    organization = sourcing_request.organization

    recipients = get_active_recipients(organization,[assigned_to],exclude_users=[actor],)

    action_url = (
        f"/organizations/{organization.slug}/sourcing/"
        f"{sourcing_request.pk}")

    payload = {"sourcing_request_id": sourcing_request.pk,"reference": sourcing_request.reference,}

    if enquiry is not None:
        payload["enquiry_id"] = enquiry.pk

    if recipients:
        notify_users(
            organization=organization,
            recipients=recipients,
            actor=actor,
            exclude_actor=True,
            event_type=Notification.EventType.SOURCING_REQUEST_CREATED,
            title=f"Sourcing request assigned: {sourcing_request.reference}",
            body=(
                f"Enquiry {enquiry.reference} "
                f"({sourcing_request.part_name}) was converted to sourcing."
                if enquiry is not None
                else (
                    f"Internal sourcing request for "
                    f"{sourcing_request.part_name} was assigned to you.")),

            action_url=action_url,data=payload,dedupe_key=f"sourcing-created-{sourcing_request.pk}",)
    
        return

    # Fall back when there is no eligible assigned recipient.
    notify_organization_roles(
        organization=organization,
        roles=[Membership.Role.OWNER, Membership.Role.ADMIN],
        actor=actor,
        exclude_actor=True,
        event_type=Notification.EventType.SOURCING_REQUEST_CREATED,
        title=f"New sourcing request: {sourcing_request.reference}",
        body=(
            f"Enquiry {enquiry.reference} "
            f"({sourcing_request.part_name}) is ready for sourcing."
            if enquiry is not None
            else (
                f"Internal sourcing request for "
                f"{sourcing_request.part_name} is ready for sourcing.")),
        action_url=action_url,data=payload,dedupe_key=f"sourcing-created-{sourcing_request.pk}",)


@transaction.atomic
def convert_enquiry_to_sourcing_request(
    *,enquiry: CustomerEnquiry,created_by=None,assigned_to=None,target_date=None,notes: str = "",) -> SourcingRequest:
    """
    Idempotently converts a CustomerEnquiry into a SourcingRequest.
    Returns an existing non-cancelled request when one already exists.
    """
    enquiry = CustomerEnquiry.objects.select_for_update().get(pk=enquiry.pk)

    _validate_active_member(organization=enquiry.organization,user=created_by,field_name="created_by",)

    _validate_active_member(organization=enquiry.organization,user=assigned_to,field_name="assigned_to",)

    if enquiry.status in {
        CustomerEnquiry.Status.CLOSED,
        CustomerEnquiry.Status.CANCELLED,}:

        raise ValidationError({"status": (
                f"Cannot convert an enquiry with status "
                f"'{enquiry.status}'.")})

    existing_request = (
        SourcingRequest.objects.filter(enquiry=enquiry)
        .exclude(status=SourcingRequest.Status.CANCELLED)
        .first())

    if existing_request is not None:
        return existing_request

    sourcing_request = SourcingRequest(
        organization=enquiry.organization,
        enquiry=enquiry,
        product=enquiry.product,
        created_by=created_by,
        assigned_to=assigned_to,
        part_name=enquiry.part_name,
        part_number=enquiry.part_number,
        specifications=enquiry.specifications,
        quantity=enquiry.quantity,
        unit_of_measure=enquiry.unit_of_measure,
        target_date=target_date or enquiry.needed_by,
        notes=notes or enquiry.notes,)

    sourcing_request.full_clean()
    sourcing_request.save()

    if enquiry.status == CustomerEnquiry.Status.NEW:
        enquiry.status = CustomerEnquiry.Status.IN_SOURCING
        enquiry.save(update_fields=["status", "updated_at"])

    _notify_sourcing_request_created(
        sourcing_request=sourcing_request,actor=created_by,assigned_to=assigned_to,enquiry=enquiry,)

    return sourcing_request


@transaction.atomic
def cancel_enquiry(*, enquiry: CustomerEnquiry) -> CustomerEnquiry:
    """
    Cancels an enquiry only after all linked sourcing requests are cancelled.
    """
    enquiry = CustomerEnquiry.objects.select_for_update().get(pk=enquiry.pk)

    if enquiry.status in {
        CustomerEnquiry.Status.QUOTED,
        CustomerEnquiry.Status.CLOSED,}:

        raise ValidationError({
            "status": (
                f"Cannot cancel an enquiry with status "
                f"'{enquiry.status}'.")})

    if enquiry.status == CustomerEnquiry.Status.CANCELLED:
        return enquiry

    has_outstanding_requests = (
        SourcingRequest.objects.filter(enquiry=enquiry)
        .exclude(status=SourcingRequest.Status.CANCELLED)
        .exists())

    if has_outstanding_requests:
        raise ValidationError({
            "status": (
                "Cancel all linked sourcing requests before "
                "cancelling this enquiry.")})

    enquiry.status = CustomerEnquiry.Status.CANCELLED
    enquiry.save(update_fields=["status", "updated_at"])

    return enquiry


@transaction.atomic
def create_internal_sourcing_request(
    *,
    organization: Organization,
    quantity: Decimal,
    created_by=None,
    product: Product | None = None,
    assigned_to=None,
    part_name: str = "",
    part_number: str = "",
    specifications: str = "",
    unit_of_measure: str = "",
    target_date=None,
    notes: str = "",) -> SourcingRequest:
    """
    Creates a standalone internal SourcingRequest.
    """
    if organization.pk is None or not organization.is_active:
        raise ValidationError({"organization": "A saved, active organization is required."})

    _validate_active_member(organization=organization,user=created_by,field_name="created_by",)
    _validate_active_member(organization=organization,user=assigned_to,field_name="assigned_to",)

    if product is not None:
        if product.organization_id != organization.pk:
            raise ValidationError({"product": "Product must belong to this organization."})

        if not product.is_active:
            raise ValidationError({"product": "Cannot link an inactive catalog product."})

        resolved_name = part_name.strip() or product.name
        resolved_sku = part_number.strip() or product.sku
        resolved_specs = specifications.strip() or product.specifications
        resolved_uom = unit_of_measure.strip() or product.unit_of_measure

    else:
        resolved_name = part_name.strip()

        if not resolved_name:
            raise ValidationError({
                "part_name": (
                    "Part name is required when no catalog "
                    "product is selected.")})

        resolved_sku = part_number.strip()
        resolved_specs = specifications.strip()
        resolved_uom = unit_of_measure.strip() or "pcs"

    sourcing_request = SourcingRequest(
        organization=organization,
        product=product,
        created_by=created_by,
        assigned_to=assigned_to,
        part_name=resolved_name,
        part_number=resolved_sku,
        specifications=resolved_specs,
        quantity=quantity,
        unit_of_measure=resolved_uom,
        target_date=target_date,
        notes=notes,)
    
    sourcing_request.full_clean()
    sourcing_request.save()

    _notify_sourcing_request_created(sourcing_request=sourcing_request,actor=created_by,assigned_to=assigned_to,)

    return sourcing_request