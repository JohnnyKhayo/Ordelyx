from rest_framework.routers import DefaultRouter
from apps.quotations.views import (CostBreakdownViewSet,QuotationViewSet,)


app_name = "quotations"

router = DefaultRouter()

router.register(
    r"(?P<slug>[-a-zA-Z0-9_]+)/cost-breakdowns",CostBreakdownViewSet,basename="cost-breakdown",)

router.register(r"(?P<slug>[-a-zA-Z0-9_]+)/quotations",QuotationViewSet,basename="quotation",)

urlpatterns = router.urls