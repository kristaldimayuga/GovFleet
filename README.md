# GovFleet

[![CI](https://github.com/kristaldimayuga/GovFleet/actions/workflows/ci.yml/badge.svg)](https://github.com/kristaldimayuga/GovFleet/actions/workflows/ci.yml)

**Government Vehicle Reservation and Fleet Management System**

GovFleet is a centralized, web-based vehicle reservation and dispatch system for a government agency. It replaces manual scheduling with a single source of truth for vehicle allocation, eliminating double-bookings, unauthorized usage, and dispatch delays under a role-based access model (**Admin**, **Scheduler**, **User**).

> CS 413 – Advanced Software Engineering · Group 7 · 1st Semester AY 2026–2027

## Feature status

| ID | Feature | Status |
|---|---|---|
| F-01 | Vehicle Reservation Request | ✅ Implemented & tested - DONE |
| — | Firebase Authentication + RBAC (Admin / Scheduler / User) | ✅ Implemented & tested |
| — | Request approval: Approve / Reject (with reason), My requests, Cancel | ✅ Implemented & tested ([QA round 1](docs/Phase-2-QA-round-1.md)) |
| — | Vehicle requests: users ask Admins to add a new vehicle; Admins register it | ✅ Implemented & tested ([details](docs/Vehicle-requests.md)) |
| — | Notifications: a bell menu tells users when their requests are approved or rejected | ✅ Implemented & tested |
| — | Driver assignment | Planned |
| — | Background jobs: automatic Ongoing / Completed / Expired, and trip reminders 24 h, 6 h and 1 h ahead (Celery + Redis) | ✅ Implemented & tested |
| — | PDF trip tickets and vehicle utilization reports (jsPDF) | ✅ Implemented & tested |

See the [F-01 implementation report](docs/F-01-implementation-report.md) for design details, API contract, and test results, and the [Lab Activity 3 summary](docs/LA3-summary.md) for the TC-05 database-outage finding and its fix.

## Tech stack

| Layer | Technology |
|---|---|
| Presentation | Django Templates, FullCalendar 6.1.15 and jsPDF 4.2.1 (both served locally) |
| Application / business logic | Python 3.14, Django 5.2, Django REST Framework 3.16 |
| Data | PostgreSQL 17 via Django ORM |
| Authentication | Firebase Authentication (email/password + Google), verified in Django with `firebase-admin`; Firebase JS SDK 13.2.0 served locally |
| Background jobs | Celery 5.7 + Django-Celery-Beat 2.9 + Redis |

## Project structure

```
govfleet/                 Django project (settings, root URLs, /health/, DB-outage middleware)
accounts/
  models.py               Profile (Firebase UID, role, agency), ApprovedAdmin
  services/               Sign-in & role rules (AccountService), email formats
  firebase.py             The only module that calls the Firebase Admin SDK
  middleware.py           Verifies "Authorization: Bearer <Firebase ID token>"
  views.py, urls.py       Sign-in page, token -> session exchange, logout, /api/me/
  management/commands/    create_admin, create_user
reservations/
  models.py               Vehicle, Reservation, VehicleRequest + DB constraints
  services/               Business logic (VehicleReservationService, ReservationWorkflowService, VehicleRequestService)
  api/                    DRF serializers, views, URLs, exception handler (JSON API)
  views.py, urls.py       HTML pages: calendar, My requests, Requests (review), Request a vehicle, Vehicle requests (Admin)
  fleet_seed.py           The 20 sample vehicles (added by migration 0003 / seed_vehicles)
  management/commands/    seed_vehicles
  templates/, static/     Pages, CSS/JS, vendored FullCalendar
  tests/                  pytest suite
scripts/                  Local database setup
docs/                     Reports and documentation
.github/workflows/        CI (pytest against PostgreSQL 17)
```

## Getting started (Windows)

### Prerequisites
- Python 3.12+ (developed on 3.14)
- Redis 6+ for the background jobs. On Windows, run it in WSL (Ubuntu): `sudo apt install redis-server`, then `sudo systemctl enable --now redis-server`. Windows reaches it at `127.0.0.1:6379`.
- PostgreSQL 13+ (developed on 17) and access to its `postgres` superuser

### 1. Install dependencies
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 2. Configure environment
Copy `.env.example` to `.env` and set real values. Generate a Django secret key with:
```powershell
.\.venv\Scripts\python.exe -c "from django.core.management.utils import get_random_secret_key as k; print(k())"
```
Use a long random value for `DB_PASSWORD`. Keep `DB_HOST=127.0.0.1` (not `localhost`) so a database outage fails fast on Windows. **Never commit `.env`.**

Optional settings (defaults shown): `DB_CONNECT_TIMEOUT=5` seconds, `THROTTLE_RESERVATION_CREATE=30/hour`, `THROTTLE_VEHICLE_REQUEST_CREATE=10/hour`, `THROTTLE_AUTH_SESSION=20/min`.

**Firebase:** in the Firebase console enable the *Email/Password* and *Google* sign-in providers and add `127.0.0.1` to *Authentication → Settings → Authorized domains*. Then set in `.env`:
- `FIREBASE_API_KEY`, `FIREBASE_AUTH_DOMAIN`, `FIREBASE_PROJECT_ID`, `FIREBASE_APP_ID`: from *Project settings → General → Your apps* (public values).
- `FIREBASE_CREDENTIALS`: absolute path to the service-account key from *Project settings → Service accounts*. **The key is a secret: keep the file outside the repository.**

### 3. Create the database
Creates a least-privilege `govfleet_app` role and the `govfleet` database from the values in `.env`. You will be prompted for the PostgreSQL superuser password (it is not stored).
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\setup_db.ps1
```

### 4. Migrate and create the first Admin
```powershell
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py create_admin govfleetadmin01@dict.gov.ph
```
`create_admin` approves the address, creates its Firebase account (already verified) and prints a one-time link to set the password. Further Admins are approved by an existing Admin under *Admin → Approved admins*.

`migrate` also adds a sample fleet of 20 vehicles (plates `SGA 1001`–`SGA 1020`), so every database has vehicles to book. If some are deleted, `manage.py seed_vehicles` adds the missing ones back; it never changes or removes existing vehicles.

### Accounts and roles

| Role | Email format | How the account is created | Sees |
|---|---|---|---|
| Admin | `govfleetadminNN@<agency>.gov.ph` | Pre-approved (`create_admin` or an existing Admin); must be verified | Everyone's reservations; approves/rejects requests; Django admin |
| Scheduler | `firstnamelastname@<agency>.gov.ph` | A User promoted by an Admin (*Admin → Users*) | Everyone's reservations; approves/rejects requests |
| User | `firstnamelastname@<agency>.gov.ph` | Signs up on the sign-in page and verifies their email, or `manage.py create_user <email>` for project accounts without an inbox | Own requests (*My requests*, with status and Cancel) + how many vehicles are free each day |

**Names:** Users and Schedulers give their first and last name when signing up, or later under *My account* (click your name or email in the top bar). Admins edit names under *Admin → Users*, and `create_user` takes `--first-name` / `--last-name`. Admins and Schedulers see the requester's name (with the email) on the Requests page, the calendar and Vehicle requests. Requesters never see who reviewed their request.

### Request approval

```text
PENDING ──approve──► APPROVED        (Admin/Scheduler; vehicle must be free)
   │  └──reject───► REJECTED         (Admin/Scheduler; a reason is required)
   └──────┴─cancel─► CANCELLED       (the requester, until the trip starts)
```

- When an Admin or Scheduler books on the calendar, they press **Confirm Reservation** and confirm in a pop-up; the booking is approved right away (the vehicle must be free), with no review step.
- Several people can request the same vehicle and time. Pending requests don't hold the vehicle; only an **approved** trip does.
- Once one request is approved, the others for that vehicle and time stay pending but can't be approved (409). The Requests page marks them, and the Scheduler rejects them with a reason.
- Admins and Schedulers review on the **Requests** page (the badge shows how many are pending). Admins can also use the *Approve* / *Reject* actions in *Admin → Reservations*; the status itself can't be edited there.
- **Notifications:** when a request or vehicle request is approved or rejected, the requester gets a notification in the bell menu (top right of every page), with the vehicle, time and any rejection reason, and a link to the request. The badge shows how many are unread; opening the menu marks them as read. Cancelling your own request, or a Scheduler/Admin deciding their own request, sends nothing.
- Requests and vehicles are shown as `RES-001` and `VEH-001`. These are display IDs; the database keys are plain numbers.

Matching the Admin email pattern is never enough on its own: the address must also be verified and approved.

**Lost or expired password link:** run `create_admin` / `create_user` again for the same address. It keeps the account, its role and its bookings, and prints a new one-time link.

**Disabling an account:** in *Admin → Users*, select the accounts and choose *Disable selected accounts* (or *Enable…*) from the actions menu. This switches the account off in both GovFleet and Firebase, revokes its Firebase tokens, and ends its open sessions on their next request. The *Active* checkbox is read-only for this reason. Revoking an approval under *Approved admins* disables that Admin's account; to bring it back, approve the address again.

### 5. Run
```powershell
.\.venv\Scripts\python.exe manage.py runserver
```
- Sign in at http://127.0.0.1:8000/ (email/password or Google)
- *Calendar* to request a vehicle, *My requests* to track or cancel them, *Requests* (Admins/Schedulers) to approve or reject
- *Request a vehicle* to ask the Admins for a kind of vehicle the fleet doesn't have; *Vehicle requests* (Admins) to register a matching vehicle or reject ([details](docs/Vehicle-requests.md))
- *Trip ticket* (My requests, and Requests for Admins/Schedulers) downloads a PDF ticket for an approved, ongoing or completed trip. Users get tickets for their own trips only; only staff copies show who approved it.
- *Reports* (Admins/Schedulers): vehicle utilization for a date range (trips, hours booked, utilization per vehicle, requests by status), on screen and as a PDF. A range with no trips says so instead of producing an empty table.
- Admins manage vehicles and accounts at http://127.0.0.1:8000/admin/

### 6. Run the background jobs
Status changes and reminders need a Celery **worker** and the **beat** scheduler, each in its own terminal, with Redis running (on Windows, open Ubuntu or run `wsl -d Ubuntu -e true` first):
```powershell
.\.venv\Scripts\celery.exe -A govfleet worker --pool=solo -l info   # --pool=solo is required on Windows
.\.venv\Scripts\celery.exe -A govfleet beat -l info
```
Every minute they:
- move **Approved** trips to **Ongoing** at their start time and to **Completed** at their end time;
- mark requests still **Pending** at their start time as **Expired**, and notify the requester;
- send in-app reminders (bell menu) **24 h, 6 h and 1 h** before each approved trip. A trip approved late only gets the reminders still ahead of it.

Every job is safe to run twice: status changes only apply to rows still in the old status, and a database constraint allows each reminder or expiry notice only once per trip. Database errors are retried with backoff (up to 5 times) and logged; anything missed is caught up on the next run, e.g. a trip that ended while the worker was off goes straight to Completed. The schedule is visible to Admins under *Admin → Periodic tasks*.

Without Celery, `manage.py run_background_jobs` does one run immediately.

### Run the tests
```powershell
.\.venv\Scripts\python.exe -m pytest
```

The same suite runs on GitHub Actions for every push and pull request to `main`, against a PostgreSQL 17 service container. CI also runs `manage.py check`, `check --deploy` and a missing-migrations check.

## API overview

All `/api/` endpoints require authentication: either the session created at sign-in, or `Authorization: Bearer <Firebase ID token>`. They return JSON, with timestamps in local time (`+08:00`).

Users never receive other people's reservations, booking times or conflict details, only daily free-vehicle counts. Admins and Schedulers see everyone's schedule.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/vehicles/` | List active vehicles |
| GET | `/api/vehicles/<id>/availability/?start_time=&end_time=` | Check if a vehicle is free |
| POST | `/api/reservations/` | Submit a reservation request (rate-limited per user); `409` if the vehicle is already **approved** for that time, or you already have a pending request for it |
| GET | `/api/reservations/mine/` | Your own requests with status, rejection reason and `can_cancel` |
| POST | `/api/reservations/<id>/cancel/` | Cancel your own pending/approved request before it starts |
| GET | `/api/reservations/review/?status=PENDING\|APPROVED\|ONGOING\|COMPLETED\|REJECTED\|CANCELLED\|EXPIRED\|ALL` | Admin/Scheduler: requests to review, with what blocks approval |
| POST | `/api/reservations/<id>/approve/` | Admin/Scheduler: approve a pending request |
| POST | `/api/reservations/<id>/reject/` | Admin/Scheduler: reject a pending request, `{"reason": "..."}` |
| POST | `/api/vehicle-requests/` | Ask the Admins to add a vehicle, `{"vehicle_type", "capacity", "reason"}` (rate-limited) |
| GET | `/api/vehicle-requests/mine/` | Your own vehicle requests with status, reason and the vehicle registered for you |
| POST | `/api/vehicle-requests/<id>/cancel/` | Cancel your own pending vehicle request |
| GET | `/api/vehicle-requests/review/?status=...` | Admin: vehicle requests to review |
| POST | `/api/vehicle-requests/<id>/approve/` | Admin: register the new vehicle `{"plate_number", "name", "vehicle_type", "capacity"}` and approve |
| POST | `/api/vehicle-requests/<id>/reject/` | Admin: reject, `{"reason": "..."}` |
| GET | `/api/notifications/` | Your newest notifications (20) and unread count, `{"unread", "results"}` |
| POST | `/api/notifications/read/` | Mark your notifications as read: `{"ids": [..]}`, or `{}` for all; returns the new unread count |
| GET | `/api/reservations/<id>/ticket/` | Trip ticket data (approved/ongoing/completed only, else `409`); Users: own trips only (`404` otherwise); `approved_by` only for Admin/Scheduler |
| GET | `/api/reports/utilization/?start=YYYY-MM-DD&end=YYYY-MM-DD` | Admin/Scheduler: per-vehicle trips, booked hours and utilization (both dates included, max 366 days) |
| GET | `/api/calendar/events/?start=&end=[&vehicle=]` | FullCalendar event feed of pending/approved/ongoing/completed trips (Users: own only; Admin/Scheduler: everyone's, with requester) |
| GET | `/api/availability/?start=YYYY-MM-DD&end=YYYY-MM-DD` | Free vehicles per day, `[{date, total, available}]`; only approved trips take a vehicle (end exclusive, max 62 days) |
| GET | `/api/availability/day/?date=YYYY-MM-DD` | One day's count plus the vehicles still free |
| GET | `/api/me/` | Signed-in account, role and agency |
| POST | `/accounts/session/` | Exchange a fresh Firebase ID token for a session (CSRF-protected, rate-limited) |
| GET | `/health/` | Database reachability probe (no login; `200` ok / `503` unavailable) |

Status codes: `400` invalid input · `401` not authenticated · `403` insufficient role, unverified email, wrong email format or unapproved Admin · `404` no such request (or not yours to cancel) · `409` time-slot conflict, or the request's status doesn't allow the action · `429` too many requests · `503` database unavailable (retry later; `Retry-After` header). Errors are always JSON and never include stack traces.
