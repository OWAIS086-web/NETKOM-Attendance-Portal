"""Short, clean jokes (office and attendance flavoured, English and Roman Urdu), written for the bot."""
import random

JOKES = [
    "Why did the employee bring a ladder to work? 🪜\nBecause he heard the attendance was *on another level*! 😄",
    "Boss: Why are you late?\nEmployee: The sign said *\"Drive slow, school ahead\"*… so I waited for the school to finish! 🏫😂",
    "Mera phone itna slow hai ke jab tak *check in* hota hai, *check out* ka time ho jata hai! 🐢😂",
    "Why don't calendars ever take leave? 📅\nBecause their days are already *numbered*! 😄",
    "Teacher: Tum late kyun aaye?\nStudent: Sir, aap ne hi kaha tha *\"Better late than never\"*! 😜",
    "My alarm and I have an agreement: it rings, I ignore it. ⏰\nThat's why I check in with *Rehnuma*! 😂",
    "Why did the computer go to the doctor? 💻🤒\nIt had a *virus*… and no sick leave left! 😄",
    "Biwi: Office kab tak ho?\nShohar: Jab tak WiFi strong hai! 📶😂",
    "Why was the math book sad? 📘\nIt had too many *problems*. Unlike you: you have *Rehnuma*! 😎",
    "Selfie lene ka asli maqsad: attendance lagana. 📸\nBaaki sab bonus filters hain! 😂",
    "What do you call a sleeping employee? 😴\nA *rest*-ource! 😄",
    "Why did the scarecrow get promoted? 🌾\nBecause he was *outstanding in his field*! 🏆😂",
    "Doctor: Aap ko araam ki zaroorat hai.\nMareez: Doctor sahab, ye baat mere boss ko likh ke de do! 📝😂",
    "Why did the phone wear glasses? 📱👓\nBecause it lost its *contacts*! 😄",
    "Monday ko main itna tired hota hoon ke *Good Morning* bhi *Good Mourning* lagta hai! 😴😂",
    "Why don't eggs tell jokes? 🥚\nThey'd crack each other up! 😂",
    "What's a computer's favourite snack? 🍪\n*Microchips!* 😄",
    "Chai ke bina subah aise hai jaise ConnectsPlus bina internet: kuch load hi nahi hota! ☕😂",
    "Why did the bicycle fall over? 🚲\nBecause it was *two tired*! 😄",
    "I told my boss I need a raise. 💸\nHe gave me a ladder! 🪜😂",
]


def pick(last: str | None = None) -> str:
    """A random joke, not the same as the last one."""
    return random.choice([j for j in JOKES if j != last] or JOKES)
