import time

from tests.conftest import JPEG, PID, make_msg, temp_files


def test_happy_path_verifies_then_marks(handler, backend, cfg):
    assert handler.handle(make_msg(handler)) == "marked"
    assert backend.calls == ["/api/attendance/verify", "/api/attendance/mark"]
    assert "Attendance marked for Ali" in handler.replies[0]
    assert "helmet" in handler.replies[0]
    assert temp_files(cfg) == []


def test_caption_name_is_not_trusted(handler, backend):
    # caption says "Sara" but sender is Ali; recognized face is Sara (id 8) -> rejected, never marked
    backend.verify_person = 8
    assert handler.handle(make_msg(handler, caption="I am Sara")) == "mismatch"
    assert "/api/attendance/mark" not in backend.calls
    assert "does not match" in handler.replies[0]


def test_unknown_face_not_marked(handler, backend):
    backend.verify_person = None
    assert handler.handle(make_msg(handler)) == "unknown_face"
    assert "/api/attendance/mark" not in backend.calls


def test_no_face_and_multiple_faces(handler, backend):
    backend.faces = 0
    assert handler.handle(make_msg(handler)) == "no_face"
    backend.faces = 2
    assert handler.handle(make_msg(handler, data=JPEG + b"1")) == "multiple_faces"
    assert "/api/attendance/mark" not in backend.calls


def test_unauthorized_sender_silent_and_no_api_call(handler, backend):
    assert handler.handle(make_msg(handler, phone="15550001111")) == "unauthorized"
    assert handler.handle(make_msg(handler, phone=None)) == "unauthorized"
    assert backend.calls == [] and handler.replies == []


def test_unauthorized_reply_when_enabled(handler, cfg):
    object.__setattr__(cfg, "reply_to_unauthorized", True)
    handler.handle(make_msg(handler, phone="15550001111"))
    assert len(handler.replies) == 1


def test_duplicate_message_id(handler, backend):
    m = make_msg(handler)
    assert handler.handle(m) == "marked"
    assert handler.handle(m) == "duplicate"
    assert backend.calls.count("/api/attendance/mark") == 1


def test_replayed_image_rejected(handler, backend):
    handler.connects = None                      # ConnectsPlus not reachable: the portal decides in or out
    assert handler.handle(make_msg(handler)) == "marked"
    assert handler.handle(make_msg(handler)) == "replay"
    assert backend.calls.count("/api/attendance/verify") == 1


def test_already_marked_today(handler, backend):
    backend.newly = False
    assert handler.handle(make_msg(handler)) == "already_marked"
    assert "already marked" in handler.replies[0]


def test_invalid_type_and_size(handler, backend, cfg):
    assert handler.handle(make_msg(handler, data=b"%PDF-1.4 not an image")) == "invalid_image"
    big = JPEG + b"0" * (2 * 1024 * 1024)
    assert handler.handle(make_msg(handler, data=big, declared_size=0)) == "invalid_image"
    assert handler.handle(make_msg(handler, data=JPEG, declared_size=10**9)) == "too_large"
    assert backend.calls == [] and temp_files(cfg) == []


def test_groups_own_messages_ignored(handler, backend):
    assert handler.handle(make_msg(handler, is_group=True)) == "ignored"      # not a watched group
    assert handler.handle(make_msg(handler, from_me=True)) == "ignored"
    assert backend.calls == []


def test_stale_and_forwarded(handler, backend):
    assert handler.handle(make_msg(handler, timestamp=time.time() - 3600)) == "old"   # no check-in, no answer
    assert handler.replies == []
    assert handler.handle(make_msg(handler, is_forwarded=True)) == "forwarded"
    assert backend.calls == []


def test_rate_limit(handler, backend):
    handler.connects = None                      # ConnectsPlus not reachable: the portal decides in or out
    results = [handler.handle(make_msg(handler, data=JPEG + bytes([i]))) for i in range(5)]
    assert results[:3] == ["marked"] * 3 and results[3:] == ["rate_limited"] * 2


def test_backend_5xx_is_retried_then_reported(handler, backend, cfg, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    backend.fail_verify = 503
    assert handler.handle(make_msg(handler)) == "api_error"
    assert backend.calls.count("/api/attendance/verify") == 2  # 1 try + 1 retry
    assert temp_files(cfg) == []


def test_bad_api_key_reported(handler, backend):
    backend.fail_verify = 401
    assert handler.handle(make_msg(handler)) == "api_auth"
    assert "misconfigured" in handler.replies[0]


def test_mark_response_must_confirm_only_sender(handler, backend):
    backend.mark_entries = [{"person_id": 99, "name": "Other", "newly_marked": True, "check_in": "2025-01-02T08:30:00"}]
    assert handler.handle(make_msg(handler)) == "unconfirmed"
    assert "marked for" not in handler.replies[0]


def test_download_failure_and_reply_failure(handler, backend, cfg):
    def boom():
        raise RuntimeError("net")
    assert handler.handle(make_msg(handler, download=boom)) == "download_failed"

    def bad_reply(_):
        raise RuntimeError("send failed")
    assert handler.handle(make_msg(handler, reply=bad_reply, data=JPEG + b"z")) == "marked"


from bot.handler import IncomingText


def text_msg(handler, text, phone="923001234567", **kw):
    d = dict(msg_id=f"t{time.time_ns()}", sender_phone=phone, text=text, is_group=False, from_me=False,
             reply=handler.replies.append)
    d.update(kw)
    return IncomingText(**d)


def test_greeting_uses_registered_name_and_asks_for_selfie(handler):
    assert handler.handle_text(text_msg(handler, "Hi")) == "greeted"
    assert "Ali" in handler.replies[0] and "How are you" in handler.replies[0] and "2️⃣ Problem in attendance" in handler.replies[0]
    assert handler.handle_text(text_msg(handler, "salam")) == "greeted" and "Wa Alaikum Assalam" in handler.replies[-1]
    assert handler.handle_text(text_msg(handler, "I am fine")) == "small_talk" and "1️⃣" in handler.replies[-1]
    assert handler.handle_text(text_msg(handler, "how are you?")) == "small_talk"
    assert handler.handle_text(text_msg(handler, "2")) == "problem_asked"            # problem in attendance
    assert "tell me your problem" in handler.replies[-1]
    assert handler.handle_text(text_msg(handler, "the app keeps crashing")) == "problem_crash"
    assert "Clear cache" in handler.replies[-1] and "check in here on WhatsApp" in handler.replies[-1]
    assert "selfie" in handler.replies[-1]
    assert handler.handle_text(text_msg(handler, "attendance")) == "prompted"
    assert handler.handle_text(text_msg(handler, "blah blah")) == "clarify"       # one follow-up question
    assert handler.handle_text(text_msg(handler, "qwerty zxcv")) == "unclear"      # ... and no loop


def test_text_from_unregistered_number(handler, cfg, backend):
    assert handler.handle_text(text_msg(handler, "hi", phone="15550001111")) == "unauthorized"
    assert handler.replies == []
    object.__setattr__(cfg, "reply_to_unauthorized", True)
    assert handler.handle_text(text_msg(handler, "hi", phone="15550001111")) == "ask_identity"   # name + ID first
    assert "Rehnuma" in handler.replies[0] and "not registered" not in handler.replies[0]
    assert "*employee ID*" in handler.replies[0]
    assert handler.handle_text(text_msg(handler, "the app keeps crashing", phone="15550001111")) == "problem_crash"
    assert handler.handle_text(text_msg(handler, "I need leave tomorrow", phone="15550001111")) == "noted_for_hr"
    assert "HR" in handler.replies[-1] and "not registered" not in " ".join(handler.replies)
    assert handler.handle_text(text_msg(handler, "4", phone="15550001111")) == "noted_for_hr"     # forgot login
    assert [(g["phone"], g["kind"]) for g in backend.guests] == [("15550001111", "leave"), ("15550001111", "login")]
    assert "Tue" in backend.guests[0]["note"] or "(" in backend.guests[0]["note"]   # the leave dates
    assert backend.calls == [] or all("/request" not in c for c in map(str, backend.calls))   # nothing in their name


def test_text_ignored_cases_and_duplicates(handler):
    assert handler.handle_text(text_msg(handler, "hi", is_group=True)) == "ignored"
    m = text_msg(handler, "hi")
    handler.handle_text(m)
    assert handler.handle_text(m) == "duplicate"


def test_typing_and_read_receipts_around_image(handler, backend):
    events = []
    m = make_msg(handler, read=lambda: events.append("read"), typing=lambda on: events.append(("typing", on)))
    assert handler.handle(m) == "marked"
    assert events == ["read", ("typing", True), ("typing", False)]


def test_cosmetic_failures_do_not_block_attendance(handler, backend):
    def boom(*_):
        raise RuntimeError("presence failed")
    assert handler.handle(make_msg(handler, read=boom, typing=boom)) == "marked"


def test_extra_unrecognized_faces_are_ignored(handler, backend):
    backend.extra_unknown = 1   # e.g. a false detection or a stranger in the background
    assert handler.handle(make_msg(handler)) == "marked"
    assert backend.calls == ["/api/attendance/verify", "/api/attendance/mark"]


def test_only_unrecognized_faces_rejected(handler, backend):
    backend.faces, backend.extra_unknown, backend.verify_person = 0, 2, None
    assert handler.handle(make_msg(handler)) == "unknown_face"
    backend.faces, backend.extra_unknown, backend.verify_person = 1, 0, None
    assert handler.handle(make_msg(handler, data=JPEG + b"q")) == "unknown_face"


def test_other_registered_employee_in_photo_rejected(handler, backend):
    # two known faces (sender + colleague): /mark would record both, so refuse
    backend.faces = 2
    assert handler.handle(make_msg(handler)) == "multiple_faces"
    assert "/api/attendance/mark" not in backend.calls


def test_rate_limited_attempts_do_not_extend_the_block(handler, backend):
    handler.connects = None                      # ConnectsPlus not reachable: the portal decides in or out
    for i in range(3):
        assert handler.handle(make_msg(handler, data=JPEG + bytes([i, 1]))) == "marked"
    for i in range(10):  # hammering while blocked
        assert handler.handle(make_msg(handler, data=JPEG + bytes([i, 2]))) == "rate_limited"
    # blocked attempts are not counted, so only the 3 real ones are in the window
    assert handler.state.recent_count("923001234567") == 3


def test_mark_sends_whatsapp_number_as_source(handler, backend):
    assert handler.handle(make_msg(handler)) == "marked"
    assert backend.sources == ["WA +923001234567"]
    assert len("WA +923001234567") <= 20   # fits the attendance.source column (VARCHAR 20)


def test_old_messages_are_not_answered(handler):
    # "hello" sent at 1 pm, delivered when the bot came back at 3 pm: kept on the Chats page, never answered
    assert handler.handle_text(text_msg(handler, "hello", timestamp=time.time() - 2 * 3600)) == "old"
    assert handler.replies == []
    assert handler.handle_text(text_msg(handler, "hello", timestamp=time.time() - 30)) == "greeted"   # new: answered
    assert len(handler.replies) == 1


def test_mark_attendance_checks_connectsplus_first(handler):
    class Lists:
        def __init__(self, not_marked, pending):
            self.l = (not_marked, pending)

        def lists(self):
            return self.l
    me = {"name": "Awais", "whatsAppNumber": "923001234567"}
    handler.connects = Lists([], [])                      # not in the API lists: present
    assert handler.handle_text(text_msg(handler, "1")) == "already_present"
    assert "already marked *present*" in handler.replies[-1]
    handler.connects = Lists([], [me])                    # checked in, not out
    assert handler.handle_text(text_msg(handler, "1")) == "already_checked_in"
    handler.connects = Lists([me], [])                    # not marked: the check-in steps
    assert handler.handle_text(text_msg(handler, "1")) == "prompted"


def test_saved_number_registers_with_a_selfie_and_is_checked_in(handler, backend, cfg):
    from tests.conftest import ApiLists
    backend.register_file = cfg.employees_file
    handler.connects = ApiLists(not_marked=("971500000009",))   # on ConnectsPlus, not checked in yet
    # a video or a forwarded photo: asked for a new selfie, nothing registered
    assert handler.handle(make_msg(handler, phone="971500000009", is_forwarded=True)) == "register_selfie_needed"
    assert "selfie" in handler.replies[-1] and not getattr(backend, "registered", 0)
    # no face in the selfie
    backend.register_face = False
    assert handler.handle(make_msg(handler, phone="971500000009", data=JPEG + b"a")) == "register_no_face"
    # a good selfie: registered, then the same photo marks attendance
    backend.register_face = True
    status = handler.handle(make_msg(handler, phone="971500000009", data=JPEG + b"b"))
    assert backend.registered == 1
    assert any("registered" in r for r in handler.replies)
    assert handler.employees.lookup("971500000009").person_id == 42
    assert status not in ("unauthorized", "registered") and "/api/attendance/verify" in backend.calls


def test_number_not_saved_on_the_bot_phone_cannot_register(handler, backend):
    assert handler.handle(make_msg(handler, phone="15550001111")) == "unauthorized"
    assert not getattr(backend, "registered", 0)


def test_menu_1_after_a_photo_check_in_says_already_present(handler):
    class StillNotMarked:                                 # ConnectsPlus has not caught up yet
        def lists(self):
            return ([{"name": "Ali", "whatsAppNumber": "923001234567"}], [])
    handler.connects = StillNotMarked()
    assert handler.handle(make_msg(handler)) == "marked"
    assert handler.handle_text(text_msg(handler, "1")) == "already_checked_in"
    assert "already *checked in*" in handler.replies[-1]


def test_confirm_my_attendance_checks_connectsplus(handler):
    class Lists:
        def __init__(self, not_marked, pending):
            self.l = (not_marked, pending)

        def lists(self):
            return self.l
    me = {"name": "Ali", "whatsAppNumber": "923001234567"}
    handler.connects = Lists([], [])
    assert handler.handle_text(text_msg(handler, "i checked in can you confirm to me")) == "confirmed_present"
    assert handler.replies[-1].startswith("✅ Yes")
    handler.connects = Lists([], [me])
    assert handler.handle_text(text_msg(handler, "am I present?")) == "confirmed_checked_in"
    handler.connects = Lists([me], [])
    assert handler.handle_text(text_msg(handler, "meri attendance lagi ya nahi")) == "confirmed_not_marked"
    assert "does *not* show" in handler.replies[-1]

    class Down:
        def lists(self):
            raise OSError("down")
    handler.connects = Down()
    assert handler.handle_text(text_msg(handler, "is my attendance marked")) == "confirm_unavailable"


def test_a_sticker_with_every_reply_never_the_same_twice_in_a_row(handler, backend):
    from bot.handler import stickers
    sent = []
    msg = lambda t: text_msg(handler, t, send_sticker=sent.append)  # noqa: E731
    group = {p.read_bytes(): p.stem.rsplit("_", 1)[0] for g in ("hello", "salam", "thanks", "love", "unclear", "bye")
             for p in stickers(g)}
    for text, want in (("Hi", "hello"), ("hello", "hello"), ("salam", "salam"), ("Hi", "hello"),
                       ("thank you", "thanks"), ("i love you", "love"), ("love it", "love"),
                       ("xqzv blorp", "unclear"), ("bye", "bye")):
        before = len(sent)
        handler._hellos.clear()                                  # (three hellos in a row get a joke: own test)
        handler.handle_text(msg(text))
        assert len(sent) == before + 1, text                    # every time, not once
        assert group[sent[-1]] == want, text
    assert all(a != b for a, b in zip(sent, sent[1:]))          # never the same one twice in a row
    backend.settings = {**backend.settings, "stickers": False}   # HR can switch them off
    handler._settings = None
    handler.handle_text(msg("thanks"))
    assert len(sent) == 9


def test_typos_and_check_out_requests(handler):
    from bot import intents
    assert intents.normalise("I want checkou") == "i want checkout"
    assert intents.normalise("app not wroking") == "app not working"
    assert intents.classify("i forgt my pasword") == intents.FORGOT_LOGIN
    assert intents.classify("can you confrim my attendance") == intents.CONFIRM

    class Lists:
        def __init__(self, not_marked, pending):
            self.l = (not_marked, pending)

        def lists(self):
            return self.l
    me = {"name": "Awais", "whatsAppNumber": "923001234567"}
    handler.connects = Lists([], [me])                    # checked in, not out: how to check out
    assert handler.handle_text(text_msg(handler, "I want checkou")) == "checkout_help"
    assert "*Check out*" in handler.replies[-1] and "already checked in" not in handler.replies[-1]
    handler.connects = Lists([me], [])                    # never checked in
    assert handler.handle_text(text_msg(handler, "chekout pls")) == "checkout_not_checked_in"
    handler.connects = Lists([], [])                      # done for the day
    assert handler.handle_text(text_msg(handler, "going home now")) == "duty_not_over"   # not in pendingCheckout


def test_who_made_you_bilal_and_developers(handler):
    sent = []
    ask = lambda t: handler.handle_text(text_msg(handler, t, send_sticker=sent.append))  # noqa: E731
    assert ask("tum ko kis na banaya hn") == "about_creator" and "Bilal the Great" in handler.replies[-1]
    assert ask("bilal kon hn") == "about_bilal" and "+971565014979" in handler.replies[-1]
    assert ask("developer kaun hai") == "about_developer"
    assert "Qazi Mubeen" in handler.replies[-1] and "Awais" in handler.replies[-1]
    assert len(sent) == 3


def test_jokes_and_hello_again_and_again(handler):
    sent = []
    say = lambda t: handler.handle_text(text_msg(handler, t, send_sticker=sent.append))  # noqa: E731
    assert say("joke sunao") == "joke"
    first = handler.replies[-1]
    assert say("tell me a joke") == "joke" and handler.replies[-1] != first     # never the same joke twice in a row
    assert say("hahaha") == "joke"
    assert [say("hello"), say("hello"), say("hello")] == ["greeted", "greeted", "hello_again"]
    assert "itne hello" in handler.replies[-1]
    assert len(sent) == 6


def test_photo_checks_out_only_when_connectsplus_lists_pending_checkout(handler, backend, cfg):
    object.__setattr__(cfg, "max_images_per_hour", 10)
    class Lists:
        def __init__(self, not_marked, pending):
            self.l = (not_marked, pending)

        def lists(self):
            return self.l
    me = {"resourceID": 251, "name": "Muhammad Awais Saeed", "whatsAppNumber": "+923001234567"}
    handler.connects = Lists([me], [])                    # not checked in: the photo checks in
    handler.handle(make_msg(handler, data=JPEG + b"1"))
    assert b'name="expect"\r\n\r\ncheck_in' in backend.mark_fields[-1]
    handler.connects = Lists([me], [])                    # ConnectsPlus not updated yet, photo minutes later
    sent = []
    assert handler.handle(make_msg(handler, data=JPEG + b"2", send_sticker=sent.append)) == "duty_not_over"
    assert "duty time is not over" in handler.replies[-1] and len(sent) == 1 and len(backend.mark_fields) == 1
    handler.connects = Lists([], [])                      # checked in, duty not over (not in pendingCheckout)
    assert handler.handle(make_msg(handler, data=JPEG + b"3")) == "duty_not_over"
    assert len(backend.mark_fields) == 1                  # nothing checked
    handler.connects = Lists([], [me])                    # duty over: the photo checks out
    assert handler.handle(make_msg(handler, data=JPEG + b"4")) == "marked"
    assert b'name="expect"\r\n\r\ncheck_out' in backend.mark_fields[-1]


def test_menu_always_shows_the_menu_and_complaints_get_it_too(handler):
    say = lambda t: handler.handle_text(text_msg(handler, t))  # noqa: E731
    for _ in range(4):                                          # never a joke, however often
        assert say("menu") == "menu" and "1️⃣" in handler.replies[-1] and "7️⃣" in handler.replies[-1]
    assert say("i want menu like 1 2 3 wala") == "menu"
    assert say("both bekar ho bhai tum") == "complaint" and "1️⃣" in handler.replies[-1]
    assert say("xqzv blorp") == "clarify" and say("qqq zzz") == "unclear"
    assert "1️⃣" in handler.replies[-1]                         # the second "didn't understand" has the menu too


def test_over_the_hourly_limit_one_wait_note_then_quiet(handler):
    from bot.handler import MAX_TEXT_REPLIES_PER_HOUR
    assert MAX_TEXT_REPLIES_PER_HOUR == 60
    for _ in range(MAX_TEXT_REPLIES_PER_HOUR):
        handler.handle_text(text_msg(handler, "menu"))
    n = len(handler.replies)
    assert handler.handle_text(text_msg(handler, "hello")) == "rate_limited"
    assert len(handler.replies) == n + 1 and "try again in about" in handler.replies[-1]
    assert handler.handle_text(text_msg(handler, "hello")) == "rate_limited"
    assert len(handler.replies) == n + 1                       # told once, then quiet


def test_hr_requests_go_to_bilal_and_feedback_to_awais(handler, cfg):
    out = []
    handler.direct_send = lambda phone, text: out.append((phone, text))
    say = lambda t: handler.handle_text(text_msg(handler, t))  # noqa: E731
    assert say("4") == "login_requested"                              # forgot login -> HR
    assert out[-1][0] == "971565014979" and "login problem" in out[-1][1] and "+923001234567" in out[-1][1]
    say("I am on leave tomorrow")
    assert out[-1][0] == "971565014979" and "Leave request" in out[-1][1]
    object.__setattr__(cfg, "reply_to_unauthorized", True)            # a number not in the portal: also to HR
    handler.handle_text(text_msg(handler, "4", phone="971501112222"))
    assert out[-1][0] == "971565014979" and "not registered in the portal" in out[-1][1]
    assert "8️⃣ Feedback" in (say("menu") and handler.replies[-1])
    assert say("8") == "feedback_asked" and "type your *feedback*" in handler.replies[-1]
    assert say("the bot is useless sometimes, please add dark mode") == "feedback_sent"   # not a complaint reply
    assert out[-1][0] == "923139255180" and "dark mode" in out[-1][1] and "Ali" in out[-1][1]
    assert say("my suggestion: add a holiday calendar") == "feedback_sent"            # feedback in one go


def test_real_messages_login_names_and_more(handler, cfg, backend):
    """Messages employees really sent: each gets a useful answer (learned from the chat log)."""
    object.__setattr__(cfg, "reply_to_unauthorized", True)
    out = []
    handler.direct_send = lambda phone, text: out.append((phone, text))
    handler.connects = None
    g = "971500000001"                                                  # a number not in the portal
    say = lambda t, p=g: handler.handle_text(text_msg(handler, t, phone=p))  # noqa: E731
    assert say("Manohar kumar gupta") == "ask_employee_id" and "Nice to meet you, *Manohar*" in handler.replies[-1]
    assert say("Hi") == "greeted" and "*Manohar*" in handler.replies[-1]          # remembered
    assert say("Sir mera connect log in nhi ho raha") == "noted_for_hr"
    assert "Forgot password" in handler.replies[-1] and "right here" in handler.replies[-1]
    assert out[-1][0] == "971565014979" and "login" in out[-1][1].lower()
    assert say("Kindly check kry") == "login_more"
    assert say("Login done ✅") == "login_fixed"
    assert say("Yesterday I am forgot mark attandance") == "past_day_forwarded" and "Attendance for a past day" in out[-1][1]
    assert say("I already submitted request but still not responce") == "hr_followup"
    assert say("I need to upload gas bill in connect expense reimbursement which catagory") == "hr_question"
    assert say("Anyone there") == "here" and say("????") == "here"
    assert say("👆") == "ask_describe"
    assert say("I am not on leave") == "not_on_leave"
    assert say("Thanks I know how to mark attendance if any issue then will ask you") == "thanks"
    assert say("Employee id: 20001029411523") == "identified" and "20001029411523" in handler.replies[-1]
    assert say("Kyaa baat hai👍") == "small_talk"
    assert say("Salam sir attendance nahi lag rahi ha meri chek kro please") == "mark_here"
    assert say("Aslam o Alaikum", "971500000002") == "ask_identity" and "Wa Alaikum Assalam" in handler.replies[-1]
    assert say("change my name to Sheryar", "971500000003") == "ask_employee_id" and "*Sheryar*" in handler.replies[-1]
    assert say("4") == "noted_for_hr"                                   # menu 4 still works
    assert say("I can't remember my login details", "923001234567") == "login_requested"   # registered employee


def test_screenshot_with_problem_words_is_answered_not_face_checked(handler, backend):
    from tests.conftest import make_msg
    handler.direct_send = lambda phone, text: None
    st = handler.handle(make_msg(handler, caption="Aslam alikom bhai ye login NAHI ho Rahi hai"))
    assert st == "login_requested" and "login" in handler.replies[-1] and not backend.mark_fields


def test_unknown_number_is_asked_for_name_and_id_and_both_are_saved(handler, cfg, backend):
    object.__setattr__(cfg, "reply_to_unauthorized", True)
    saved = []
    handler.api.save_identity = lambda phone, name, emp: saved.append((phone, name, emp)) or {}
    p = "971500000009"
    say = lambda t: handler.handle_text(text_msg(handler, t, phone=p))  # noqa: E731
    assert say("Hi") == "ask_identity"
    assert "*full name* and *employee ID*" in handler.replies[-1] and "Ali Khan, ID 12345" in handler.replies[-1]
    assert say("sheryar") == "ask_employee_id" and "*Sheryar*" in handler.replies[-1]
    assert say("251") == "identified" and "*251*" in handler.replies[-1] and "1️⃣" in handler.replies[-1]
    assert saved[-1] == (p, "", "251") and saved[0] == (p, "Sheryar", "")
    assert handler.state.told_name(p) == "Sheryar" and handler.state.told_id(p) == "251"
    assert say("Hi") == "greeted" and "*Sheryar*" in handler.replies[-1]          # known now: not asked again
    q = "971500000010"                                                           # name and ID in one message
    assert handler.handle_text(text_msg(handler, "Ali Khan, ID 12345", phone=q)) == "identified"
    assert handler.state.told_name(q) == "Ali Khan" and handler.state.told_id(q) == "12345"
    r = "971500000011"                                                           # a real request is answered first
    assert handler.handle_text(text_msg(handler, "unable to login", phone=r)) == "noted_for_hr"


def test_cant_login_checks_the_connect_server_first(handler, backend):
    out = []
    handler.direct_send = lambda phone, text: out.append((phone, text))

    class Down:
        up = False
        def server_up(self):
            return self.up
        def lists(self):
            return [], []
    handler.connects = Down()
    assert handler.handle_text(text_msg(handler, "login nahi ho raha")) == "server_down"
    assert "server is *not working right now*" in handler.replies[-1] and "not* your phone" in handler.replies[-1]
    assert len(out) == 1 and "Connect server is not working" in out[0][1] and not backend.helps
    assert handler.handle_text(text_msg(handler, "unable to login")) == "server_down" and len(out) == 1   # HR told once
    handler.connects.up = True
    handler._server_seen = None                                          # the next check: server answers again
    assert handler.handle_text(text_msg(handler, "unable to login")) == "login_requested"
    assert "Forgot password" in handler.replies[-1]


def test_connectsplus_server_up_check():
    import httpx
    from bot.app_reminders import ConnectsPlus
    ok = ConnectsPlus("http://x", client=httpx.Client(base_url="http://x",
                      transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"notMarked": []}))))
    bad = ConnectsPlus("http://x", client=httpx.Client(base_url="http://x",
                       transport=httpx.MockTransport(lambda r: httpx.Response(503))))
    def boom(r):
        raise httpx.ConnectError("down")
    gone = ConnectsPlus("http://x", client=httpx.Client(base_url="http://x", transport=httpx.MockTransport(boom)))
    assert ok.server_up() and not bad.server_up() and not gone.server_up()


def test_other_everyday_questions_get_real_answers(handler, backend):
    out = []
    handler.direct_send = lambda phone, text: out.append((phone, text))
    handler.connects = None
    say = lambda t: handler.handle_text(text_msg(handler, t))  # noqa: E731
    for text, status, hr_label in [
            ("salary kab aayegi", "hr_salary", "Salary question"),
            ("how many leaves left", "hr_leave_balance", "Leave balance"),
            ("is my leave approved", "hr_leave_status", "leave request"),
            ("kal chutti hai?", "hr_holiday", "Holiday"),
            ("I will be late today traffic", "hr_late", "Coming late"),
            ("I need half day today", "hr_early", "Leaving early"),
            ("I am at client site today", "hr_site", "away from the office"),
            ("I want to talk to HR", "hr_contact_hr", "talk to HR"),
            ("I changed my number", "hr_number_change", "number change"),
            ("office timing kya hai", "hr_duty_time", "Duty time")]:
        assert say(text) == status, text
        assert out[-1][0] == "971565014979" and hr_label.lower() in out[-1][1].lower(), text
    for text, status in [("send app link", "app_link"), ("aaj kya date hai", "datetime"),
                         ("Happy new year", "festival"), ("sorry", "sorry"), ("wait", "wait"), ("test", "test"),
                         ("yes", "ack"), ("👍", "ack"), ("🙏", "thanks"), ("ok", "thanks")]:
        assert say(text) == status, text
    assert "Happy New Year" in handler.replies[-6] or any("Happy New Year" in r for r in handler.replies)
