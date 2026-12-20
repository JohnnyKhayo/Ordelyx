from django.db import models

from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.common.models import TimeStampedModel
from apps.common.validators import normalize_email
from apps.organizations.models import Organization

# Create your models here.
class BasePartner(TimeStampedModel):
    """
    Abstract base model for organization-scoped business partners
    (Suppliers and Customers).
    """

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="%(class)ss",)
    
    name = models.CharField(_("business name"), max_length=255)
    contact_person = models.CharField(_("contact person"), max_length=255, blank=True)
    email = models.EmailField(_("email address"), blank=True)
    phone = models.CharField(_("phone number"), max_length=50, blank=True)
    website = models.URLField(_("website"), blank=True)
    address = models.TextField(_("address"), blank=True)
    tax_id = models.CharField(_("tax / VAT / PIN ID"), max_length=100, blank=True)
    notes = models.TextField(_("notes"), blank=True)
    is_active = models.BooleanField(_("active"), default=True)

    class Meta:
        abstract = True
        ordering = ["name"]

    def save(self, *args, **kwargs):
        self.email = normalize_email(self.email)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.organization.name})"


class Supplier(BasePartner):
    """
    External business or vendor that supplies products,
    components, parts, or other goods to an organization.
    """

    class Meta:
        verbose_name = _("supplier")
        verbose_name_plural = _("suppliers")
        ordering = ["name"]
        indexes = [
            models.Index(
                fields=["organization", "is_active"],
                name="supplier_org_active_idx",),
            models.Index(
                fields=["organization", "name"],
                name="supplier_org_name_idx",),]


class Customer(BasePartner):
    """
    External business or client that purchases products
    or receives quotations from an organization.
    """

    class Meta:
        verbose_name = _("customer")
        verbose_name_plural = _("customers")
        ordering = ["name"]
        indexes = [
            models.Index(fields=["organization", "is_active"], name="customer_org_active_idx",),
            models.Index(fields=["organization", "name"], name="customer_org_name_idx",),
        ]