"""Leave requests and reminder times from the chat, reminders sent by the bot, silent group photos."""
import time
from datetime import date

from bot import commands
from tests.conftest import JPEG, PHONE, make_msg
from tests.test_site_rules import make_text

TODAY = date(2026, 12, 12)


# ------------------------------------------------------------------ parsing
def test_parse_leave_formats():
    p = commands.parse_leave("leave 15/12 sick fever", TODAY)
    assert (p["start"], p["end"], p["kind"], p["note"]) == (date(2026, 12, 15), date(2026, 12, 15), "sick", "fever")
    p = commands.parse_leave("Leave 20-12 to 24-12 annual family visit", TODAY)
    assert (p["start"], p["end"], p["kind"], p["note"]) == (date(2026, 12, 20), date(2026, 12, 24), "annual", "family visit")
    p = commands.parse_leave("leave tomorrow emergency", TODAY)
    assert (p["start"], p["kind"]) == (date(2026, 12, 13), "other")
    p = commands.parse_leave("leave 3 jan till 5 jan", TODAY)            # next year, not last January
    assert (p["start"], p["end"]) == (date(2027, 1, 3), date(2027, 1, 5))
    assert commands.parse_leave("leave 2026-12-30", TODAY)["start"] == date(2026, 12, 30)
    assert isinstance(commands.parse_leave("leave please", TODAY), str)
    assert isinstance(commands.parse_leave("leave 31/02", TODAY), str)
    assert isinstance(commands.parse_leave("leave 20/12 to 18/12", TODAY), str)


def test_parse_remind():
    assert commands.parse_remind("remind") is None
    assert commands.parse_remind("remind off") == {"check_in": "off", "check_out": "off"}
    assert commands.parse_remind("remind on") == {"check_in": "", "check_out": ""}
    assert commands.parse_remind("remind 07:30 17:00") == {"check_in": "07:30", "check_out": "17:00"}
    assert commands.parse_remind("remind 7:30am 5pm") == {"check_in": "07:30", "check_out": "17:00"}
    assert commands.parse_remind("remind 7 am 5 pm") == {"check_in": "07:00", "check_out": "17:00"}
    assert commands.parse_remind("remind out 17:45") == {"check_in": None, "check_out": "17:45"}
    assert commands.parse_remind("remind in off") == {"check_in": "off", "check_out": None}
    assert isinstance(commands.parse_remind("remind tomorrow"), str)


# ------------------------------------------------------------------ chat
def test_leave_request_from_chat(handler, backend):
    assert handler.handle_text(make_text(handler, "leave 15/12 to 16/12 sick")) == "leave_requested"
    req = backend.leaves[-1]
    assert req["person_id"] == 7 and req["kind"] == "sick" and req["start"].endswith("-12-15")
    assert "Leave request sent to HR" in handler.replies[-1] and "2 days" in handler.replies[-1]
    assert handler.handle_text(make_text(handler, "leave")) == "leave_help"
    assert "leave 15/12 sick" in handler.replies[-1]


def test_remind_keeps_the_other_time(handler, backend):
    assert handler.handle_text(make_text(handler, "remind 07:15 16:30")) == "remind_saved"
    assert backend.reminder["own"] == ["07:15", "16:30"]
    assert handler.handle_text(make_text(handler, "remind out 18:00")) == "remind_saved"
    assert backend.reminder["own"] == ["07:15", "18:00"]
    assert "check-in *07:15*" in handler.replies[-1]
    assert handler.handle_text(make_text(handler, "remind on")) == "remind_saved"
    assert backend.reminder["own"] == [None, None]


# ------------------------------------------------------------------ reminders the bot sends
def test_outbox_only_to_recent_contacts(handler, backend):
    handler._sleep = lambda s: None
    backend.outbox = {"contact_days": 30, "messages": [
        {"id": 1, "person_id": 7, "phone": PHONE, "text": "check in please"},
        {"id": 2, "person_id": 8, "phone": "923009999999", "text": "check in please"},   # never wrote to the bot
        {"id": 3, "person_id": 9, "phone": "971500000000", "text": "x"}]}                # not authorised
    handler.state.touch(PHONE)
    sent = []
    assert handler.run_outbox(lambda phone, text: sent.append((phone, text))) == 1
    assert sent == [(PHONE, "check in please")]
    assert {(i["id"], i["result"]) for i in backend.sent} == {(1, "sent"), (2, "skipped"), (3, "skipped")}


def test_outbox_failure_is_retried_later(handler, backend):
    handler._sleep = lambda s: None
    backend.outbox = {"contact_days": 0, "messages": [{"id": 5, "person_id": 7, "phone": PHONE, "text": "x"}]}

    def broken(phone, text):
        raise RuntimeError("offline")
    assert handler.run_outbox(broken) == 0
    assert backend.sent == [{"id": 5, "result": "failed"}]


# ------------------------------------------------------------------ watched group
def test_group_photo_recorded_silently(handler, backend):
    msg = make_msg(handler, is_group=True, sender_phone=None, group_name="UAE NETKOM HSE Program ")
    backend.mark_entries = [{"person_id": 7, "name": "Ali", "action": "check_in", "check_in": "2026-12-12T07:10:00"},
                            {"person_id": 8, "name": "Sara", "action": "check_in", "check_in": "2026-12-12T07:10:00"}]
    assert handler.handle(msg) == "group_recorded"
    assert handler.replies == []                                   # nothing is posted in the group
    assert backend.calls == ["/api/attendance/mark"] and backend.sources == ["WA group"]
    assert b"checkin_only" in backend.mark_fields[0] and b"taken_at" in backend.mark_fields[0]
    assert b"UAE NETKOM HSE Program" in backend.mark_fields[0]                  # logged for the group page
    # the same photo again (re-posted) is not sent twice
    again = make_msg(handler, is_group=True, sender_phone=None, group_name="UAE NETKOM HSE PROGRAM")
    assert handler.handle(again) == "replay"


def test_other_groups_and_old_photos_ignored(handler, backend):
    assert handler.handle(make_msg(handler, is_group=True, group_name="Family")) == "ignored"
    old = make_msg(handler, is_group=True, group_name="UAE NETKOM HSE PROGRAM", timestamp=time.time() - 2 * 86400)
    assert handler.handle(old) == "stale"
    backend.settings = {"groups": ["UAE NETKOM HSE PROGRAM"], "group_attendance": False}
    handler._settings = None
    assert handler.handle(make_msg(handler, is_group=True, group_name="UAE NETKOM HSE PROGRAM")) == "ignored"
    assert backend.calls == [] and handler.replies == []


def test_group_messages_do_not_use_up_a_persons_limit(handler, backend):
    for _ in range(4):
        handler.handle(make_msg(handler, data=JPEG + str(time.time_ns()).encode(), is_group=True,
                                group_name="UAE NETKOM HSE PROGRAM"))
    assert handler.state.recent_count(PHONE) == 0


# ------------------------------------------------------------------ "Sync today" (history sync)
def test_group_anchor_is_newest(handler):
    s = handler.state
    now = time.time()
    s.remember_group_msg("g1@g.us", "old", now - 2 * 86400, False)
    s.remember_group_msg("g1@g.us", "b", now - 600, True)
    s.remember_group_msg("g1@g.us", "a", now - 1200, False)
    assert s.group_anchor("g1@g.us") == ("b", now - 600, True)
    assert s.group_anchor("other@g.us") is None


def test_history_sync_photos_go_through_the_group_path(handler, backend):
    pytest = __import__("pytest")
    neonize_events = pytest.importorskip("neonize.events")
    from bot import wa_adapter
    data = neonize_events.HistorySyncEv().Data
    conv = data.conversations.add()
    conv.ID = "120363@g.us"
    for i, (has_img, from_me) in enumerate([(True, False), (False, False), (True, True)]):
        wm = conv.messages.add().message
        wm.key.ID, wm.key.fromMe, wm.messageTimestamp = f"H{i}", from_me, int(time.time()) - 3600
        if has_img:
            wm.message.imageMessage.mediaKey = b"k"
            wm.message.imageMessage.fileLength = len(JPEG)

    class Client:
        def get_group_info(self, jid):
            class G:
                class GroupName:
                    Name = "UAE NETKOM HSE PROGRAM"
            return G
        def download_any(self, m):
            return JPEG
    wa_adapter._group_names.clear()
    found = wa_adapter.history_images(Client(), data, handler)
    assert [m.msg_id for m in found] == ["H0"]                      # only other people's photos
    assert handler.state.group_anchor("120363@g.us")[0] in ("H0", "H1", "H2")  # every message remembered
    asked = []
    wa_adapter.history_images(Client(), data, handler, more=lambda key, chat, oldest: asked.append((key, oldest[0])))
    assert asked and asked[0][0] == "120363@g.us"                   # oldest of the batch offered for paging
    assert handler.handle(found[0]) == "group_recorded" and handler.replies == []
    assert handler.handle(found[0]) == "duplicate"                  # a second sync does not double it


def test_session_anchor_uses_newest_row(tmp_path):
    import sqlite3
    from bot import wa_adapter
    db = tmp_path / "s.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE whatsmeow_message_secrets(our_jid, chat_jid, sender_jid, message_id, key)")
    con.executemany("INSERT INTO whatsmeow_message_secrets VALUES(?,?,?,?,?)", [
        ("971500000000:12@s.whatsapp.net", "g@g.us", "923001@s.whatsapp.net", "OLD", b""),
        ("971500000000:12@s.whatsapp.net", "g@g.us", "971500000000@s.whatsapp.net", "NEW", b""),
        ("971500000000:12@s.whatsapp.net", "h@g.us", "923001@s.whatsapp.net", "OTHER", b"")])
    con.commit()
    con.close()
    msg_id, _, from_me = wa_adapter.session_anchor(db, "g@g.us")
    assert (msg_id, from_me) == ("NEW", True)
    assert wa_adapter.session_anchor(db, "none@g.us") is None
    assert wa_adapter.session_anchor(tmp_path / "missing.db", "g@g.us") is None
