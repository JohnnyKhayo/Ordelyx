from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.notifications.models import Notification
from apps.notifications.recipients import get_active_recipients
from apps.notifications.services import notify_users
from apps.organizations.models import Membership
from apps.sourcing.models import SourcingRequest, SupplierOffer


@transaction.atomic
def select_supplier_offer(*,offer: SupplierOffer,selected_by=None,) -> SupplierOffer:
    """
    Selects one eligible supplier offer and rejects competing offers.

    Locks the parent sourcing request before locking the offer.
    Selection is idempotent when the same offer was already selected.
    """
    sourcing_request = (SourcingRequest.objects
        .select_for_update()
        .get(pk=offer.sourcing_request_id))

    offer = (SupplierOffer.objects
        .select_for_update()
        .select_related("supplier")
        .get(pk=offer.pk,sourcing_request=sourcing_request,))

    if selected_by is not None:
        is_active_member = Membership.objects.filter(
            organization=sourcing_request.organization, user=selected_by,user__is_active=True,is_active=True,).exists()

        if not is_active_member:
            raise ValidationError({"selected_by": (
                    "Selector must be an active member "
                    "of this organization.")})

    if sourcing_request.status == SourcingRequest.Status.SELECTED:
        if offer.status == SupplierOffer.Status.SELECTED:
            return offer

        raise ValidationError({"status": "A supplier offer has already been selected."})

    if sourcing_request.status not in {
        SourcingRequest.Status.OPEN,
        SourcingRequest.Status.OFFERS_RECEIVED,}:
        raise ValidationError({"status": (
                "Cannot select an offer for this sourcing request.")})

    if offer.status not in {
        SupplierOffer.Status.SUBMITTED,
        SupplierOffer.Status.SHORTLISTED,}:

        raise ValidationError({"status": (
                f"Cannot select an offer with status '{offer.status}'.")})

    if not offer.supplier.is_active:
        raise ValidationError({"supplier": "Cannot select an offer from an inactive supplier."})

    if (
        offer.valid_until
        and offer.valid_until < timezone.localdate()):
        raise ValidationError({"valid_until": (
                "This supplier offer has expired. "
                "Request a renewed offer first.")})

    if offer.available_quantity < sourcing_request.quantity:
        raise ValidationError({"available_quantity": (
                f"Offered quantity ({offer.available_quantity}) is less "
                f"than required quantity ({sourcing_request.quantity}).")})

    now = timezone.now()

    SupplierOffer.objects.filter(sourcing_request=sourcing_request,status__in=[
            SupplierOffer.Status.SUBMITTED,
            SupplierOffer.Status.SHORTLISTED,
        ],).exclude(pk=offer.pk,).update(status=SupplierOffer.Status.REJECTED,updated_at=now,)

    offer.status = SupplierOffer.Status.SELECTED
    offer.save(update_fields=["status", "updated_at"])

    sourcing_request.status = SourcingRequest.Status.SELECTED
    sourcing_request.save(update_fields=["status", "updated_at"])

    recipients = get_active_recipients(sourcing_request.organization,
        [sourcing_request.created_by,sourcing_request.assigned_to,],)

    if recipients:
        notify_users(
            organization=sourcing_request.organization,
            recipients=recipients,
            actor=selected_by,
            exclude_actor=True,
            event_type=Notification.EventType.SUPPLIER_OFFER_SELECTED,
            title=(
                f"Supplier offer selected for "
                f"{sourcing_request.reference}"),
            body=(
                f"Offer from {offer.supplier.name} "
                f"({offer.unit_price} {offer.currency}) was selected."),

            action_url=(
                f"/organizations/{sourcing_request.organization.slug}"
                f"/sourcing/{sourcing_request.pk}"),

            data={
                "sourcing_request_id": sourcing_request.pk,
                "supplier_offer_id": offer.pk,
                "reference": sourcing_request.reference,},dedupe_key=f"offer-selected-{offer.pk}",)

    return offer


@transaction.atomic
def close_sourcing_request(*,sourcing_request: SourcingRequest,) -> SourcingRequest:
    """
    Closes a sourcing request after a supplier offer has been selected.
    Repeated closure is idempotent.
    """
    sourcing_request = (
        SourcingRequest.objects
        .select_for_update()
        .get(pk=sourcing_request.pk))

    if sourcing_request.status == SourcingRequest.Status.CLOSED:
        return sourcing_request

    if sourcing_request.status != SourcingRequest.Status.SELECTED:
        raise ValidationError({"status": (
                "A sourcing request can only be closed after "
                "a supplier offer is selected.")})

    sourcing_request.status = SourcingRequest.Status.CLOSED
    sourcing_request.save(update_fields=["status", "updated_at"])

    return sourcing_request


@transaction.atomic
def cancel_sourcing_request(*,sourcing_request: SourcingRequest,) -> SourcingRequest:
    """
    Cancels an eligible sourcing request and rejects outstanding offers.
    Repeated cancellation is idempotent.
    """
    sourcing_request = (SourcingRequest.objects
        .select_for_update()
        .get(pk=sourcing_request.pk))

    if sourcing_request.status == SourcingRequest.Status.CANCELLED:
        return sourcing_request

    if sourcing_request.status in {
        SourcingRequest.Status.SELECTED,
        SourcingRequest.Status.CLOSED,}:
        raise ValidationError({
            "status": (
                f"Cannot cancel a sourcing request with "
                f"status '{sourcing_request.status}'.")})

    now = timezone.now()

    sourcing_request.offers.filter(status__in=[
            SupplierOffer.Status.SUBMITTED,
            SupplierOffer.Status.SHORTLISTED,]).update(status=SupplierOffer.Status.REJECTED,updated_at=now,)

    sourcing_request.status = SourcingRequest.Status.CANCELLED
    sourcing_request.save(update_fields=["status", "updated_at"])

    return sourcing_request