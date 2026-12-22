from rest_framework.routers import DefaultRouter

from apps.sourcing.views import (CustomerEnquiryViewSet,SourcingRequestViewSet,SupplierOfferViewSet,)


app_name = "sourcing"

router = DefaultRouter()

# Customer enquiries
router.register(r"(?P<slug>[-a-zA-Z0-9_]+)/enquiries",CustomerEnquiryViewSet,basename="enquiry",)

# Sourcing requests
router.register(r"(?P<slug>[-a-zA-Z0-9_]+)/sourcing-requests",SourcingRequestViewSet,basename="sourcing-request",)

# Supplier offers
router.register(r"(?P<slug>[-a-zA-Z0-9_]+)/supplier-offers",SupplierOfferViewSet,basename="supplier-offer")

urlpatterns = router.urls