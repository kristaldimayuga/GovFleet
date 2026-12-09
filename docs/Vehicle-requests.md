# Vehicle Requests — Ask the Admins to Add a Vehicle to the Fleet

| | |
|---|---|
| **Project** | GovFleet — Government Vehicle Reservation and Fleet Management System |
| **Course** | CS 413 Advanced Software Engineering · Group 7 |
| **Branch** | `feature/vehicle-requests` |
| **Date** | December 10, 2026 |
| **Result** | 45 new tests; 290/290 automated tests passing |

Users can already reserve the vehicles in the fleet. This feature covers the opposite case: the fleet doesn't have the kind of vehicle someone needs. A user asks the Admins for it, for example **a 50-seat bus**. An Admin finds a matching vehicle and **registers it**, which adds it to the fleet and links it to the request. The user can then reserve it on the calendar like any other vehicle.

---

## 1. Decisions

| Question | Decision |
|---|---|
| What is requested? | A **new** vehicle for the fleet (type, seats, reason). No trip dates; trips are still booked on the calendar. |
| What does approving do? | The Admin **registers the new vehicle** (plate number, make/model, type, seats). The vehicle is created and linked to the request in one transaction: both happen or neither does. An existing vehicle can't be used. |
| Who reviews? | **Admins only.** Schedulers and Users get `403`. |
| A separate "Sourcing" status while the Admin looks for a vehicle? | **No.** The request stays *Pending* until it is registered (*Approved*) or *Rejected*. |
| Must the vehicle match exactly? | **Warn only.** The form is pre-filled with the requested type and seats. If the vehicle has fewer seats, the page warns and asks the Admin to confirm, but the Admin can still save. |

---

## 2. Lifecycle

```text
PENDING ──approve──► APPROVED      Admin registers the new vehicle (added to the fleet, linked here)
   │  └──reject───► REJECTED       Admin; a reason is required and shown to the requester
   └──cancel───────► CANCELLED     The requester, while still pending
```

| Rule | Response if broken |
|---|---|
| Only Admins can list, approve or reject vehicle requests | `403` |
| Only pending requests can be approved or rejected | `409 invalid_status` |
| Vehicle type is required (max 50); seats 1–60; a reason is required (max 500) | `400` |
| One person can have at most **5** pending vehicle requests | `400` |
| Submitting is rate-limited per user (`THROTTLE_VEHICLE_REQUEST_CREATE`, default `10/hour`) | `429` |
| Approving needs plate number (max 20), make/model (max 100), type and seats (1–60) | `400` (field errors) |
| The plate number must not already be in the fleet (case and spacing ignored, so `nbc  1234` is saved as `NBC 1234`) | `400 plate_number` |
| Rejecting needs a reason | `400` |
| Only the requester can cancel, and only while pending | `404` (others' requests) / `409` |

**Data integrity.** A database check guarantees that an approved request always has a linked vehicle (`vehicle_request_approved_has_vehicle`). A vehicle that fulfilled a request can't be deleted (`PROTECT`); retire it by deactivating it, as with any vehicle. Review actions lock the request row, so two Admins acting at the same moment can't both change it. The plate's unique constraint is the final guard against registering the same vehicle twice.

**Visibility.** Users see only their own vehicle requests: the status, the rejection reason, and the vehicle registered for them. They don't see who reviewed a request. Admins see every request with the requester and the reviewer.

---

## 3. How to use it

**User (e.g. `rctorres@dict.gov.ph`)**
1. Open **Request a vehicle** in the menu.
2. Enter the vehicle type (`Bus`), seats (`50`) and why the fleet needs it, then click **Send request to Admin**.
3. The request appears under *My vehicle requests* as **Pending** (`VRQ-001`). It can be cancelled while pending.
4. Once approved, it shows **Approved — Fulfilled by NBC 1234 — Hino RK1J (VEH-021)** with a link to reserve it on the calendar. If rejected, it shows the reason.

**Admin (e.g. `govfleetadmin03@dict.gov.ph`)**
1. Open **Vehicle requests** in the menu. The badge shows how many are pending.
2. Find a vehicle that matches the request.
3. Click **Approve…**. The *Register the vehicle* form is pre-filled with the requested type and seats. Enter the plate number and make/model, then click **Register and approve**.
4. Or click **Reject…** and give a reason.
5. The history is also visible, read-only, under *Admin → Vehicle requests*.

---

## 4. API

| Method | Endpoint | Who | Purpose |
|---|---|---|---|
| POST | `/api/vehicle-requests/` | Any signed-in user | `{"vehicle_type", "capacity", "reason"}`; rate-limited |
| GET | `/api/vehicle-requests/mine/` | Any signed-in user | Own requests with status, rejection reason, `fulfilled_by` and `can_cancel` |
| POST | `/api/vehicle-requests/<id>/cancel/` | The requester | Cancel while pending |
| GET | `/api/vehicle-requests/review/?status=PENDING\|APPROVED\|REJECTED\|CANCELLED\|ALL` | Admin | Requests to review (pending: oldest first) |
| POST | `/api/vehicle-requests/<id>/approve/` | Admin | `{"plate_number", "name", "vehicle_type", "capacity"}`: registers the new vehicle and approves |
| POST | `/api/vehicle-requests/<id>/reject/` | Admin | `{"reason": "..."}` |

Pages: `/reservations/request-vehicle/` (everyone) and `/reservations/vehicle-requests/` (Admins).

---

## 5. What changed

| Layer | Files |
|---|---|
| Data | `reservations/models.py` (`VehicleRequest`, display ID `VRQ-001`, two check constraints); migration `0004_vehiclerequest` |
| Business logic | `reservations/services/vehicle_request_service.py` (new: submit, approve-by-registering, reject, cancel, my requests, review queue, pending count) |
| API | `reservations/api/views.py`, `serializers.py`, `urls.py` |
| Pages | `vehicle_request.html` + `vehicle_request.js` (users), `vehicle_request_review.html` + `vehicle_request_review.js` (Admins); menu links and badge in `base.html` / `context_processors.py`; styles in `govfleet.css` |
| Admin | `reservations/admin.py` (read-only *Vehicle requests*) |
| Settings | `THROTTLE_VEHICLE_REQUEST_CREATE` in `govfleet/settings.py` and `.env.example` |
| Tests | `reservations/tests/test_vehicle_requests.py` (45 tests) |

---

## 6. Test checklist

1. Run `manage.py migrate` (adds the `VehicleRequest` table).
2. As a User, open *Request a vehicle* and send "Bus, 50 seats". It is listed as **Pending** with a `VRQ-` ID.
3. Try seats `0` or an empty reason. The form refuses it.
4. As an Admin, open *Vehicle requests*. The badge shows the count, and the request is listed with the requester.
5. Click **Approve…** and enter a plate that is already in the fleet (e.g. `SGA 1001`). The error appears under the plate number, and nothing is saved.
6. Change the seats to `45`. A warning appears, and saving asks for confirmation.
7. Enter a new plate and make/model, then click **Register and approve**. The bus appears in *Admin → Vehicles* and in the calendar's vehicle list.
8. As the User, the request shows **Approved** with the new bus. Reserve it on the calendar.
9. Send another request and reject it with a reason as the Admin. The User sees **Rejected** and the reason.
10. As a Scheduler, open `/reservations/vehicle-requests/`. It returns 403, and the menu has no *Vehicle requests* link.
