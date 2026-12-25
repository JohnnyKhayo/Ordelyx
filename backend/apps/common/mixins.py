from django.http import Http404
from django.shortcuts import get_object_or_404
from apps.organizations.models import Organization

class OrganizationScopedMixin:
    """
    Authenticates the request first, then resolves an active Organization
    from `<slug:slug>` in URL kwargs and attaches it to `request.organization`.
    """

    organization_lookup_url_kwarg = "slug"

    def get_organization(self) -> Organization:
        slug = self.kwargs.get(self.organization_lookup_url_kwarg)
        if not slug:
            raise Http404("Organization not found.")

        existing = getattr(self.request, "organization", None)
        if (
            existing is not None
            and getattr(existing, "slug", None) == slug
            and getattr(existing, "is_active", False)):

            return existing

        organization = get_object_or_404(Organization,slug=slug,is_active=True,)
        
        self.request.organization = organization
        return organization

    def initial(self, request, *args, **kwargs):
        if getattr(self, "swagger_fake_view", False):
            return super().initial(request, *args, **kwargs)

        # Authenticate before tenant lookup so anonymous requests receive 401
        # instead of probing whether a slug exists.
        self.perform_authentication(request)
        if request.user and request.user.is_authenticated and request.user.is_active:
            self.get_organization()

        return super().initial(request, *args, **kwargs)