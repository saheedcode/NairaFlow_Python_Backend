from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from .formatting import format_naira
from .models import Wallet
from .services import daily_outflow_kobo, get_limits, remaining_daily_limit


class WalletStatementLineSerializer(serializers.Serializer):
    date_lagos = serializers.DateField()
    reference = serializers.CharField()
    type = serializers.CharField()
    direction = serializers.ChoiceField(choices=("in", "out"))
    amount_kobo = serializers.IntegerField()
    amount_naira = serializers.CharField()
    balance_after_kobo = serializers.IntegerField()
    balance_after_naira = serializers.CharField()
    description = serializers.CharField(allow_blank=True)


class WalletStatementSerializer(serializers.Serializer):
    date_from = serializers.DateField()
    date_to = serializers.DateField()
    opening_balance_kobo = serializers.IntegerField()
    closing_balance_kobo = serializers.IntegerField()
    total_in_kobo = serializers.IntegerField()
    total_out_kobo = serializers.IntegerField()
    count = serializers.IntegerField()
    lines = WalletStatementLineSerializer(many=True)


class WalletLimitsSerializer(serializers.Serializer):
    daily_limit_kobo = serializers.IntegerField(allow_null=True)
    max_balance_kobo = serializers.IntegerField(allow_null=True)
    per_transaction_kobo = serializers.IntegerField(allow_null=True)


class WalletSummarySerializer(serializers.ModelSerializer):
    balance_kobo = serializers.SerializerMethodField()
    balance_naira = serializers.SerializerMethodField()
    tier = serializers.SerializerMethodField()
    daily_outflow_kobo = serializers.SerializerMethodField()
    remaining_daily_limit_kobo = serializers.SerializerMethodField()
    limits = serializers.SerializerMethodField()

    class Meta:
        model = Wallet
        fields = (
            "balance_kobo",
            "balance_naira",
            "currency",
            "status",
            "tier",
            "daily_outflow_kobo",
            "remaining_daily_limit_kobo",
            "limits",
        )

    @extend_schema_field(serializers.IntegerField())
    def get_balance_kobo(self, wallet):
        return wallet.balance

    @extend_schema_field(serializers.CharField())
    def get_balance_naira(self, wallet):
        return format_naira(wallet.balance)

    @extend_schema_field(serializers.IntegerField(allow_null=True))
    def get_tier(self, wallet):
        return get_limits(wallet.user).tier

    @extend_schema_field(serializers.IntegerField())
    def get_daily_outflow_kobo(self, wallet):
        return daily_outflow_kobo(wallet)

    @extend_schema_field(serializers.IntegerField(allow_null=True))
    def get_remaining_daily_limit_kobo(self, wallet):
        limits = get_limits(wallet.user)
        return remaining_daily_limit(limits, daily_outflow_kobo(wallet))

    @extend_schema_field(WalletLimitsSerializer)
    def get_limits(self, wallet):
        limits = get_limits(wallet.user)
        return {
            "daily_limit_kobo": limits.daily_limit,
            "max_balance_kobo": limits.max_balance,
            "per_transaction_kobo": limits.per_transaction,
        }


class WalletTransactionSerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    reference = serializers.CharField(source="entry.reference", read_only=True)
    type = serializers.CharField(source="entry.transaction_type", read_only=True)
    direction = serializers.SerializerMethodField()
    amount_kobo = serializers.IntegerField(source="amount", read_only=True)
    amount_naira = serializers.SerializerMethodField()
    balance_after_kobo = serializers.IntegerField(source="balance_after", read_only=True)
    balance_after_naira = serializers.SerializerMethodField()
    description = serializers.CharField(source="entry.description", read_only=True)
    status = serializers.SerializerMethodField()
    created_at = serializers.DateTimeField(read_only=True)

    @extend_schema_field(serializers.ChoiceField(choices=("in", "out")))
    def get_direction(self, line):
        return "in" if line.direction == "credit" else "out"

    @extend_schema_field(serializers.CharField())
    def get_amount_naira(self, line):
        return format_naira(line.amount)

    @extend_schema_field(serializers.CharField())
    def get_balance_after_naira(self, line):
        return format_naira(line.balance_after)

    @extend_schema_field(serializers.ChoiceField(choices=("successful", "reversed")))
    def get_status(self, line):
        return "reversed" if getattr(line, "is_reversed", False) else "successful"
