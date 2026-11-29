from django.urls import path

from .views import WalletStatementView, WalletSummaryView, WalletTransactionListView

urlpatterns = [
    path("wallet/", WalletSummaryView.as_view(), name="wallet-summary"),
    path("wallet/transactions/", WalletTransactionListView.as_view(), name="wallet-transactions"),
    path("wallet/statement/", WalletStatementView.as_view(), name="wallet-statement"),
]
