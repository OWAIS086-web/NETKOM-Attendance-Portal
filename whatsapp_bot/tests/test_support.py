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
