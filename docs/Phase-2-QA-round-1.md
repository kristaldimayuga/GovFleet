# Phase 2 QA Round 1 — Findings and Fixes

| | |
|---|---|
| **Project** | GovFleet — Government Vehicle Reservation and Fleet Management System |
| **Course** | CS 413 Advanced Software Engineering · Group 7 |
| **Tested** | Phase 2 (Firebase Authentication + RBAC), merged in PR #3 |
| **Date** | December 9, 2026 |
| **Fix branch** | `fix/phase2-qa` |
| **Result** | 5 findings fixed, 2 suggestions applied; 245/245 automated tests passing |

This document records the five findings from the group's first QA pass on Phase 2 and how each one was fixed. Findings 01, 03 and 04 needed the request-approval workflow that was planned for Phase 3, so that workflow is delivered here (without driver assignment, which is still planned).

---

## 1. Findings

| # | Role | Finding | Fix | Tests |
|---|---|---|---|---|
| 01 | User | No section where a user can see whether their vehicle request was approved | New **My requests** page: every request with its status (Pending / Approved / Rejected / Cancelled), the rejection reason, and a **Cancel** button until the trip starts. The calendar's confirmation and event details link to it. | `test_api_my_requests_*`, `test_api_cancel_*`, `test_requester_can_cancel_pending_or_approved`, `test_my_requests_page_for_any_user` |
| 02 | Admin | Add 20 vehicles to the database; they must be there whenever an Admin signs in | Migration `0003_seed_sample_fleet` adds 20 sample vehicles (`SGA 1001`–`SGA 1020`) to every database (each member's and CI). `manage.py seed_vehicles` restores any that are deleted. Existing vehicles are never changed. | `test_sample_fleet_has_20_unique_vehicles`, `test_seeding_is_idempotent_and_never_overwrites`, `test_seed_vehicles_command`, `test_migration_seeds_the_fleet` |
| 03 | Admin | No Approve / Reject button | New **Requests** page for Admins and Schedulers with **Approve** and **Reject…** (a reason is required and shown to the requester), filters by status, and a pending-count badge in the menu. The same actions are available in *Admin → Reservations*. | `test_api_approve_by_staff`, `test_api_users_cannot_review`, `test_api_reject*`, `test_admin_approve_action`, `test_admin_reject_action_asks_for_a_reason`, `test_review_page_is_staff_only` |
| 04 | Admin | Allow several requests for the same time while that time is not yet approved | Pending requests no longer hold the vehicle; only **approved** (and ongoing) trips do. The database constraint now covers only approved/ongoing trips. When one request is approved, the overlapping ones **stay pending** (group decision) but can't be approved (409); the Requests page marks them. | `test_overlapping_pending_requests_from_different_people_are_allowed`, `test_competing_request_cannot_be_approved_after_one_is`, `test_approving_one_leaves_competing_requests_pending`, `test_database_allows_overlapping_pending_requests`, `test_concurrent_approvals_of_overlapping_requests_approve_exactly_one` |
| 05 | Admin | Show IDs as 001 instead of 1, 2, 3 | Requests are shown as `RES-001` and vehicles as `VEH-001` on every page, in the API (`display_id`) and in the Django admin. Display only; database keys are unchanged. Numbers grow past 999 (`RES-1000`). | `test_display_id_format`, `test_models_expose_display_ids`, `test_api_returns_display_ids`, `test_admin_*_shows_ids*` |

### Suggestions applied

| Suggestion | Change |
|---|---|
| Hide *Groups* in the admin page | Removed from *Authentication and Authorization*. GovFleet's access comes from each user's role, so Django's permission groups had no effect and could mislead. (`test_groups_are_not_in_the_admin`) |
| Update CI actions | `actions/checkout@v7` and `actions/setup-python@v7`, which run on Node 24 (GitHub deprecated Node 20). |

---

## 2. Request lifecycle

```text
PENDING ──approve──► APPROVED      Admin/Scheduler; vehicle must be free at that time
   │  └──reject───► REJECTED       Admin/Scheduler; reason required
   └──────┴─cancel─► CANCELLED     The requester, until the trip starts
```

| Rule | Response if broken |
|---|---|
| Only Admins and Schedulers approve or reject | `403` |
| Only pending requests can be approved or rejected | `409 invalid_status` |
| A request can't be approved after its start time (it can still be rejected) | `409 invalid_status` |
| A request can't be approved if the vehicle is approved for an overlapping trip, or deactivated | `409 vehicle_unavailable` (with the conflicting `RES-` IDs for staff) |
| Rejecting needs a reason (max 500 characters) | `400` |
| Only the requester can cancel, and only pending/approved trips that haven't started | `404` (others' requests) / `409` |
| One person can't file two pending requests for the same vehicle and overlapping time | `409` |
| A new request for a time the vehicle is already **approved** for | `409` |

**Concurrency.** Approving locks the vehicle row and then the reservation row, in the same order as creating a request, so two Schedulers approving competing requests at the same moment can't both succeed. The PostgreSQL exclusion constraint on approved/ongoing trips is the final guard. A test runs two simultaneous approvals and checks that exactly one wins.

**Visibility is unchanged.** Users still see only their own requests and daily free-vehicle counts. Rejection reasons are shown to the requester; who reviewed a request is shown only to Admins and Schedulers.

---

## 3. What changed

| Layer | Files |
|---|---|
| Data | `reservations/models.py` (review fields, `display_id`, constraint covers approved/ongoing only); migrations `0002`, `0003`; `reservations/fleet_seed.py` |
| Business logic | `reservations/services/workflow_service.py` (new: approve, reject, cancel, my requests, review queue); `reservation_service.py` (pending no longer blocks; duplicate-request guard) |
| API | `reservations/api/views.py`, `serializers.py`, `urls.py`: `/api/reservations/mine/`, `/review/`, `/<id>/approve/`, `/<id>/reject/`, `/<id>/cancel/` |
| Pages | `my_requests.html` + `my_requests.js`, `review.html` + `review.js`, shared `common.js`; navigation and badge in `base.html` (`reservations/context_processors.py`); calendar shows IDs and links |
| Admin | `reservations/admin.py` (IDs, Approve/Reject actions, read-only status, link to Requests page); `accounts/admin.py` (Groups hidden) |
| Commands | `manage.py seed_vehicles` |
| CI | `.github/workflows/ci.yml` |

---

## 4. Re-test checklist

1. Run `manage.py migrate`, then confirm *Admin → Vehicles* lists the 20 sample vehicles with `VEH-` IDs.
2. As a User, request a vehicle and time. The confirmation shows `RES-0xx` and links to *My requests*, where it is **Pending**.
3. As a second User, request the **same vehicle and time**. It is accepted (Finding 04).
4. As the first User, request the same vehicle and time again. It is refused, because you already have a pending request.
5. As an Admin or Scheduler, open *Requests*. Both requests are listed, each marked "1 other pending request".
6. Approve one. The other now says the vehicle is already approved, and it has no Approve button.
7. Reject the other with a reason. That User sees **Rejected** and the reason in *My requests*.
8. As the approved User, cancel in *My requests*. The vehicle becomes free again in the day's count.
9. Try *Admin → Reservations → Approve / Reject selected* and check that the status field can't be edited.
10. Check that *Groups* is gone from the admin home page.
