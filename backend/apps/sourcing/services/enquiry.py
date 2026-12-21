from django.core.exceptions import ValidationError
from django.db import transaction

from apps.organizations.models import Membership
from apps.sourcing.models import CustomerEnquiry, SourcingRequest


@transaction.atomic
def convert_enquiry_to_sourcing_request(*, enquiry: CustomerEnquiry,created_by=None,assigned_to=None,target_date=None,notes: str = "",) -> SourcingRequest:
    """
    Idempotently converts a CustomerEnquiry into an active SourcingRequest.
    If an active (non-cancelled) SourcingRequest already exists for this enquiry,
    returns it instead of creating duplicate procurement work.
    """
    enquiry = CustomerEnquiry.objects.select_for_update().get(pk=enquiry.pk)

    if enquiry.status in {CustomerEnquiry.Status.CLOSED, CustomerEnquiry.Status.CANCELLED}:
        raise ValidationError({"status": f"Cannot convert an enquiry with status '{enquiry.status}'."})

    existing_request = (SourcingRequest.objects.filter(enquiry=enquiry)
        .exclude(status=SourcingRequest.Status.CANCELLED)
        .first())
    if existing_request is not None:
        return existing_request

    if created_by is not None:
        is_creator_member = Membership.objects.filter(organization=enquiry.organization,user=created_by,is_active=True,).exists()
        if not is_creator_member:
            raise ValidationError({"created_by": "Creator must be an active member of this organization."})

    if assigned_to is not None:
        is_assignee_member = Membership.objects.filter(organization=enquiry.organization,user=assigned_to, is_active=True,).exists()
        if not is_assignee_member:
            raise ValidationError({"assigned_to": "Assigned user must be an active member of this organization."})

    sourcing_request = SourcingRequest.objects.create(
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

    if enquiry.status == CustomerEnquiry.Status.NEW:
        enquiry.status = CustomerEnquiry.Status.IN_SOURCING
        enquiry.save(update_fields=["status", "updated_at"])

    return sourcing_request


@transaction.atomic
def cancel_enquiry(*, enquiry: CustomerEnquiry) -> CustomerEnquiry:
    """
    Cancels an enquiry only after all linked sourcing requests are cancelled.
    """
    enquiry = CustomerEnquiry.objects.select_for_update().get(pk=enquiry.pk)

    if enquiry.status in {CustomerEnquiry.Status.QUOTED, CustomerEnquiry.Status.CLOSED}:
        raise ValidationError({"status": f"Cannot cancel an enquiry with status '{enquiry.status}'."})

    if enquiry.status == CustomerEnquiry.Status.CANCELLED:
        return enquiry

    has_outstanding_requests = (SourcingRequest.objects.filter(enquiry=enquiry)
        .exclude(status=SourcingRequest.Status.CANCELLED)
        .exists())
    if has_outstanding_requests:
        raise ValidationError({"status": "Cancel all linked sourcing requests before cancelling this enquiry."})

    enquiry.status = CustomerEnquiry.Status.CANCELLED
    enquiry.save(update_fields=["status", "updated_at"])
    return enquiry
