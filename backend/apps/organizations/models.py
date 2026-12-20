import uuid

from django.conf import settings
from django.db import models
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _


class Organization(models.Model):
    """
    A business workspace / tenant in Ordelyx.
    """
    RESERVED_SLUGS = {"admin", "api", "auth", "login", "logout", "register","settings","new","create","dashboard",}

    name = models.CharField(_("name"), max_length=255)
    slug = models.SlugField(_("slug"), unique=True, max_length=255, blank=True,)
    is_active = models.BooleanField(_("active"), default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("organization")
        verbose_name_plural = _("organizations")
        ordering = ["name"]

    def save(self, *args, **kwargs):
        if not self.slug:
            base_slug = slugify(self.name) or "organization"

            if base_slug in self.RESERVED_SLUGS:
                slug = f"{base_slug}-{uuid.uuid4().hex[:8]}"
            else:
                slug = base_slug

            while Organization.objects.filter(slug=slug).exists():
                slug = f"{base_slug}-{uuid.uuid4().hex[:8]}"

            self.slug = slug

        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class Membership(models.Model):
    """
    Links a user to an organization and defines their role
    within that organization.
    """

    class Role(models.TextChoices):
        OWNER = "owner", _("Owner")
        ADMIN = "admin", _("Administrator")
        STAFF = "staff", _("Staff")

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="memberships",)

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="memberships",)
    role = models.CharField(_("role"), max_length=20,choices=Role.choices, default=Role.STAFF,)
    is_active = models.BooleanField(_("active"), default=True)
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("membership")
        verbose_name_plural = _("memberships")
        ordering = ["-joined_at"]

        constraints = [
            models.UniqueConstraint(
                fields=["user", "organization"],
                name="unique_user_organization_membership",
            )
        ]

    def __str__(self):
        return f"{self.user.email} -> {self.organization.name} ({self.role})"