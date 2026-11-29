import csv
from datetime import date, timedelta

from django.db.models import Exists, OuterRef, Q, Sum
from django.http import HttpResponse
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.generics import ListAPIView
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.ledger.models import JournalEntry, JournalLine

from .formatting import LAGOS, format_naira, lagos_day_bounds, lagos_midnight
from .models import Wallet
from .serializers import WalletStatementSerializer, WalletSummarySerializer, WalletTransactionSerializer
from .services import WALLET_ROLES, ensure_wallet

MAX_STATEMENT_LINES = 5_000
MAX_STATEMENT_DAYS = 365


def _wallet_for_request(user):
    if getattr(user, "role", None) not in WALLET_ROLES:
        from rest_framework.exceptions import NotFound

        raise NotFound("Wallet not found.")
    wallet = Wallet.objects.select_related("ledger_account", "user").filter(user=user).first()
    return wallet or ensure_wallet(user)


def _parse_date(value, field):
    if not value:
        return None
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise serializers.ValidationError({field: "Use YYYY-MM-DD."}) from None
    if parsed.isoformat() != value:
        raise serializers.ValidationError({field: "Use YYYY-MM-DD."})
    return parsed


def _filtered_lines(request, wallet):
    lines = (
        JournalLine.objects.filter(account_id=wallet.ledger_account_id)
        .select_related("entry")
        .annotate(is_reversed=Exists(JournalEntry.objects.filter(reverses_id=OuterRef("entry_id")).values("pk")))
    )
    direction = request.query_params.get("direction")
    if direction:
        if direction not in {"in", "out"}:
            raise serializers.ValidationError({"direction": "Must be 'in' or 'out'."})
        lines = lines.filter(direction="credit" if direction == "in" else "debit")

    transaction_type = request.query_params.get("type")
    if transaction_type:
        lines = lines.filter(entry__transaction_type=transaction_type)

    transaction_status = request.query_params.get("status")
    if transaction_status:
        if transaction_status not in {"successful", "reversed"}:
            raise serializers.ValidationError({"status": "Must be 'successful' or 'reversed'."})
        lines = lines.filter(is_reversed=transaction_status == "reversed")

    date_from = _parse_date(request.query_params.get("date_from"), "date_from")
    date_to = _parse_date(request.query_params.get("date_to"), "date_to")
    if date_from and date_to and date_from > date_to:
        raise serializers.ValidationError({"date_to": "Must be on or after date_from."})
    if date_from:
        lines = lines.filter(created_at__gte=lagos_midnight(date_from))
    if date_to:
        lines = lines.filter(created_at__lt=lagos_midnight(date_to + timedelta(days=1)))
    return lines


class WalletSummaryView(APIView):
    permission_classes = (IsAuthenticated,)

    @extend_schema(responses=WalletSummarySerializer)
    def get(self, request):
        wallet = _wallet_for_request(request.user)
        return Response(WalletSummarySerializer(wallet).data)


class WalletPagination(PageNumberPagination):
    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100

    def get_page_size(self, request):
        raw_size = request.query_params.get(self.page_size_query_param)
        if raw_size is not None:
            try:
                page_size = int(raw_size)
            except ValueError:
                raise serializers.ValidationError({"page_size": "Must be an integer."}) from None
            if not 1 <= page_size <= self.max_page_size:
                raise serializers.ValidationError({"page_size": f"Must be between 1 and {self.max_page_size}."})
            return page_size
        return self.page_size


class WalletTransactionListView(ListAPIView):
    permission_classes = (IsAuthenticated,)
    serializer_class = WalletTransactionSerializer
    pagination_class = WalletPagination

    def get_queryset(self):
        wallet = _wallet_for_request(self.request.user)
        return _filtered_lines(self.request, wallet).order_by("-created_at", "-id")


def _statement_line(line):
    created_at = line.created_at.astimezone(LAGOS)
    return {
        "date_lagos": created_at.date().isoformat(),
        "reference": line.entry.reference,
        "type": line.entry.transaction_type,
        "direction": "in" if line.direction == "credit" else "out",
        "amount_kobo": line.amount,
        "amount_naira": format_naira(line.amount),
        "balance_after_kobo": line.balance_after,
        "balance_after_naira": format_naira(line.balance_after),
        "description": line.entry.description,
    }


def _safe_csv_cell(value):
    value = str(value)
    if value.lstrip(" \t\r\n").startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


class WalletStatementView(APIView):
    permission_classes = (IsAuthenticated,)

    @extend_schema(responses=WalletStatementSerializer)
    def get(self, request):
        wallet = _wallet_for_request(request.user)
        date_from = _parse_date(request.query_params.get("date_from"), "date_from")
        date_to = _parse_date(request.query_params.get("date_to"), "date_to")
        if not date_from or not date_to:
            raise serializers.ValidationError({"date_range": "date_from and date_to are required."})
        if date_from > date_to:
            raise serializers.ValidationError({"date_to": "Must be on or after date_from."})
        if (date_to - date_from).days >= MAX_STATEMENT_DAYS:
            raise serializers.ValidationError({"date_range": f"Must not exceed {MAX_STATEMENT_DAYS} days."})

        start = lagos_midnight(date_from)
        _, end = lagos_day_bounds(lagos_midnight(date_to))
        account_lines = JournalLine.objects.filter(account_id=wallet.ledger_account_id)
        lines = (
            account_lines.filter(created_at__gte=start, created_at__lt=end).select_related("entry").order_by("created_at", "id")
        )
        if lines.count() > MAX_STATEMENT_LINES:
            raise serializers.ValidationError({"date_range": f"Statement exceeds {MAX_STATEMENT_LINES} lines."})

        before = account_lines.filter(created_at__lt=start).aggregate(
            credits=Sum("amount", filter=Q(direction="credit")),
            debits=Sum("amount", filter=Q(direction="debit")),
        )
        opening = int(before["credits"] or 0) - int(before["debits"] or 0)
        credits = sum(line.amount for line in lines if line.direction == "credit")
        debits = sum(line.amount for line in lines if line.direction == "debit")
        rows = [_statement_line(line) for line in lines]
        export = request.query_params.get("export", "")
        if export not in {"", "csv"}:
            raise serializers.ValidationError({"export": "Must be 'csv' when provided."})
        if export == "csv":
            response = HttpResponse(content_type="text/csv; charset=utf-8")
            response["Content-Disposition"] = 'attachment; filename="wallet-statement.csv"'
            writer = csv.writer(response)
            headers = (
                "date_lagos",
                "reference",
                "type",
                "direction",
                "amount_kobo",
                "amount_naira",
                "balance_after_kobo",
                "balance_after_naira",
                "description",
            )
            writer.writerow(headers)
            for row in rows:
                writer.writerow([_safe_csv_cell(row[name]) for name in headers])
            return response

        return Response(
            {
                "date_from": date_from.isoformat(),
                "date_to": date_to.isoformat(),
                "opening_balance_kobo": opening,
                "closing_balance_kobo": opening + credits - debits,
                "total_in_kobo": credits,
                "total_out_kobo": debits,
                "count": len(rows),
                "lines": rows,
            }
        )
