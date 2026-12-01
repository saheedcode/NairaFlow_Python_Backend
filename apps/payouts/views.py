from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import permissions, status
from rest_framework.pagination import CursorPagination
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from apps.accounts.models import User

from .models import BankBeneficiary, BankWithdrawal, BeneficiaryProvision
from .serializers import (
    AdminBeneficiaryProvisionInputSerializer,
    AdminWithdrawalDecisionSerializer,
    AdminWithdrawalInputSerializer,
    AdminWithdrawalRejectionSerializer,
    BankSerializer,
    BankWithdrawalSerializer,
    BeneficiaryProvisionInputSerializer,
    BeneficiaryProvisionResultSerializer,
    BeneficiaryReviewSerializer,
    BeneficiarySerializer,
    CustomerWithdrawalInputSerializer,
    EarningsDashboardSerializer,
    EarningsSummarySerializer,
    WebhookAckSerializer,
    WithdrawalQuoteSerializer,
)
from .services import (
    approve_admin_earnings_withdrawal,
    create_admin_earnings_withdrawal,
    create_customer_withdrawal,
    earnings_dashboard,
    earnings_summary,
    list_banks,
    provision_bank_beneficiary,
    quote_customer_withdrawal,
    reject_admin_earnings_withdrawal,
    verify_beneficiary,
)
from .webhooks import process_paystack_webhook


class IsAdminRole(BasePermission):
    def has_permission(self, request, view):
        return bool(
            request.user
            and request.user.is_authenticated
            and request.user.is_active
            and request.user.is_staff
            and request.user.role == User.Role.ADMIN
        )


class IsComplianceRole(BasePermission):
    def has_permission(self, request, view):
        return bool(
            request.user
            and request.user.is_authenticated
            and request.user.is_active
            and request.user.is_staff
            and request.user.role == User.Role.COMPLIANCE
        )


class PayoutPagination(CursorPagination):
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100
    ordering = ("-created_at", "-pk")


class BankListView(APIView):
    permission_classes = (IsAuthenticated,)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "bank_list"

    @extend_schema(responses=BankSerializer(many=True), tags=["Payouts"])
    def get(self, request):
        return Response(list_banks())


class CustomerBeneficiariesView(APIView):
    permission_classes = (IsAuthenticated,)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "bank_resolution"

    @extend_schema(responses=BeneficiarySerializer(many=True), tags=["Payouts"])
    def get(self, request):
        rows = BankBeneficiary.objects.filter(
            owner=request.user,
            scope=BankBeneficiary.Scope.CUSTOMER,
        )
        return Response(BeneficiarySerializer(rows, many=True).data)

    @extend_schema(
        request=BeneficiaryProvisionInputSerializer,
        responses={201: BeneficiaryProvisionResultSerializer, 202: BeneficiaryProvisionResultSerializer},
        tags=["Payouts"],
    )
    def post(self, request):
        serializer = BeneficiaryProvisionInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = provision_bank_beneficiary(
            request.user,
            scope=BankBeneficiary.Scope.CUSTOMER,
            bank_code=serializer.validated_data["bank_code"],
            account_number=serializer.validated_data["account_number"],
            idempotency_key=request.headers.get("Idempotency-Key"),
        )
        beneficiary = result.provision.beneficiary
        response_data = {
            "state": result.provision.state,
            "beneficiary": BeneficiarySerializer(beneficiary).data if beneficiary else None,
            "resolved_account_name": result.resolved_account_name or (beneficiary.account_name_masked if beneficiary else None),
        }
        code = (
            status.HTTP_201_CREATED
            if result.provision.state == BeneficiaryProvision.State.COMPLETED
            else status.HTTP_202_ACCEPTED
        )
        return Response(response_data, status=code)


class AdminBeneficiariesView(APIView):
    permission_classes = (IsAuthenticated, IsAdminRole)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "admin_payout"

    @extend_schema(responses=BeneficiarySerializer(many=True), tags=["Admin earnings"])
    def get(self, request):
        rows = BankBeneficiary.objects.filter(
            owner=request.user,
            scope=BankBeneficiary.Scope.ADMIN_EARNINGS,
        )
        return Response(BeneficiarySerializer(rows, many=True).data)

    @extend_schema(
        request=AdminBeneficiaryProvisionInputSerializer,
        responses={201: BeneficiaryProvisionResultSerializer, 202: BeneficiaryProvisionResultSerializer},
        tags=["Admin earnings"],
    )
    def post(self, request):
        serializer = AdminBeneficiaryProvisionInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = provision_bank_beneficiary(
            request.user,
            scope=BankBeneficiary.Scope.ADMIN_EARNINGS,
            bank_code=serializer.validated_data["bank_code"],
            account_number=serializer.validated_data["account_number"],
            idempotency_key=request.headers.get("Idempotency-Key"),
            step_up_password=serializer.validated_data.get("step_up_password"),
        )
        beneficiary = result.provision.beneficiary
        response_data = {
            "state": result.provision.state,
            "beneficiary": BeneficiarySerializer(beneficiary).data if beneficiary else None,
            "resolved_account_name": result.resolved_account_name or (beneficiary.account_name_masked if beneficiary else None),
        }
        code = (
            status.HTTP_201_CREATED
            if result.provision.state == BeneficiaryProvision.State.COMPLETED
            else status.HTTP_202_ACCEPTED
        )
        return Response(response_data, status=code)


class BeneficiaryReviewView(APIView):
    permission_classes = (IsAuthenticated, IsComplianceRole)

    @extend_schema(
        request=BeneficiaryReviewSerializer,
        responses=BeneficiarySerializer,
        tags=["Payout operations"],
    )
    def post(self, request, pk):
        serializer = BeneficiaryReviewSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        beneficiary = verify_beneficiary(
            beneficiary_id=pk,
            actor=request.user,
            decision=serializer.validated_data["decision"],
            reason=serializer.validated_data["reason"],
        )
        return Response(BeneficiarySerializer(beneficiary).data)


class CustomerWithdrawalsView(APIView):
    permission_classes = (IsAuthenticated,)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "payout_create"

    @extend_schema(responses=BankWithdrawalSerializer(many=True), tags=["Payouts"])
    def get(self, request):
        queryset = BankWithdrawal.objects.filter(
            requester=request.user,
            flow=BankWithdrawal.Flow.CUSTOMER_WALLET,
        ).select_related("beneficiary")
        paginator = PayoutPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        return paginator.get_paginated_response(BankWithdrawalSerializer(page, many=True).data)

    @extend_schema(
        request=CustomerWithdrawalInputSerializer,
        responses={202: BankWithdrawalSerializer},
        tags=["Payouts"],
    )
    def post(self, request):
        serializer = CustomerWithdrawalInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        withdrawal = create_customer_withdrawal(
            request.user,
            beneficiary_id=serializer.validated_data["beneficiary_id"],
            amount_kobo=serializer.validated_data["amount_kobo"],
            idempotency_key=request.headers.get("Idempotency-Key"),
        )
        return Response(BankWithdrawalSerializer(withdrawal).data, status=status.HTTP_202_ACCEPTED)


class CustomerWithdrawalQuoteView(APIView):
    permission_classes = (IsAuthenticated,)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "payout_create"

    @extend_schema(
        request=CustomerWithdrawalInputSerializer,
        responses=WithdrawalQuoteSerializer,
        tags=["Payouts"],
    )
    def post(self, request):
        serializer = CustomerWithdrawalInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        quote = quote_customer_withdrawal(
            request.user,
            beneficiary_id=serializer.validated_data["beneficiary_id"],
            amount_kobo=serializer.validated_data["amount_kobo"],
        )
        return Response(WithdrawalQuoteSerializer(quote).data)


class CustomerWithdrawalDetailView(APIView):
    permission_classes = (IsAuthenticated,)

    @extend_schema(responses=BankWithdrawalSerializer, tags=["Payouts"])
    def get(self, request, pk):
        withdrawal = get_object_or_404(
            BankWithdrawal.objects.select_related("beneficiary"),
            pk=pk,
            requester=request.user,
            flow=BankWithdrawal.Flow.CUSTOMER_WALLET,
        )
        return Response(BankWithdrawalSerializer(withdrawal).data)


class AdminEarningsView(APIView):
    permission_classes = (IsAuthenticated, IsAdminRole)

    @extend_schema(responses=EarningsSummarySerializer, tags=["Admin earnings"])
    def get(self, request):
        return Response(earnings_summary())


class AdminEarningsDashboardView(APIView):
    permission_classes = (IsAuthenticated, IsAdminRole)

    @extend_schema(responses=EarningsDashboardSerializer, tags=["Admin earnings"])
    def get(self, request):
        return Response(EarningsDashboardSerializer(earnings_dashboard()).data)


class AdminEarningsWithdrawalsView(APIView):
    permission_classes = (IsAuthenticated, IsAdminRole)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "admin_payout"

    @extend_schema(responses=BankWithdrawalSerializer(many=True), tags=["Admin earnings"])
    def get(self, request):
        queryset = BankWithdrawal.objects.filter(
            requester=request.user,
            flow=BankWithdrawal.Flow.ADMIN_EARNINGS,
        ).select_related("beneficiary")
        paginator = PayoutPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        return paginator.get_paginated_response(BankWithdrawalSerializer(page, many=True).data)

    @extend_schema(
        request=AdminWithdrawalInputSerializer,
        responses={202: BankWithdrawalSerializer},
        tags=["Admin earnings"],
    )
    def post(self, request):
        serializer = AdminWithdrawalInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        withdrawal = create_admin_earnings_withdrawal(
            request.user,
            beneficiary_id=serializer.validated_data["beneficiary_id"],
            amount_kobo=serializer.validated_data["amount_kobo"],
            idempotency_key=request.headers.get("Idempotency-Key"),
            step_up_password=serializer.validated_data["step_up_password"],
        )
        return Response(BankWithdrawalSerializer(withdrawal).data, status=status.HTTP_202_ACCEPTED)


class AdminEarningsWithdrawalDetailView(APIView):
    permission_classes = (IsAuthenticated, IsAdminRole)

    @extend_schema(responses=BankWithdrawalSerializer, tags=["Admin earnings"])
    def get(self, request, pk):
        withdrawal = get_object_or_404(
            BankWithdrawal.objects.select_related("beneficiary"),
            pk=pk,
            requester=request.user,
            flow=BankWithdrawal.Flow.ADMIN_EARNINGS,
        )
        return Response(BankWithdrawalSerializer(withdrawal).data)


class AdminEarningsWithdrawalApproveView(APIView):
    permission_classes = (IsAuthenticated, IsAdminRole)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "admin_payout"

    @extend_schema(request=AdminWithdrawalDecisionSerializer, responses=BankWithdrawalSerializer, tags=["Admin earnings"])
    def post(self, request, pk):
        serializer = AdminWithdrawalDecisionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        withdrawal = approve_admin_earnings_withdrawal(
            withdrawal_id=pk,
            actor=request.user,
            step_up_password=serializer.validated_data["step_up_password"],
        )
        return Response(BankWithdrawalSerializer(withdrawal).data, status=status.HTTP_202_ACCEPTED)


class AdminEarningsWithdrawalRejectView(APIView):
    permission_classes = (IsAuthenticated, IsAdminRole)
    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "admin_payout"

    @extend_schema(request=AdminWithdrawalRejectionSerializer, responses=BankWithdrawalSerializer, tags=["Admin earnings"])
    def post(self, request, pk):
        serializer = AdminWithdrawalRejectionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        withdrawal = reject_admin_earnings_withdrawal(
            withdrawal_id=pk,
            actor=request.user,
            step_up_password=serializer.validated_data["step_up_password"],
            reason=serializer.validated_data["reason"],
        )
        return Response(BankWithdrawalSerializer(withdrawal).data)


class PaystackWebhookView(APIView):
    permission_classes = (permissions.AllowAny,)
    authentication_classes = ()
    throttle_classes = ()

    @extend_schema(request=None, responses={200: WebhookAckSerializer}, tags=["Provider webhooks"])
    def post(self, request):
        if not process_paystack_webhook(raw_body=request.body, headers=request.headers):
            return Response({"detail": "Invalid webhook."}, status=status.HTTP_401_UNAUTHORIZED)
        return Response({"received": True}, status=status.HTTP_200_OK)
