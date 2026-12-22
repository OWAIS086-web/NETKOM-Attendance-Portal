import pytest

from bot.config import Config, ConfigError
from bot.employees import EmployeeDirectory, EmployeeFileError, mask_phone, normalize_phone
from bot.media import InvalidImage, sniff_type, sweep_temp, temp_image, validate_image
from bot.state import StateStore


def test_phone_normalization():
    assert normalize_phone("+92 300-1234567") == "923001234567"
    assert normalize_phone("00923001234567") == "923001234567"
    assert mask_phone("923001234567") == "923****567"


def test_employee_file_errors(tmp_path):
    f = tmp_path / "e.csv"
    f.write_text("phone,person_id\n923001234567,1\n923001234567,2\n")
    with pytest.raises(EmployeeFileError):
        EmployeeDirectory.from_csv(f)
    f.write_text("name\nx\n")
    with pytest.raises(EmployeeFileError):
        EmployeeDirectory.from_csv(f)
    with pytest.raises(EmployeeFileError):
        EmployeeDirectory.from_csv(tmp_path / "missing.csv")


def test_media_validation(tmp_path):
    assert sniff_type(b"RIFF\0\0\0\0WEBPxxxx") == "image/webp"
    assert validate_image(b"\x89PNG\r\n\x1a\n" + b"0", 100) == "image/png"
    for bad in (b"", b"GIF89a....", b"\xff\xd8\xff" + b"0" * 200):
        with pytest.raises(InvalidImage):
            validate_image(bad, 100)
    with temp_image(b"\xff\xd8\xff", "image/jpeg", tmp_path) as p:
        assert p.exists()
    assert not p.exists()
    (tmp_path / "wa_old.jpg").write_bytes(b"x")
    assert sweep_temp(tmp_path, older_than_s=0) == 1


def test_state_store(tmp_path):
    s = StateStore(tmp_path / "s.db")
    assert s.claim_message("a") and not s.claim_message("a")
    s.remember_image("h", "1")
    assert s.image_seen("h")


def test_config_requires_https_and_key(tmp_path, monkeypatch):
    for k in ("ATTENDANCE_API_URL", "DEVICE_API_KEY", "EMPLOYEES_FILE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BOT_DATA_DIR", str(tmp_path))
    with pytest.raises(ConfigError):
        Config.from_env(tmp_path / "none.env")
    monkeypatch.setenv("DEVICE_API_KEY", "secret")
    monkeypatch.setenv("EMPLOYEES_FILE", "e.csv")
    monkeypatch.setenv("ATTENDANCE_API_URL", "http://attendance.example.com")
    with pytest.raises(ConfigError):
        Config.from_env(tmp_path / "none.env")
    monkeypatch.setenv("ATTENDANCE_API_URL", "https://attendance.example.com/")
    cfg = Config.from_env(tmp_path / "none.env")
    assert cfg.api_base_url == "https://attendance.example.com"
    assert "secret" not in repr(cfg)


def test_employee_directory_reloads_when_file_changes(tmp_path):
    import os
    f = tmp_path / "e.csv"
    f.write_text("phone,person_id,name\n923001234567,1,A\n")
    d = EmployeeDirectory.from_csv(f)
    assert d.lookup("923009999999") is None
    f.write_text("phone,person_id,name\n923001234567,1,A\n923009999999,2,B\n")
    os.utime(f, (f.stat().st_atime, f.stat().st_mtime + 5))
    d.reload_if_changed()
    assert d.lookup("+92 300 9999999").person_id == 2
    f.write_text("garbage")
    os.utime(f, (f.stat().st_atime, f.stat().st_mtime + 5))
    d.reload_if_changed()  # bad file keeps the last good list
    assert d.lookup("923009999999") is not None


def test_local_number_in_employee_list_matches_whatsapp_number(tmp_path):
    from bot.employees import EmployeeDirectory
    f = tmp_path / "e.csv"
    f.write_text("phone,person_id,name\n03191234580,128,awais\n0501234567,5,x\n0601234567,6,y\n")
    d = EmployeeDirectory.from_csv(f)
    assert d.lookup("923191234580").person_id == 128
    assert d.lookup("+92 319 1234580").person_id == 128
    assert d.lookup("971501234567").person_id == 5
    assert d.lookup("923001234567") is None


def test_greeting_uses_the_bot_name(handler, backend):
    from tests.test_site_rules import make_text
    assert handler.handle_text(make_text(handler, "hello")) == "greeted"
    assert "I'm *Rehnuma*, the AI assistant for Netkom employees.\n" in handler.replies[-1]
    backend.settings["bot_name"] = "Rahbar"
    handler._settings = None
    handler.handle_text(make_text(handler, "salam"))
    assert "I'm *Rahbar*" in handler.replies[-1] and "Wa Alaikum Assalam" in handler.replies[-1]


def test_greeting_comes_with_the_logo(handler):
    from tests.test_site_rules import make_text
    from bot.handler import BANNER
    pics = []
    msg = make_text(handler, "hi")
    msg.send_image = lambda data, caption: pics.append((data, caption))
    n = len(handler.replies)
    assert handler.handle_text(msg) == "greeted"
    assert pics[0][0] == BANNER.read_bytes() and "Rehnuma" in pics[0][1] and len(handler.replies) == n   # one message


def test_already_checked_in_in_many_words():
    from bot import intents
    for t in ("i am already check in at 8:00", "already checkin", "check in ho gaya", "attendance laga di hai"):
        assert intents.classify(t) == intents.APP_CHECKED_IN, t


def test_small_talk_gets_a_friendly_answer(handler):
    from tests.test_site_rules import make_text
    assert handler.handle_text(make_text(handler, "i love you")) == "small_talk"
    assert "kind of you" in handler.replies[-1] and "AI assistant for Netkom employees" in handler.replies[-1]
    assert handler.handle_text(make_text(handler, "who are you?")) == "small_talk" and "I can help you" in handler.replies[-1]
    assert handler.handle_text(make_text(handler, "bye")) == "small_talk" and "Take care" in handler.replies[-1]
    assert handler.handle_text(make_text(handler, "I love you, I am sick today")) != "small_talk"   # the request wins


def test_not_understood_is_friendly(handler):
    from tests.test_site_rules import make_text
    assert handler.handle_text(make_text(handler, "blah blah")) == "clarify"
    assert "didn't quite get that" in handler.replies[-1] and "7️⃣" in handler.replies[-1]
