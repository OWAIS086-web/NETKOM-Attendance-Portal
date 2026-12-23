"""What does a free-form chat message want? Built-in word matching, English and Roman Urdu.

No keywords or menus are required from the employee: each intent has phrases and single words
that point to it, typos in common words are tolerated (one letter off, for words of 5+
letters), and the intent with the strongest evidence wins. When nothing (or two things
equally) match, the caller asks one short follow-up question (CLARIFY) and accepts a number
or a word as the answer.

Runs on the server itself: no message leaves it.
"""
from __future__ import annotations

import re

ATTENDANCE, LEAVE, APP_PROBLEM, FORGOT_LOGIN, TUTORIAL, GREETING, THANKS, REMIND, NO = (
    "attendance", "leave", "app_problem", "forgot_login", "tutorial", "greeting", "thanks", "remind", "no")
HOW_ARE_YOU, FEELING = "how_are_you", "feeling"     # small talk: "how are you?" / "I am fine"
GUIDE = "guide"                                      # picture guide: checking in on the app
CHAT = "chat"                                        # small talk: who are you, compliments, love, bye
HR_GUIDE = "hr_guide"                                # picture guide: HR requests on the app
APP_CHECKED_IN = "app_checked_in"                    # "I checked in on the app (ConnectsPlus)"
CONFIRM = "confirm"                                  # "am I present? can you confirm my check-in?"
NEGATIONS = {"not", "can't", "cant", "cannot", "unable", "nahi", "nhi", "didn't", "didnt", "couldn't", "couldnt",
             "won't", "wont", "isn't", "doesn't", "problem", "issue"}

# phrase (several words, matched in order inside the message) -> weight 3; word -> weight 1-2
PHRASES = {
    LEAVE: ["on leave", "take leave", "need leave", "want leave", "apply leave", "not coming", "not come",
            "cant come", "can't come", "cannot come", "won't come", "will not come", "day off", "off today",
            "sick leave", "not feeling well", "feeling sick", "aaj nahi aa", "kal nahi aa", "nahi aa sakti", "nahi aaunga", "nahi aunga", "nahi aonga", "nahi aa sakta",
            "nahi aa raha", "chutti chahiye", "chutti pe", "chutti par", "chhutti", "absent today", "not working today",
            "at hospital", "in hospital", "family emergency"],
    APP_PROBLEM: ["not work", "try everything", "tried everything", "tried all", "didn't work", "did not work",
                  "still not", "nothing work", "not solved", "not fixed", "phir bhi", "abhi bhi", "ab bhi",
                  "same problem", "same issue", "no use", "not helping", "didn't help", "did not help",
                  "can't check in", "cannot check in", "cant check in", "unable to check in", "not able to check in",
                  "check in nahi", "checkin nahi", "problem in attendance", "attendance problem", "attendance issue",
                  "problem with attendance", "issue with attendance", "app issue", "app crash", "crashing",
                  "keeps crashing", "not opening", "khul nahi", "location not", "gps", "face not",
                  "not working", "doesn't work", "does not work", "not sending", "can't send", "cannot send",
                  "cant send", "not send", "won't send", "camera not", "video not", "photo not", "picture not",
                  "not uploading", "not going", "nahi ja", "nahi ho raha", "nahi chal", "kaam nahi", "kam nahi",
                  "phone problem", "app problem", "mobile problem", "phone kharab", "mobile kharab", "error",
                  "stuck", "failed", "keeps failing", "not accepted", "not recognised", "not recognized",
                  "network problem", "no internet", "net nahi", "data nahi"],
    FORGOT_LOGIN: ["forgot password", "forget password", "forgot my password", "forgot login", "forgot my login",
                   "forget login", "lost password", "reset password", "password reset", "can't login",
                   "cannot login", "cant login", "can't log in", "cannot log in", "login problem", "login issue",
                   "password bhool", "password bhul", "password yaad nahi", "login nahi", "username forgot",
                   "forgot username", "account locked", "locked out"],
    GUIDE: ["guide me", "step by step", "screenshot", "screenshots", "pictures", "picture guide", "show me how",
            "how to use the app", "how to use app", "new in company", "new in the company", "joined today",
            "just joined", "i'm new", "i am new", "im new", "new here", "new employee", "first time", "first day",
            "how do i mark", "how to mark", "how can i mark", "how to check in", "how do i check in",
            "attendance in app", "attendance on app", "app me attendance", "app mein attendance"],
    HR_GUIDE: ["hr request", "hr requests", "request to hr", "request hr", "hr se request", "hr ko request",
               "bank details", "bank detail", "bank account", "change bank", "salary account", "account change",
               "delay deduction", "deduction refund", "refund deduction", "missed allowance", "allowance missing",
               "allowance nahi", "mobile allowance", "phone allowance", "add mobile", "overtime query", "over time",
               "resignation notice", "submit resignation", "resign", "job chor", "naukri chor", "highlight achievement",
               "work achievement", "grievance", "complaint", "shikayat", "raise a concern", "work concern"],
    TUTORIAL: ["how to", "how do i", "how can i", "what to do", "what should i do", "kaise", "kese", "kesay",
               "kya karna", "kya karun", "teach me", "show me", "explain", "tutorial", "steps",
               "instructions", "i don't know", "i dont know", "samajh nahi", "pata nahi", "need help", "help me"],
    ATTENDANCE: ["check in", "check-in", "checkin", "check out", "check-out", "checkout", "mark attendance",
                 "my attendance", "attendance lagani", "haziri", "hazri", "i am here", "reached", "pohanch",
                 "punch in", "punch out", "sign in"],
    REMIND: ["remind me", "reminder time", "stop reminder", "stop reminders", "reminders off", "change reminder"],
    APP_CHECKED_IN: ["checked in on the app", "check in on the app", "checked in on app", "check in on app",
                     "checkin on app", "checked in on connectsplus", "already check", "already mark",
                     "already done", "check in done", "checkin done", "check-in done", "check in ho gaya",
                     "check in ho gya", "checkin ho gaya", "check in kar chuka", "check in kar chuki", "laga chuka",
                     "laga chuki", "laga diya", "attendance marked", "marked my attendance", "i did check in", "check in on connectsplus", "already checked in",
                     "i have checked in", "i checked in", "i've checked in", "done on the app", "done on app",
                     "marked on the app", "marked on app", "marked in app", "attendance done", "app se laga",
                     "app par laga", "app pe laga", "app pr laga", "attendance laga di", "haziri laga di",
                     "hazri laga di", "laga di hai", "laga li hai", "check in kar liya", "check in kar li",
                     "checkin kar li", "checked in already", "did it on the app", "did check in"],
    CONFIRM: ["can you confirm", "could you confirm", "please confirm", "pls confirm", "plz confirm", "confirm me",
              "confirm to me", "confirm my", "confirm it", "confirm if", "confirm that", "confirm kar", "confirm karo",
              "confirm krdo", "confirm kardo", "confirm kr", "am i present", "am i marked", "am i checked in",
              "am i check in", "is my attendance", "is attendance marked", "my attendance marked", "attendance marked or",
              "did my attendance", "has my attendance", "was my attendance", "did i check in", "did i checked in",
              "have i checked in", "was i marked", "is it marked", "is it done", "is my check in", "is my checkin",
              "check my attendance", "check my status", "my attendance status", "attendance status", "my status",
              "show present", "showing present", "show me present", "am i absent", "is it showing",
              "attendance lagi", "attendance lag gayi", "attendance lag gai", "haziri lagi", "hazri lagi",
              "haziri lag gayi", "hazri lag gayi", "mark hui", "mark ho gayi", "mark hogayi", "lagi ya nahi",
              "lagi hai ya", "hui ya nahi", "verify my", "can you check", "could you check"],
    CHAT: ["i love you", "love you", "luv you", "love u", "miss you", "miss u", "i like you", "marry me",
           "you are good", "you are very good", "you are great", "you are nice", "you are the best", "you are amazing",
           "you are smart", "good bot", "nice bot", "good job", "well done", "great job", "nice work",
           "who are you", "who r u", "what are you", "what is your name", "what's your name", "your name",
           "are you a bot", "are you bot", "are you human", "are you real", "are you ai", "are you a robot",
           "kaun ho", "kon ho", "tum kaun", "aap kaun", "ap kaun", "tumhara naam", "aapka naam", "apka naam",
           "good night", "bye", "goodbye", "good bye", "see you", "allah hafiz", "khuda hafiz", "take care"],
    THANKS: ["thank you", "thanks", "thank u", "shukriya", "shukria", "jazakallah", "ok thanks", "thank you so much",
             "thanks a lot", "many thanks", "bohat shukriya", "bahut shukriya", "jazak allah", "meharbani"],
    GREETING: ["assalam", "salam", "aoa", "good morning", "good evening", "good afternoon"],
    HOW_ARE_YOU: ["how are you", "how r u", "how are u", "kaise ho", "kese ho", "kaisay ho", "kya haal", "kia haal",
                  "kya hal", "aap kaise", "how is it going", "how's it going"],
    FEELING: ["i am fine", "i'm fine", "im fine", "i am good", "i'm good", "im good", "doing well", "all good",
              "theek hoon", "theek hun", "thik hoon", "thik hun", "main theek", "alhamdulillah", "not bad",
              "i am ok", "i'm ok", "fine thanks", "fine thank you", "very good", "great"],
    NO: ["not on leave", "no leave", "cancel", "never mind", "nevermind", "no thanks", "nahi chahiye", "galti"],
}
WORDS = {
    LEAVE: {"leave": 2, "chutti": 2, "chhutti": 2, "sick": 2, "ill": 1, "fever": 2, "bimar": 2, "beemar": 2,
            "bukhar": 2, "hospital": 1, "absent": 2, "vacation": 2, "holiday": 1, "off": 1, "emergency": 1,
            "funeral": 2, "wedding": 1, "shadi": 1, "doctor": 1},
    APP_PROBLEM: {"problem": 1, "issue": 1, "masla": 2, "masala": 1, "error": 2, "kharab": 2, "broken": 2,
                  "camera": 1, "phone": 1, "mobile": 1, "app": 1, "whatsapp": 1, "network": 1, "internet": 1,
                  "signal": 1, "crash": 2, "hang": 1, "slow": 1, "blurry": 1, "dark": 1, "battery": 1},
    FORGOT_LOGIN: {"password": 3, "login": 2, "username": 2, "pin": 1, "forgot": 1, "forget": 1, "locked": 1},
    GUIDE: {"guide": 3, "screenshots": 3, "pictures": 3, "new": 1},
    HR_GUIDE: {"allowance": 3, "deduction": 3, "deductions": 3, "overtime": 3, "resignation": 3, "resign": 3,
               "grievance": 3, "complaint": 3, "refund": 2, "bank": 2, "salary": 2, "achievement": 2,
               "shikayat": 3, "istifa": 3, "kataoti": 3},
    TUTORIAL: {"help": 2, "how": 1, "tutorial": 3, "madad": 2, "steps": 2, "explain": 2, "kaise": 2,
               "?": 0},
    ATTENDANCE: {"attendance": 2, "present": 1, "haziri": 2, "hazri": 2, "mark": 1, "selfie": 1, "photo": 1,
                 "video": 1, "in": 0, "out": 0},
    APP_CHECKED_IN: {"connectsplus": 2},
    CONFIRM: {"confirm": 2, "confirmation": 2, "verify": 2},
    CHAT: {"bye": 3, "byebye": 3, "gn": 2, "❤": 3, "❤️": 3, "😘": 3, "😍": 3, "lol": 2, "haha": 2, "hahaha": 2},
    THANKS: {"thankyou": 3, "thanku": 3, "thanx": 3, "thnx": 3, "thnks": 3, "thanks": 3, "tnx": 3, "ty": 2,
             "shukran": 3, "jazakallah": 3, "jazakallahkhair": 3, "meharbani": 3, "mehrbani": 3, "thank": 2, "shukriya": 3, "shukria": 3, "thx": 3, "ok": 1, "okay": 1, "done": 1},
    FEELING: {"fine": 2, "good": 1, "theek": 2, "thik": 2, "alhamdulillah": 3, "great": 1, "well": 1},
    GREETING: {"hi": 2, "hello": 2, "hey": 2, "salam": 2, "aoa": 2, "assalamualaikum": 2, "assalamoalaikum": 2,
               "start": 1, "menu": 1},
    NO: {"no": 2, "nahi": 1, "nope": 2, "cancel": 3, "wrong": 1},
}
# Answers to the follow-up question: a number or one of these words.
MENU = ("1️⃣ Mark my attendance\n2️⃣ Problem in attendance\n3️⃣ I am on leave\n"
        "4️⃣ I forgot my login\n5️⃣ Help\n6️⃣ Guide: how to mark attendance in the app (pictures)\n"
        "7️⃣ Guide: how to send an HR request in the app (pictures)\n\nReply with the number, or just tell me in your own words.")
CLARIFY = "🤔 Sorry, I did not quite understand. What would you like to do?\n\n" + MENU
CHOICES = {"1": ATTENDANCE, "2": APP_PROBLEM, "3": LEAVE, "4": FORGOT_LOGIN, "5": TUTORIAL, "6": GUIDE, "7": HR_GUIDE}


FIXED_PHRASES = ("it works", "it's working", "its working", "working now", "works now", "solved", "fixed",
                 "ho gaya", "ho gya", "theek ho", "thik ho", "chal gaya", "chal gya", "done now", "it worked",
                 "problem solved", "now ok", "all good now")


def fixed(text: str) -> bool:
    """ "It works now" after the bot's tips."""
    t = f" {normalise(text)} "
    return any(f" {p} " in t or (" " in p and p in t) for p in FIXED_PHRASES) and not \
        (NEGATIONS - {"problem", "issue"}) & set(t.split())


def normalise(text: str) -> str:
    text = text.lower().replace("’", "'")
    text = re.sub(r"[^\w'?\- ]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _near(word: str, target: str) -> bool:
    """One letter added, removed or changed (only for longer words, so short words stay exact)."""
    if len(target) < 5 or abs(len(word) - len(target)) > 1:
        return False
    if len(word) == len(target):
        return sum(a != b for a, b in zip(word, target)) == 1
    short, long_ = sorted((word, target), key=len)
    return any(long_[:i] + long_[i + 1:] == short for i in range(len(long_)))


def scores(text: str) -> dict[str, int]:
    t = normalise(text)
    words = t.split()
    padded = f" {t} "
    out: dict[str, int] = {}
    for intent, phrases in PHRASES.items():
        for ph in phrases:
            if f" {ph} " in padded or (len(ph.split()) > 1 and ph in t):
                out[intent] = out.get(intent, 0) + 3
    for intent, table in WORDS.items():
        for w in words:
            weight = table.get(w)
            if weight is None:
                weight = next((v for k, v in table.items() if v and _near(w, k)), None)
            if weight:
                out[intent] = out.get(intent, 0) + weight
    return out


def classify(text: str) -> str | None:
    """The intent, or None when nothing (or no single thing) clearly matches."""
    t = normalise(text)
    if t in CHOICES:
        return CHOICES[t]
    s = scores(text)
    if not s:
        return None
    # A greeting or thanks next to a real request: the request wins.
    real = {k: v for k, v in s.items() if k not in (GREETING, THANKS, HOW_ARE_YOU, FEELING, CHAT)}
    # Small talk ("i love you", "who are you", "bye") unless a real request is clearly there too.
    if s.get(CHAT, 0) >= 2 and max(real.values(), default=0) < 2:
        return CHAT
    # Small talk ("how are you?", "I'm fine") unless a real request is clearly there too.
    talk = max((HOW_ARE_YOU, FEELING), key=lambda k: s.get(k, 0))
    if s.get(talk, 0) > s.get(GREETING, 0) and max(real.values(), default=0) < 3 \
            and s.get(talk, 0) > max(real.values(), default=0):
        return talk
    real.pop(HOW_ARE_YOU, None)
    pool = real or s
    best = sorted(pool.items(), key=lambda kv: -kv[1])
    # "I checked in, can you confirm?", "am I present?": look it up and answer yes / no
    if pool.get(CONFIRM, 0) >= 3 and best[0][0] in (CONFIRM, ATTENDANCE, APP_CHECKED_IN) \
            or pool.get(CONFIRM, 0) >= 2 and best[0][0] in (CONFIRM, ATTENDANCE, APP_CHECKED_IN) \
            and not (pool.get(APP_PROBLEM, 0) > pool.get(CONFIRM, 0)):
        return CONFIRM
    if pool.get(HR_GUIDE, 0) >= 3 and best[0][0] in (TUTORIAL, ATTENDANCE, GUIDE, HR_GUIDE, APP_PROBLEM):
        return HR_GUIDE             # "how do I resign", "missed allowance problem": the HR request guide
    if pool.get(GUIDE, 0) >= 3 and best[0][0] in (TUTORIAL, ATTENDANCE, GUIDE):
        return GUIDE                # "how do I mark attendance", "step by step": the picture guide
    if best[0][0] == APP_CHECKED_IN and NEGATIONS & set(normalise(text).split()):
        return APP_PROBLEM          # "I can't check in on the app"
    if len(best) > 1 and best[0][1] == best[1][1]:
        top = {best[0][0], best[1][0]}
        # "forgot password, app not working": the login is the specific one
        if APP_CHECKED_IN in top:
            return APP_PROBLEM if NEGATIONS & set(normalise(text).split()) else APP_CHECKED_IN
        for specific in (NO, FORGOT_LOGIN, LEAVE, APP_PROBLEM, REMIND):
            if specific in top:
                return specific
        return None
    return best[0][0]


def chat_kind(text: str) -> str:
    """Which small talk: love | who | bye | praise | laugh."""
    t = f" {normalise(text)} "
    if any(w in t for w in (" love", " luv", " miss you", " miss u", " like you", " marry", "❤", "😘", "😍")):
        return "love"
    if any(w in t for w in (" who ", " what are you", " name", " bot ", " bot?", " human", " real", " ai ", " ai?",
                            " robot", " kaun", " kon ", " naam")):
        return "who"
    if any(w in t for w in (" bye", " good night", " gn ", " see you", " hafiz", " take care")):
        return "bye"
    if any(w in t for w in (" lol", " haha")):
        return "laugh"
    return "praise"
