from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import permissions, serializers
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.wallets.formatting import format_naira
from apps.wallets.services import daily_outflow_kobo, ensure_wallet

from .models import KYCProfile
from .services import KYC_ROLES, ensure_kyc_profile, next_tier_row, tier_row, upgrade_requirements


class MoneyValueSerializer(serializers.Serializer):
    kobo = serializers.IntegerField(allow_null=True)
    naira = serializers.CharField(allow_null=True)


class KYCLimitsSerializer(serializers.Serializer):
    daily_limit = MoneyValueSerializer(allow_null=True)
    max_balance = MoneyValueSerializer(allow_null=True)
    per_transaction_limit = MoneyValueSerializer(allow_null=True)


class KYCRequirementSerializer(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    met = serializers.BooleanField()


class NextTierSerializer(serializers.Serializer):
    tier = serializers.IntegerField()
    name = serializers.CharField()
    limits = KYCLimitsSerializer()
    requirements = KYCRequirementSerializer(many=True)
    missing = serializers.ListField(child=serializers.CharField())


class KYCStatusSerializer(serializers.Serializer):
    tier = serializers.IntegerField()
    tier_name = serializers.CharField()
    status = serializers.CharField()
    verification = serializers.DictField(child=serializers.BooleanField())
    limits = KYCLimitsSerializer()
    daily_outflow = MoneyValueSerializer()
    remaining_daily_limit = MoneyValueSerializer(allow_null=True)
    next_tier = NextTierSerializer(allow_null=True)


def _money(kobo):
    return None if kobo is None else {"kobo": kobo, "naira": format_naira(kobo)}


def _limits(row):
    return {
        "daily_limit": _money(row["daily_limit"]),
        "max_balance": _money(row["max_balance"]),
        "per_transaction_limit": _money(row["per_transaction_limit"]),
    }  # null = unlimited


class KYCStatusView(APIView):
    """GET /api/v1/kyc/status/: the caller's tier, limits, usage today, and what is needed for the next tier."""

    permission_classes = [permissions.IsAuthenticated]

    @extend_schema(responses=KYCStatusSerializer)
    def get(self, request):
        user = request.user
        if getattr(user, "role", "customer") not in KYC_ROLES:
            raise NotFound("KYC does not apply to this account.")
        profile = KYCProfile.objects.filter(user=user).first() or ensure_kyc_profile(user)
        row = tier_row(profile.current_tier_id)

        wallet = ensure_wallet(user)
        outflow = daily_outflow_kobo(wallet, timezone.now())
        remaining = None if row["daily_limit"] is None else max(0, row["daily_limit"] - outflow)

        nxt = next_tier_row(row["level"])
        upgrade = None
        if nxt:
            reqs = upgrade_requirements(profile, nxt)
            upgrade = {
                "tier": nxt["level"],
                "name": nxt["name"],
                "limits": _limits(nxt),
                "requirements": reqs,
                "missing": [r["code"] for r in reqs if not r["met"]],
            }
        return Response(
            {
                "tier": row["level"],
                "tier_name": row["name"],
                "status": profile.status,
                "verification": {
                    "bvn_verified": profile.bvn_verified,
                    "nin_verified": profile.nin_verified,
                    "address_verified": profile.address_verified,
                    "id_document_verified": profile.id_document_verified,
                },
                "limits": _limits(row),
                "daily_outflow": _money(outflow),
                "remaining_daily_limit": _money(remaining),
                "next_tier": upgrade,  # null at the highest tier
            }
        )
