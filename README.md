# NETKOM Attendance Portal (FastAPI + Vue 3)

HR logs in, registers workers with a face photo, then uploads site photos. Every person in a
photo is identified, checked for PPE (helmet, safety jacket, blue uniform shirt, safety shoes)
and, if requested, marked present for the day. Attendance can be viewed per week, month, year
or custom range, for one person or many, and exported to CSV.

## Run for development (Windows)

    cd backend
    python -m venv .venv
    .venv\Scripts\pip install -r requirements.txt
    .venv\Scripts\python -m uvicorn app.main:app --port 8000

    cd frontend
    npm install --legacy-peer-deps
    npm run dev            # http://localhost:5173

Default HR login: `hr` / `ChangeMe123!` (set `HR_USERNAME` / `HR_PASSWORD` before first start
to change it). Development data is in `backend/data/app.db` (SQLite).

Logging in with the default password only allows setting a new one (at least 10 characters);
the portal asks for it straight away. After `LOGIN_MAX_FAILS` (5) wrong passwords for one user
name within `LOGIN_LOCK_MINUTES` (15), that name is locked for the rest of the window.

Database changes: new tables are created automatically. A change to an existing table goes in
`backend/app/migrations.py` as the next numbered step; it runs once at startup (see the notes
at the top of that file).

## Run in production (Docker)

    copy .env.example .env     # set strong values
    docker compose up -d --build                # http://localhost:8080
    docker compose up -d --scale backend=4      # scale API containers

Stack: nginx (serves Vue build, load-balances /api) -> N FastAPI containers (each with
`WORKERS` uvicorn processes) -> PostgreSQL. The API is stateless (JWT auth, all data in the
database), so containers can be added on one or more hosts. Each process loads the models
once (~1 GB RAM per process on CPU). Face matching uses an in-memory matrix per process,
refreshed automatically when people are added or removed.

## Attendance API (for cameras / other systems)

Set `DEVICE_API_KEY` in `.env`, then:

    curl -H "X-API-Key: <key>" -F "file=@photo.jpg" http://<host>:8080/api/attendance/mark

The first scan of the day is the check-in. A scan at least `MIN_CHECKOUT_GAP_MIN` minutes
later (default 60) is the check-out; later scans move the check-out (the last one wins). Each
result carries `action`: `check_in`, `check_out` or `already`. HR tokens work too
(`Authorization: Bearer <token>`). Optional form fields: `lat`, `lon`, `check_location=true`
(refuse scans outside the person's site area) and, with a video instead of a photo,
`liveness_turns` (see Liveness below).

| Method | Path | Purpose |
|---|---|---|
| POST | /api/auth/login | `{username, password}` -> `{token}` |
| GET/DELETE | /api/people, /api/people/{id} | list / delete people |
| POST | /api/register | form: `name`, `employee_code?`, `file` (one face) |
| POST | /api/analyze | form: `file`, `mark_attendance` (true/false) |
| POST | /api/attendance/mark | form: `file`; HR token or X-API-Key |
| POST | /api/attendance/manual | `{person_id, day?}` |
| DELETE | /api/attendance/{person_id}/{day} | remove a record |
| GET | /api/attendance/report?start=&end=&person_ids=1,2 | summary + records |
| GET | /api/attendance/export.csv?start=&end=&person_ids=&site_id= | CSV daily log |
| GET | /api/attendance/export.xlsx?start=&end=&person_ids=&site_id= | Payroll Excel (summary, daily log, PPE missing) |
| GET | /api/reports/ppe, /api/reports/ppe.xlsx?start=&end=&site_id= | PPE missing by day and site |
| CRUD | /api/sites, /api/shifts, /api/holidays, /api/leaves | Settings page |
| POST | /api/people/assign | `{person_ids, site_id, set_site, shift_id, set_shift}` |
| GET/POST | /api/alerts/status, /api/alerts/test | email alerts |
| GET/POST/DELETE | /api/training/status, /feedback, /train, /data | PPE training |

Interactive docs: http://localhost:8000/docs

## Working time, sites, holidays, leave

Set these up on **Sites & settings**:

- **Shifts**: start, end (an end before the start is a night shift), grace minutes, overtime
  threshold, working days, one default shift. Late = check-in after start + grace. Overtime =
  time beyond the shift when it is at least the threshold; every minute worked on a day off
  or a holiday counts as overtime.
- **Sites**: optional location and radius. A person's shift comes from their own shift, else
  their site's shift, else the default shift.
- **Holidays** and **leave** (annual, sick, casual, unpaid, other) count as neither absent
  nor present.
- The payroll Excel has one row per person (working days, present, absent, leave, holidays,
  late, hours, overtime, attendance %). Its layout is generic: rename or reorder columns in
  `backend/app/reports.py` (`payroll_rows`) to match a customer's payroll software.

## Photo or video, and which PPE, per site

On **Sites & settings > Sites**, set the company defaults and, per site:

- **WhatsApp proof**: *video selfie* (head-turn liveness check, below), the right choice for
  office staff, or *photo*, quicker for field crews. With **crew photos** allowed, one photo
  of the team (e.g. taken by the supervisor) checks in everyone recognised in it. The bot
  replies with one line per person. Anyone in it whose site needs a video is refused.
- **Required PPE**: any of helmet, safety jacket, blue shirt, safety shoes. None ticked = an office with no PPE check. Every item is still detected and
  shown (unrequired ones greyed as "optional"). Only required items decide "PPE complete"
  and are stored on the attendance record and in the PPE report.

People without a site follow the company defaults. HR uploads in the portal and camera
devices are not limited by the proof rule. Gloves and glasses are no longer checked (they
were unreliable on real site photos); old settings that still list them are ignored.

The blue shirt is found by colour on the person's own pixels outside the vest. Under a vest
often only the sleeves show, and at night the blue is dull, so the limits are low: at least
0.4% of the person box visible as shirt (`SHIRT_MIN_VISIBLE`), 0.3% blue
(`SHIRT_MIN_BLUE_AREA`) and 16% of the visible shirt blue (`SHIRT_MIN_BLUE_SHARE`). When the
helmet model is unsure (both "helmet" and "no helmet"), the middle of the head is checked
for a white or coloured shell, white also under orange or purple street light. Both were
tuned on 45 workers from real crew photos (all correct after, 9 wrong before).

## Running 24 hours a day (Windows)

    run_all.bat                                                # once: installs everything
    powershell -ExecutionPolicy Bypass -File install_autostart.ps1

`install_autostart.ps1` adds a scheduled task that starts `server_watchdog.ps1` at log-on, and
turns off sleep on mains power. The watchdog serves the whole portal on
http://localhost:8000 (API + built pages, no separate frontend). It restarts the server within
seconds if it crashes, or after 90 s without an answer. The server restarts the WhatsApp bot
within a minute if it stops, and after 10 minutes if it stays disconnected. `run_server.bat`
runs the watchdog in a window instead. `stop_all.bat` stops everything (including the task's
run); `install_autostart.ps1 -Uninstall` removes the task. Logs: `backend\data\watchdog.log`.
After a reboot the portal starts when this Windows user logs on, so turn on automatic sign-in,
and email alerts, so you hear about problems. A PC that is switched off or loses internet still
stops attendance: a small always-on server or VPS is more reliable than a desk PC.

## WhatsApp location and liveness

For people whose site needs a video, the bot answers a photo with a random
challenge ("turn your head LEFT ➜ RIGHT ➜ LEFT") and expects a short selfie video doing it. The
server counts the turns from the face landmarks. It checks that the nose moves *in front of*
the face plane (a printed or on-screen photo is flat, however it is tilted or moved), and
that the same person is in the whole video. Try a video locally with:

    cd backend && .venv\Scripts\python -m app.liveness video.mp4 3

The server logs the measurements of every video ("liveness video ..." in the server log:
reason, turns seen, depth, roll speed/range), so a refusal can be explained. To keep refused
videos for checking, set `LIVENESS_KEEP_FAILED=data/liveness_failed` (off by default: the videos
show employees' faces; delete them when done).

Any real head turn is accepted, even if the person turned more or fewer times than asked. Set
`LIVENESS_EXACT_TURNS=true` to require the exact number of turns (stricter against replayed videos).

Settings: `LIVENESS_DEPTH` (default 0.06) and `LIVENESS_DEPTH_AGREEMENT` (0.5). They were
tuned on synthetic head-turn videos and photo attacks. Check them with a few real phone
videos from your workers before relying on them.

Each employee may have up to `MAX_IMAGES_PER_HOUR` (default 10) photos/videos *checked* per
hour. Ones the bot turns away itself (a photo where a video is needed, too old, forwarded, a
repeat) do not count.

If a person's site has a location, they must also share their location on WhatsApp (current
location, not a forwarded or searched place, at most `LOCATION_MAX_AGE_S` old). A video sent
first is kept until the location arrives. A fake-GPS app can still defeat the location check.

## Reminders, leave requests, group photos and stored photos (WhatsApp bot page)

- **Reminders**: at 08:00 (check-in) and 17:00 (check-out) by default, the bot messages employees who
  have not checked in / out yet. Not on days off, holidays or approved leave. Each person can have own
  times (WhatsApp bot page, or in the chat: `remind 07:30 17:00`, `remind off`). To protect the number,
  the bot writes first only to employees who wrote to it in the last 30 days, and spaces messages out.
- **Leave from the chat**: `leave 15/12 sick`, `leave 20/12 to 24/12 annual`. The request is *pending*
  until HR approves or rejects it (Sites & settings > Leave); the employee is told on WhatsApp.
- **Group photos**: photos posted in the watched group(s) (default "UAE NETKOM HSE PROGRAM"; the bot's
  number must be a member) check in everyone recognised, at the time the photo was posted. The bot
  posts nothing in the group; the records show in the portal with source "WhatsApp group".
- **Stored photos/videos**: the photo or video of each check-in / check-out is kept for 90 days
  (data/proofs) and shown in Attendance (tick one person, then "In" / "Out" in their log).
- **PPE training photos** are listed in Sites & settings > PPE training, each with a Delete button.

Head-turn videos are accepted whatever number of turns the person makes, as long as the turn is real
(`LIVENESS_EXACT_TURNS=true` asks for the exact number again).

## Email alerts

Set `SMTP_HOST`, `SMTP_PORT` (587), `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` and
`ALERT_EMAILS` (comma-separated). The server emails when the WhatsApp bot stops (and restarts
it), when WhatsApp is unlinked or disconnected for a while, and when disk space is low
(`DISK_MIN_FREE_GB`, default 5, `DISK_MIN_FREE_PCT`, default 10). It sends a reminder every `ALERT_REPEAT_HOURS` and a
"resolved" email when the problem clears. Test it on **Sites & settings > Email alerts**.

## Models (all pretrained, downloaded on first start)

- Faces: YuNet detection + SFace recognition (OpenCV Zoo). Match threshold cosine 0.363.
  Each registered person can match only one face per photo.
- People with outlines: YOLOv8s-seg (COCO).
- Helmet + safety vest: YOLO11m hard-hat/vest model (wesjos/Yolo-hard-hat-safety-vest).
- Safety shoes (+ second helmet opinion): YOLOv8m PPE model (keremberke).
- Blue uniform shirt: colour of the person's own pixels around the torso, ignoring skin and
  the vest. Tune in `backend/app/ppe_service.py` (`blue_shirt`).

Each helmet/vest/shoe detection is given to exactly one person, so people standing close
together do not share PPE. Safety shoes and blue shirt are the least reliable checks.

**Teaching the checks with site photos:** on Detect & mark, press "PPE answer wrong? Correct
it", tick what each person really wears and save. After about 30 corrected people per item
(with "yes" and "no" examples), press Train on Sites & settings > PPE training. One small
classifier per item is trained on the body region's colours plus features from the PPE
detector. It is switched on only if it beats the built-in rule on held-back photos. Photos
are stored in `data/ppe_training`; delete them there or with the "Delete training photos"
button.
