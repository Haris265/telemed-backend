# Analytics API contracts (Super Admin + Clinic)

Auth: `Authorization: Bearer <access_token>`  
All endpoints are **GET** — no request body. Filters are query params.

## Shared date filters

| Param | Meaning |
|-------|---------|
| `date_from` | `YYYY-MM-DD` inclusive (`token_date`) |
| `date_to` | `YYYY-MM-DD` inclusive |
| `today=1` | Restrict to Pakistan “today” only |

Defaults:

- Clinic dashboard + Super Admin analytics: **current calendar month** (Asia/Karachi)
- Clinic doctor detail: **all-time** unless params given

`status_counts` keys: `upcoming` | `completed` | `cancelled` | `rejected`  
Contribution `%` = `100 * count / total` (all statuses), 1 decimal.

---

## 1. Clinic Admin — dashboard

`GET /api/clinic/dashboard/`

- Role: `clinic_admin`
- Package lock: **does not block** (200 even when locked)

```json
{
  "clinic_id": 1,
  "clinic_name": "Alpha Clinic",
  "filters": {
    "date_from": "2026-11-01",
    "date_to": "2026-11-30",
    "today": false
  },
  "total_doctors": 4,
  "total_appointments": 101,
  "unique_patients": 12,
  "today_upcoming": 3,
  "status_counts": {
    "upcoming": 5,
    "completed": 90,
    "cancelled": 4,
    "rejected": 2
  },
  "top_doctor": {
    "name": "Dr. High",
    "doctor_uuid": "a1b2c3d4-...",
    "appointment_count": 51,
    "percentage": 50.5
  },
  "lowest_doctor": {
    "name": "Dr. Low",
    "doctor_uuid": "...",
    "appointment_count": 20,
    "percentage": 19.8
  },
  "doctors_with_zero_appointments": [
    { "name": "Dr. Idle", "doctor_uuid": "..." }
  ],
  "doctor_contributions": [
    {
      "doctor_uuid": "...",
      "doctor_id": 10,
      "name": "Dr. High",
      "appointment_count": 51,
      "percentage": 50.5,
      "status_counts": {
        "upcoming": 1,
        "completed": 50,
        "cancelled": 0,
        "rejected": 0
      }
    }
  ]
}
```

`top_doctor` / `lowest_doctor` may be `null`. `today_upcoming` is always **today** (independent of date filter).

Errors: `401`, `403` (non–clinic-admin).

---

## 2. Clinic Admin — doctor detail (low-level)

`GET /api/clinic/doctors/<doctor_uuid>/`

- Role: `clinic_admin` + **active package**
- `appointments` list max **50**; `stats` counts are full aggregates

```json
{
  "stats": {
    "patient_count": 8,
    "upcoming_count": 2,
    "completed_count": 60,
    "cancelled_count": 1,
    "rejected_count": 0,
    "total_appointments": 63,
    "unique_patients": 8,
    "today_upcoming": 1,
    "contribution_percentage": 42.5,
    "status_counts": {
      "upcoming": 2,
      "completed": 60,
      "cancelled": 1,
      "rejected": 0
    },
    "gross_fees": "120000.00",
    "clinic_commission_total": "24000.00",
    "doctor_earnings_total": "96000.00",
    "earnings_window": {
      "source": "recent_appointments",
      "limit": 50,
      "appointments_in_window": 50
    }
  }
}
```

Also returns: `clinic_link`, `availability`, `upcoming_slots`, `patients`, `appointments`.

Errors: `401`, `403` (locked package / wrong role), `404`.

---

## 3. Super Admin — dashboard

`GET /api/superadmin/dashboard/`

Billing keys preserved; appointment KPIs added:

```json
{
  "active_subscriptions": 3,
  "pending_requests": 1,
  "total_packages": 5,
  "total_clinics": 12,
  "cash_collected_month": "150000.00",
  "recent_payments": [],
  "pending_request_list": [],
  "total_appointments": 500,
  "status_counts": {
    "upcoming": 40,
    "completed": 420,
    "cancelled": 30,
    "rejected": 10
  },
  "active_doctors": 25,
  "clinic_rankings": [
    {
      "clinic_id": 1,
      "name": "Alpha Clinic",
      "appointment_count": 100,
      "percentage": 20.0,
      "doctors_count": 4
    }
  ],
  "analytics_filters": {
    "date_from": "2026-11-01",
    "date_to": "2026-11-30",
    "today": false
  }
}
```

Dashboard `clinic_rankings` is **top 10**.

---

## 4. Super Admin — clinic rankings

`GET /api/superadmin/analytics/clinics/`

```json
{
  "filters": {
    "date_from": "2026-11-01",
    "date_to": "2026-11-30",
    "today": false
  },
  "total_appointments": 500,
  "clinics": [
    {
      "clinic_id": 1,
      "name": "Alpha Clinic",
      "appointment_count": 100,
      "percentage": 20.0,
      "doctors_count": 4
    }
  ]
}
```

Zero-booking clinics are omitted. No hard limit on list length.

---

## 5. Super Admin — clinic detail

`GET /api/superadmin/analytics/clinics/<clinic_id>/`

`<clinic_id>` = integer PK.

Same shape as clinic dashboard snapshot **plus** `city`, `area`, `is_active`.

`404`: `{ "detail": "Not found." }`

---

## Frontend map

| Portal screen | Endpoint |
|---------------|----------|
| Clinic dashboard | `GET /api/clinic/dashboard/` |
| Clinic doctor detail | `GET /api/clinic/doctors/<uuid>/` |
| SA dashboard | `GET /api/superadmin/dashboard/` |
| SA clinic rankings | `GET /api/superadmin/analytics/clinics/` |
| SA clinic analytics detail | `GET /api/superadmin/analytics/clinics/<pk>/` |
