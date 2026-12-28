"""What real employees write to the bot, beyond the menu intents (bot/intents.py).

Learned from the chat log: most messages are "the Connect app does not log in" (in many spellings, English and
Roman Urdu), people introducing themselves by name, asking HR to mark a past day, following up an HR request,
or a screenshot with a few words. Each helper answers one question about a message and never sends anything.
"""
from __future__ import annotations

import re

from . import intents


def _clean(text: str) -> str:
    text = (text or "").lower().replace("’", "'")
    text = re.sub(r"[^\w'? ]+", " ", text.replace("\n", " . "))
    return " ".join(text.split())


def _words(text: str) -> list[str]:
    return _clean(text).split()


# ------------------------------------------------------------------ login to the Connect app
_LOGIN = re.compile(r"\b(log ?in|logn|loging|logged|login_|sign ?in|password|passwrd|otp|log ?out|logout|"
                    r"logged out|auto logout)\b")
_LOGIN_BAD = {"not", "nahi", "nhi", "ni", "nai", "nahin", "nhai", "can't", "cant", "cannot", "unable", "issue",
              "problem", "support", "help", "error", "failed", "fail", "wrong", "forgot", "forget", "bhool", "bhul",
              "otp", "logout", "reset", "locked", "no", "invalid", "incorrect", "expired", "check"}
_LOGIN_OK = re.compile(r"\b(done|ho gaya|ho gya|hogaya|hogya|ho gai|ho gayi|working now|works now|fixed|solved|"
                       r"successful|successfully|logged in now|login ho gaya|resolved)\b")


def login_state(text: str) -> str | None:
    """'trouble': they cannot log in to the app ("login nahi ho raha", "unable to login", "auto logout, otp").
    'done': it works now ("Login done ✅"). None: not about logging in."""
    t = _clean(text)
    if not _LOGIN.search(t):
        return None
    words = set(t.split())
    if _LOGIN_OK.search(t) and not (words & {"not", "nahi", "nhi", "ni", "nai", "can't", "cant", "cannot",
                                             "unable", "still"}):
        return "done"
    if words & _LOGIN_BAD or re.search(r"\b(auto ?logout|logged out|not being login|no login)\b", t):
        return "trouble"
    if len(words) <= 4:                # "login", "login issue", "App login": a short message about it
        return "trouble"
    return None


# ------------------------------------------------------------------ "I am Manohar kumar gupta"
NAME_HINTS = {
    "muhammad", "mohammad", "mohammed", "muhammed", "mohd", "md", "ali", "khan", "ahmed", "ahmad", "kumar",
    "hussain", "husain", "hussein", "shah", "syed", "sayed", "sheikh", "shaikh", "malik", "iqbal", "raza", "abbas",
    "abbasi", "butt", "qureshi", "yadav", "gupta", "singh", "sharma", "rahman", "rehman", "ullah", "uddin", "haq",
    "shahid", "imran", "asad", "zahid", "rashid", "bilal", "awais", "usman", "umar", "hamza", "hassan", "hasan",
    "haseeb", "adnan", "amir", "aamir", "sohail", "waseem", "wasim", "danish", "faraz", "salman", "suleman",
    "sulaiman", "sajid", "adeel", "qasim", "mehran", "yasir", "asif", "kamran", "noman", "farhan", "arslan",
    "farrukh", "tariq", "nadeem", "shoaib", "zubair", "irfan", "rizwan", "akhtar", "mahmood", "mehmood", "aslam",
    "parvez", "pervez", "latif", "shaban", "touseef", "tauseef", "mubashir", "mubshair", "pramod", "rahul",
    "deepak", "manohar", "sujit", "shailesh", "prasad", "patel", "tyagi", "paswan", "mohanty", "alam", "aalam",
    "akbar", "anjum", "nuvaid", "ghani", "munir", "munawar", "shehzad", "rauf", "rafiq", "irshad", "fraz",
    "ashraf", "intekhab", "ehsan", "mamoon", "sheryar", "shehryar", "waqar", "qazi", "jafar", "sadik", "sadiq",
    "akhter", "mustaqeem", "radheshyam", "vidyakant", "kshetrajit", "akbarsha", "hubesh", "tamas", "masab",
    "belal", "nasir", "akif", "gulam", "ghulam", "abdul", "abdullah", "ahsan", "saeed", "javed", "naveed",
}
# words that are never part of a name in these chats (filler around the name, or ordinary words)
_FILLER = {"hi", "hii", "hiii", "hy", "hey", "heyy", "hello", "helo", "hlo", "salam", "salaam", "aoa", "assalam",
           "assalamualaikum", "assalamu", "alaikum", "alikum", "alikom", "aslam o", "walaikum", "sir", "sirji",
           "bhai", "brother", "bro", "dear", "mr", "mrs", "ms", "engr", "eng", "dr", "netkom", "here", "team",
           "leader", "manager", "from", "the", "is", "am", "i", "i'm", "im", "my", "name", "this", "me", "and",
           "good", "morning", "evening", "ji", "sahab", "sahib", "jee"}
_COMMON = set()
for _table in (intents.PHRASES, intents.WORDS):
    for _vals in _table.values():
        for _v in _vals:
            _COMMON.update(_v.split())
_COMMON.update(intents.VOCAB)
_COMMON.update({
    "kindly", "check", "kry", "kro", "karo", "anyone", "there", "showing", "show", "this", "that", "these", "wesy",
    "directly", "open", "ho", "jati", "thi", "hai", "ha", "hain", "hn", "kya", "kyaa", "baat", "ok", "okay",
    "yes", "no", "please", "plz", "not", "app", "today", "yesterday", "nice", "good", "fine", "well", "done",
    "rha", "raha", "rahi", "ri", "ni", "nhi", "nahi", "kr", "kar", "mera", "meri", "mere", "ye", "yah", "wo",
    "see", "sent", "send", "photo", "picture", "image", "pic", "screenshot", "issue", "problem", "working", "work",
    "attendance", "login", "log", "in", "out", "to", "for", "of", "on", "at", "a", "an", "it", "be", "can", "will",
    "still", "also", "now", "new", "old", "number", "id", "employee", "contact", "account", "phone", "mobile",
    "aj", "aaj", "kal", "bi", "bhi", "hi", "ap", "aap", "tum", "you", "we", "they", "he", "she", "what", "why",
    "how", "when", "where", "who", "sar", "zameen", "connect", "connects", "plus", "myconnects", "support",
    "its", "it's", "thankx", "thanx", "thnx", "thx", "alikom", "alaikum", "alikum", "alekum", "aleikum", "kum",
})
_COMMON -= NAME_HINTS
_INTRO = [re.compile(p) for p in (
    r"\bmy name is ([a-z][a-z ]+)", r"\bmy name ([a-z][a-z ]+)", r"\bname is ([a-z][a-z ]+)",
    r"\bcall me ([a-z][a-z ]+)", r"\bchange my name to ([a-z][a-z ]+)", r"\bthis is ([a-z][a-z ]+)",
    r"\b(?:i am|i'm|im|am) ([a-z][a-z ]+)", r"\b(?:ma|main|mai|mein|me) ([a-z]+(?: [a-z]+)?) (?:bat|baat)\b",
    r"^(?:hi|hello|hey|salam)?\s*([a-z][a-z ]+?) (?:is )?here\b",
)]


def _name_words(segment: str) -> list[str]:
    out = []
    for w in segment.split():
        if w in _FILLER:
            if out:
                break                  # "Akhtar Munir netkom": stop at the filler after the name
            continue
        if not w.isalpha() or len(w) < 2 or w in _COMMON:
            break
        out.append(w)
    return out[:4]


def introduced_name(text: str, saved_name: str = "") -> str | None:
    """The name someone gives for themselves: "Hi i am Adnan Aslam", "Muhammad Qasim here", "Brother ma waseem
    bat kr rha ho", "VIDYAKANT", "Hi / Pramod Yadav". None when the message is not (also) a name."""
    raw = re.sub(r"(?i)\b(aslam|asalam|salam|assalam)\s*(o|u|ul|-)?\s*(alikom|alaikum|alikum|alekum|aleikum|kum)\b",
                 "salam", (text or "").replace("’", "'"))
    saved = {w for w in _words(saved_name) if len(w) > 2}
    lines = [ln for ln in re.split(r"[\n/,.\-!]+", raw) if ln.strip()]
    for line in lines:
        seg = _clean(line)
        for rx in _INTRO:
            m = rx.search(seg)
            if m:
                found = _name_words(m.group(1))
                if found and (len(found) >= 2 or set(found) & NAME_HINTS or set(found) & saved
                              or line.strip()[:1].isupper() or found[0] not in _COMMON and len(found[0]) > 3):
                    return " ".join(w.capitalize() for w in found)
    for line in lines:                   # a line that is only a name ("Hi tamas khan", "Sajid ali", "EHSAN UL HAQ")
        seg = _clean(line)
        words = seg.split()
        found = _name_words(seg)
        rest = [w for w in words if w not in _FILLER]
        if not found or len(found) != len(rest):
            continue
        orig = [w for w in re.findall(r"[A-Za-z]+", line) if w.lower() in found]
        cased = bool(orig) and all(w[:1].isupper() for w in orig)
        if set(found) & NAME_HINTS or set(found) & saved or cased and (len(found) >= 2 or len(found[0]) >= 4):
            return " ".join(w.capitalize() for w in found)
    return None


def loose_name(text: str) -> str | None:
    """The bot asked "what is your name?": a reply of 1-4 plain words ("sheryar", "ali raza") is the name."""
    seg = _clean(text)
    found = _name_words(seg)
    rest = [w for w in seg.split() if w not in _FILLER]
    if found and len(found) == len(rest) and intents.classify(text) in (None, intents.GREETING):
        return " ".join(w.capitalize() for w in found)
    return None


def employee_id(text: str, waiting: bool = False) -> str | None:
    """ "Employee id: 20001029411523", "my id is 251", "emp code 1234"; when the bot asked for it, any number
    that is not a phone number ("251", "20001029411523")."""
    t = _clean(text)
    m = re.search(r"\b(?:employee|emp|staff|resource|my)?\s*(?:id|code|no|number)\s*(?:is\s*)?(\d{2,20})\b", t)
    if m:
        return m.group(1)
    if waiting:
        for num in re.findall(r"\b\d{2,20}\b", t):
            if not (len(num) >= 10 and num[:1] == "0" or len(num) >= 11 and num[:2] in ("92", "97", "91")):
                return num
    return None


def only_a_name(text: str, saved_name: str = "") -> bool:
    """The message is just a greeting and/or a name, nothing else to answer."""
    name = introduced_name(text, saved_name)
    if not name:
        return False
    left = [w for w in _words(text) if w not in _FILLER and w not in set(_words(name))]
    return all(w in {"is", "here", "bat", "baat", "kr", "kar", "rha", "raha", "rhi", "rahi", "ho", "hun", "hoon",
                     "ul", "ji", "speaking", "netkom", "leader", "team", "ma", "main", "mai", "mein", "me", "change",
                     "to", "call", "its", "it's", "please", "pls", "plz", "bol"} for w in left)


def wants_rename(text: str, strict: bool = False) -> bool:
    """ "call me Sheryar", "change my name to Sheryar" (strict); also "my name is Sheryar": the name to use."""
    rx = r"\b(call me|change my name)\b" if strict else r"\b(call me|change my name|my name is|my name)\b"
    return bool(re.search(rx, _clean(text)))


# ------------------------------------------------------------------ other things people asked
def past_attendance(text: str) -> bool:
    """A day that is over: "Yesterday I forgot mark attendance", "unable to mark my attendance before many days"."""
    t = _clean(text)
    day = re.search(r"\b(yesterday|kal ki|kal attendance|before many days|many days|last days|previous day|"
                    r"past days|pichle|pichhle|last week|last month|from \d+|since \d+)\b", t)
    return bool(day and re.search(r"\b(attend|attandance|attendence|attendance|mark|check ?in|haziri|hazri)", t))


def mark_for_me(text: str) -> bool:
    """ "kindly mark my attendance", "aaj ki attendance dal do", "attendance laga do": they ask HR/the bot to do it."""
    t = _clean(text)
    return bool(re.search(r"\b(kindly mark|please mark|mark my attendance|mark me|dal do|daal do|laga do|lagado|"
                          r"lga do|attendance lagao|attendance dalo|mark kar do|mark kr do)\b", t))


def attendance_failing(text: str) -> bool:
    """ "attendance nahi lag rahi", "Attendance is not being taken", "unable to mark attendance"."""
    t = _clean(text)
    return bool(re.search(r"\battendance\b.{0,25}\b(nahi|nhi|ni|not)\b|\b(unable|can't|cant|cannot|not able)\b"
                          r".{0,15}\b(mark|attendance)", t))


def hr_followup(text: str) -> bool:
    """ "I already submitted request but still no response": they are waiting on HR."""
    t = _clean(text)
    return bool(re.search(r"\b(submitted|submit|applied|request|application|sent)\b", t)
                and re.search(r"\b(no|not|still|yet|pending|waiting)\b.{0,15}\b(respon\w*|reply|replied|answer|"
                              r"approved|approve|action)\b|\bstill (pending|waiting)\b", t))


def hr_question(text: str) -> str | None:
    """A question only HR can answer: expenses / reimbursement, allowance, salary, account. The topic, or None."""
    t = _clean(text)
    for topic, rx in (("Expense / reimbursement", r"\b(expense|expenses|reimburse\w*|bill|claim|receipt)\b"),
                      ("Allowance", r"\ballowance\b"), ("Salary", r"\b(salary|payslip|pay slip|tankhwa)\b"),
                      ("Account change", r"\bchange (my )?account\b|\baccount change\b")):
        if re.search(rx, t):
            return topic
    return None


def anyone_there(text: str) -> bool:
    t = (text or "").strip()
    return bool(re.fullmatch(r"[?\s!.]+", t)) or bool(re.search(
        r"\b(anyone there|any one there|is anyone|koi hai|hello\?|are you there|r u there|reply please|"
        r"reply me|answer me|jawab do)\b", _clean(t)))


def pointing(text: str) -> bool:
    """ "👆", "Showing this", "see this": about a picture they sent."""
    t = (text or "").strip()
    return bool(re.fullmatch(r"[👆👇⬆️☝️\s]+", t)) or bool(re.fullmatch(
        r"(it is |its |it's )?(showing|show|see|dekho|ye dekho|yeh dekho|look)( this| it| here)?( please)?",
        _clean(t)))


def not_on_leave(text: str) -> bool:
    return bool(re.search(r"\b(not on leave|no leave|leave nahi|chutti nahi|not leave)\b", _clean(text)))


def already_knows(text: str) -> bool:
    """ "Thanks I know how to mark attendance": no guide needed."""
    return bool(re.search(r"\b(i know|already know|i knw|pata hai|maloom hai|i will ask|will ask you)\b",
                          _clean(text)))


def id_or_number(text: str) -> bool:
    """ "Employee id: 20001029411523", "0553679084": they sent a number to identify themselves."""
    t = _clean(text)
    return bool(re.search(r"\d{6,}", t)) and len([w for w in t.split() if not w.isdigit()]) <= 3


def praise(text: str) -> bool:
    return bool(re.search(r"\b(nice|kya baat|kyaa baat|kia baat|good job|well done|great job|bohat acha|"
                          r"bahut acha|very nice|superb)\b", _clean(text)))


def laugh(text: str) -> bool:
    return bool(re.fullmatch(r"(he){2,}h?|(ha){2,}h?|(hi){2,}|(ho){2,}|lol+|lmao|😂+|🤣+", _clean(text) or text.strip()))


# ------------------------------------------------------------------ other things employees may ask
# kind -> pattern (on the cleaned, lower-case text). FORWARD_KINDS go to HR; the rest the bot answers itself.
MORE = [
    ("salary", r"\b(salary|salry|tankhwa|tankha|payslip|pay slip|payment not|not paid|paisay|paise nahi|"
               r"salary kab|when salary|salary late|salary nahi)\b"),
    ("leave_balance", r"\b(leave balance|leaves left|remaining leave|how many leave|kitni chutti|kitni leave|"
                      r"annual leave left|balance leave)\b"),
    ("leave_status", r"\b(leave status|leave approved|leave approve|is my leave|meri leave|leave ka kya|"
                     r"leave accepted|leave reject|status of my leave)\b"),
    ("holiday", r"\b(holiday|holidays|chutti hai|off hai|is tomorrow off|tomorrow off|public holiday|"
                r"eid ki chutti|office band|office closed|office open)\b"),
    ("late", r"\b(will be late|i am late|i'm late|im late|running late|late ho|late hon|late hun|der ho|"
             r"der se|thora late|little late|traffic|late aun|late aaun|late aa)\b"),
    ("early", r"\b(leave early|leaving early|go early|early leave|half day|halfday|short leave|jaldi ja|"
              r"jaldi jana|early off|early chutti)\b"),
    ("site", r"\b(client site|field visit|field work|on site visit|another site|other site|outside office|"
             r"out of office|site visit|working from home|work from home|wfh|remote work)\b"),
    ("contact_hr", r"\b(talk to hr|speak to hr|call hr|hr number|hr ka number|hr contact|contact hr|hr kaun|"
                   r"who is hr|talk to a human|real person|talk to someone|baat karni|manager se baat|"
                   r"talk to (my )?(supervisor|manager)|supervisor se baat|supervisor ka number)\b"),
    ("number_change", r"\b(new number|number change|change number|changed my number|naya number|"
                      r"number badal|other number|another number)\b"),
    ("duty_time", r"\b(office time|office timing|duty time|duty timing|shift time|shift timing|working hours|"
                  r"duty kab|office kab|kitne baje|what time.{0,15}(start|check in|come|office)|timing kya)\b"),
    ("app_link", r"\b(app link|download link|link bhejo|link send|where.{0,10}download|download.{0,12}app|"
                 r"app kahan|play store|app store|apk)\b"),
    ("datetime", r"\b(aaj kya date|what is the date|today date|today's date|date kya|time kya|what time is it|"
                 r"what is the time|kitne bje|kya time)\b"),
    ("festival", r"\b(eid mubarak|ramadan mubarak|ramzan mubarak|jumma mubarak|jummah mubarak|happy new year|"
                 r"new year|merry christmas|happy diwali|diwali|happy holi|happy eid|mubarak ho)\b"),
    ("sorry", r"^(sorry|sory|maaf|maafi|my bad|oops)\b"),
    ("wait", r"^(wait|ruko|one minute|1 minute|ek minute|just a minute|hold on|ok wait|thora ruko)\b"),
    ("test", r"^(test|testing|check|hello test|bot test)$"),
    ("yes", r"^(yes|yess|yeah|yup|ji|jee|haan|han|haa|g|ok ji|ji haan|sure|alright|theek hai|thik hai|ok sir|"
            r"okay sir|done|acha|achha|accha|ok)$"),
]
FORWARD_KINDS = {"salary": "Salary question", "leave_balance": "Leave balance question",
                 "holiday": "Holiday / office open question", "late": "Coming late today",
                 "early": "Leaving early / half day", "site": "Working away from the office today",
                 "contact_hr": "Wants to talk to HR", "number_change": "Phone number change",
                 "duty_time": "Duty time question", "leave_status": "Asks about their leave request"}
_EMOJI_ONLY = {"👍": "yes", "👌": "yes", "🙏": "thanks", "❤️": "love", "❤": "love", "😊": "smile", "🙂": "smile",
               "😀": "smile", "😁": "smile", "✅": "yes", "💯": "yes", "👋": "hi"}


def more(text: str) -> str | None:
    """Which of the other questions (MORE) this is, or None."""
    raw = (text or "").strip()
    if raw and all(ch in "".join(_EMOJI_ONLY) + " \ufe0f" for ch in raw):
        return "emoji:" + _EMOJI_ONLY.get(raw.replace(" ", "")[:2], _EMOJI_ONLY.get(raw[:1], "smile"))
    t = _clean(text)
    for kind, rx in MORE:
        if re.search(rx, t):
            return kind
    return None
