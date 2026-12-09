# Phase 2 Firebase Authentication and RBAC — Implementation Report

| | |
|---|---|
| **Project** | GovFleet — Government Vehicle Reservation and Fleet Management System |
| **Course** | CS 413 Advanced Software Engineering · Group 7 |
| **Phase** | 2 — Firebase Authentication + Role-Based Access Control (Admin / Scheduler / User) |
| **Status** | Implemented; 177/177 automated tests passing |
| **Date** | December 9, 2026 |
| **Branch** | `feature/phase2-firebase-rbac` (PR #3) |

---

## 1. Summary

Phase 2 replaces F-01's temporary Django password login with **Firebase Authentication** and adds the three roles from Lab Activity 2: **Admin**, **Scheduler** and **User**.

- Firebase checks the password (or the Google account) and issues a signed ID token (a JWT).
- GovFleet verifies that token with the `firebase-admin` SDK and maps the Firebase UID to a local "shadow" user record. That record carries the role.
- Every page and API endpoint enforces the role.

**Key outcomes:**

- **No passwords in GovFleet.** Firebase is the only credential store; local accounts have unusable passwords.
- **Admin rights can't be self-granted.** An Admin needs a matching email address, a verified email, *and* prior approval.
- **Users can't see other people's schedules.** They see their own bookings and how many vehicles are free each day.

### Requirements (as decided by the group) — met

| Requirement | How it is met |
|---|---|
| Sign in with email/password and Google | Firebase JS SDK on the sign-in page; both providers enabled in project `govfleet-9a5e9` |
| Admin email `govfleetadminNN@<agency>.gov.ph`; User email `firstnamelastname@<agency>.gov.ph` | `accounts/services/email_policy.py`; anything else is refused with `403 email_not_allowed` |
| Admin = pattern + verified + pre-approved | `ApprovedAdmin` allowlist; first Admin via `manage.py create_admin`, later ones approved by an Admin |
| Scheduler = a User promoted by an Admin; sees everyone's schedule | Role field on the user's profile, edited in *Admin → Users* |
| Users see only "x of y vehicles available" per day, not others' bookings | Daily availability endpoints; calendar feed filtered by role |
| Admin sees everyone's schedule | Calendar feed returns all bookings, with requester and purpose |
| Service-account key kept outside the repository | `.env` holds only the key's path (`FIREBASE_CREDENTIALS`) |

---

## 2. Scope

### In scope (delivered)
- `accounts` app: `Profile` (role, Firebase UID, agency) and `ApprovedAdmin`
- Firebase ID-token verification middleware (`Authorization: Bearer`) and a token → Django session exchange for pages
- Sign-in page: email/password, create account with email verification, Google, forgot password
- Role-aware calendar feed, conflict responses and availability check
- Daily availability API and the date panel on the calendar
- Django admin restricted to Admins; approving Admins, promoting Schedulers, disabling and enabling accounts
- `create_admin` / `create_user` commands for project accounts without a real inbox
- Firebase JS SDK 13.2.0 vendored (no npm build, no CDN)

### Out of scope (later phases)
- Scheduler approve/reject workflow and driver assignment (Phase 3)
- Celery status transitions and reminders (Phase 4)
- jsPDF trip tickets and reports (Phase 5)

---

## 3. Architecture

```
Browser (login.html + login.js, Firebase JS SDK)
   │ 1. email/password or Google  ──►  Firebase Authentication
   │ 2. ◄── ID token (JWT, ~1 h)
   │ 3. POST /accounts/session/ {idToken} + CSRF token
   ▼
Django
   SessionLoginView ─► AccountService.authenticate_token(require_recent_sign_in=True)
                            ├─ accounts.firebase.verify_id_token  (signature, expiry, audience,
                            │                                       issuer, revocation)
                            └─ AccountService.sync_user           (email rules, role, shadow user)
   ◄── Django session cookie (8 h)

API clients may instead send  Authorization: Bearer <ID token>  on every request:
   FirebaseAuthenticationMiddleware ─► AccountService.authenticate_token ─► request.user
```

### Layer responsibilities

| Layer | Module | Responsibility |
|---|---|---|
| Presentation | `accounts/templates/accounts/login.html`, `accounts/static/accounts/login.js` | Firebase sign-in UI; posts the ID token; no role logic |
| HTTP | `accounts/views.py`, `accounts/middleware.py`, `reservations/api/views.py` | Parse requests, call services, map domain errors to status codes |
| Business logic | `accounts/services/account_service.py`, `email_policy.py` | Email rules, role assignment, provisioning, disable/enable |
| Integration | `accounts/firebase.py` | The only module that uses `firebase-admin`; translates SDK errors into domain errors |
| Data | `accounts/models.py` | `Profile`, `ApprovedAdmin` |

---

## 4. Components

| Component | Purpose |
|---|---|
| `FirebaseAuthenticationMiddleware` | Verifies `Bearer` tokens on every request; rejects bad ones with JSON 401/403/503 before any view runs |
| `FirebaseAuthentication` (DRF) | Lets DRF views see the user set by the middleware |
| `SessionLoginView` (`POST /accounts/session/`) | Exchanges a fresh ID token for a Django session; CSRF-protected and rate-limited |
| `AccountService` | `authenticate_token`, `sync_user`, `provision_admin`, `provision_user`, `revoke_admin`, `disable_account`, `enable_account` |
| `IsAdminRole`, `IsStaffRole` | DRF permission classes for later phases |
| `admin_login` | Replaces the Django admin's password form with a redirect to the Firebase sign-in page |
| `create_admin`, `create_user [--scheduler]` | Provision a verified Firebase account and print a one-time set-password link |

---

## 5. Data model

### `Profile` (one per Django user, created automatically)
| Field | Notes |
|---|---|
| `user` | One-to-one with Django's `User` (`username` = `email`) |
| `firebase_uid` | Unique; set on first sign-in or at provisioning |
| `role` | `ADMIN`, `SCHEDULER` or `USER` (default); indexed |
| `agency` | Taken from the email domain (`dict` in `kcdimayuga@dict.gov.ph`) |
| `display_name` | From the Firebase token, if present |

Validation: the `ADMIN` role is only allowed for Admin-format emails, and Admin-format emails can only have the `ADMIN` role.

### `ApprovedAdmin`
| Field | Notes |
|---|---|
| `email` | Unique; must match the Admin pattern |
| `approved_by` | The Admin who approved it (empty for the first Admin, created by the command) |

Django's `is_staff` / `is_superuser` are kept in step with the role: only Admins have them, so only Admins can open the Django admin.

---

## 6. Sign-in rules

On every successful token verification, `sync_user` applies these rules in order:

1. The token must have a UID and an email → otherwise `401 invalid_token` / `403 email_not_allowed`.
2. `email_verified` must be true → otherwise `403 email_not_verified`.
3. Admin-format email → must be in `ApprovedAdmin` (`403 admin_not_approved`); role becomes `ADMIN`.
4. User-format email → keeps its current role (`USER` or `SCHEDULER`).
5. Anything else → `403 email_not_allowed`.
6. The local account must be active → otherwise `403 account_disabled`.

Starting a **session** additionally requires that the user signed in to Firebase within the last 5 minutes (`401 recent_sign_in_required`). A stolen old token therefore can't be turned into an 8-hour session.

### Email formats
| Role | Pattern | Example |
|---|---|---|
| Admin | `govfleetadmin` + 2 digits `@<agency>.gov.ph` | `govfleetadmin01@dict.gov.ph` |
| User / Scheduler | 2–64 letters `@<agency>.gov.ph` (the `govfleetadmin` prefix is reserved) | `kcdimayuga@dict.gov.ph` |

---

## 7. Visibility and daily availability

| | User | Scheduler | Admin |
|---|---|---|---|
| Calendar feed | Own bookings only | Everyone's, with requester and purpose | Same as Scheduler |
| 409 conflict response | "Vehicle unavailable", no times | Includes the conflicting time slots | Same as Scheduler |
| Daily availability | ✓ | ✓ | ✓ |
| Django admin (`/admin/`) | 403 | 403 | ✓ |

**Daily availability:** a vehicle is *taken* on a day if it has any Approved or Ongoing reservation that overlaps that local day (00:00–24:00, Asia/Manila). Pending, rejected, cancelled and completed reservations don't count. (Until QA round 1, pending requests also took the vehicle; see [Phase-2-QA-round-1.md](Phase-2-QA-round-1.md).) Reservation end times are exclusive, so a booking that ends exactly at midnight doesn't take the next day. Ranges are limited to 62 days per request.

The role is read on every request, so promoting or demoting a user takes effect on their next click, without signing in again.

---

## 8. API contract (new or changed in Phase 2)

| Method | Path | Notes |
|---|---|---|
| POST | `/accounts/session/` | `{idToken, next?}` → `{redirect, role}`; CSRF required; 20 per minute per client |
| POST | `/accounts/logout/` | Ends the session and signs the browser out of Firebase |
| GET | `/api/me/` | `{email, role, agency, display_name}` |
| GET | `/api/availability/?start=YYYY-MM-DD&end=YYYY-MM-DD` | `[{date, total, available}]`, `end` exclusive, max 62 days |
| GET | `/api/availability/day/?date=YYYY-MM-DD` | `{date, total, available, free_vehicles: [...]}` |
| GET | `/api/calendar/events/` | Now filtered by role (see §7) |
| POST | `/api/reservations/` | 409 body includes `conflicts` only for Admin/Scheduler |

### Status codes
| Code | When |
|---|---|
| 400 | Missing or invalid input |
| 401 | Missing, invalid, expired or revoked token; sign-in too old for a session |
| 403 | Email not verified or not allowed, Admin not approved, account disabled, role lacks access |
| 409 | Vehicle already reserved for the requested time |
| 429 | Too many sign-in attempts or reservation requests |
| 503 | Firebase or the database is unreachable |

---

## 9. Security

- **Token verification** checks the signature, expiry, audience (`govfleet-9a5e9`), issuer and revocation. Up to 10 s of clock difference is tolerated.
- **Login CSRF** is prevented: the session exchange requires Django's CSRF token.
- **Session fixation** is prevented: Django's `login()` issues a new session ID.
- **Open redirects** are prevented: `next` is only followed when it points to this site.
- **No account enumeration:** "Forgot password" shows the same message whether or not the email exists.
- **The service-account key** stays outside the repository and is never logged. Only its path is in `.env`.
- **Disabling an account** switches it off locally first, so access ends immediately even if Firebase is unreachable. It then disables the Firebase account and revokes its tokens.
- **No third-party scripts:** the Firebase SDK is served from the app; an import map redirects its internal gstatic URL to the local copy.

---

## 10. Testing

177 automated tests (pytest + pytest-django, PostgreSQL 17), also run by GitHub Actions on every pull request. Firebase is replaced by mocks in tests, so CI needs no credentials.

| File | Tests | Covers |
|---|---|---|
| `accounts/tests/test_email_policy.py` | 22 | Admin and User patterns, normalisation, agency extraction |
| `accounts/tests/test_account_service.py` | 23 | Sign-in rules, role keeping, provisioning, revoke, no-write fast path |
| `accounts/tests/test_firebase_wrapper.py` | 17 | SDK error mapping (401/503), revocation check, provisioning, disable/enable |
| `accounts/tests/test_http.py` | 36 | Bearer middleware, session sign-in (CSRF, stale token, throttle, `next`), logout, admin access, disable/enable actions, commands |
| `reservations/tests/test_availability.py` | 15 | Daily counts, midnight boundary, status filtering, range limits |
| `reservations/tests/test_api.py` | 31 | Role-filtered calendar and 409 responses, demotion takes effect immediately |
| Other F-01 suites | 33 | Unchanged F-01 behaviour, concurrency, resilience |

Required coverage from the project guidelines:

| Requirement | Tests |
|---|---|
| Firebase JWT middleware verification | `test_valid_bearer_token_authenticates`, `test_bearer_failures`, `test_bearer_unverified_email_is_403`, `test_bad_tokens_become_invalid_token` |
| RBAC enforcement | `test_admin_site_forbidden_for_non_admins`, `test_calendar_events_users_see_only_their_own`, `test_overlap_409_shows_conflict_times_to_staff`, `test_permission_classes` |
| 409 conflicts and concurrent booking | Kept from F-01 and still passing |

---

## 11. Known limitations and assumptions

1. **Project mailboxes are not real.** Accounts such as `govfleetadmin01@dict.gov.ph` are created with `create_admin` / `create_user`, which mark the email as verified. Their one-time password links expire after about an hour; running the command again prints a new one.
2. **Accounts disabled directly in the Firebase console** keep an existing GovFleet session for up to 8 hours. Use *Admin → Users → Disable selected accounts*, which ends sessions immediately.
3. **Sign-in throttling is per server process** (local-memory cache), like the reservation throttle. It moves to Redis in Phase 4.
4. **Google sign-in** only accepts Google accounts whose email follows the agency format, which in practice means Google Workspace accounts on `*.gov.ph`.
5. **Firebase's Authorized domains** must list the host the site is served from (`127.0.0.1` locally).

---

## 12. Next phases

| Phase | Work | Prerequisite |
|---|---|---|
| 3 | Scheduler workflow: approve/reject requests (with reason), assign driver and vehicle, requester cancellation | Phase 2 (merged) |
| 4 | Celery + Django-Celery-Beat + Redis: `Approved → Ongoing → Completed`, reminders, retries; move throttle cache to Redis | Redis installed |
| 5 | jsPDF trip tickets and utilization reports with empty-dataset handling | Phases 3–4 |

---

## 13. Post-review fixes (December 9, 2026)

A review of the finished branch led to these fixes, all in one follow-up commit.

| Item | Change | Verified by |
|---|---|---|
| Admin sign-in redirect | Opening an `/admin/` page while signed out now returns you to that page after sign-in. Before, the return address was `/admin/login/` itself, which answered 403 even for Admins, and any `&` in the address was cut off. | `test_admin_login_keeps_the_full_return_address`, `test_admin_lands_on_the_page_they_asked_for_after_signing_in`, `test_admin_login_ignores_offsite_next` |
| Disable / enable accounts | New actions in *Admin → Users* that update GovFleet and Firebase together and revoke tokens; *Active* made read-only; Admins can't disable themselves; a revoked Admin can't be re-enabled without re-approval | `test_disable_action_*`, `test_enable_action*`, `test_admin_cannot_disable_themselves`, `test_disabling_also_revokes_tokens` |
| Fewer database writes | A token sign-in that changes nothing no longer rewrites the profile (one read instead of a locked write) | `test_unchanged_sign_in_does_not_write`, `test_changed_details_are_still_saved` |
| Session ends when deactivated | Confirmed by test: a deactivated user is signed out on their next request | `test_deactivated_user_is_signed_out_on_next_request` |
| Demotion is immediate | Confirmed by test: a demoted Scheduler stops seeing others' bookings on the next request | `test_demoted_scheduler_loses_visibility_immediately` |
| Documentation | This report; vendored Firebase README (license, verified npm integrity, file hashes); README account-management notes; corrected test helper comment | — |
