"""Reminders for everyone ConnectsPlus lists as not checked in."""
from datetime import datetime

from bot import app_reminders as AR
from tests.conftest import PHONE


class FakeConnects:
    def __init__(self, people, present=()):
        self.people, self.present, self.calls = people, list(present), 0

    def pending_checkout(self):
        self.calls += 1
        return self.present

    def not_marked(self):
        self.calls += 1
        return self.people

    def lists(self):
        self.calls += 1
        return list(self.people), list(self.present)

    def everyone(self):
        self.calls += 1
        return list(self.people) + list(self.present)


PEOPLE = [{"resourceID": 1, "name": "abdul sattar", "phoneNumber": "0521150452"},
          {"resourceID": 2, "name": "Irfan", "whatsAppNumber": "559438551"},
          {"resourceID": 3, "name": "Ali", "phoneNumber": "+" + PHONE},          # on the bot's list: portal reminds
          {"resourceID": 4, "name": "Bad", "phoneNumber": "12"}]


def setup(handler, backend, when, people=PEOPLE, wrote=True):
    """wrote: everyone in people has written to the bot (only they get reminders)."""
    if wrote:
        for p in people:
            ph = AR.intl_phone(AR.person_phone(p), handler.cfg.default_country_code)
            if ph:
                handler.state.touch(ph)
    backend.settings = {**backend.settings, "reminders": True, "app_reminders": True, "app_reminder_rounds": 2,
                        "reminder_times": ["08:00", "09:00", "10:00"], "window_min": 180, "app_name": "ConnectsPlus"}
    handler.connects = FakeConnects(people)
    handler._now = lambda: when.timestamp()
    handler._sleep = lambda s: None
    sent = []
    return sent, lambda phone, text: sent.append((phone, text))


def test_intl_phone():
    assert AR.intl_phone("0521150452", "971") == "971521150452"
    assert AR.intl_phone("559438551", "971") == "971559438551"
    assert AR.intl_phone("+971 54 311 0071", "971") == "971543110071"
    assert AR.intl_phone("00923001234567", "971") == "923001234567"
    assert AR.intl_phone("12", "971") == ""


def test_due_round():
    times = ["08:00", "09:00"]
    assert AR.due_round(datetime(2026, 12, 16, 7, 59), times, 180) is None
    assert AR.due_round(datetime(2026, 12, 16, 8, 30), times, 180)[0] == 0
    assert AR.due_round(datetime(2026, 12, 16, 9, 1), times, 180)[0] == 1
    assert AR.due_round(datetime(2026, 12, 16, 12, 1), times, 180) is None     # 3 h after the last round


def test_reminds_missing_people_once_per_round(handler, backend):
    sent, send = setup(handler, backend, datetime(2026, 12, 16, 8, 5))
    assert handler.app_reminders(send) == 2
    assert [p for p, _ in sent] == ["971521150452", "971559438551"]
    assert "Good morning Abdul" in sent[0][1] and "as you start your day" in sent[0][1] and "*ConnectsPlus*" in sent[0][1]
    assert handler.app_reminders(send) == 0 and handler.connects.calls == 1     # round done: not asked again
    handler._now = lambda: datetime(2026, 12, 16, 9, 5).timestamp()
    assert handler.app_reminders(send) == 0 and len(sent) == 2                 # never a second reminder a day
    handler._now = lambda: datetime(2026, 12, 16, 10, 5).timestamp()           # only 2 rounds for them
    assert handler.app_reminders(send) == 0


def test_limit_carries_over_to_next_run(handler, backend):
    sent, send = setup(handler, backend, datetime(2026, 12, 16, 8, 5))
    assert handler.app_reminders(send, limit=1) == 1
    assert handler.app_reminders(send, limit=5) == 1                            # the next run sends the rest
    assert len({p for p, _ in sent}) == 2


def many(n):
    return [{"resourceID": i, "name": f"Person {i}", "whatsAppNumber": f"05{i:08d}"} for i in range(n)]


def test_everyone_is_covered_in_batches_of_ten(handler, backend):
    sent, send = setup(handler, backend, datetime(2026, 12, 16, 8, 0), people=many(25))
    counts = [handler.app_reminders(send) for _ in range(5)]                    # one batch per outbox run
    assert counts == [10, 10, 5, 0, 0]
    assert len({p for p, _ in sent}) == 25


def test_400_people_all_reminded_once_with_one_bulk_lookup(handler, backend):
    people = many(400)
    sent, send = setup(handler, backend, datetime(2026, 12, 16, 9, 0), people=people)
    lookups = []

    def lookup(phones):
        lookups.append(len(phones))
        return {p: not p.endswith("7") for p in phones}                       # 40 numbers are not on WhatsApp
    handler._lookup = lookup
    t = datetime(2026, 12, 16, 9, 0).timestamp()
    for run in range(60):                                                       # every 30 s: 30 minutes
        handler._now = lambda: t + run * 30
        handler.app_reminders(send)
    assert lookups == [400]                                                     # looked up once, in bulk
    assert len(sent) == 360 and len({p for p, _ in sent}) == 360                # everyone else, exactly once
    assert not any(p.endswith("7") for p, _ in sent)


def test_too_many_requests_pauses_and_retries_the_rest(handler, backend):
    sent, send = setup(handler, backend, datetime(2026, 12, 16, 8, 0), people=many(6))
    t = datetime(2026, 12, 16, 8, 0).timestamp()
    limited = {"on": True}

    def flaky(phone, text):
        if len(sent) == 3 and limited["on"]:
            raise RuntimeError("failed to get user info: info query returned status 429")
        sent.append((phone, text))
    assert handler.app_reminders(flaky) == 3                                    # paused at the 4th
    handler._now = lambda: t + 300
    assert handler.app_reminders(flaky) == 0                                    # still waiting (10 min)
    limited["on"] = False
    handler._now = lambda: t + 601
    assert handler.app_reminders(flaky) == 3
    assert len({p for p, _ in sent}) == 6                                       # nobody skipped


def test_number_not_on_whatsapp_is_skipped_not_retried(handler, backend):
    sent, send = setup(handler, backend, datetime(2026, 12, 16, 8, 0), people=many(3))

    def picky(phone, text):
        if phone.endswith("1"):
            raise RuntimeError("recipient is not on WhatsApp")
        sent.append((phone, text))
    assert handler.app_reminders(picky) == 3 and len(sent) == 2
    assert handler.app_reminders(picky) == 0                                    # round done


def test_switched_off(handler, backend):
    sent, send = setup(handler, backend, datetime(2026, 12, 16, 8, 5))
    backend.settings["app_reminders"] = False
    assert handler.app_reminders(send) == 0 and handler.connects.calls == 0


def test_connectsplus_down_sends_nothing(handler, backend):
    sent, send = setup(handler, backend, datetime(2026, 12, 16, 8, 5))

    def boom():
        raise OSError("down")
    handler.connects.not_marked = boom
    assert handler.app_reminders(send) == 0 and sent == []


def test_present_people_get_only_a_checkout_reminder(handler, backend):
    sent, send = setup(handler, backend, datetime(2026, 12, 16, 17, 5))
    backend.settings["check_out"] = "17:00"
    handler.connects = FakeConnects(PEOPLE, present=[{"name": "sara x", "phoneNumber": "0501234567"},
                                                     {"name": "Ali", "phoneNumber": "+" + PHONE}])
    handler.state.touch("971501234567")              # Sara wrote to the bot
    assert handler.app_reminders(send) == 1
    assert sent == [("971501234567", "⏰ Sara, don't forget to *check out* on *ConnectsPlus* before you leave.")]
    assert handler.app_reminders(send) == 0          # once a day


def test_no_app_reminders_on_sunday(handler, backend):
    sent, send = setup(handler, backend, datetime(2026, 12, 20, 8, 5))       # a Sunday
    assert handler.app_reminders(send) == 0 and handler.connects.calls == 0
    backend.settings["work_days"] = [0, 1, 2, 3, 4, 5, 6]                   # HR made Sunday a work day
    handler._settings = None
    assert handler.app_reminders(send) == 2



def test_offline_bot_keeps_everyone_for_later(handler, backend):
    sent, _ = setup(handler, backend, datetime(2026, 12, 16, 9, 0))
    t0 = handler._now()

    def offline(phone, text):
        raise RuntimeError("the store doesn't contain a device JID")
    assert handler.app_reminders(offline) == 0
    handler._now = lambda: t0 + 61                                              # reconnected a minute later

    def ok(phone, text):
        sent.append((phone, text))
    assert handler.app_reminders(ok) == 2                                       # nobody was lost


def test_only_people_who_wrote_to_the_bot_are_reminded(handler, backend):
    sent, send = setup(handler, backend, datetime(2026, 12, 16, 8, 5), wrote=False)
    handler.state.touch("971559438551")                                          # only Irfan wrote ("Hi I am Irfan")
    assert handler.app_reminders(send) == 1 and [p for p, _ in sent] == ["971559438551"]


def test_people_who_wrote_before_are_read_from_the_portal(handler, backend):
    sent, send = setup(handler, backend, datetime(2026, 12, 16, 8, 5), wrote=False)
    backend.senders = ["971521150452"]                                           # Abdul's chat is on the portal
    assert handler.app_reminders(send) == 1 and [p for p, _ in sent] == ["971521150452"]


def test_nobody_wrote_nobody_is_messaged(handler, backend):
    sent, send = setup(handler, backend, datetime(2026, 12, 16, 8, 5), wrote=False)
    assert handler.app_reminders(send) == 0 and sent == []


def test_a_stranger_who_writes_is_remembered(handler, backend):
    from bot.handler import IncomingText
    handler.handle_text(IncomingText(msg_id="m1", sender_phone="971559438551", text="Hi I am Irfan",
                                     from_me=False, is_group=False, reply=lambda t: None))
    assert handler.state.last_contact("971559438551") is not None


def _history(convs, pushnames=()):
    from types import SimpleNamespace as NS

    def msg(ts, from_me):
        return NS(message=NS(messageTimestamp=ts, key=NS(fromMe=from_me)))
    return NS(pushnames=[NS(ID=i, pushname=n) for i, n in pushnames],
              conversations=[NS(ID=i, pnJID=pn, name=name, displayName="", messages=[msg(*m) for m in ms])
                             for i, pn, name, ms in convs])


def test_whatsapp_chats_at_qr_scan_give_number_and_name():
    from bot.wa_adapter import history_contacts
    data = _history([
        ("971559438551@s.whatsapp.net", "", "Shahbaz Ahmad Netkom", [(100, True), (200, False)]),  # wrote
        ("1234@lid", "971521150452@s.whatsapp.net", "", [(300, False)]),                         # wrote, by LID
        ("971500000001@s.whatsapp.net", "", "Honey Netkom", [(400, True)]),                       # only the bot wrote
        ("120363@g.us", "", "Group", [(500, False)]),                                             # a group
    ], pushnames=[("1234@lid", "Saif ur Rehman")])
    assert history_contacts(data) == [("971559438551", "Shahbaz Ahmad Netkom", 200.0),
                                      ("971521150452", "Saif ur Rehman", 300.0)]


def test_chats_read_at_qr_scan_get_reminders(handler, backend):
    sent, send = setup(handler, backend, datetime(2026, 12, 16, 8, 5), wrote=False)
    handler.remember_contacts([("971559438551", "Irfan Netkom", 200.0)])
    assert handler.state.wa_contacts() == [("971559438551", "Irfan Netkom", 200.0)]
    assert handler.app_reminders(send) == 1 and [p for p, _ in sent] == ["971559438551"]


def test_saved_only_is_not_enough_they_must_have_chatted(handler, backend):
    sent, send = setup(handler, backend, datetime(2026, 12, 16, 8, 5), wrote=False)
    assert handler.load_phone_contacts(lambda: {"971559438551": "Irfan Netkom"}) == 1
    assert backend.contacts == [{"phone": "971559438551", "name": "Irfan Netkom", "at": handler._now(),
                                 "chatted": False, "saved": True}]
    handler.state.replace_saved_contacts({"971559438551": "Irfan Netkom", "971521150452": "Abdul Netkom"})
    handler.state.save_wa_contact("971559438551", "Irfan Netkom", 5.0)   # Irfan wrote to the bot (Sync)
    # Abdul is saved on the phone too but never wrote: nothing to him
    assert handler.app_reminders(send) == 1 and [p for p, _ in sent] == ["971559438551"]


def test_phone_contacts_refresh_and_failure(handler, backend):
    setup(handler, backend, datetime(2026, 12, 16, 8, 5), wrote=False)
    assert handler.load_phone_contacts(lambda: {"971559438551": "Irfan Netkom", "971521150452": "Abdul Netkom"}) == 2
    assert handler.load_phone_contacts(lambda: {}) == -1                 # not again for 30 minutes
    handler._now = lambda: datetime(2026, 12, 16, 8, 40).timestamp()
    assert handler.load_phone_contacts(lambda: {"971521150452": "Abdul Netkom"}) == 1    # Irfan deleted

    def boom():
        raise RuntimeError("store")
    handler._now = lambda: datetime(2026, 12, 16, 9, 20).timestamp()
    assert handler.load_phone_contacts(boom) == -1                       # the last list is kept
    assert handler.state.saved_contact("971521150452") == "Abdul Netkom"
    assert handler.state.saved_contact("971559438551") is None


def test_checkout_now_only_chatted_numbers_once(handler, backend):
    sent, send = setup(handler, backend, datetime(2026, 12, 16, 13, 30), wrote=False)
    handler.connects = FakeConnects([], present=[{"name": "Muhammad Awais Saeed", "whatsAppNumber": "+923001234567"},
                                                 {"name": "Stranger", "whatsAppNumber": "0509999999"}])
    handler.state.replace_saved_contacts({"923001234567": "Awais Saeed", "971509999999": "Stranger"})
    handler.state.touch("923001234567")                                   # only Awais wrote to the bot
    assert handler.send_checkout_now(send) == ["923001234567"]
    assert sent == [("923001234567", "⏰ Muhammad, don't forget to *check out* on *ConnectsPlus* before you leave.")]
    assert handler.send_checkout_now(send) == []                        # not twice in a day


def test_checkin_now_only_chatted_numbers_once(handler, backend):
    sent, send = setup(handler, backend, datetime(2026, 12, 16, 13, 40), wrote=False)
    handler.state.replace_saved_contacts({"971559438551": "Irfan Netkom", "971521150452": "Abdul Netkom"})
    handler.state.touch("971559438551")
    assert handler.send_checkin_now(send) == ["971559438551"]            # Abdul only saved, never wrote
    assert "check-in is missing" in sent[0][1] and "Irfan" in sent[0][1]
    assert handler.send_checkin_now(send) == []                          # not twice in a day


def test_noon_reminder_says_missing():
    from datetime import time as T
    assert "Good morning" in AR.text("Ali", "Connect", 0, 1, T(9, 0))
    assert "check-in is missing" in AR.text("Ali", "Connect", 0, 1, T(12, 0))


def test_one_checkin_reminder_a_day_whichever_way(handler, backend):
    sent, send = setup(handler, backend, datetime(2026, 12, 16, 12, 5), wrote=False)
    backend.settings["reminder_times"] = ["12:00"]
    handler.state.touch("971559438551")
    assert handler.send_checkin_now(send) == ["971559438551"]                 # HR sent one by hand
    assert handler.app_reminders(send) == 0 and len(sent) == 1                # the 12:00 round skips him


def test_session_chats_reads_who_wrote(tmp_path):
    import sqlite3
    from bot.wa_adapter import session_chats
    db = tmp_path / "s.db"
    con = sqlite3.connect(db)
    con.executescript("""
        CREATE TABLE whatsmeow_device(jid TEXT, lid TEXT);
        CREATE TABLE whatsmeow_message_secrets(our_jid, chat_jid, sender_jid, message_id, key);
        CREATE TABLE whatsmeow_lid_map(lid TEXT, pn TEXT);
        CREATE TABLE whatsmeow_contacts(our_jid, their_jid, first_name, full_name, push_name, business_name, redacted_phone);
        INSERT INTO whatsmeow_device VALUES('923000000001:2@s.whatsapp.net', '111:2@lid');
        INSERT INTO whatsmeow_message_secrets VALUES('x', '222@lid', '222@lid', 'm1', 'k');   -- Shahbaz wrote
        INSERT INTO whatsmeow_message_secrets VALUES('x', '333@lid', '111:2@lid', 'm2', 'k'); -- only the bot wrote
        INSERT INTO whatsmeow_message_secrets VALUES('x', '1203@g.us', '444@lid', 'm3', 'k'); -- a group
        INSERT INTO whatsmeow_lid_map VALUES('222', '971559438551');
        INSERT INTO whatsmeow_lid_map VALUES('333', '971500000000');
        INSERT INTO whatsmeow_contacts VALUES('x', '971559438551@s.whatsapp.net', '', 'Shahbaz Netkom', 'Shah', '', '');
    """)
    con.close()
    assert [(p, n) for p, n, _ in session_chats(db)] == [("971559438551", "Shahbaz Netkom")]


def test_sync_reads_whatsapp_and_reports(handler, backend):
    setup(handler, backend, datetime(2026, 12, 16, 8, 5), wrote=False)
    saved, chatted = handler.sync_contacts(lambda: {"971521150452": "Abdul Netkom"},
                                           lambda: [("971559438551", "Irfan Netkom", 5.0)])
    assert (saved, chatted) == (1, 1)
    assert {c["phone"]: (c["saved"], c["chatted"]) for c in backend.contacts} == {
        "971521150452": (True, False), "971559438551": (False, True)}
    assert backend.sync_note.startswith("1 people who chatted")
