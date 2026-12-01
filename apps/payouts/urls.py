from django.urls import path

from .views import (
    AdminBeneficiariesView,
    AdminEarningsView,
    AdminEarningsDashboardView,
    AdminEarningsWithdrawalApproveView,
    AdminEarningsWithdrawalDetailView,
    AdminEarningsWithdrawalRejectView,
    AdminEarningsWithdrawalsView,
    BankListView,
    BeneficiaryReviewView,
    CustomerBeneficiariesView,
    CustomerWithdrawalDetailView,
    CustomerWithdrawalQuoteView,
    CustomerWithdrawalsView,
    PaystackWebhookView,
)

urlpatterns = [
    path("bank/banks/", BankListView.as_view(), name="payout-bank-list"),
    path("bank/beneficiaries/", CustomerBeneficiariesView.as_view(), name="customer-bank-beneficiaries"),
    path("bank/beneficiaries/<int:pk>/review/", BeneficiaryReviewView.as_view(), name="payout-beneficiary-review"),
    path("wallet/withdrawals/", CustomerWithdrawalsView.as_view(), name="customer-withdrawals"),
    path("wallet/withdrawals/quote/", CustomerWithdrawalQuoteView.as_view(), name="customer-withdrawal-quote"),
    path("wallet/withdrawals/<int:pk>/", CustomerWithdrawalDetailView.as_view(), name="customer-withdrawal-detail"),
    path(
        "wallet/withdrawals/<int:pk>/receipt/",
        CustomerWithdrawalDetailView.as_view(),
        name="customer-withdrawal-receipt",
    ),
    path("admin/earnings/", AdminEarningsView.as_view(), name="admin-earnings"),
    path("admin/earnings/dashboard/", AdminEarningsDashboardView.as_view(), name="admin-earnings-dashboard"),
    path("admin/earnings/beneficiaries/", AdminBeneficiariesView.as_view(), name="admin-earnings-beneficiaries"),
    path("admin/earnings/withdrawals/", AdminEarningsWithdrawalsView.as_view(), name="admin-earnings-withdrawals"),
    path(
        "admin/earnings/withdrawals/<int:pk>/",
        AdminEarningsWithdrawalDetailView.as_view(),
        name="admin-earnings-withdrawal-detail",
    ),
    path(
        "admin/earnings/withdrawals/<int:pk>/approve/",
        AdminEarningsWithdrawalApproveView.as_view(),
        name="admin-earnings-withdrawal-approve",
    ),
    path(
        "admin/earnings/withdrawals/<int:pk>/reject/",
        AdminEarningsWithdrawalRejectView.as_view(),
        name="admin-earnings-withdrawal-reject",
    ),
    path("webhooks/paystack/", PaystackWebhookView.as_view(), name="paystack-payout-webhook"),
]
