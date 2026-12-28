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
from hse import api, engine, jobs, store, learn, wa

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
assert learn.counts()["helmet"] == {"yes": 1, "no": 0}
assert c.put(f"/api/hse/people/{p2}", json={"helmet": True, "safety_jacket": True, "blue_shirt": True,
                                            "safety_shoes": True, "worker_id": 99}).status_code == 422
rv = c.get("/api/hse/review?source=all").json()
assert rv["reviewed"] == 1 and rv["left"] == 1

# training photos are kept apart from the group photos
pid = jobs.add_photo(b"train", "training", msg_id="train:x.jpg")
assert c.get("/api/hse/photos").json()["total"] == 1 and c.get("/api/hse/photos?source=training").json()["total"] == 1
assert c.get("/api/hse/dashboard").json()["today"]["photos"] == 1
assert learn.train()["items"]["helmet"]["used"] is False                   # too few examples: detectors stay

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

CHAT = """12/1/26, 8:01 AM - +92 300 1111111: IMG-20261201-WA0001.jpg (file attached)
12/1/26, 8:01 AM - +92 300 1111111: IMG-20261201-WA0002.jpg (file attached)
12/1/26, 8:02 AM - +92 300 1111111: Ali Khan
Sara Ahmed
12/1/26, 8:05 AM - +971 50 2222222: IMG-20261201-WA0003.jpg (file attached)
12/1/26, 8:06 AM - +92 300 1111111: good morning
"""


def _env(tmp_path):
    return {**os.environ, "DATA_DIR": str(tmp_path / "data"), "HSE_WORKER": "false", "PYTHONUTF8": "1",
            "PYTHONPATH": str(BACKEND)}


def test_hse_module_end_to_end(tmp_path):
    p = subprocess.run([sys.executable, "-c", CHILD, str(tmp_path / "data")], cwd=BACKEND, env=_env(tmp_path),
                       capture_output=True, text=True, timeout=300)
    assert p.returncode == 0 and p.stdout.strip().endswith("OK"), p.stderr[-3000:]


def test_names_under_photos_from_the_chat_export(tmp_path):
    chat = tmp_path / "chat.txt"
    chat.write_text(CHAT, encoding="utf-8")
    code = ("import sys, json\nfrom pathlib import Path\nfrom hse import jobs\n"
            "print(json.dumps(jobs.chat_names(Path(sys.argv[1]))))")
    p = subprocess.run([sys.executable, "-c", code, str(chat)], cwd=BACKEND, env=_env(tmp_path),
                       capture_output=True, text=True, timeout=300)
    import json
    out = json.loads(p.stdout.strip().splitlines()[-1])
    assert out["IMG-20261201-WA0001.jpg"]["names"] == "Ali Khan\nSara Ahmed"
    assert out["IMG-20261201-WA0002.jpg"]["names"] == "Ali Khan\nSara Ahmed"
    assert out["IMG-20261201-WA0003.jpg"]["names"] == ""          # another sender, no names after it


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
