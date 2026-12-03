# NETKOM WhatsApp Attendance Bot

Employees send a selfie to a dedicated WhatsApp number. The bot checks the sender's phone
against an authorized list, sends the photo to the portal for face recognition, and confirms
attendance only if the recognized face is the sender's own employee record.

The bot never writes to the database. It calls the portal API with `X-API-Key`.

## Findings about the portal this design is based on

| Item | Finding |
|---|---|
| `POST /api/attendance/mark` | Auth: HR bearer or `X-API-Key` (= `DEVICE_API_KEY`). Marks **every** recognized person in the image, immediately. Idempotent per person per day (`newly_marked`). |
| `POST /api/analyze` | Recognition without marking, but HR bearer only. A device key cannot use it. |
| Employee table | `people` has `id`, `name`, `employee_code`. **No phone number.** |
| Pipeline | OpenCV YuNet + SFace, cosine threshold 0.363. No liveness detection. |

Consequence: calling `/mark` alone cannot protect against a sender submitting a colleague's
photo, because the colleague would be marked before the bot could object. So this change adds
one **additive** endpoint, `POST /api/attendance/verify` (backend/app/main.py, 9 lines). It
runs the same `analyze()` pipeline with the same auth and records nothing. Existing endpoints,
models, database schema and frontend are unchanged.

Because the portal has no phone column, the phone-to-employee mapping lives in a CSV on the bot
host (`phone,person_id,name`), where `person_id` is the id shown in the portal's people list.

## Flow

1. Ignore groups, own messages, non-images. Claim the WhatsApp message id (duplicates dropped).
2. Sender phone must be in the CSV (LID addresses are resolved to phone numbers). Otherwise silent ignore.
3. Per-sender rate limit, message age limit, forwarded-photo rejection.
4. Download, check size, check real file type by magic bytes (JPEG/PNG/WebP), reject a previously used image (SHA-256).
5. `POST /verify`. Require exactly one face, known, and `person_id` equal to the sender's mapped id. The caption is never used.
6. `POST /mark`. Confirm the response lists exactly that employee, then reply.
7. Delete the temp file (also on errors; stale files swept at startup).

## Library choice

Python: **neonize 0.12.4** (Python bindings for Go `whatsmeow`, multi-device protocol, no browser).
Checked: PyPI release Nov 2026, repo not archived, `whatsmeow` active Dec 2026. Verified in this
repo that it installs on Windows/Python 3.13 and exposes QR pairing, `MessageEv`,
`download_any`, `send_message`, and LID-to-phone lookup. No Node.js adapter was needed.
Not verified here: a live QR login against WhatsApp (needs a real phone).

## Linking from the portal (recommended)

With the bot installed (venv + requirements below) and DEVICE_API_KEY set on the backend, open the portal > **WhatsApp bot**. Click **Link WhatsApp**, scan the QR shown there, and enter employee phone numbers. The backend runs the bot as a child process, restarts it with the server once linked (`WHATSAPP_AUTOSTART=false` disables this), and applies phone changes immediately. This needs the backend and bot on the same machine (not the stock docker-compose layout). Optional backend settings: `WHATSAPP_BOT_DIR`, `WHATSAPP_BOT_PYTHON`, `WHATSAPP_API_URL` (default http://127.0.0.1:8000).

## Setup (Windows)

```powershell
cd whatsapp_bot
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env
copy employees.example.csv employees.csv   # edit
.\.venv\Scripts\python -m bot
```

## Setup (Linux)

```bash
cd whatsapp_bot
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env && cp employees.example.csv employees.csv   # edit
.venv/bin/python -m bot
```

On first start a QR code prints in the terminal and is saved as `data/login_qr.png` (use the PNG if the console cannot show it; it is deleted once linked). On the **dedicated bot phone**: WhatsApp >
Linked devices > Link a device. The session is stored in `data/whatsapp_session*`
(WhatsApp credentials; keep private, back up, never commit).

FFmpeg is optional; neonize warns about it, but this bot only handles photos.

## Deployment

- Backend: set `DEVICE_API_KEY` (already supported by docker-compose) and deploy the updated backend so `/verify` exists.
- Use HTTPS for `ATTENDANCE_API_URL` unless the bot and API share a host (the bot refuses plain http to remote hosts).
- Linux: copy `netkom-whatsapp-bot.service` to `/etc/systemd/system/`, adjust paths and user, `systemctl enable --now netkom-whatsapp-bot`. Run the first QR login interactively before enabling the service.
- Windows: run under NSSM or Task Scheduler ("at startup", restart on failure) with the working directory set to `whatsapp_bot`.
- Run exactly one bot instance per WhatsApp session.
- Logs: `data/bot.log` (rotating). Phone numbers are masked; the API key is never logged.

## Tests

```
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\.venv\Scripts\python -m pytest
```

WhatsApp and the backend are mocked (httpx `MockTransport`, real neonize protobuf objects).

## Limitations

- **No liveness detection.** A photo of a photo or a screen can pass recognition. The replay hash, age limit and forwarded-photo rejection only reduce casual abuse. WhatsApp strips EXIF and location, so capture time and place cannot be verified.
- Phone numbers can be spoofed only by taking over the SIM or WhatsApp account; the bot trusts the account.
- The check between `/verify` and `/mark` is two separate recognition runs; they could theoretically differ if embeddings change in between. The bot confirms the `/mark` result lists only the sender.
- If `/mark` is called after a rare mismatch, the bot cannot undo it (the device key cannot delete). HR can delete records in the portal.
- Image dedupe by hash fails if the same photo is re-encoded.
- State (dedupe, rate limit) is in local SQLite; one instance only.
- Not tested with a real phone: QR scan, receiving real WhatsApp images and sending replies are untested. Everything up to the QR code was run live (see below).

## WhatsApp policy risks

neonize/whatsmeow is an **unofficial** client. WhatsApp's Terms prohibit unauthorized
automated access, and accounts that automate can be banned. Mitigations: use a dedicated
number you can afford to lose, reply only to known employees, keep volume low, do not message
unsolicited, avoid groups. For a production-grade, policy-compliant setup use the official
WhatsApp Business Cloud API (webhook-based; the handler in `bot/handler.py` is transport-independent and can be reused).


