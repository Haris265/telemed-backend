"""Dashboard / clinic me tools."""

from __future__ import annotations

from pydantic import BaseModel, Field

from appointments.analytics import clinic_snapshot, parse_date_filters
from billing.serializers import ClinicBillingSerializer
from billing.services import clinic_access_state, clinic_ledger_balance
from clinic_bot.context import ClinicAdminContext


class EmptyArgs(BaseModel):
    pass


class DashboardArgs(BaseModel):
    mode: str = Field(
        default="default",
        description="Analytics mode: default (current month) or all / custom via dates.",
    )
    date_from: str | None = Field(default=None, description="YYYY-MM-DD optional")
    date_to: str | None = Field(default=None, description="YYYY-MM-DD optional")


def build_dashboard_tools(ctx: ClinicAdminContext):
    from . import ok, wrap_tool

    def get_clinic_me() -> str:
        data = ClinicBillingSerializer(ctx.clinic).data
        data["ledger_balance"] = str(clinic_ledger_balance(ctx.clinic))
        data.update(clinic_access_state(ctx.clinic))
        return ok(data)

    def get_dashboard(
        mode: str = "default",
        date_from: str | None = None,
        date_to: str | None = None,
    ) -> str:
        params: dict = {}
        if mode and mode != "default":
            params["mode"] = mode
        if date_from:
            params["date_from"] = date_from
        if date_to:
            params["date_to"] = date_to
        filters = parse_date_filters(params, default_current_month=True)
        return ok(clinic_snapshot(ctx.clinic, filters))

    return [
        wrap_tool(
            "get_clinic_me",
            "Get clinic profile, access lock state, ledger balance, and active subscription.",
            EmptyArgs,
            lambda: get_clinic_me(),
        ),
        wrap_tool(
            "get_dashboard_analytics",
            "Get clinic appointment analytics KPIs for a date range (default: current month).",
            DashboardArgs,
            get_dashboard,
        ),
    ]
