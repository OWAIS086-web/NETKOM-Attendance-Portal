"""A number saved on the bot phone registers its face by sending a selfie on WhatsApp."""
import numpy as np

from app import chats, connects, main, whatsapp_ctl
from app.db import Embedding, Person
from tests.test_bot_features import client, db  # noqa: F401  (fixtures)

LISTS = {"success": True, "date": "2026-12-23",
         "notMarked": [{"resourceID": 77, "name": "Omar Khan", "whatsAppNumber": "0501234567"}], "pendingCheckout": []}


def test_selfie_registers_a_saved_number(db, monkeypatch, tmp_path):
    monkeypatch.setattr(whatsapp_ctl, "EMPLOYEES", tmp_path / "employees.csv")
    monkeypatch.setattr(main, "read_image", lambda f: _img())
    monkeypatch.setattr(main.faces, "detect", lambda img: [np.zeros(15, dtype=np.float32) + 10])
    monkeypatch.setattr(main.faces, "embed", lambda img, f: np.ones(512, dtype=np.float32))
    monkeypatch.setattr(connects, "URL", "https://connects.test")
    monkeypatch.setattr(connects, "_get", lambda path: LISTS)
    connects.forget()
    c = client(db, main.app.router, chats.router)
    c.post("/api/bot/contacts", json=[{"phone": "971501234567", "name": "Omar Netkom", "saved": True},
                                      {"phone": "971509999999", "name": "Stranger", "chatted": True}])
    sel = lambda phone, **kw: c.post("/api/bot/self-register", data={"phone": phone, **kw},  # noqa: E731
                                      files=None if kw else {"file": ("s.jpg", b"x", "image/jpeg")})
    assert sel("971509999999", check="true").status_code == 403      # chatted only, not saved on the phone
    assert sel("971501234567", check="true").json() == {"allowed": True}
    out = sel("971501234567").json()
    person = db.get(Person, out["person_id"])
    assert (person.name, person.employee_code) == ("Omar Khan", "77")  # ConnectsPlus name and resourceID
    assert db.query(Embedding).filter(Embedding.person_id == person.id).count() == 1
    assert whatsapp_ctl._read_map() == {person.id: "971501234567"}
    assert sel("971501234567", check="true").status_code == 409      # registered already
    connects.forget()


async def _img():
    return np.zeros((300, 300, 3), dtype=np.uint8)
