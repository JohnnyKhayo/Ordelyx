from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.sourcing.models import SourcingRequest, SupplierOffer


@transaction.atomic
def select_supplier_offer(*, offer: SupplierOffer) -> SupplierOffer:
    """
    Selects one eligible supplier offer (valid, non-expired, sufficient quantity)
    and rejects competing submitted/shortlisted offers. Locks parent SourcingRequest first.
    """
    sourcing_request = SourcingRequest.objects.select_for_update().get(pk=offer.sourcing_request_id)
    offer = SupplierOffer.objects.select_for_update().get(pk=offer.pk, sourcing_request=sourcing_request)

    if sourcing_request.status == SourcingRequest.Status.SELECTED:
        if offer.status == SupplierOffer.Status.SELECTED:
            return offer
        raise ValidationError({"status": "A supplier offer has already been selected."})

    if sourcing_request.status not in {
        SourcingRequest.Status.OPEN,
        SourcingRequest.Status.OFFERS_RECEIVED,}:

        raise ValidationError({"status": "Cannot select an offer for this sourcing request."})

    if offer.status not in {
        SupplierOffer.Status.SUBMITTED,
        SupplierOffer.Status.SHORTLISTED,}:

        raise ValidationError({"status": f"Cannot select an offer with status '{offer.status}'."})

    if offer.valid_until and offer.valid_until < timezone.localdate():
        raise ValidationError({"valid_until": "This supplier offer has expired. Request a renewed offer first."})

    if offer.available_quantity < sourcing_request.quantity:
        raise ValidationError({
                "available_quantity": (
                    f"Offered quantity ({offer.available_quantity}) is less than "
                    f"required quantity ({sourcing_request.quantity}).")})

    SupplierOffer.objects.filter(
        sourcing_request=sourcing_request,
        status__in=[
            SupplierOffer.Status.SUBMITTED,
            SupplierOffer.Status.SHORTLISTED,
        ],).exclude(pk=offer.pk).update(status=SupplierOffer.Status.REJECTED)

    offer.status = SupplierOffer.Status.SELECTED
    offer.save(update_fields=["status", "updated_at"])

    sourcing_request.status = SourcingRequest.Status.SELECTED
    sourcing_request.save(update_fields=["status", "updated_at"])

    return offer


@transaction.atomic
def close_sourcing_request(*, sourcing_request: SourcingRequest) -> SourcingRequest:
    sourcing_request = SourcingRequest.objects.select_for_update().get(pk=sourcing_request.pk)

    if sourcing_request.status == SourcingRequest.Status.CLOSED:
        return sourcing_request

    if sourcing_request.status != SourcingRequest.Status.SELECTED:
        raise ValidationError({"status": "A sourcing request can only be closed after a supplier offer is selected."})

    sourcing_request.status = SourcingRequest.Status.CLOSED
    sourcing_request.save(update_fields=["status", "updated_at"])
    return sourcing_request


@transaction.atomic
def cancel_sourcing_request(*, sourcing_request: SourcingRequest) -> SourcingRequest:
    sourcing_request = SourcingRequest.objects.select_for_update().get(pk=sourcing_request.pk)

    if sourcing_request.status == SourcingRequest.Status.CANCELLED:
        return sourcing_request

    if sourcing_request.status in {
        SourcingRequest.Status.SELECTED,
        SourcingRequest.Status.CLOSED,}:
        
        raise ValidationError({"status": f"Cannot cancel a sourcing request with status '{sourcing_request.status}'."})

    sourcing_request.offers.filter(status__in=[SupplierOffer.Status.SUBMITTED,
            SupplierOffer.Status.SHORTLISTED,]).update(status=SupplierOffer.Status.REJECTED)

    sourcing_request.status = SourcingRequest.Status.CANCELLED
    sourcing_request.save(update_fields=["status", "updated_at"])
    return sourcing_request