"""One phone format everywhere: +<country code><number> (E.164). Numbers typed without a country code are Sierra Leone numbers."""
import re

from rest_framework import serializers

DEFAULT_CODE = "232"


def normalize_phone(value: str) -> str:
    raw = (value or "").strip()
    if not raw:
        return ""
    v = re.sub(r"[\s().\-]", "", raw)
    if v.startswith("00"):
        v = "+" + v[2:]
    plus = v.startswith("+")
    digits = v[1:] if plus else v
    if not digits.isdigit():
        raise serializers.ValidationError("Enter a valid phone number.")
    if plus:
        ok = 8 <= len(digits) <= 15
    else:
        digits = digits.lstrip("0")
        if digits.startswith(DEFAULT_CODE) and len(digits) >= 11:
            ok = len(digits) <= 15
        else:
            ok = 6 <= len(digits) <= 10
            digits = DEFAULT_CODE + digits
    if not ok:
        raise serializers.ValidationError("Enter a valid phone number with its country code.")
    return "+" + digits


class PhoneField(serializers.CharField):
    def __init__(self, **kw):
        kw.setdefault("max_length", 30)
        super().__init__(**kw)

    def to_internal_value(self, data):
        return normalize_phone(super().to_internal_value(data))
