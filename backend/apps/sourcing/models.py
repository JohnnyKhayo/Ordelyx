from django.db import models, transaction
import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, RegexValidator
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from apps.catalog.models import Product
from apps.common.models import TimeStampedModel
from apps.organizations.models import Organization
from apps.partners.models import Customer, Supplier

# Create your models here.
def _generate_reference(prefix: str) -> str:
    """
    Generates a collision-resistant reference code (e.g. ENQ-A1B2C3D4E5F6).
    """
    return f"{prefix}-{uuid.uuid4().hex[:12].upper()}"


CURRENCY_VALIDATOR = RegexValidator(regex=r"^[A-Z]{3}$",message=_("Currency must be a 3-letter uppercase ISO code (e.g., KES, USD, EUR)."),)


class CustomerEnquiry(TimeStampedModel):
    """
    Records a customer's commercial request for a product or industrial part
    before or during supplier sourcing.
    """

    class Status(models.TextChoices):
        NEW = "new", _("New")
        IN_SOURCING = "in_sourcing", _("In Sourcing")
        QUOTED = "quoted", _("Quoted")
        CLOSED = "closed", _("Closed")
        CANCELLED = "cancelled", _("Cancelled")

    organization = models.ForeignKey(Organization,on_delete=models.CASCADE,related_name="customer_enquiries",)
    customer = models.ForeignKey(Customer,on_delete=models.PROTECT,related_name="enquiries",)
    product = models.ForeignKey(Product, on_delete=models.SET_NULL,null=True,blank=True,related_name="enquiries",)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.SET_NULL,null=True, blank=True,related_name="created_enquiries",)
    reference = models.CharField(_("enquiry reference"),max_length=32,blank=True,)
    part_name = models.CharField(_("requested part / product"),max_length=255,)
    part_number = models.CharField(_("part number / SKU"),max_length=100,blank=True,)
    specifications = models.TextField(_("technical specifications"),blank=True,)
    quantity = models.DecimalField(_("requested quantity"),max_digits=12,decimal_places=2,validators=[MinValueValidator(Decimal("0.01"))],)
    unit_of_measure = models.CharField(_("unit of measure"),max_length=50,default="pcs",)
    needed_by = models.DateField(_("needed by date"),null=True,blank=True,)
    status = models.CharField(_("status"),max_length=20,choices=Status.choices,default=Status.NEW,)
    notes = models.TextField(_("notes"),blank=True,)

    class Meta:
        verbose_name = _("customer enquiry")
        verbose_name_plural = _("customer enquiries")
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["organization", "status"],name="enquiry_org_status_idx",),
            models.Index(fields=["organization", "customer"],name="enquiry_org_customer_idx",),]
        constraints = [
            models.UniqueConstraint(fields=["organization", "reference"],name="unique_enquiry_reference_per_org",),
            models.CheckConstraint(condition=Q(quantity__gt=Decimal("0.00")),name="enquiry_quantity_positive",),]

    def clean(self):
        super().clean()
        errors = {}

        if self.customer_id and self.organization_id:
            if self.customer.organization_id != self.organization_id:
                errors["customer"] = "Customer must belong to the same organization."

        if self.product_id and self.organization_id:
            if self.product.organization_id != self.organization_id:
                errors["product"] = "Product must belong to the same organization."

        if self.created_by_id and self.organization_id:
            from apps.organizations.models import Membership

            is_member = Membership.objects.filter(organization_id=self.organization_id, user_id=self.created_by_id,is_active=True,).exists()
            if not is_member:
                errors["created_by"] = "Creator must be an active member of this organization."

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = _generate_reference("ENQ")
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.reference} - {self.part_name}"


class SourcingRequest(TimeStampedModel):
    """
    Tracks operational procurement work to source a part from suppliers.
    Supports both enquiry-driven sourcing and internal stock/catalog sourcing.
    """

    class Status(models.TextChoices):
        OPEN = "open", _("Open")
        OFFERS_RECEIVED = "offers_received", _("Offers Received")
        SELECTED = "selected", _("Supplier Selected")
        CLOSED = "closed", _("Closed")
        CANCELLED = "cancelled", _("Cancelled")

    organization = models.ForeignKey(Organization,on_delete=models.CASCADE,related_name="sourcing_requests",)
    enquiry = models.ForeignKey(CustomerEnquiry,on_delete=models.PROTECT,null=True,blank=True,related_name="sourcing_requests",)
    product = models.ForeignKey(Product,on_delete=models.SET_NULL,null=True,blank=True,related_name="sourcing_requests",)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.SET_NULL,null=True,blank=True,related_name="created_sourcing_requests",)
    assigned_to = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.SET_NULL,null=True,blank=True,related_name="assigned_sourcing_requests",)
    reference = models.CharField(_("sourcing reference"),max_length=32,blank=True,)
    part_name = models.CharField(_("part / product name"),max_length=255,)
    part_number = models.CharField(_("part number / SKU"),max_length=100,blank=True,)
    specifications = models.TextField(_("technical specifications"),blank=True,)
    quantity = models.DecimalField(_("required quantity"),max_digits=12,decimal_places=2,validators=[MinValueValidator(Decimal("0.01"))],)
    unit_of_measure = models.CharField(_("unit of measure"),max_length=50,default="pcs",)
    target_date = models.DateField(_("target sourcing date"),null=True,blank=True,)
    status = models.CharField(_("status"),max_length=20,choices=Status.choices,default=Status.OPEN,)
    notes = models.TextField(_("notes"),blank=True,)

    class Meta:
        verbose_name = _("sourcing request")
        verbose_name_plural = _("sourcing requests")
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["organization", "status"],name="sourcing_org_status_idx",),]
        constraints = [
            models.UniqueConstraint(fields=["organization", "reference"],name="unique_sourcing_reference_per_org",),
            models.CheckConstraint(condition=Q(quantity__gt=Decimal("0.00")),name="sourcing_quantity_positive",),]

    def clean(self):
        super().clean()
        errors = {}

        if self.enquiry_id and self.organization_id:
            if self.enquiry.organization_id != self.organization_id:
                errors["enquiry"] = "Enquiry must belong to the same organization."

        if self.product_id and self.organization_id:
            if self.product.organization_id != self.organization_id:
                errors["product"] = "Product must belong to the same organization."

        if self.created_by_id and self.organization_id:
            from apps.organizations.models import Membership

            is_member = Membership.objects.filter(organization_id=self.organization_id,user_id=self.created_by_id,is_active=True,).exists()
            if not is_member:
                errors["created_by"] = "Creator must be an active member of this organization."

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = _generate_reference("SRC")
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.reference} - {self.part_name}"


class SupplierOffer(TimeStampedModel):
    """
    A supplier's commercial quote/offer against a SourcingRequest.
    Multiple offers per supplier are permitted to preserve revision history.
    """

    class Status(models.TextChoices):
        SUBMITTED = "submitted", _("Submitted")
        SHORTLISTED = "shortlisted", _("Shortlisted")
        SELECTED = "selected", _("Selected")
        REJECTED = "rejected", _("Rejected")
        SUPERSEDED = "superseded", _("Superseded")

    organization = models.ForeignKey(Organization,on_delete=models.CASCADE,related_name="supplier_offers",)
    sourcing_request = models.ForeignKey(SourcingRequest,on_delete=models.PROTECT,related_name="offers",)
    supplier = models.ForeignKey(Supplier,on_delete=models.PROTECT,related_name="offers",)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.SET_NULL,null=True,blank=True,related_name="created_supplier_offers",)
    item_description = models.CharField(_("offered item description"),max_length=255,blank=True,)
    unit_price = models.DecimalField(_("unit purchase price"),max_digits=14,decimal_places=2,validators=[MinValueValidator(Decimal("0.00"))],)
    currency = models.CharField(_("currency code"),max_length=3,default="KES",validators=[CURRENCY_VALIDATOR],)
    available_quantity = models.DecimalField(_("available quantity"),max_digits=12,decimal_places=2,validators=[MinValueValidator(Decimal("0.01"))],)
    lead_time_days = models.PositiveIntegerField(_("delivery lead time (days)"),null=True,blank=True,)
    valid_until = models.DateField(_("offer valid until"),null=True,blank=True,)
    commercial_terms = models.TextField(_("commercial & delivery terms"),blank=True,)
    status = models.CharField( _("status"),max_length=20,choices=Status.choices,default=Status.SUBMITTED,)
    notes = models.TextField(_("notes"),blank=True,)

    class Meta:
        verbose_name = _("supplier offer")
        verbose_name_plural = _("supplier offers")
        ordering = ["unit_price", "lead_time_days", "-created_at"]
        indexes = [models.Index(fields=["organization", "sourcing_request"],name="offer_org_request_idx",),
            models.Index(fields=["organization", "status"],name="offer_org_status_idx",),]
        constraints = [models.UniqueConstraint(fields=["sourcing_request"],condition=Q(status="selected"),name="unique_selected_offer_per_request",),
            models.CheckConstraint(condition=Q(unit_price__gte=Decimal("0.00")),name="offer_unit_price_non_negative",),
            models.CheckConstraint(condition=Q(available_quantity__gt=Decimal("0.00")),name="offer_available_quantity_positive",),]

    def clean(self):
        super().clean()
        errors = {}

        if self.sourcing_request_id and self.organization_id:
            if self.sourcing_request.organization_id != self.organization_id:
                errors["sourcing_request"] = ("Sourcing request must belong to the same organization.")

        if self.supplier_id and self.organization_id:
            if self.supplier.organization_id != self.organization_id:
                errors["supplier"] = "Supplier must belong to the same organization."

        if self.created_by_id and self.organization_id:
            from apps.organizations.models import Membership

            is_member = Membership.objects.filter(organization_id=self.organization_id,user_id=self.created_by_id,is_active=True,).exists()
            if not is_member:
                errors["created_by"] = ("The person recording this offer must be an active member of this organization.")

        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.supplier.name} - {self.unit_price} {self.currency}"