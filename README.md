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

Every recognised person in the photo is marked present today (one record per person per day;
repeats return `newly_marked: false`). HR tokens work too (`Authorization: Bearer <token>`).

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
| GET | /api/attendance/export.csv?start=&end=&person_ids= | CSV |

Interactive docs: http://localhost:8000/docs

## Models (all pretrained, downloaded on first start)

- Faces: YuNet detection + SFace recognition (OpenCV Zoo). Match threshold cosine 0.363.
  Each registered person can match only one face per photo.
- People with outlines: YOLOv8s-seg (COCO).
- Helmet + safety vest: YOLO11m hard-hat/vest model (wesjos/Yolo-hard-hat-safety-vest).
- Safety shoes (+ second helmet opinion): YOLOv8m PPE model (keremberke).
- Blue uniform shirt: colour of the person's own pixels around the torso, ignoring skin and
  the vest. Tune in `backend/app/ppe_service.py` (`blue_shirt`).

Each helmet/vest/shoe detection is given to exactly one person, so people standing close
together do not share PPE. Safety shoes and blue shirt are the least reliable checks; for
best results, fine-tune on your own labelled site photos.
