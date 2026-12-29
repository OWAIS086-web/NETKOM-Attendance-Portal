"""HSE AI module: separate data, group photos in, results per worker, review and training counts.

Runs in a child process with its own DATA_DIR, so the real data/hse database is never touched."""
import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent

CHILD = r'''
import json, sys
import numpy as np
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app import security
from hse import api, engine, jobs, store, wa

# A fake detector: two workers per photo; the first wears everything, the second has no helmet.
def fake_analyze(img):
    return [{"box": [10, 10, 100, 300], "face": [30, 15, 70, 60], "worker_id": 1, "face_score": 0.7,
             "helmet": True, "safety_jacket": True, "blue_shirt": True, "safety_shoes": True},
            {"box": [150, 10, 250, 300], "face": None, "worker_id": None, "face_score": None,
             "helmet": False, "safety_jacket": True, "blue_shirt": True, "safety_shoes": True}]
engine.analyze = fake_analyze
engine.load_image = lambda p: np.zeros((400, 600, 3), np.uint8)

app = FastAPI(); app.include_router(api.router)
app.dependency_overrides[security.current_hr] = lambda: "hr"
app.dependency_overrides[security.hr_or_device] = lambda: "device"
c = TestClient(app)

# workers: parsed from user-data style names, one face sample each
assert engine.parse_user_file(__import__("pathlib").Path("Aamir_Shehzad-20023058796914.jpg")) == ("Aamir Shehzad", "20023058796914")
wid = jobs.save_worker("Aamir Shehzad", "20023058796914", b"x", ".jpg", np.ones(128, np.float32))
assert wid == 1 and jobs.save_worker("Aamir S.", "20023058796914", b"y", ".jpg", np.ones(128, np.float32)) == 1
assert store.one("SELECT count(*) n FROM embeddings")["n"] == 1          # updated, not duplicated
m = engine.match([np.ones(128, np.float32), -np.ones(128, np.float32)])
assert m[0][0] == 1 and m[1][0] is None and abs(m[0][1] - 1) < 1e-4

# a group photo arrives (from the watcher), then the names written under it
r = c.post("/api/hse/ingest", files={"file": ("a.jpg", b"img-bytes", "image/jpeg")},
           data={"msg_id": "M1", "sender": "Site lead", "caption": "", "group_name": "UAE NETKOM HSE PROGRAM"}).json()
assert r["duplicate"] is False
assert c.post("/api/hse/ingest", files={"file": ("a.jpg", b"img-bytes", "image/jpeg")},
              data={"msg_id": "M1"}).json()["duplicate"] is True
assert c.post("/api/hse/ingest/names", json={"sender": "Site lead", "text": "Aamir / Bilal"}).json()["updated"] == 1
jobs.check_photo(r["id"])

ph = c.get(f"/api/hse/photos/{r['id']}").json()
assert ph["names"] == "Aamir / Bilal" and len(ph["people"]) == 2 and ph["compliant"] is False
assert ph["people"][0]["name"] == "Aamir S." and ph["people"][0]["compliant"]
assert ph["people"][1]["missing"] == ["Helmet"]
d = c.get("/api/hse/dashboard").json()
assert d["today"]["people"] == 2 and d["today"]["compliant"] == 1 and d["today"]["missing"]["Helmet"] == 1
assert d["not_compliant"][0]["missing"] == ["Helmet"]
assert c.get("/api/hse/photos?only=problems").json()["total"] == 1

# HR corrects worker 2: actually wears a helmet. The correction wins everywhere.
p2 = ph["people"][1]["id"]
c.put(f"/api/hse/people/{p2}", json={"helmet": True, "safety_jacket": True, "blue_shirt": True, "safety_shoes": True,
                                     "worker_id": None})
assert c.get(f"/api/hse/photos/{r['id']}").json()["compliant"] is True
assert c.get("/api/hse/dashboard").json()["today"]["compliant"] == 2
assert c.put(f"/api/hse/people/{p2}", json={"helmet": True, "safety_jacket": True, "blue_shirt": True,
                                            "safety_shoes": True, "worker_id": 99}).status_code == 422
# checking the photo again keeps the review (and still the 2 workers)
jobs.check_photo(r["id"])
again = c.get(f"/api/hse/photos/{r['id']}").json()
assert len(again["people"]) == 2 and again["people"][1]["reviewed"] and again["people"][1]["ppe"]["helmet"] is True
assert again["people"][1]["detected"]["helmet"] is False

# present: the recognised worker, with the gear of their latest photo; CSV download
pr = c.get("/api/hse/presence").json()
assert pr["summary"]["present"] == 1 and pr["present"][0]["name"] == "Aamir S." and pr["present"][0]["compliant"]
assert pr["unknown_faces"] == 0 and pr["absent"] == []
from datetime import date
csv = c.get(f"/api/hse/presence.csv?start={date.today()}&end={date.today()}").text
assert "Aamir S." in csv and "All gear" in csv

# scorecard: 1 point for present + 1 per gear item, out of 5 per site day
sc = c.get("/api/hse/scorecard?days=90").json()
today = date.today().isoformat()
assert sc["site_days"] == [today]
w1 = sc["workers"][0]
assert w1["days"][today]["score"] == 5 and w1["percent"] == 100 and w1["present_days"] == 1 and w1["full_days"] == 1
p1 = again["people"][0]["id"]
c.put(f"/api/hse/people/{p1}", json={"helmet": False, "safety_jacket": True, "blue_shirt": True, "safety_shoes": True,
                                     "worker_id": 1})
w1 = c.get("/api/hse/scorecard?days=7").json()["workers"][0]
assert w1["days"][today]["score"] == 4 and w1["percent"] == 80 and w1["days"][today]["missing"] == ["Helmet"]
assert w1["items"]["helmet"] == 0 and w1["items"]["safety_shoes"] == 1
mo = c.get("/api/hse/scorecard/monthly?months=3").json()
this = today[:7]
assert [m["month"] for m in mo["months"]][-1] == this and len(mo["months"]) == 3
m1 = mo["workers"][0]["months"][this]
assert (m1["points"], m1["max"], m1["percent"], m1["present_days"]) == (4, 5, 80, 1) and mo["months"][-1]["team_percent"] == 80
assert "80" in c.get("/api/hse/scorecard/monthly.csv?months=3").text
scsv = c.get("/api/hse/scorecard.csv?days=90").text
assert "Aamir S." in scsv and "Score %" in scsv and today in scsv
c.put(f"/api/hse/people/{p1}", json={"helmet": True, "safety_jacket": True, "blue_shirt": True, "safety_shoes": True,
                                     "worker_id": 1})

# test a photo: result now; with save=true it is kept and checked at once
t = c.post("/api/hse/test", files={"file": ("t.jpg", b"x", "image/jpeg")}, data={"save": "true"}).json()
assert t["status"] == "done" and len(t["people"]) == 2 and t["people"][0]["name"] == "Aamir S."

# old training photos stay out of the pages
jobs.add_photo(b"train", "training", msg_id="train:x.jpg")
assert c.get("/api/hse/photos").json()["total"] == 2 and c.get("/api/hse/dashboard").json()["today"]["photos"] == 2

# register: one face per photo; the same employee ID adds a face photo; edit
one_face = [np.array([30, 15, 40, 45], np.float32)]          # x, y, w, h: the first worker of fake_analyze
engine.faces.detect = lambda img: one_face
engine.faces.embed = lambda img, f: np.ones(128, np.float32)
import cv2
ok, png = cv2.imencode(".png", np.zeros((20, 20, 3), np.uint8))
r1 = c.post("/api/hse/workers", data={"name": "Bilal Khan", "employee_id": "555"}, files={"file": ("f.png", png.tobytes(), "image/png")}).json()
r2 = c.post("/api/hse/workers", data={"name": "Bilal Khan", "employee_id": "555"}, files={"file": ("f.png", png.tobytes(), "image/png")}).json()
assert r1["new"] and not r2["new"] and r2["id"] == r1["id"] and r2["samples"] == 2
assert r1["face"] == [30, 15, 70, 60] and r1["gear"]["ppe"]["helmet"] is True     # shown on the Register page
engine.faces.detect = lambda img: one_face * 2
assert c.post("/api/hse/workers", data={"name": "Two People"}, files={"file": ("f.png", png.tobytes(), "image/png")}).status_code == 422
assert c.put(f"/api/hse/workers/{r1['id']}", json={"name": "Bilal A. Khan", "employee_id": "20023058796914"}).status_code == 409
assert c.put(f"/api/hse/workers/{r1['id']}", json={"name": "Bilal A. Khan", "employee_id": "556"}).json()["ok"]

# HSE WhatsApp: not linked here, the default group
s = c.get("/api/hse/whatsapp").json()
assert s["group"] == "UAE NETKOM HSE PROGRAM" and s["running"] is False and s["linked"] is False
c.put("/api/hse/whatsapp/group", json={"group": "Other HSE"})
assert c.get("/api/hse/whatsapp").json()["group"] == "Other HSE"

# deleting a worker keeps the results, as Unknown
c.delete("/api/hse/workers/1")
assert c.get(f"/api/hse/photos/{r['id']}").json()["people"][0]["name"] is None
assert str(store.DB_PATH).startswith(sys.argv[1])
print("OK")
'''

def _env(tmp_path):
    return {**os.environ, "DATA_DIR": str(tmp_path / "data"), "HSE_WORKER": "false", "PYTHONUTF8": "1",
            "PYTHONPATH": str(BACKEND)}


def test_hse_module_end_to_end(tmp_path):
    p = subprocess.run([sys.executable, "-c", CHILD, str(tmp_path / "data")], cwd=BACKEND, env=_env(tmp_path),
                       capture_output=True, text=True, timeout=300)
    assert p.returncode == 0 and p.stdout.strip().endswith("OK"), p.stderr[-3000:]


def test_watcher_is_silent_and_reads_only_the_hse_group():
    bot_py = REPO / "whatsapp_bot" / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not bot_py.exists():
        import pytest
        pytest.skip("bot venv (neonize) not installed")
    code = ("import os\nos.environ['HSE_GROUP']='UAE NETKOM HSE PROGRAM'\nimport hse_watcher.__main__ as w\n"
            "class C:\n  pass\nc = C()\nfor n in w.SEND_METHODS: setattr(c, n, lambda *a, **k: 1/0)\nw.silence(c)\n"
            "assert all(getattr(c, n)('x') is None for n in w.SEND_METHODS)\n"
            "assert w.is_hse_group('UAE NETKOM HSE PROGRAM') and w.is_hse_group(' uae netkom hse program ')\n"
            "assert not w.is_hse_group('NETKOM Attendance') and not w.is_hse_group('')\n"
            "src = open(w.__file__, encoding='utf-8').read()\n"
            "assert 'if not src.IsGroup:' in src and 'return' in src\nprint('OK')")
    p = subprocess.run([str(bot_py), "-c", code], cwd=REPO, capture_output=True, text=True, timeout=120,
                       env={**os.environ, "PYTHONUTF8": "1", "HSE_DATA_DIR": str(REPO / "backend" / "data" / "hse" / "whatsapp")})
    assert p.returncode == 0 and p.stdout.strip() == "OK", p.stderr[-2000:]


def test_blue_shirt_under_the_vest_counts_from_the_collar(tmp_path):
    code = r"""
import numpy as np
from hse import engine
img = np.zeros((300, 200, 3), np.uint8); img[:] = (40, 230, 200)          # hi-vis vest everywhere
face = np.array([75, 40, 50, 60], np.float32)                               # x, y, w, h
assert engine.collar_blue(img, face) < engine.COLLAR_MIN_BLUE
img[105:125, 80:120] = (220, 160, 30)                                       # a blue collar under the chin
assert engine.collar_blue(img, face) >= engine.COLLAR_MIN_BLUE
img[105:125, 80:120] = (60, 25, 10)                                         # dark navy: not counted
assert engine.collar_blue(img, face) < engine.COLLAR_MIN_BLUE
print("OK")
"""
    p = subprocess.run([sys.executable, "-c", code], cwd=BACKEND, env=_env(tmp_path), capture_output=True, text=True,
                       timeout=300)
    assert p.returncode == 0 and p.stdout.strip().endswith("OK"), p.stderr[-2000:]


def test_hse_shoes_rule(tmp_path):
    code = r"""
from hse.engine import hse_shoes
assert hse_shoes(0.9, 0.0, False, 0.0)          # the detector sees shoes
assert hse_shoes(0.0, 0.2, True, 0.8)           # feet in the photo, tan shoes on sand (skin-coloured): still shoes
assert not hse_shoes(0.0, 0.0, False, 0.0)      # close-up, feet not in the photo
assert not hse_shoes(0.0, 0.7, True, 0.0)       # the detector is sure: no shoes
print("OK")
"""
    p = subprocess.run([sys.executable, "-c", code], cwd=BACKEND, env=_env(tmp_path), capture_output=True, text=True,
                       timeout=300)
    assert p.returncode == 0 and p.stdout.strip().endswith("OK"), p.stderr[-2000:]


def test_watcher_remembers_where_to_fetch_missed_photos(tmp_path):
    """Photos posted while HSE AI was off: the watcher keeps the group's newest message as the starting point
    for asking the phone (else WhatsApp's own session store), and reads WhatsApp history for the group's photos."""
    bot_py = REPO / "whatsapp_bot" / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not bot_py.exists():
        import pytest
        pytest.skip("bot venv (neonize) not installed")
    code = r"""
import sqlite3
import hse_watcher.__main__ as w
g = '1203-1@g.us'
assert w.session_anchor(g) is None                                   # no session store yet
con = sqlite3.connect(w.DATA / 'session.sqlite3')
con.execute('create table whatsmeow_message_secrets(our_jid, chat_jid, sender_jid, message_id, key)')
con.execute("insert into whatsmeow_message_secrets values ('971500:3@s.whatsapp.net', ?, '971522@s.whatsapp.net', 'OLD', 'k')", (g,))
con.execute("insert into whatsmeow_message_secrets values ('971500:3@s.whatsapp.net', ?, '971500@s.whatsapp.net', 'NEW', 'k')", (g,))
con.commit(); con.close()
a = w.session_anchor(g)
assert a[0] == 'NEW' and a[2] is True, a                              # newest row, sent by the linked phone itself
w.remember(g, 'B', 200.0, False); w.remember(g, 'A', 100.0, False); w.remember(g, 'C', 300.0, True); w.remember(g, 'B2', 150.0, False)
assert w.anchors()[g] == {'newest': ['C', 300.0, True], 'oldest': ['A', 100.0, False]}
src = open(w.__file__, encoding='utf-8').read()
assert w.HISTORY_DAYS == 90 and 'int((ts or time.time()) * 1000)' in src and 'int(oldest[2] * 1000)' in src   # ms, as WhatsApp expects
assert 'BACKFILL_DONE.exists()' in src and 'b["tried"] = True' in src          # the older photos are fetched once
assert 'fill_gap(src.Chat' in src and 'oldest is not None' in src               # new message fills the gap before it
assert '@client.event(HistorySyncEv)' in src and 'is_hse_group(gname)' in src.split('def _history')[1].split('def sync_loop')[0]
print('OK')
"""
    p = subprocess.run([str(bot_py), "-c", code], cwd=REPO, capture_output=True, text=True, timeout=120,
                       env={**os.environ, "PYTHONUTF8": "1", "HSE_DATA_DIR": str(tmp_path)})
    assert p.returncode == 0 and p.stdout.strip() == "OK", p.stderr[-2000:]


def test_only_whole_people_are_counted(tmp_path):
    """A harness tag on someone's chest (a small box inside them, no face) is not a worker; a whole person turned away
    (tall, no face, on their own) still is."""
    code = r"""
from hse.engine import complete_people
H = 600
people = [([360, 60, 500, 470], 0), ([20, 50, 200, 490], 0), ([415, 185, 445, 250], 0),      # 2 workers + the tag
          ([600, 70, 720, 480], 0), ([240, 300, 300, 420], 0)]                                # turned away + a bag
kept, face_of = complete_people(people, {0: 0, 1: 1}, H)
assert [b for b, _ in kept] == [[360, 60, 500, 470], [20, 50, 200, 490], [600, 70, 720, 480]], kept
assert face_of == {0: 0, 1: 1}
print("OK")
"""
    p = subprocess.run([sys.executable, "-c", code], cwd=BACKEND, env=_env(tmp_path), capture_output=True, text=True,
                       timeout=300)
    assert p.returncode == 0 and p.stdout.strip().endswith("OK"), p.stderr[-2000:]
