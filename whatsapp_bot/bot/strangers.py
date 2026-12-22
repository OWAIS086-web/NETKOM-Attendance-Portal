"""Answers for numbers that are not on the employee list.

Every message gets a short, polite answer that fits what was asked (English and Roman Urdu): a greeting,
"please add me", "I don't have HR's contact", "who are you", "I am an employee", job questions, thanks,
small talk, and messages that are not about work (answered with a clear boundary). They never reach the
attendance functions. HR sees these chats on the portal's Chats page.
"""
from __future__ import annotations

import re

COMPANY = "Netkom"                     # the company; its attendance app is "Connect"

GREETING, ADD_ME, HR_CONTACT, WHO, EMPLOYEE, JOB, ATTENDANCE, THANKS, HOW_ARE_YOU, OFF_TOPIC, NAME, OTHER = (
    "greeting", "add_me", "hr_contact", "who", "employee", "job", "attendance", "thanks", "how_are_you",
    "off_topic", "name", "other")

# checked in this order: the first that matches wins
RULES: list[tuple[str, tuple[str, ...], tuple[str, ...]]] = [
    # (intent, phrases found anywhere, whole words)
    (OFF_TOPIC, ("hook up", "hookup", "hokeup", "love you", "i love", "meet tonight", "go out", "be my", "girl friend",
                 "boy friend", "kiss", "sexy", "date me", "dating", "marry", "shadi", "pyar", "💋", "👄", "😘", "😍", "❤"),
     ("darling", "babe", "baby", "jaan", "jaanu", "janu", "sweetheart", "honey", "girlfriend", "boyfriend", "single",
      "cute", "hot", "beautiful", "handsome")),
    (HR_CONTACT, ("hr contact", "hr's contact", "hrs contact", "hr number", "hr's number", "hr email", "contact hr",
                  "contact of hr", "number of hr", "hr ka number", "hr ka contact", "hr se baat", "talk to hr",
                  "reach hr", "don't have hr", "dont have hr", "do not have hr", "who is hr", "where is hr", "hr kaun",
                  "how to contact", "how can i contact", "hr ko kaise"), ()),
    (ADD_ME, ("add me", "add my number", "register me", "register my", "add my", "ask her", "ask him", "ask hr",
              "tell hr", "on my behalf", "my behalf", "behaf", "behalf", "number add", "add kar", "add karo", "add krdo",
              "add kardo", "registered karo", "register karo", "mujhe add", "mera number", "include me", "enroll me"),
     ()),
    (EMPLOYEE, ("i am employee", "i am an employee", "i'm an employee", "im an employee", "i am a employee",
                "i work for", "i work at", "i work in", "i am working", "i'm working", "new joiner", "new joining",
                "i joined", "just joined", "i am new", "i'm new", "im new", "staff member", "i am staff",
                "main employee", "mein employee", "mai employee", "kaam karta", "kaam karti", "naya hoon", "nai hoon"),
     ()),
    (JOB, ("looking for job", "need a job", "need job", "any job", "job opening", "apply for", "send cv", "my cv",
           "send resume", "naukri", "nokri", "kaam chahiye", "job chahiye"),
     ("job", "jobs", "vacancy", "vacancies", "hiring", "recruitment", "cv", "resume", "interview", "salary")),
    (WHO, ("who are you", "who r u", "who is this", "what is this", "what are you", "are you a bot", "are you bot",
           "are you human", "are you real", "kaun ho", "kon ho", "ap kaun", "aap kaun", "tum kaun", "ye kya hai",
           "what is rehnuma", "who is rehnuma", "your name", "tumhara naam", "apka naam", "aapka naam"), ("bot",)),
    (ATTENDANCE, ("check in", "check-in", "checkin", "check out", "mark attendance", "my attendance", "haazri",
                  "hazri", "haziri", "attendance"), ("attendance", "present", "absent")),
    (HOW_ARE_YOU, ("how are you", "how r u", "how are u", "kaise ho", "kese ho", "kaisy ho", "kya haal", "kia haal",
                   "how is it going", "whats up", "what's up", "sup"), ()),
    (THANKS, ("thank you", "thanks", "thank u", "jazak", "shukriya", "shukria", "👍", "🙏"),
     ("thx", "ty", "ok", "okay", "k", "acha", "achha", "theek", "thik", "fine", "sure", "alright")),
    (GREETING, ("assalam", "asalam", "salam", "aoa", "good morning", "good evening", "good afternoon"),
     ("hi", "hello", "helo", "hellow", "hey", "hy", "hii", "hlo", "salaam", "slam")),
    (NAME, ("my name is", "mera naam", "name is", "employee id", "emp id", "id is", "my id"), ()),
]


def normalise(text: str) -> str:
    t = (text or "").lower().replace("’", "'")
    return re.sub(r"\s+", " ", t).strip()


def classify(text: str) -> str:
    t = normalise(text)
    words = set(re.sub(r"[^\w' ]+", " ", t).split())
    for intent, phrases, singles in RULES:
        if any(p in t for p in phrases) or words & set(singles):
            return intent
    return OTHER


def reply(text: str, bot: str, hr_contact: str = "", media: str = "") -> str:
    """The answer to a message from a number that is not on the employee list.
    media: "photo" / "video" / "location" for a message that is not text."""
    hr = (hr_contact or "").strip()
    reach = (f"📞 You can reach HR here: *{hr}*" if hr else
             f"Please contact the {COMPANY} office or your supervisor: they can ask HR to add your number.")
    register = (f"If you work for {COMPANY}, HR has to add this WhatsApp number first. {reach}\n\n"
                "_Please also send me your *full name* and *employee ID*: HR can read this chat._")
    if media:
        return (f"🙏 Thank you. I can only check {media}s from {COMPANY} employees, and this number is not "
                f"registered yet, so I did not use it.\n\n{register}")
    intent = classify(text)
    t = normalise(text)
    salam = any(w in t for w in ("salam", "assalam", "asalam", "aoa", "slam"))
    if intent == OFF_TOPIC:
        return (f"🙏 I'm *{bot}*, the AI assistant for {COMPANY} employees. I can only help with "
                "work and attendance, so I can't answer that.\n\nIf you need help with attendance, just tell me.")
    if intent == HR_CONTACT:
        if hr:
            return (f"📞 Sure. You can reach HR here: *{hr}*\n\nTell them your *full name* and *employee ID* "
                    "and ask them to add this WhatsApp number.")
        return (f"🙏 I'm sorry, I can't share HR's private contact. Please ask the {COMPANY} office or your "
                "supervisor: they can pass your number to HR.\n\n"
                "_You can also send me your *full name* and *employee ID*: HR can read this chat._")
    if intent == ADD_ME:
        return (f"📝 I can't add numbers myself, but I have noted your request: HR can read this chat.\n\n"
                "Please send me your *full name* and *employee ID* so HR knows who you are. "
                + (f"You can also contact HR directly: *{hr}*" if hr else
                   f"You can also ask your supervisor or the {COMPANY} office to remind HR."))
    if intent == NAME:
        return ("👍 Thank you, I have noted it: HR can read this chat and will check it. Once your number is "
                "added, you can mark your attendance here.")
    if intent == EMPLOYEE:
        return (f"👋 Welcome! Your number is not on the {COMPANY} employee list yet.\n\n{register}")
    if intent == JOB:
        return (f"🙏 I'm *{bot}*, the AI assistant for {COMPANY} employees, so I can't help with jobs or "
                f"applications. Please contact the {COMPANY} office directly.")
    if intent == WHO:
        return (f"🤖 I'm *{bot}*, the AI assistant for {COMPANY} employees: they check in and "
                "out here, ask for leave and get help with the attendance app.\n\n"
                f"This number is not registered as a {COMPANY} employee. {register}")
    if intent == ATTENDANCE:
        return (f"📋 I can only mark attendance for registered {COMPANY} employees, and this number is not on "
                f"the list yet.\n\n{register}")
    if intent == HOW_ARE_YOU:
        return (f"😊 I'm fine, thank you! I'm *{bot}*, the AI assistant for {COMPANY} employees. "
                "How can I help you?")
    if intent == THANKS:
        return "👍 You're welcome! Message me any time if you need help with attendance."
    if intent == GREETING:
        hello = "Wa Alaikum Assalam" if salam else "Hello"
        return (f"👋 {hello}! I'm *{bot}*, the AI assistant for {COMPANY} employees.\n\n"
                f"I see this number is not registered as a {COMPANY} employee yet, so I can't mark attendance "
                f"for it. {register}")
    return (f"🙏 I'm *{bot}*, the AI assistant for {COMPANY} employees. I'm not sure I understood, "
            f"and this number is not registered as a {COMPANY} employee yet.\n\n{register}")
