from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.common.financial import normalize_and_validate_currency, quantize_money
from apps.notifications.models import Notification
from apps.notifications.recipients import (get_active_recipients,get_active_role_recipients,)
from apps.notifications.services import notify_users
from apps.organizations.models import Membership, Organization
from apps.partners.models import Customer
from apps.quotations.models import CostBreakdown, Quotation, QuotationItem
from apps.sourcing.models import CustomerEnquiry


HUNDRED = Decimal("100")
APPROVER_ROLES = ( Membership.Role.OWNER,Membership.Role.ADMIN,)

def _compute_line_amounts(
    *,
    quantity: Decimal,
    unit_price: Decimal,
    tax_percentage: Decimal,) -> tuple[Decimal, Decimal, Decimal]:
    subtotal = quantize_money(quantity * unit_price)
    tax = quantize_money(subtotal * (tax_percentage / HUNDRED))
    total = quantize_money(subtotal + tax)

    return subtotal, tax, total


def _resolve_active_actor(organization: Organization,user,):
    """
    Returns the user only if they still have an active membership
    and an active account in the organization.
    """
    active = get_active_recipients(organization, [user])
    return active[0] if active else None


@transaction.atomic
def recalculate_quotation_totals(quotation: Quotation,) -> Quotation:
    quotation = Quotation.objects.select_for_update().get(pk=quotation.pk)

    subtotal = Decimal("0.00")
    tax = Decimal("0.00")
    total = Decimal("0.00")

    for item in quotation.items.all():
        subtotal += item.line_subtotal
        tax += item.line_tax
        total += item.line_total

    quotation.subtotal_amount = quantize_money(subtotal)
    quotation.tax_amount = quantize_money(tax)
    quotation.total_amount = quantize_money(total)

    quotation.save(update_fields=["subtotal_amount","tax_amount","total_amount","updated_at",])

    return quotation


@transaction.atomic
def create_quotation(
    *,
    organization: Organization,
    customer: Customer,
    currency: str,
    items: list[dict],
    enquiry: CustomerEnquiry | None = None,
    cost_breakdown: CostBreakdown | None = None,
    valid_until=None,
    payment_terms: str = "",
    delivery_terms: str = "",
    notes: str = "",
    created_by=None,) -> Quotation:
    """
    Creates a DRAFT quotation with snapshotted line items
    and exact Decimal totals.
    """
    if not items:
        raise ValidationError({"items": "A quotation must contain at least one line item."})

    if created_by is not None:
        is_member = Membership.objects.filter(organization=organization,user=created_by,user__is_active=True,is_active=True,).exists()

        if not is_member:
            raise ValidationError({"created_by": (
                    "Creator must be an active member "
                    "of this organization.")})

    norm_currency = normalize_and_validate_currency(currency,"currency",)

    quotation = Quotation(
        organization=organization,
        customer=customer,
        enquiry=enquiry,
        cost_breakdown=cost_breakdown,
        currency=norm_currency,
        valid_until=valid_until,
        payment_terms=payment_terms,
        delivery_terms=delivery_terms,
        notes=notes,
        created_by=created_by,)

    quotation.full_clean()
    quotation.save()

    for line in items:
        product = line.get("product")

        part_name = (line.get("part_name")
            or (product.name if product else "")).strip()

        if not part_name:
            raise ValidationError({"items": ("Each line item must specify part_name or product.")})

        part_number = (
            line.get("part_number")
            or (product.sku if product else "")).strip()

        specifications = (
            line.get("specifications")
            or (product.specifications if product else "")).strip()

        uom = (
            line.get("unit_of_measure")
            or (product.unit_of_measure if product else "pcs")).strip()

        quantity = line["quantity"]
        unit_price = line["unit_price"]
        tax_percentage = line.get("tax_percentage",Decimal("0.000"),)

        line_subtotal, line_tax, line_total = _compute_line_amounts(quantity=quantity,unit_price=unit_price,tax_percentage=tax_percentage,)

        item = QuotationItem(
            quotation=quotation,
            product=product,
            part_name=part_name,
            part_number=part_number,
            specifications=specifications,
            unit_of_measure=uom,
            quantity=quantity,
            unit_price=unit_price,
            tax_percentage=tax_percentage,
            line_subtotal=line_subtotal,
            line_tax=line_tax,
            line_total=line_total,)

        item.full_clean()
        item.save()

    quotation = recalculate_quotation_totals(quotation)

    recipients = get_active_role_recipients(organization,APPROVER_ROLES,exclude_users=[created_by],)

    if recipients:
        notify_users(
            organization=organization,
            recipients=recipients,
            actor=created_by,
            exclude_actor=True,
            event_type=Notification.EventType.QUOTATION_CREATED,
            title=(
                f"Draft quotation created: "
                f"{quotation.reference} v{quotation.version}"),
            body=(
                f"Quotation for {customer.name} totaling "
                f"{quotation.total_amount} {quotation.currency}."),
            action_url=(
                f"/organizations/{organization.slug}"
                f"/quotations/{quotation.pk}"),
            data={
                "quotation_id": quotation.pk,
                "reference": quotation.reference,
                "version": quotation.version,},
            dedupe_key=f"quotation-created-{quotation.pk}",)

    return quotation


@transaction.atomic
def submit_quotation_for_approval(
    *,
    quotation: Quotation,) -> Quotation:
    quotation = Quotation.objects.select_for_update().get(pk=quotation.pk)

    if quotation.status == Quotation.Status.PENDING_APPROVAL:
        return quotation

    if quotation.status != Quotation.Status.DRAFT:
        raise ValidationError({
            "status": (
                "Cannot submit a quotation with status "
                f"'{quotation.status}' for approval.")})

    if not quotation.items.exists():
        raise ValidationError({"items": "Cannot submit an empty quotation for approval."})

    quotation.status = Quotation.Status.PENDING_APPROVAL
    quotation.save(update_fields=["status", "updated_at"])

    submitter = _resolve_active_actor(quotation.organization,quotation.created_by,)

    recipients = get_active_role_recipients(
        quotation.organization,APPROVER_ROLES,exclude_users=[submitter] if submitter else None,)

    if recipients:
        notify_users(
            organization=quotation.organization,
            recipients=recipients,
            actor=submitter,
            exclude_actor=True,
            priority=Notification.Priority.HIGH,
            event_type=Notification.EventType.QUOTATION_SUBMITTED,
            title=(
                f"Approval needed: "
                f"{quotation.reference} v{quotation.version}"),
            body=(
                f"Quotation for {quotation.customer.name} "
                f"({quotation.total_amount} {quotation.currency}) "
                "awaits approval."),

            action_url=(
                f"/organizations/{quotation.organization.slug}"
                f"/quotations/{quotation.pk}"),
            data={
                "quotation_id": quotation.pk,
                "reference": quotation.reference,
                "version": quotation.version,},
            dedupe_key=f"quotation-submitted-{quotation.pk}",)

    return quotation


@transaction.atomic
def approve_quotation(*,quotation: Quotation,approver,) -> Quotation:
    quotation = Quotation.objects.select_for_update().get(pk=quotation.pk)

    is_privileged = Membership.objects.filter(
        organization=quotation.organization,
        user=approver,
        user__is_active=True,
        is_active=True,
        role__in=APPROVER_ROLES,).exists()

    if not is_privileged:
        raise ValidationError({
            "approved_by": ("Only an active OWNER or ADMIN can approve quotations.")})

    if quotation.status == Quotation.Status.APPROVED:
        return quotation

    if quotation.status != Quotation.Status.PENDING_APPROVAL:
        raise ValidationError({
            "status": (
                "Only quotations pending approval can be approved "
                f"(current: '{quotation.status}').")})

    quotation.status = Quotation.Status.APPROVED
    quotation.approved_by = approver
    quotation.approved_at = timezone.now()

    quotation.save(update_fields=["status","approved_by","approved_at","updated_at",])

    recipients = get_active_recipients(quotation.organization,[quotation.created_by],exclude_users=[approver],)

    if recipients:
        notify_users(
            organization=quotation.organization,
            recipients=recipients,
            actor=approver,
            exclude_actor=True,
            event_type=Notification.EventType.QUOTATION_APPROVED,
            title=(
                f"Quotation approved: "
                f"{quotation.reference} v{quotation.version}"),
            body=(f"Quotation for {quotation.customer.name} was approved."),
            action_url=(
                f"/organizations/{quotation.organization.slug}"
                f"/quotations/{quotation.pk}"),
            data={"quotation_id": quotation.pk,"reference": quotation.reference,"version": quotation.version,},
            dedupe_key=f"quotation-approved-{quotation.pk}",)

    return quotation


@transaction.atomic
def send_quotation(
    *,
    quotation: Quotation,) -> Quotation:
    quotation = Quotation.objects.select_for_update().get(pk=quotation.pk)

    if quotation.status == Quotation.Status.SENT:
        return quotation

    if quotation.status != Quotation.Status.APPROVED:
        raise ValidationError({
            "status": (
                "Quotation must be approved before sending "
                f"(current: '{quotation.status}').")})

    if quotation.valid_until and quotation.valid_until < timezone.localdate():
        raise ValidationError({"valid_until": ("Cannot send a quotation whose validity date has passed.")})

    quotation.status = Quotation.Status.SENT
    quotation.sent_at = timezone.now()

    quotation.save(update_fields=["status", "sent_at", "updated_at"])

    if quotation.enquiry_id:
        enquiry = CustomerEnquiry.objects.select_for_update().get(pk=quotation.enquiry_id)

        if enquiry.status in {CustomerEnquiry.Status.NEW,CustomerEnquiry.Status.IN_SOURCING,}:
            enquiry.status = CustomerEnquiry.Status.QUOTED
            enquiry.save(update_fields=["status", "updated_at"])

    recipients = get_active_recipients(quotation.organization,[quotation.created_by],)

    if recipients:
        notify_users(
            organization=quotation.organization,
            recipients=recipients,
            actor=None,
            exclude_actor=False,
            event_type=Notification.EventType.QUOTATION_SENT,
            title=(
                f"Quotation sent: "
                f"{quotation.reference} v{quotation.version}"),
            body=(f"Quotation was sent to {quotation.customer.name}."),
            action_url=(
                f"/organizations/{quotation.organization.slug}"
                f"/quotations/{quotation.pk}"),
            data={
                "quotation_id": quotation.pk,"reference": quotation.reference,"version": quotation.version,},
            dedupe_key=f"quotation-sent-{quotation.pk}",)

    return quotation


@transaction.atomic
def record_quotation_outcome(
    *,
    quotation: Quotation,
    accepted: bool,) -> Quotation:
    quotation = Quotation.objects.select_for_update().get(pk=quotation.pk)

    target_status = (
        Quotation.Status.ACCEPTED
        if accepted
        else Quotation.Status.REJECTED)

    if quotation.status == target_status:
        return quotation

    if quotation.status != Quotation.Status.SENT:
        raise ValidationError({"status": ("Only sent quotations can be marked accepted or rejected.")})

    quotation.status = target_status
    quotation.responded_at = timezone.now()

    quotation.save(update_fields=["status", "responded_at", "updated_at"])

    role_recipients = get_active_role_recipients(quotation.organization,APPROVER_ROLES,)
    creator_recipients = get_active_recipients(quotation.organization,[quotation.created_by],)
    combined_recipients = get_active_recipients(quotation.organization,[*role_recipients, *creator_recipients],)

    if combined_recipients:
        event_type = (
            Notification.EventType.QUOTATION_ACCEPTED
            if accepted
            else Notification.EventType.QUOTATION_REJECTED)

        outcome_word = "accepted" if accepted else "rejected"

        priority = (
            Notification.Priority.HIGH
            if accepted
            else Notification.Priority.NORMAL)

        notify_users(
            organization=quotation.organization,
            recipients=combined_recipients,
            actor=None,
            exclude_actor=False,
            event_type=event_type,
            priority=priority,
            title=(
                f"Quotation {outcome_word}: "
                f"{quotation.reference} v{quotation.version}"),
            body=(
                f"{quotation.customer.name} {outcome_word} "
                f"quotation {quotation.reference} v{quotation.version}."),
            action_url=(
                f"/organizations/{quotation.organization.slug}"
                f"/quotations/{quotation.pk}"),
            data={
                "quotation_id": quotation.pk,
                "reference": quotation.reference,
                "version": quotation.version,},
            dedupe_key=f"quotation-outcome-{quotation.pk}",)

    return quotation


@transaction.atomic
def cancel_quotation(
    *,
    quotation: Quotation,) -> Quotation:
    quotation = Quotation.objects.select_for_update().get(
        pk=quotation.pk)

    if quotation.status == Quotation.Status.CANCELLED:
        return quotation

    if quotation.status in {
        Quotation.Status.ACCEPTED,
        Quotation.Status.SUPERSEDED,}:
        raise ValidationError({
            "status": (
                f"Cannot cancel a quotation with status "
                f"'{quotation.status}'.")})

    quotation.status = Quotation.Status.CANCELLED
    quotation.save(update_fields=["status", "updated_at"])

    return quotation


@transaction.atomic
def create_quotation_revision(quotation: Quotation,created_by=None,valid_until=None,) -> Quotation:
    """
    Marks an approved/sent/rejected/expired quotation as SUPERSEDED
    and creates a new DRAFT revision retaining the same reference
    and incrementing the version by one.

    A supplied valid_until date overrides the original validity date.
    If omitted, the original validity date is retained.
    """
    original = Quotation.objects.select_for_update().get(pk=quotation.pk)

    if original.status not in {
        Quotation.Status.APPROVED,
        Quotation.Status.SENT,
        Quotation.Status.REJECTED,
        Quotation.Status.EXPIRED,}:
        raise ValidationError({"status": (
                "Cannot create a revision from a quotation with "
                f"status '{original.status}'.")})

    if hasattr(original, "next_version"):
        raise ValidationError({"version": "A newer revision already exists for this quotation."})

    if created_by is not None:
        is_member = Membership.objects.filter(organization=original.organization,user=created_by,user__is_active=True,is_active=True, ).exists()

        if not is_member:
            raise ValidationError({
                "created_by": (
                    "Creator must be an active member "
                    "of this organization.")})

    original.status = Quotation.Status.SUPERSEDED
    original.save(update_fields=["status", "updated_at"])

    revision = Quotation(
        organization=original.organization,
        customer=original.customer,
        enquiry=original.enquiry,
        cost_breakdown=original.cost_breakdown,
        previous_version=original,
        version=original.version + 1,
        reference=original.reference,
        currency=original.currency,
        valid_until=(
            valid_until
            if valid_until is not None
            else original.valid_until),
        payment_terms=original.payment_terms,
        delivery_terms=original.delivery_terms,
        notes=original.notes,
        created_by=created_by,)

    revision.full_clean()
    revision.save()

    new_items = [
        QuotationItem(
            quotation=revision,
            product=old_item.product,
            part_name=old_item.part_name,
            part_number=old_item.part_number,
            specifications=old_item.specifications,
            unit_of_measure=old_item.unit_of_measure,
            quantity=old_item.quantity,
            unit_price=old_item.unit_price,
            tax_percentage=old_item.tax_percentage,
            line_subtotal=old_item.line_subtotal,
            line_tax=old_item.line_tax,
            line_total=old_item.line_total,)
        for old_item in original.items.all()]

    if new_items:
        QuotationItem.objects.bulk_create(new_items)

    revision = recalculate_quotation_totals(revision)

    recipients = get_active_role_recipients(original.organization,APPROVER_ROLES,exclude_users=[created_by],)

    if recipients:
        notify_users(
            organization=original.organization,
            recipients=recipients,
            actor=created_by,
            exclude_actor=True,
            event_type=Notification.EventType.QUOTATION_REVISED,
            title=(
                f"Quotation revised: "
                f"{revision.reference} v{revision.version}"),
            body=(
                f"Revision v{revision.version} created from "
                f"{original.reference} v{original.version}."),
            action_url=(
                f"/organizations/{original.organization.slug}"
                f"/quotations/{revision.pk}"),
            data={"quotation_id": revision.pk,"reference": revision.reference,"version": revision.version,},
            dedupe_key=f"quotation-revised-{revision.pk}",)

    return revision