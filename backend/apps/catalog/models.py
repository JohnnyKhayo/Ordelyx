from django.db import models

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils.translation import gettext_lazy as _

from apps.common.models import TimeStampedModel
from apps.organizations.models import Organization

# Create your models here.
class ProductCategory(TimeStampedModel):
    """
    Organization-scoped classification for products and industrial parts.
    """

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="product_categories", verbose_name=_("organization"),)
    name = models.CharField(_("category name"), max_length=150,)
    description = models.TextField( _("description"), blank=True,)
    is_active = models.BooleanField( _("active"), default=True,)

    class Meta:
        verbose_name = _("product category")
        verbose_name_plural = _("product categories")
        ordering = ["name"]

        constraints = [models.UniqueConstraint(Lower("name"), "organization", name="unique_category_name_per_org",),]

        indexes = [
            models.Index(fields=["organization", "is_active"], name="category_org_active_idx",),
            models.Index(fields=["organization", "name"], name="category_org_name_idx",),
        ]

    def __str__(self):
        return f"{self.name} ({self.organization.name})"


class Product(TimeStampedModel):
    """
    Organization-scoped product or industrial part catalogue record.

    This model stores product information and specifications.
    It does not represent warehouse stock or inventory quantities.
    """

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="products", verbose_name=_("organization"),)
    category = models.ForeignKey(ProductCategory,on_delete=models.SET_NULL, null=True,blank=True, related_name="products", verbose_name=_("category"),)
    sku = models.CharField(_("SKU / part number"), max_length=100, blank=True, help_text=_("Manufacturer part number or internal SKU."),)
    name = models.CharField(_("product / part name"), max_length=255,)
    description = models.TextField(_("description"), blank=True,)
    specifications = models.TextField(_("technical specifications"), blank=True,help_text=_(
            "Technical details such as dimensions, voltage, "
            "material grade, or compatibility."),)

    unit_of_measure = models.CharField(_("unit of measure"), max_length=50, default="pcs", help_text=_("Examples: pcs, set, box, kg, meter, liter."),)
    is_active = models.BooleanField(_("active"),default=True,)

    class Meta:
        verbose_name = _("product")
        verbose_name_plural = _("products")
        ordering = ["name"]

        constraints = [models.UniqueConstraint(fields=["organization", "sku"], condition=~Q(sku=""), name="unique_product_sku_per_org",),]

        indexes = [
            models.Index(fields=["organization", "is_active"], name="product_org_active_idx",),
            models.Index(fields=["organization", "name"], name="product_org_name_idx",),
            models.Index(fields=["organization", "sku"], name="product_org_sku_idx",),
        ]

    def clean(self):
        """
        Ensure the selected category belongs to the same organization.
        """
        super().clean()

        if (
            self.category_id
            and self.organization_id
            and self.category.organization_id != self.organization_id):

            raise ValidationError({"category": _("The selected category must belong to the same organization.")})

    def __str__(self):
        label = f"[{self.sku}] {self.name}" if self.sku else self.name
        return f"{label} ({self.organization.name})"