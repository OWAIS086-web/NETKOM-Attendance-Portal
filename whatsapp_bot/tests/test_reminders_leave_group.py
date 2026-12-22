"""Leave requests and reminder times from the chat, reminders sent by the bot, silent group photos."""
import time
from datetime import date

from bot import commands
from tests.conftest import JPEG, PHONE, make_msg
from tests.test_site_rules import make_text

TODAY = date(2026, 12, 12)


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


def test_remind_keeps_the_other_time(handler, backend):
    assert handler.handle_text(make_text(handler, "remind 07:15 16:30")) == "remind_saved"
    assert backend.reminder["own"] == ["07:15", "16:30"]
    assert handler.handle_text(make_text(handler, "remind out 18:00")) == "remind_saved"
    assert backend.reminder["own"] == ["07:15", "18:00"]
    assert "check-in *07:15*" in handler.replies[-1]
    assert handler.handle_text(make_text(handler, "remind on")) == "remind_saved"
    assert backend.reminder["own"] == [None, None]


# ------------------------------------------------------------------ reminders the bot sends
def test_outbox_only_to_saved_or_chatted(handler, backend):
    handler._sleep = lambda s: None
    backend.outbox = {"contact_days": 30, "messages": [
        {"id": 1, "person_id": 7, "phone": PHONE, "text": "check in please"},
        {"id": 2, "person_id": 8, "phone": "923009999999", "text": "check in please"},   # never wrote, not saved
        {"id": 3, "person_id": 9, "phone": "971500000000", "text": "x"}]}                # not authorised
    handler.state.touch(PHONE, 1.0)          # chatted once, long ago: still reminded
    sent = []
    assert handler.run_outbox(lambda phone, text: sent.append((phone, text))) == 1
    assert sent == [(PHONE, "check in please")]
    assert {(i["id"], i["result"]) for i in backend.sent} == {(1, "sent"), (2, "skipped"), (3, "skipped")}


def test_outbox_failure_is_retried_later(handler, backend):
    handler._sleep = lambda s: None
    backend.outbox = {"contact_days": 0, "messages": [{"id": 5, "person_id": 7, "phone": PHONE, "text": "x"}]}
    handler.state.touch(PHONE)              # chatted with the bot once: may be reminded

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


# ------------------------------------------------------------------ free-form chat
def test_free_form_leave_with_dates_goes_to_hr(handler, backend):
    assert handler.handle_text(make_text(handler, "I am sick today, fever")) == "leave_requested"
    assert backend.leaves[0]["kind"] == "sick" and backend.leaves[0]["start"] == backend.leaves[0]["end"]
    assert "sent to HR" in handler.replies[-1]


def test_on_leave_without_dates_asks_explains_absent_and_follows_up(handler, backend, monkeypatch):
    assert handler.handle_text(make_text(handler, "I will not come")) == "leave_asked"
    assert "absent" in handler.replies[-1]
    sent = []
    handler._now = lambda: time.time() + 3 * 3600            # later, still no request
    monkeypatch.setattr("bot.handler.FOLLOW_HOURS", (0, 24))
    assert handler.leave_followups(lambda p, t: sent.append(t)) == 1
    assert "absent" in sent[0]
    assert handler.leave_followups(lambda p, t: sent.append(t)) == 0  # not again so soon
    assert handler.handle_text(make_text(handler, "tomorrow for 2 days")) == "leave_requested"
    assert backend.leaves[-1]["start"] != backend.leaves[-1]["end"]
    handler._now = lambda: time.time() + 9 * 3600
    assert handler.leave_followups(lambda p, t: sent.append(t)) == 0  # sent: no more follow-ups


def test_leave_can_be_cancelled(handler, backend):
    handler.handle_text(make_text(handler, "chutti chahiye"))
    assert handler.handle_text(make_text(handler, "no, cancel")) == "leave_cancelled"
    assert backend.leaves == []


def test_problem_option_asks_then_answers_each_problem(handler, backend):
    assert handler.handle_text(make_text(handler, "I have a problem in attendance")) == "problem_asked"
    assert handler.handle_text(make_text(handler, "2")) == "problem_asked"            # asked again, not sent to HR
    assert handler.handle_text(make_text(handler, "no internet")) == "problem_internet"
    assert "Airplane mode" in handler.replies[-1] and "check in here on WhatsApp" in handler.replies[-1]
    assert handler.handle_text(make_text(handler, "camera not working")) == "problem_face"
    assert handler.handle_text(make_text(handler, "location nahi aa rahi app me")) == "problem_location"
    assert handler.handle_text(make_text(handler, "battery dead")) == "problem_phone"
    assert backend.helps == []                                    # all answered by the bot


def test_problems_the_bot_cannot_fix_go_to_hr(handler, backend):
    assert handler.handle_text(make_text(handler, "my check-in shows absent but I came")) == "problem_forwarded"
    assert backend.helps[-1]["kind"] == "problem" and "HR" in handler.replies[-1]
    handler.handle_text(make_text(handler, "2"))
    assert handler.handle_text(make_text(handler, "my supervisor changed my duty site yesterday")) == "problem_forwarded"
    assert "supervisor" in backend.helps[-1]["note"]


def test_screenshot_sample_replies(handler, backend):
    """The sample replies to "your check-in is missing, please check in on ConnectsPlus"."""
    assert handler.handle_text(make_text(handler, "I see the reminder and check in on the app")) == "app_checked_in"
    assert backend.helps[-1]["kind"] == "app_checkin" and "not remind you again" in handler.replies[-1]
    assert handler.handle_text(make_text(handler, "The app keeps crashing on my phone")) == "problem_crash"
    assert handler.handle_text(make_text(handler, "I can't remember my login details")) == "login_requested"
    assert handler.handle_text(make_text(handler, "I'm new. How do I mark attendance?")) == "tutorial"
    assert "First choice" in handler.replies[-1] and "*Connect*" in handler.replies[-1]   # no picture support
    assert handler.handle_text(make_text(handler, "I'm on leave today")) == "leave_requested"
    assert handler.handle_text(make_text(handler, "I can't check in on the app")) == "problem_asked"


def test_forgot_login_goes_to_hr_manager_once(handler, backend):
    assert handler.handle_text(make_text(handler, "I forgot my password")) == "login_requested"
    assert "HR Manager" in handler.replies[-1] and backend.helps[0]["kind"] == "login"
    assert handler.handle_text(make_text(handler, "password bhool gaya")) == "login_pending"


def test_help_gets_the_tutorial(handler):
    assert handler.handle_text(make_text(handler, "how does this work?")) == "tutorial"
    assert "How to mark attendance" in handler.replies[-1]


def test_unclear_asks_one_question_then_number_answers(handler, backend):
    assert handler.handle_text(make_text(handler, "hmm")) == "clarify"
    assert handler.handle_text(make_text(handler, "2")) == "problem_asked"


def test_still_not_working_after_tips_goes_to_hr(handler, backend):
    handler.handle_text(make_text(handler, "2"))
    assert handler.handle_text(make_text(handler, "Location / GPS not working")) == "problem_location"
    assert handler.handle_text(make_text(handler, "I try everything but not work")) == "problem_forwarded"
    assert "location" in backend.helps[-1]["note"] and "HR" in handler.replies[-1]
    assert handler.handle_text(make_text(handler, "app keeps crashing")) == "problem_crash"
    assert handler.handle_text(make_text(handler, "ho gaya, thanks")) == "problem_fixed"
    assert len(backend.helps) == 1
    handler.handle_text(make_text(handler, "no internet"))
    assert handler.handle_text(make_text(handler, "2")) == "problem_asked"         # a fresh menu choice, not "still"


def test_already_marked_shows_only_the_time(handler, backend):
    backend.newly = False
    from tests.conftest import JPEG
    handler.handle(make_msg(handler, JPEG))
    assert "already marked present today at 08:30." in handler.replies[-1]


def test_thank_you_spellings(handler):
    for t in ("Thankyou", "thank you", "Thanku", "thnx", "JazakAllah"):
        assert handler.handle_text(make_text(handler, t)) == "thanks"


def test_new_employee_gets_the_picture_guide(handler, tmp_path, monkeypatch):
    from bot import guide
    for i in range(5):
        (tmp_path / f"step {i}.jpeg").write_bytes(JPEG)
    monkeypatch.setattr(guide, "GUIDE_DIR", tmp_path)
    pics = []
    m = make_text(handler, "I am new in company, how do I mark attendance?")
    m.send_image = lambda data, caption: pics.append(caption)
    assert handler.handle_text(m) == "guide_sent"
    assert len(pics) == 5 and pics[0].startswith("*Step 1 of 5:*") and "CHECK IN" in pics[4]
    assert "check out" in handler.replies[-1]
    m = make_text(handler, "6")                                   # menu 6: the guide again, every time
    m.send_image = lambda data, caption: pics.append(caption)
    assert handler.handle_text(m) == "guide_sent" and len(pics) == 10
    m = make_text(handler, "5")                                   # menu 5: help text, no pictures
    m.send_image = lambda data, caption: pics.append(caption)
    assert handler.handle_text(m) == "tutorial" and len(pics) == 10 and "*6*" in handler.replies[-1]


def test_app_checkin_is_checked_on_connectsplus(handler, backend):
    backend.app_state = "not_marked"
    assert handler.handle_text(make_text(handler, "I checked in on the app")) == "app_not_marked"
    assert "does not show a check-in" in handler.replies[-1] and backend.helps == []     # reminders keep going
    backend.app_state = "pending_checkout"
    assert handler.handle_text(make_text(handler, "I checked in on the app")) == "app_checked_in"
    assert "I can see your check-in" in handler.replies[-1] and backend.helps[-1]["kind"] == "app_checkin"


def test_reminders_come_with_the_logo(handler, backend):
    from bot.handler import BANNER
    handler._sleep = lambda s: None
    backend.outbox = {"contact_days": 0, "messages": [
        {"id": 1, "person_id": 7, "phone": PHONE, "text": "⏰ Hi Ali, your check-in for today is missing."},
        {"id": 2, "person_id": 7, "phone": PHONE, "text": "✅ HR approved your leave."}]}
    handler.state.touch(PHONE)              # chatted with the bot once: may be reminded
    texts, pics = [], []
    assert handler.run_outbox(lambda p, t: texts.append(t), lambda p, data, cap: pics.append((data, cap))) == 2
    assert pics == [(BANNER.read_bytes(), "⏰ Hi Ali, your check-in for today is missing.")]   # one message: logo + text
    assert texts == ["✅ HR approved your leave."]                                        # HR notices stay text


def test_reminder_falls_back_to_text_when_the_picture_fails(handler, backend):
    handler._sleep = lambda s: None
    backend.outbox = {"contact_days": 0, "messages": [{"id": 1, "person_id": 7, "phone": PHONE, "text": "⏰ check in"}]}
    handler.state.touch(PHONE)              # chatted with the bot once: may be reminded
    texts = []

    def broken(phone, data, caption):
        raise RuntimeError("upload failed")
    assert handler.run_outbox(lambda p, t: texts.append(t), broken) == 1 and texts == ["⏰ check in"]


def test_hr_request_guide_is_menu_7(handler, tmp_path, monkeypatch):
    from bot import guide
    for i in range(5):
        (tmp_path / f"step {i}.jpeg").write_bytes(JPEG)
        (tmp_path / f"Hr step {i}.jpeg").write_bytes(JPEG)
    monkeypatch.setattr(guide, "GUIDE_DIR", tmp_path)
    assert len(guide.steps("App")) == 5 and len(guide.hr_steps("App")) == 5   # the two guides stay apart
    for text in ("7", "how do I change my bank details?", "my allowance is missing", "I want to resign",
                 "overtime query", "how to send HR request"):
        pics = []
        m = make_text(handler, text)
        m.send_image = lambda data, caption: pics.append(caption)
        assert handler.handle_text(m) == "hr_guide_sent", text
        assert len(pics) == 5 and "HR Request" in pics[2] and "Grievance" in pics[4]
    m = make_text(handler, "6")                                   # menu 6 is still the check-in guide
    pics = []
    m.send_image = lambda data, caption: pics.append(caption)
    assert handler.handle_text(m) == "guide_sent" and "CHECK IN" in pics[4]


def test_outbox_only_after_they_chatted(handler, backend):
    handler._sleep = lambda s: None
    backend.outbox = {"contact_days": 30, "messages": [
        {"id": 2, "person_id": 8, "phone": "923009999999", "text": "check in please"}]}
    handler.state.replace_saved_contacts({"923009999999": "Sara Netkom"})        # saved, never wrote
    sent = []
    assert handler.run_outbox(lambda phone, text: sent.append((phone, text))) == 0   # not on the chatted list
    handler.state.save_wa_contact("923009999999", "Sara Netkom", 5.0)            # she wrote (Sync)
    assert handler.run_outbox(lambda phone, text: sent.append((phone, text))) == 1


def test_outbox_reminder_only_once_a_day(handler, backend):
    handler._sleep = lambda s: None
    handler.state.touch(PHONE)
    backend.outbox = {"contact_days": 0, "messages": [
        {"id": 1, "person_id": 7, "phone": PHONE, "text": "⏰ check in", "kind": "in"},
        {"id": 2, "person_id": 7, "phone": PHONE, "text": "⏰ check in again", "kind": "in"},
        {"id": 3, "person_id": 7, "phone": PHONE, "text": "✅ HR approved your leave.", "kind": "notice"}]}
    sent = []
    assert handler.run_outbox(lambda p, t: sent.append(t), lambda p, d, c: sent.append(c)) == 2
    assert sent == ["⏰ check in", "✅ HR approved your leave."]


def test_reminder_only_if_the_api_lists_them(handler, backend):
    from tests.conftest import ApiLists
    handler._sleep = lambda s: None
    handler.state.touch(PHONE)
    handler.connects = ApiLists(not_marked=())          # checked in on Connect (like Bilal): not missing
    backend.outbox = {"contact_days": 0, "messages": [
        {"id": 1, "person_id": 7, "phone": PHONE, "text": "⏰ check in", "kind": "in"}]}
    sent = []
    assert handler.run_outbox(lambda p, t: sent.append(t), lambda p, d, c: sent.append(c)) == 0
    assert backend.sent == [{"id": 1, "result": "skipped"}]


def test_no_reminder_when_the_api_is_down(handler, backend):
    handler._sleep = lambda s: None
    handler.state.touch(PHONE)

    class Down:
        def lists(self):
            raise OSError("down")
    handler.connects = Down()
    backend.outbox = {"contact_days": 0, "messages": [
        {"id": 1, "person_id": 7, "phone": PHONE, "text": "⏰ check in", "kind": "in"}]}
    assert handler.run_outbox(lambda p, t: None, lambda p, d, c: None) == 0


def test_outbox_answer_to_an_unregistered_number(handler, backend):
    handler._sleep = lambda s: None
    backend.outbox = {"messages": [
        {"id": -3, "person_id": None, "phone": "923001112233", "text": "✅ Awais, approved.", "kind": "notice",
         "guest": True}]}
    sent = []
    assert handler.run_outbox(lambda p, t: sent.append((p, t))) == 0          # never wrote to the bot: nothing
    handler.state.touch("923001112233")
    assert handler.run_outbox(lambda p, t: sent.append((p, t))) == 1
    assert sent == [("923001112233", "✅ Awais, approved.")]
