"""Clinic-admin context for portal bot tools."""

from __future__ import annotations

from dataclasses import dataclass

from django.contrib.auth.models import AbstractBaseUser

from billing.services import clinic_access_state
from catalog.models import Clinic


@dataclass
class ClinicAdminContext:
    clinic: Clinic
    user: AbstractBaseUser
    access_locked: bool
    lock_reason: str

    @property
    def clinic_id(self) -> int:
        return int(self.clinic.id)

    @property
    def user_id(self) -> int:
        return int(self.user.pk)


def build_context(*, clinic: Clinic, user: AbstractBaseUser) -> ClinicAdminContext:
    state = clinic_access_state(clinic)
    return ClinicAdminContext(
        clinic=clinic,
        user=user,
        access_locked=bool(state.get("access_locked")),
        lock_reason=str(state.get("lock_reason") or ""),
    )
