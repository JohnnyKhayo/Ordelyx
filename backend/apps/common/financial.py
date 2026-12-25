from decimal import ROUND_HALF_UP, Decimal
from django.core.exceptions import ValidationError

try:
    import pycountry
    ISO_4217_CURRENCIES = frozenset(c.alpha_3 for c in pycountry.currencies)
except ImportError:
    ISO_4217_CURRENCIES = frozenset({
        "AED", "AFN", "ALL", "AMD", "ANG", "AOA", "ARS", "AUD", "AWG", "AZN",
        "BAM", "BBD", "BDT", "BGN", "BHD", "BIF", "BMD", "BND", "BOB", "BRL",
        "BSD", "BTN", "BWP", "BYN", "BZD", "CAD", "CDF", "CHF", "CLP", "CNY",
        "COP", "CRC", "CUP", "CVE", "CZK", "DJF", "DKK", "DOP", "DZD", "EGP",
        "ERN", "ETB", "EUR", "FJD", "FKP", "GBP", "GEL", "GHS", "GIP", "GMD",
        "GNF", "GTQ", "GYD", "HKD", "HNL", "HTG", "HUF", "IDR", "ILS", "INR",
        "IQD", "IRR", "ISK", "JMD", "JOD", "JPY", "KES", "KGS", "KHR", "KMF",
        "KPW", "KRW", "KWD", "KYD", "KZT", "LAK", "LBP", "LKR", "LRD", "LSL",
        "LYD", "MAD", "MDL", "MGA", "MKD", "MMK", "MNT", "MOP", "MRU", "MUR",
        "MVR", "MWK", "MXN", "MYR", "MZN", "NAD", "NGN", "NIO", "NOK", "NPR",
        "NZD", "OMR", "PAB", "PEN", "PGK", "PHP", "PKR", "PLN", "PYG", "QAR",
        "RON", "RSD", "RUB", "RWF", "SAR", "SBD", "SCR", "SDG", "SEK", "SGD",
        "SHP", "SLE", "SOS", "SRD", "SSP", "STN", "SVC", "SYP", "SZL", "THB",
        "TJS", "TMT", "TND", "TOP", "TRY", "TTD", "TWD", "TZS", "UAH", "UGX",
        "USD", "UYU", "UZS", "VES", "VND", "VUV", "WST", "XAF", "XCD", "XOF",
        "XPF", "YER", "ZAR", "ZMW", "ZWL",})

MONEY_PLACES = Decimal("0.01")
UNIT_PLACES = Decimal("0.0001")


def normalize_and_validate_currency(code: str, field_name: str = "currency") -> str:
    if not code or not isinstance(code, str):
        raise ValidationError({field_name: "Currency code is required."})
    cleaned = code.strip().upper()
    if cleaned not in ISO_4217_CURRENCIES:
        raise ValidationError({field_name: f"'{cleaned}' is not a valid ISO 4217 currency code."})
    return cleaned

def quantize_money(value: Decimal) -> Decimal:
    return value.quantize(MONEY_PLACES, rounding=ROUND_HALF_UP)

def quantize_unit_price(value: Decimal) -> Decimal:
    return value.quantize(UNIT_PLACES, rounding=ROUND_HALF_UP)