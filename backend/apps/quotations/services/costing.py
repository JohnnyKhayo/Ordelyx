from decimal import Decimal
from django.core.exceptions import ValidationError
from django.db import transaction

from apps.common.financial import (normalize_and_validate_currency,quantize_money,quantize_unit_price,)
from apps.organizations.models import Membership, Organization
from apps.quotations.models import CostBreakdown, CostItem
from apps.sourcing.models import SourcingRequest, SupplierOffer

RATE_ONE = Decimal("1.00000000")
HUNDRED = Decimal("100")


@transaction.atomic
def recalculate_cost_breakdown(breakdown: CostBreakdown) -> CostBreakdown:
    """
    Atomically locks the parent CostBreakdown and recomputes landed acquisition costs
    and recommended selling prices in target_currency using Decimal ROUND_HALF_UP.
    """
    breakdown = CostBreakdown.objects.select_for_update().get(pk=breakdown.pk)

    base_total_source = breakdown.base_unit_cost * breakdown.quantity
    base_total_target = quantize_money(base_total_source * breakdown.exchange_rate)

    additional_target = Decimal("0.00")
    for item in breakdown.items.all():
        additional_target += quantize_money(item.amount * item.exchange_rate_to_target)

    total_additional = quantize_money(additional_target)
    total_landed = quantize_money(base_total_target + total_additional)
    unit_landed = quantize_unit_price(total_landed / breakdown.quantity)

    pct = breakdown.pricing_percentage
    if breakdown.pricing_method == CostBreakdown.PricingMethod.MARKUP:
        multiplier = Decimal("1") + (pct / HUNDRED)
        rec_unit = quantize_unit_price(unit_landed * multiplier)
    else:
        if pct >= HUNDRED:
            raise ValidationError({"pricing_percentage": "Target gross margin must be below 100%."})
        divisor = Decimal("1") - (pct / HUNDRED)
        rec_unit = quantize_unit_price(unit_landed / divisor)

    rec_subtotal = quantize_money(rec_unit * breakdown.quantity)
    rec_tax = quantize_money(rec_subtotal * (breakdown.tax_percentage / HUNDRED))
    rec_total = quantize_money(rec_subtotal + rec_tax)

    breakdown.total_additional_costs = total_additional
    breakdown.total_landed_cost = total_landed
    breakdown.unit_landed_cost = unit_landed
    breakdown.recommended_unit_price = rec_unit
    breakdown.recommended_total_price = rec_total
    breakdown.save(
        update_fields=[
            "total_additional_costs",
            "total_landed_cost",
            "unit_landed_cost",
            "recommended_unit_price",
            "recommended_total_price",
            "updated_at",])
    return breakdown


@transaction.atomic
def create_cost_breakdown(
    *,
    organization: Organization,
    title: str,
    source_currency: str,
    target_currency: str,
    exchange_rate: Decimal,
    quantity: Decimal,
    base_unit_cost: Decimal,
    pricing_method: str = CostBreakdown.PricingMethod.MARKUP,
    pricing_percentage: Decimal = Decimal("0.000"),
    tax_percentage: Decimal = Decimal("0.000"),
    sourcing_request: SourcingRequest | None = None,
    supplier_offer: SupplierOffer | None = None,
    created_by=None,
    notes: str = "",
    items: list[dict] | None = None,) -> CostBreakdown:
    """
    Validates tenant boundaries, supplier offer eligibility, and currency rates,
    then creates a CostBreakdown with optional CostItems and computes all totals.
    """
    if created_by is not None:
        is_member = Membership.objects.filter(organization=organization,user=created_by,user__is_active=True,is_active=True,).exists()
        if not is_member:
            raise ValidationError({"created_by": "Creator must be an active member of this organization."})

    norm_source = normalize_and_validate_currency(source_currency, "source_currency")
    norm_target = normalize_and_validate_currency(target_currency, "target_currency")

    if norm_source == norm_target and exchange_rate != RATE_ONE:
        raise ValidationError(
            {"exchange_rate": "Exchange rate must be 1.00000000 when source and target currencies match."})

    if sourcing_request is not None and sourcing_request.organization_id != organization.id:
        raise ValidationError({"sourcing_request": "Sourcing request must belong to this organization."})

    if supplier_offer is not None:
        if sourcing_request is None:raise ValidationError(
                {"sourcing_request": "Sourcing request must be specified when linking a supplier offer."})
        if supplier_offer.organization_id != organization.id:
            raise ValidationError({"supplier_offer": "Supplier offer must belong to this organization."})
        if supplier_offer.sourcing_request_id != sourcing_request.id:
            raise ValidationError({"supplier_offer": "Supplier offer does not belong to the selected sourcing request."})
        if supplier_offer.status != SupplierOffer.Status.SELECTED:
            raise ValidationError({"supplier_offer": "Cost breakdown can only reference a selected supplier offer."})
        if supplier_offer.currency != norm_source:
            raise ValidationError({"source_currency": f"Source currency must match the supplier offer currency ({supplier_offer.currency})."})
        if supplier_offer.available_quantity < quantity:
            raise ValidationError(
                {
                    "quantity": (
                        f"Costing quantity ({quantity}) exceeds offer available quantity "
                        f"({supplier_offer.available_quantity}).")})

    breakdown = CostBreakdown(
        organization=organization,
        sourcing_request=sourcing_request,
        supplier_offer=supplier_offer,
        created_by=created_by,
        title=title.strip(),
        source_currency=norm_source,
        target_currency=norm_target,
        exchange_rate=exchange_rate,
        quantity=quantity,
        base_unit_cost=base_unit_cost,
        pricing_method=pricing_method,
        pricing_percentage=pricing_percentage,
        tax_percentage=tax_percentage,
        notes=notes,)
    
    breakdown.full_clean()
    breakdown.save()

    for item_data in items or []:
        item_currency = normalize_and_validate_currency(item_data["currency"], "currency")
        item_rate = item_data["exchange_rate_to_target"]
        if item_currency == norm_target and item_rate != RATE_ONE:
            raise ValidationError({"items": f"Exchange rate must be 1.00000000 when item currency matches {norm_target}."})
        cost_item = CostItem(
            cost_breakdown=breakdown,
            cost_type=item_data.get("cost_type", CostItem.CostType.OTHER),
            description=item_data["description"].strip(),
            amount=item_data["amount"],
            currency=item_currency,
            exchange_rate_to_target=item_rate,)
        
        cost_item.full_clean()
        cost_item.save()

    return recalculate_cost_breakdown(breakdown)


@transaction.atomic
def add_cost_item(
    *,
    cost_breakdown: CostBreakdown,
    description: str,
    amount: Decimal,
    currency: str,
    exchange_rate_to_target: Decimal,
    cost_type: str = CostItem.CostType.OTHER,) -> CostBreakdown:
    """
    Atomically locks the parent CostBreakdown, adds a CostItem, and recalculates totals.
    """
    cost_breakdown = CostBreakdown.objects.select_for_update().get(pk=cost_breakdown.pk)
    norm_currency = normalize_and_validate_currency(currency, "currency")

    if norm_currency == cost_breakdown.target_currency and exchange_rate_to_target != RATE_ONE:
        raise ValidationError(
            {"exchange_rate_to_target": f"Exchange rate must be 1.00000000 when currency matches {cost_breakdown.target_currency}."})

    cost_item = CostItem(
        cost_breakdown=cost_breakdown,cost_type=cost_type,description=description.strip(),amount=amount, currency=norm_currency,exchange_rate_to_target=exchange_rate_to_target,)
    cost_item.full_clean()
    cost_item.save()

    return recalculate_cost_breakdown(cost_breakdown)


@transaction.atomic
def update_cost_item(
    *,
    cost_item: CostItem,
    description: str | None = None,
    amount: Decimal | None = None,
    currency: str | None = None,
    exchange_rate_to_target: Decimal | None = None,
    cost_type: str | None = None,) -> CostBreakdown:
    """
    Atomically locks the parent CostBreakdown, updates a CostItem, and recalculates totals.
    """
    breakdown = CostBreakdown.objects.select_for_update().get(pk=cost_item.cost_breakdown_id)
    cost_item = CostItem.objects.select_for_update().get(pk=cost_item.pk, cost_breakdown=breakdown)

    if description is not None:
        cost_item.description = description.strip()
    if amount is not None:
        cost_item.amount = amount
    if currency is not None:
        cost_item.currency = normalize_and_validate_currency(currency, "currency")
    if exchange_rate_to_target is not None:
        cost_item.exchange_rate_to_target = exchange_rate_to_target
    if cost_type is not None:
        cost_item.cost_type = cost_type

    if cost_item.currency == breakdown.target_currency and cost_item.exchange_rate_to_target != RATE_ONE:
        raise ValidationError({"exchange_rate_to_target": f"Exchange rate must be 1.00000000 when currency matches {breakdown.target_currency}."})

    cost_item.full_clean()
    cost_item.save()

    return recalculate_cost_breakdown(breakdown)


@transaction.atomic
def remove_cost_item(*, cost_item: CostItem) -> CostBreakdown:
    """
    Atomically locks the parent CostBreakdown, deletes a CostItem, and recalculates totals.
    """
    breakdown = CostBreakdown.objects.select_for_update().get(pk=cost_item.cost_breakdown_id)
    locked_item = CostItem.objects.select_for_update().get(pk=cost_item.pk,cost_breakdown=breakdown,)
    locked_item.delete()
    return recalculate_cost_breakdown(breakdown)