"""Attendance problems an employee describes in their own words, and what to tell them.

Check-in happens first on the attendance app (ConnectsPlus); this WhatsApp bot is the backup
when the app or phone has a problem. So every answer gives a quick fix for the app and then
the way to check in here meanwhile (the caller adds that part). Problems the bot cannot solve
(e.g. "my check-in shows absent") are forwarded to HR (FORWARD).

Word matching, English and Roman Urdu, like bot/intents.py.
"""
from __future__ import annotations

from .intents import _near, normalise

CRASH, INSTALL, INTERNET, LOCATION, FACE, PHONE, RECORD = (
    "crash", "install", "internet", "location", "face", "phone", "record")
FORWARD = {RECORD}          # the bot cannot fix these: HR looks at them

# phrase (several words) -> 3, word -> its weight
PHRASES = {
    CRASH: ["keeps crashing", "app crash", "app closes", "app close", "closes itself", "not opening", "won't open",
            "doesn't open", "does not open", "open nahi", "khul nahi", "band ho", "white screen", "blank screen",
            "keeps loading", "stuck on", "not responding", "app not working", "app is not working", "app kaam nahi",
            "app nahi chal", "app error", "something went wrong", "button not working", "submit not working"],
    INSTALL: ["new phone", "naya phone", "naya mobile", "changed my phone", "phone change", "app deleted",
              "deleted the app", "uninstalled", "not installed", "don't have the app", "dont have the app",
              "no app", "app nahi hai", "can't find the app", "where is the app", "need to update",
              "update required", "old version"],
    INTERNET: ["no internet", "internet nahi", "net nahi", "no network", "network nahi", "no signal", "signal nahi",
               "data nahi", "no data", "wifi not", "wi-fi not", "internet not working", "network problem",
               "internet problem", "offline", "no balance", "package khatam", "package finished"],
    LOCATION: ["location not", "gps not", "location off", "location nahi", "out of range", "outside the area",
               "wrong location", "location wrong", "location error", "not at site", "location permission",
               "out of location", "outside location"],
    FACE: ["face not", "face nahi", "not recognising", "not recognizing", "not recognised", "not recognized",
           "face scan", "face id", "camera not", "camera nahi", "camera black", "selfie not", "photo not",
           "picture not", "face match", "doesn't recognize", "does not recognize"],
    PHONE: ["phone broken", "phone kharab", "mobile kharab", "phone dead", "battery dead", "battery low",
            "battery khatam", "phone lost", "phone gum", "mobile gum", "no phone", "phone nahi", "mobile nahi",
            "screen broken", "screen toot", "phone stolen", "phone off", "phone band", "charger nahi",
            "using friend", "colleague's phone", "dost ka phone", "phone at home", "phone ghar"],
    RECORD: ["shows absent", "showing absent", "marked absent", "absent lag", "wrong time", "time wrong",
             "not recorded", "not showing", "doesn't show", "does not show", "not saved", "not counted",
             "attendance missing", "check-in missing", "checkin missing", "nahi lagi", "nahi aayi", "nahi dikh",
             "already checked in", "but it says", "still says", "late mark", "marked late", "check out missing",
             "forgot to check out", "forgot checkout", "check out nahi"],
}
WORDS = {
    CRASH: {"crash": 3, "crashing": 3, "crashes": 3, "crashed": 3, "hang": 2, "hangs": 2, "freeze": 2, "frozen": 2,
            "stuck": 2, "loading": 2, "slow": 1, "error": 1, "bug": 2, "glitch": 2, "close": 1, "closes": 1},
    INSTALL: {"install": 3, "installed": 2, "uninstall": 3, "download": 2, "update": 2, "version": 1,
              "playstore": 2, "deleted": 1, "new": 1},
    INTERNET: {"internet": 3, "network": 3, "wifi": 3, "signal": 2, "data": 1, "offline": 3, "net": 1, "balance": 1},
    LOCATION: {"location": 3, "gps": 3, "map": 1, "range": 1, "geofence": 3, "site": 1},
    FACE: {"face": 3, "camera": 3, "selfie": 2, "recognise": 3, "recognize": 3, "scan": 1, "photo": 1,
           "blurry": 2, "dark": 1, "mask": 1},
    PHONE: {"battery": 3, "broken": 2, "dead": 2, "lost": 2, "stolen": 3, "charger": 2, "screen": 1, "gum": 1,
            "kharab": 1, "toot": 2, "phone": 1, "mobile": 1},
    RECORD: {"absent": 3, "record": 2, "recorded": 2, "showing": 1, "shows": 1, "wrong": 2, "missing": 2,
             "late": 2, "salary": 2, "deducted": 2, "checkout": 1},
}

TIPS = {
    CRASH: ("🛠️ *The app is crashing or not opening.* Try this:\n"
            "1. Close the app fully and open it again\n"
            "2. Restart your phone\n"
            "3. Update the app from the Play Store / App Store\n"
            "4. Android: Settings ➜ Apps ➜ {app} ➜ Storage ➜ *Clear cache*\n"
            "5. Still not working? Uninstall and install it again, then log in"),
    INSTALL: ("📲 *Installing or updating the app:*\n"
              "1. Open the Play Store (Android) or App Store (iPhone) and search *{app}*\n"
              "2. Install or update it, open it and log in with your usual login\n"
              "3. Allow camera and location when it asks\n"
              "Forgot your login? Just tell me *forgot login*."),
    INTERNET: ("📶 *No internet / network.* Try this:\n"
               "1. Turn mobile data off and on again, or switch to Wi-Fi\n"
               "2. Turn Airplane mode on for 10 seconds, then off\n"
               "3. Check you have data balance / a package\n"
               "4. Move to a place with better signal\n"
               "The app and WhatsApp both need internet. If WhatsApp works but the app does not, check in here."),
    LOCATION: ("📍 *Location problem in the app.* Try this:\n"
               "1. Turn on Location (GPS) in the phone settings, mode *High accuracy*\n"
               "2. Settings ➜ Apps ➜ {app} ➜ Permissions ➜ Location ➜ *Allow*\n"
               "3. Go outside or near a window for a minute so the GPS can find you\n"
               "4. Close and open the app again"),
    FACE: ("🙂 *Face / camera not working.* Try this:\n"
           "1. Stand in good light, facing the light, not against a window\n"
           "2. Remove mask, sunglasses and cap; hold the phone at eye level\n"
           "3. Clean the camera lens\n"
           "4. Settings ➜ Apps ➜ {app} ➜ Permissions ➜ Camera ➜ *Allow*\n"
           "5. Close other apps using the camera and restart the phone"),
    PHONE: ("📵 *Phone problem.* No worries:\n"
            "• Battery low/dead: charge it for a few minutes, then check in\n"
            "• Phone broken, lost or at home: ask your supervisor or a colleague to take a *crew photo* "
            "with you in it and post it in the group, or tell HR\n"
            "• Using another phone: you can't check in for yourself from it here (only your registered number "
            "can); please tell HR"),
    RECORD: ("📝 *Attendance record problem.* I have sent this to HR to check and correct it. "
             "I will message you when HR has looked at it."),
}


def match(text: str) -> str | None:
    """The kind of problem, or None when the message does not say."""
    t = normalise(text)
    padded, words = f" {t} ", t.split()
    score: dict[str, int] = {}
    for kind, phrases in PHRASES.items():
        for ph in phrases:
            if f" {ph} " in padded or (" " in ph and ph in t):
                score[kind] = score.get(kind, 0) + 3
    for kind, table in WORDS.items():
        for w in words:
            weight = table.get(w)
            if weight is None:
                weight = next((v for k, v in table.items() if _near(w, k)), None)
            if weight:
                score[kind] = score.get(kind, 0) + weight
    if not score:
        return None
    best = max(score.values())
    if best < 2:
        return None
    top = [k for k, v in score.items() if v == best]
    # a wrong record is the most specific: it needs HR whatever else is said
    return RECORD if RECORD in top else top[0]


def tips(kind: str, app: str) -> str:
    return TIPS[kind].replace("{app}", app)
