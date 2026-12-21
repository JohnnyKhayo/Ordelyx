from django.core.exceptions import ValidationError
from django.db import transaction

from apps.organizations.models import Membership
from apps.sourcing.models import SourcingRequest, SupplierOffer


@transaction.atomic
def record_supplier_offer(*, sourcing_request: SourcingRequest, supplier,created_by=None,supersede_previous: bool = False,**offer_data,) -> SupplierOffer:
    """
    Records a supplier offer while the request is OPEN or OFFERS_RECEIVED.
    """
    sourcing_request = SourcingRequest.objects.select_for_update().get(pk=sourcing_request.pk)

    if sourcing_request.status not in {
        SourcingRequest.Status.OPEN,
        SourcingRequest.Status.OFFERS_RECEIVED,}:
        
        raise ValidationError({"sourcing_request": f"Cannot record offers for a '{sourcing_request.status}' request."})

    if supplier.organization_id != sourcing_request.organization_id:
        raise ValidationError({"supplier": "Supplier must belong to the same organization."})

    if not supplier.is_active:
        raise ValidationError({"supplier": "Cannot record an offer from an inactive supplier."})

    if created_by is not None:
        is_creator_member = Membership.objects.filter(organization=sourcing_request.organization,user=created_by,is_active=True,).exists()
        if not is_creator_member:
            raise ValidationError({"created_by": "Creator must be an active member of this organization."})

    if supersede_previous:
        SupplierOffer.objects.filter(
            sourcing_request=sourcing_request,
            supplier=supplier,
            status__in=[
                SupplierOffer.Status.SUBMITTED,
                SupplierOffer.Status.SHORTLISTED,
            ],).update(status=SupplierOffer.Status.SUPERSEDED)

    offer = SupplierOffer.objects.create(
        organization=sourcing_request.organization,
        sourcing_request=sourcing_request,
        supplier=supplier,
        created_by=created_by,
        **offer_data,)

    if sourcing_request.status == SourcingRequest.Status.OPEN:
        sourcing_request.status = SourcingRequest.Status.OFFERS_RECEIVED
        sourcing_request.save(update_fields=["status", "updated_at"])

    return offer


@transaction.atomic
def shortlist_supplier_offer(*, offer: SupplierOffer) -> SupplierOffer:
    sourcing_request = SourcingRequest.objects.select_for_update().get(pk=offer.sourcing_request_id)
    offer = SupplierOffer.objects.select_for_update().get(pk=offer.pk, sourcing_request=sourcing_request)

    if sourcing_request.status not in {
        SourcingRequest.Status.OPEN,
        SourcingRequest.Status.OFFERS_RECEIVED,}:

        raise ValidationError({"status": "Cannot shortlist offers on this sourcing request."})

    if offer.status == SupplierOffer.Status.SHORTLISTED:
        return offer

    if offer.status != SupplierOffer.Status.SUBMITTED:
        raise ValidationError({"status": "Only submitted offers can be shortlisted."})

    offer.status = SupplierOffer.Status.SHORTLISTED
    offer.save(update_fields=["status", "updated_at"])
    return offer


@transaction.atomic
def reject_supplier_offer(*, offer: SupplierOffer) -> SupplierOffer:
    sourcing_request = SourcingRequest.objects.select_for_update().get(pk=offer.sourcing_request_id)
    offer = SupplierOffer.objects.select_for_update().get(pk=offer.pk, sourcing_request=sourcing_request)

    if offer.status == SupplierOffer.Status.REJECTED:
        return offer

    if offer.status not in {
        SupplierOffer.Status.SUBMITTED,
        SupplierOffer.Status.SHORTLISTED,}:

        raise ValidationError({"status": "Only submitted or shortlisted offers can be rejected."})

    offer.status = SupplierOffer.Status.REJECTED
    offer.save(update_fields=["status", "updated_at"])
    return offer