import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from apps.catalog.models import Product
from apps.common.models import TimeStampedModel
from apps.organizations.models import Organization
from apps.partners.models import Customer
from apps.sourcing.models import CustomerEnquiry, SourcingRequest, SupplierOffer

# Create your models here.

# Shared currency configuration
CURRENCY_VALIDATOR = RegexValidator(regex=r"^[A-Z]{3}$",message=_(
        "Use a three-letter uppercase currency code, "
        "such as USD, EUR, GBP or KES."),)

def generate_quotation_reference():
    """
    Generate a globally unique quotation reference.

    Revisions must reuse the original reference and increment
    the version number in the quotation service.
    """
    return f"QUO-{uuid.uuid4().hex.upper()}"

# 1. Cost breakdown

class CostBreakdown(TimeStampedModel):
    """
    Stores a snapshot of the acquisition cost and pricing assumptions
    used to prepare a customer quotation.

    Supplier acquisition costs are stored in source_currency.
    The final costing and recommended prices are stored in target_currency.

    Calculations are performed by the costing service, not by model save().
    """

    class PricingMethod(models.TextChoices):
        MARKUP = "markup", _("Markup on cost")
        MARGIN = "margin", _("Target gross margin")

    organization = models.ForeignKey(Organization,on_delete=models.CASCADE,related_name="cost_breakdowns",)
    sourcing_request = models.ForeignKey(SourcingRequest,on_delete=models.PROTECT,null=True,blank=True,related_name="cost_breakdowns",)
    supplier_offer = models.ForeignKey(SupplierOffer,on_delete=models.PROTECT,null=True,blank=True,related_name="cost_breakdowns",)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.SET_NULL,null=True,blank=True,related_name="created_cost_breakdowns",)
    title = models.CharField(max_length=255,)

    # Supplier acquisition currency and quotation currency.
    source_currency = models.CharField(max_length=3,validators=[CURRENCY_VALIDATOR],)
    target_currency = models.CharField(max_length=3,validators=[CURRENCY_VALIDATOR],)

    # Rate means: 1 source currency unit = X target currency units.
    exchange_rate = models.DecimalField(max_digits=20,decimal_places=8,validators=[MinValueValidator(Decimal("0.00000001")),],)
    quantity = models.DecimalField(max_digits=14,decimal_places=3,validators=[MinValueValidator(Decimal("0.001")),],)

    # Supplier unit cost, expressed in source_currency.
    base_unit_cost = models.DecimalField(max_digits=16,decimal_places=4,validators=[MinValueValidator(Decimal("0.00")),],)
    pricing_method = models.CharField(max_length=16,choices=PricingMethod.choices,default=PricingMethod.MARKUP,)

    # Markup percentage or target gross margin percentage.
    pricing_percentage = models.DecimalField(max_digits=7,decimal_places=3,default=Decimal("0.000"),
        validators=[MinValueValidator(Decimal("0.00")),],)

    tax_percentage = models.DecimalField(max_digits=7,decimal_places=3,default=Decimal("0.000"),
        validators=[MinValueValidator(Decimal("0.00")),],)

    # All summary amounts below are expressed in target_currency.
    total_additional_costs = models.DecimalField(max_digits=16,decimal_places=2,default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00")),],)

    total_landed_cost = models.DecimalField(max_digits=16,decimal_places=2,default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00")),],)

    unit_landed_cost = models.DecimalField(max_digits=16,decimal_places=4,default=Decimal("0.0000"),
        validators=[MinValueValidator(Decimal("0.00")),],)

    recommended_unit_price = models.DecimalField(max_digits=16,decimal_places=4,default=Decimal("0.0000"),
        validators=[MinValueValidator(Decimal("0.00")),],)

    recommended_total_price = models.DecimalField(max_digits=16,decimal_places=2,default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00")),],)

    notes = models.TextField(blank=True,)

    class Meta:
        verbose_name = _("cost breakdown")
        verbose_name_plural = _("cost breakdowns")
        ordering = ["-created_at"]

        indexes = [
            models.Index(fields=["organization", "created_at"],name="cost_org_created_idx",),
            models.Index(fields=["organization", "source_currency", "target_currency"],name="cost_org_currency_idx",),]

        constraints = [
            models.CheckConstraint(condition=Q(quantity__gt=Decimal("0.000")),name="cost_quantity_positive",),
            models.CheckConstraint(
                condition=Q(exchange_rate__gt=Decimal("0.00000000")),name="cost_exchange_rate_positive",),
            models.CheckConstraint(condition=Q(base_unit_cost__gte=Decimal("0.00")),name="cost_base_nonnegative",),
            models.CheckConstraint(condition=Q(pricing_percentage__gte=Decimal("0.000")),name="cost_pricing_nonnegative",),
            models.CheckConstraint(condition=Q(tax_percentage__gte=Decimal("0.000")),name="cost_tax_nonnegative",),
            models.CheckConstraint(
                condition=(
                    Q(pricing_method="markup")
                    | (
                        Q(pricing_method="margin")
                        & Q(pricing_percentage__lt=Decimal("100.000")))),
                name="cost_margin_below_100",),
            models.CheckConstraint(condition=Q(total_additional_costs__gte=Decimal("0.00")),name="cost_additional_nonnegative",),
            models.CheckConstraint(condition=Q(total_landed_cost__gte=Decimal("0.00")),name="cost_landed_nonnegative",),
        ]

    def clean(self):
        super().clean()
        errors = {}

        if self.sourcing_request_id and self.organization_id:
            if (
                self.sourcing_request.organization_id
                != self.organization_id):
                errors["sourcing_request"] = ("Sourcing request must belong to the same organization.")

        if self.supplier_offer_id and self.organization_id:
            if self.supplier_offer.organization_id != self.organization_id:
                errors["supplier_offer"] = ("Supplier offer must belong to the same organization.")

        if self.supplier_offer_id and self.sourcing_request_id:
            if (
                self.supplier_offer.sourcing_request_id
                != self.sourcing_request_id):
                errors["supplier_offer"] = ( "Supplier offer must belong to the selected sourcing request.")

        if self.supplier_offer_id and self.source_currency:
            if self.supplier_offer.currency != self.source_currency:
                errors["source_currency"] = ("Source currency must match the supplier offer currency.")

        if (
            self.source_currency
            and self.target_currency
            and self.source_currency == self.target_currency
            and self.exchange_rate is not None
            and self.exchange_rate != Decimal("1.00000000")):
            errors["exchange_rate"] = ("Exchange rate must be 1 when source and target currencies match.")

        if (
            self.pricing_method == self.PricingMethod.MARGIN
            and self.pricing_percentage >= Decimal("100.000")):
            errors["pricing_percentage"] = ("Target gross margin must be below 100%.")

        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return (
            f"{self.title} "
            f"({self.target_currency} {self.recommended_total_price})")


# 2. Additional landed cost items

class CostItem(TimeStampedModel):
    """
    One additional cost in a landed-cost calculation.

    Each item records its own currency and exchange-rate snapshot.
    This supports costs invoiced in currencies different from the
    supplier's acquisition currency.
    """

    class CostType(models.TextChoices):
        FREIGHT = "freight", _("Freight and shipping")
        CUSTOMS = "customs", _("Customs and duties")
        HANDLING = "handling", _("Handling and packaging")
        INSURANCE = "insurance", _("Insurance")
        STORAGE = "storage", _("Storage")
        OTHER = "other", _("Other expense")

    cost_breakdown = models.ForeignKey(CostBreakdown,on_delete=models.CASCADE, related_name="items",)
    cost_type = models.CharField(max_length=20,choices=CostType.choices,default=CostType.OTHER,)
    description = models.CharField(max_length=255,)
    amount = models.DecimalField(max_digits=16,decimal_places=2,validators=[MinValueValidator(Decimal("0.00")),],)
    currency = models.CharField(max_length=3,validators=[CURRENCY_VALIDATOR],)

    # Rate means: 1 item currency unit = X target currency units.
    exchange_rate_to_target = models.DecimalField(max_digits=20,decimal_places=8,
        validators=[MinValueValidator(Decimal("0.00000001")),],)

    class Meta:
        verbose_name = _("cost item")
        verbose_name_plural = _("cost items")
        ordering = ["id"]

        constraints = [
            models.CheckConstraint(condition=Q(amount__gte=Decimal("0.00")),name="cost_item_amount_nonnegative",),
            models.CheckConstraint(condition=Q(exchange_rate_to_target__gt=Decimal("0.00000000")),name="cost_item_rate_positive",),]

        indexes = [models.Index(fields=["cost_breakdown", "cost_type"],name="cost_item_type_idx",),]

    def clean(self):
        super().clean()

        if (
            self.cost_breakdown_id
            and self.currency
            and self.exchange_rate_to_target is not None
            and self.currency == self.cost_breakdown.target_currency
            and self.exchange_rate_to_target != Decimal("1.00000000")):

            raise ValidationError({"exchange_rate_to_target": (
                    "Exchange rate must be 1 when the item currency "
                    "matches the costing target currency.")})

    def __str__(self):
        return f"{self.description}: {self.currency} {self.amount}"


# 3. Customer quotations

class Quotation(TimeStampedModel):
    """
    Customer-facing commercial quotation.

    Revisions retain the same reference and increment the version.
    Issued quotation values are treated as historical snapshots.
    Changes to an issued quotation must be made through a revision
    service rather than silently overwriting the original.
    """

    class Status(models.TextChoices):
        DRAFT = "draft", _("Draft")
        PENDING_APPROVAL = "pending_approval", _("Pending approval")
        APPROVED = "approved", _("Approved")
        SENT = "sent", _("Sent to customer")
        ACCEPTED = "accepted", _("Accepted")
        REJECTED = "rejected", _("Rejected")
        EXPIRED = "expired", _("Expired")
        CANCELLED = "cancelled", _("Cancelled")
        SUPERSEDED = "superseded", _("Superseded by revision")

    organization = models.ForeignKey(Organization,on_delete=models.CASCADE,related_name="quotations",)
    customer = models.ForeignKey(Customer,on_delete=models.PROTECT,related_name="quotations",)
    enquiry = models.ForeignKey(CustomerEnquiry,on_delete=models.PROTECT,null=True,blank=True,related_name="quotations",)
    cost_breakdown = models.ForeignKey(CostBreakdown,on_delete=models.PROTECT,null=True,blank=True,related_name="quotations",)

    # A revision points to the quotation it replaces.
    # OneToOne prevents multiple direct successors to the same version.
    previous_version = models.OneToOneField("self",on_delete=models.PROTECT,null=True,blank=True,related_name="next_version",)
    version = models.PositiveIntegerField(default=1,validators=[MinValueValidator(1)],)

    # Same reference across all versions of the same quotation.
    reference = models.CharField(max_length=36,default=generate_quotation_reference,editable=False,)
    currency = models.CharField(max_length=3,validators=[CURRENCY_VALIDATOR],)
    subtotal_amount = models.DecimalField(max_digits=16,decimal_places=2,default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],)

    tax_amount = models.DecimalField(max_digits=16,decimal_places=2,default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],)

    total_amount = models.DecimalField(max_digits=16,decimal_places=2,default=Decimal("0.00"),validators=[MinValueValidator(Decimal("0.00"))],)
    valid_until = models.DateField(null=True,blank=True,)
    payment_terms = models.TextField(blank=True,)
    delivery_terms = models.TextField(blank=True,)
    notes = models.TextField(blank=True,)
    status = models.CharField(max_length=20,choices=Status.choices,default=Status.DRAFT,)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.SET_NULL,null=True,blank=True,related_name="created_quotations",)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,on_delete=models.SET_NULL, null=True,blank=True,related_name="approved_quotations",)

    approved_at = models.DateTimeField(null=True,blank=True,)
    sent_at = models.DateTimeField(null=True,blank=True,)
    responded_at = models.DateTimeField(null=True,blank=True,)

    class Meta:
        verbose_name = _("quotation")
        verbose_name_plural = _("quotations")
        ordering = ["-created_at"]

        indexes = [
            models.Index(fields=["organization", "status"],name="quote_org_status_idx",),
            models.Index(fields=["organization", "customer"],name="quote_org_customer_idx",),
            models.Index(fields=["organization", "reference"],name="quote_org_reference_idx",),]

        constraints = [
            models.UniqueConstraint(fields=["organization", "reference", "version"],name="unique_quote_ref_version",),
            models.CheckConstraint(condition=Q(version__gte=1),name="quote_version_positive",),
            models.CheckConstraint(condition=Q(subtotal_amount__gte=Decimal("0.00")),name="quote_subtotal_nonnegative",),
            models.CheckConstraint(condition=Q(tax_amount__gte=Decimal("0.00")),name="quote_tax_nonnegative",),
            models.CheckConstraint(condition=Q(total_amount__gte=Decimal("0.00")),name="quote_total_nonnegative",),
            models.CheckConstraint(condition=(
                    Q(approved_by__isnull=True, approved_at__isnull=True)
                    | Q(approved_by__isnull=False, approved_at__isnull=False)),name="quote_approval_fields_paired",),]

    def clean(self):
        super().clean()
        errors = {}

        if self.customer_id and self.organization_id:
            if self.customer.organization_id != self.organization_id:
                errors["customer"] = ("Customer must belong to the same organization.")

        if self.enquiry_id and self.organization_id:
            if self.enquiry.organization_id != self.organization_id:
                errors["enquiry"] = ("Enquiry must belong to the same organization.")
            elif self.customer_id and self.enquiry.customer_id != self.customer_id:
                errors["customer"] = ("Customer must match the customer on the enquiry.")

        if self.cost_breakdown_id and self.organization_id:
            if self.cost_breakdown.organization_id != self.organization_id:
                errors["cost_breakdown"] = ("Cost breakdown must belong to the same organization.")
            elif self.currency and self.cost_breakdown.target_currency != self.currency:
                errors["currency"] = ("Quotation currency must match the costing target currency.")

        if self.previous_version_id:
            previous = self.previous_version

            if previous.organization_id != self.organization_id:
                errors["previous_version"] = ("Previous quotation must belong to the same organization.")

            if previous.reference != self.reference:
                errors["reference"] = ("A quotation revision must retain its original reference.")

            if self.version != previous.version + 1:
                errors["version"] = ("A revision must increment the previous version by one.")

            if previous.customer_id != self.customer_id:
                errors["customer"] = ("A quotation revision must retain the same customer.")

        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.reference} v{self.version} - {self.customer.name}"


# 4. Quotation line items

class QuotationItem(TimeStampedModel):
    """
    A customer-facing quotation line.

    Product details are copied into snapshot fields so that later
    catalogue edits do not rewrite historical quotations.
    """

    quotation = models.ForeignKey(Quotation,on_delete=models.CASCADE,related_name="items",)
    product = models.ForeignKey(Product,on_delete=models.SET_NULL,null=True,blank=True,related_name="quotation_items",)
    part_name = models.CharField(max_length=255,)
    part_number = models.CharField(max_length=100,blank=True,)
    specifications = models.TextField(blank=True,)
    unit_of_measure = models.CharField(max_length=50,default="pcs",)
    quantity = models.DecimalField(max_digits=14,decimal_places=3,validators=[MinValueValidator(Decimal("0.001")),],)

    # Selling price excluding tax, in the quotation currency.
    unit_price = models.DecimalField(max_digits=16,decimal_places=4,
        validators=[MinValueValidator(Decimal("0.00")),],)

    tax_percentage = models.DecimalField(max_digits=7,decimal_places=3,default=Decimal("0.000"),
        validators=[MinValueValidator(Decimal("0.00")),],)

    line_subtotal = models.DecimalField(max_digits=16,decimal_places=2,default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00")),],)

    line_tax = models.DecimalField(max_digits=16,decimal_places=2,default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00")),],)

    line_total = models.DecimalField(max_digits=16,decimal_places=2,default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00")),],)

    class Meta:
        verbose_name = _("quotation item")
        verbose_name_plural = _("quotation items")
        ordering = ["id"]

        constraints = [
            models.CheckConstraint(condition=Q(quantity__gt=Decimal("0.000")),name="quote_item_quantity_positive",),
            models.CheckConstraint(condition=Q(unit_price__gte=Decimal("0.00")),name="quote_item_price_nonnegative",),
            models.CheckConstraint(condition=Q(tax_percentage__gte=Decimal("0.000")),name="quote_item_tax_nonnegative",),
            models.CheckConstraint(condition=Q(line_subtotal__gte=Decimal("0.00")),name="quote_item_subtotal_nonnegative",),
            models.CheckConstraint(condition=Q(line_tax__gte=Decimal("0.00")),name="quote_item_tax_amount_nonnegative",),
            models.CheckConstraint(condition=Q(line_total__gte=Decimal("0.00")),name="quote_item_total_nonnegative",),]

    def clean(self):
        super().clean()

        if self.product_id and self.quotation_id:
            if (
                self.product.organization_id
                != self.quotation.organization_id):
                raise ValidationError({"product": ("Product must belong to the quotation's organization.")})

    def __str__(self):
        return f"{self.part_name} x {self.quantity}"