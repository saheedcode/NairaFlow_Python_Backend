from rest_framework import serializers

from .models import BankBeneficiary, BankWithdrawal, BeneficiaryProvision


class BankSerializer(serializers.Serializer):
    code = serializers.CharField()
    name = serializers.CharField()


class BeneficiarySerializer(serializers.ModelSerializer):
    class Meta:
        model = BankBeneficiary
        fields = (
            "id",
            "scope",
            "bank_code",
            "bank_name",
            "account_name_masked",
            "account_last4",
            "status",
            "verified_at",
            "created_at",
        )
        read_only_fields = fields


class BeneficiaryProvisionInputSerializer(serializers.Serializer):
    bank_code = serializers.RegexField(r"^[A-Za-z0-9_-]{1,32}$")
    account_number = serializers.RegexField(r"^\d{10}$", write_only=True)
    step_up_password = serializers.CharField(write_only=True, required=False, allow_blank=False)


class AdminBeneficiaryProvisionInputSerializer(BeneficiaryProvisionInputSerializer):
    step_up_password = serializers.CharField(write_only=True, allow_blank=False)


class BeneficiaryProvisionResultSerializer(serializers.Serializer):
    state = serializers.ChoiceField(choices=BeneficiaryProvision.State.choices)
    beneficiary = BeneficiarySerializer(allow_null=True)
    resolved_account_name = serializers.CharField(allow_null=True)


class CustomerWithdrawalInputSerializer(serializers.Serializer):
    beneficiary_id = serializers.IntegerField(min_value=1)
    amount_kobo = serializers.IntegerField(min_value=1)


class WithdrawalQuoteSerializer(serializers.Serializer):
    amount_kobo = serializers.IntegerField()
    fee_kobo = serializers.IntegerField()
    total_debit_kobo = serializers.IntegerField()
    currency = serializers.CharField()


class AdminWithdrawalInputSerializer(CustomerWithdrawalInputSerializer):
    step_up_password = serializers.CharField(write_only=True, allow_blank=False)


class AdminWithdrawalDecisionSerializer(serializers.Serializer):
    step_up_password = serializers.CharField(write_only=True, allow_blank=False)


class AdminWithdrawalRejectionSerializer(AdminWithdrawalDecisionSerializer):
    reason = serializers.CharField(max_length=255, allow_blank=False)


class BankWithdrawalSerializer(serializers.ModelSerializer):
    beneficiary = BeneficiarySerializer(read_only=True)

    class Meta:
        model = BankWithdrawal
        fields = (
            "id",
            "flow",
            "beneficiary",
            "provider_reference",
            "amount_kobo",
            "fee_kobo",
            "total_debit_kobo",
            "provider_fee_kobo",
            "state",
            "status_code",
            "approved_at",
            "created_at",
            "updated_at",
            "completed_at",
        )
        read_only_fields = fields


class EarningsSummarySerializer(serializers.Serializer):
    settled_kobo = serializers.IntegerField()
    available_kobo = serializers.IntegerField()
    pending_kobo = serializers.IntegerField()
    withdrawn_kobo = serializers.IntegerField()
    in_flight_kobo = serializers.IntegerField()


class EarningsTrendPointSerializer(serializers.Serializer):
    date = serializers.DateField()
    settled_kobo = serializers.IntegerField()


class EarningsSettlementSerializer(serializers.Serializer):
    reference = serializers.CharField()
    description = serializers.CharField(allow_blank=True)
    amount_kobo = serializers.IntegerField()
    created_at = serializers.DateTimeField()


class EarningsDashboardSerializer(serializers.Serializer):
    summary = EarningsSummarySerializer()
    period_days = serializers.IntegerField()
    daily_trend = EarningsTrendPointSerializer(many=True)
    recent_settlements = EarningsSettlementSerializer(many=True)
    recent_withdrawals = BankWithdrawalSerializer(many=True)


class BeneficiaryReviewSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(choices=(BankBeneficiary.Status.ACTIVE, BankBeneficiary.Status.REJECTED))
    reason = serializers.CharField(max_length=255, allow_blank=False)


class WebhookAckSerializer(serializers.Serializer):
    received = serializers.BooleanField()
