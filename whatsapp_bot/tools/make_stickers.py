"""Make the bot's animated WhatsApp stickers (GIF-like) in bot/assets/stickers/<group>_<n>.webp.

Our own drawings (no downloaded GIFs): an emoji that moves, a short line of text, a coloured frame.
Each reply kind has a group of stickers; the bot picks one at random and never the same one twice in a row.
Run on Windows (uses the Segoe UI Emoji and Segoe UI Bold fonts):  python tools/make_stickers.py
WhatsApp animated stickers: 512x512 WebP, under 500 KB.
"""
import math
import shutil
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parents[1] / "bot" / "assets" / "stickers"
EMOJI = "C:/Windows/Fonts/seguiemj.ttf"
BOLD = "C:/Windows/Fonts/segoeuib.ttf"
SIZE, FRAMES, MS = 512, 16, 80
DARK, WHITE = (8, 40, 42, 255), (255, 255, 255, 255)
COLOURS = {"teal": (45, 212, 191, 255), "pink": (244, 114, 182, 255), "gold": (250, 204, 21, 255),
           "blue": (96, 165, 250, 255), "purple": (192, 132, 252, 255), "green": (74, 222, 128, 255),
           "orange": (251, 146, 60, 255), "red": (248, 113, 113, 255)}

# group: [(emoji, title, subtitle, motion, colour)]   motion: wave pulse bounce tilt spin shake float zoom
STICKERS = {
    "hello": [("👋", "Hello!", "Rehnuma · Netkom", "wave", "teal"),
              ("😊", "Hi there!", "How can I help?", "bounce", "gold"),
              ("🤗", "Welcome!", "Good to see you", "pulse", "pink"),
              ("🌟", "Hey!", "Rehnuma is here", "spin", "purple"),
              ("☀️", "Good day!", "Ready to help", "float", "orange")],
    "salam": [("🤲", "Wa Alaikum", "Assalam!", "pulse", "green"),
              ("🌙", "Assalam o", "Alaikum!", "float", "teal"),
              ("🕌", "Salam!", "Welcome to Netkom", "bounce", "blue"),
              ("✨", "Wa Alaikum", "Assalam 🙂", "spin", "gold")],
    "thanks": [("🙏", "You're welcome!", "Happy to help", "pulse", "teal"),
               ("😊", "Anytime!", "Always here for you", "bounce", "gold"),
               ("🤝", "My pleasure!", "Rehnuma · Netkom", "shake", "blue"),
               ("💐", "Shukriya!", "Khush rahein", "float", "pink")],
    "love": [("❤️", "Aww, thanks!", "So kind of you", "pulse", "red"),
             ("🥰", "That's sweet!", "You made my day", "bounce", "pink"),
             ("💖", "So kind!", "Thank you", "zoom", "pink"),
             ("😊", "Thank you!", "Happy to help you", "tilt", "purple"),
             ("🌹", "Much love!", "Team Netkom", "float", "red")],
    "praise": [("😎", "Thank you!", "Doing my best", "tilt", "blue"),
               ("🏆", "Thanks!", "Team work!", "bounce", "gold"),
               ("💪", "Thank you!", "Always ready", "shake", "orange"),
               ("🌟", "You're great too!", "Keep shining", "spin", "purple")],
    "bye": [("👋", "Bye!", "Take care", "wave", "teal"),
            ("😊", "See you!", "Message me any time", "bounce", "gold"),
            ("🌙", "Good night!", "Rest well", "float", "purple"),
            ("🤲", "Allah Hafiz!", "Take care", "pulse", "green")],
    "laugh": [("😂", "Haha!", "Glad you smiled", "shake", "gold"),
              ("😄", "Hehe!", "Have a great day", "bounce", "orange"),
              ("🤣", "Hahaha!", "Good one!", "shake", "pink"),
              ("😜", "Got you!", "Rehnuma jokes", "tilt", "purple"),
              ("🎭", "Joke time!", "Smile please", "bounce", "teal")],
    "bot": [("🤖", "I'm Rehnuma!", "Your AI assistant", "tilt", "teal"),
            ("💡", "Ask me!", "Attendance & help", "pulse", "gold")],
    "howareyou": [("😊", "I'm great!", "Thanks for asking", "bounce", "teal"),
                  ("🤩", "Doing well!", "And you?", "spin", "gold"),
                  ("💚", "All good!", "Hope you are too", "pulse", "green")],
    "happy": [("😄", "Great!", "Glad to hear it", "bounce", "gold"),
              ("👍", "Awesome!", "Have a good day", "shake", "teal"),
              ("🌈", "Wonderful!", "Keep smiling", "float", "purple")],
    "unclear": [("🤔", "Sorry?", "I didn't get that", "tilt", "teal"),
                ("🙈", "Oops!", "Try the menu", "shake", "orange"),
                ("❓", "Hmm…", "Say it another way?", "bounce", "blue"),
                ("🧐", "Pardon?", "Reply with a number", "zoom", "purple")],
    "present": [("✅", "You're present!", "All done today", "pulse", "green"),
                ("🎉", "All set!", "Attendance done", "spin", "gold"),
                ("🌟", "Great job!", "Marked present", "bounce", "teal")],
    "checkedin": [("✅", "Checked in!", "Don't forget to check out", "pulse", "green"),
                  ("💼", "On duty!", "Have a great day", "bounce", "blue"),
                  ("🚀", "Let's go!", "You're checked in", "float", "teal")],
    "notyet": [("⏰", "Not yet!", "Please check in", "shake", "orange"),
               ("📲", "Check in!", "Open the app", "bounce", "red"),
               ("🙂", "Almost!", "Check in first", "tilt", "gold")],
    "checkout": [("🏁", "Check out!", "Open the app", "wave", "teal"),
                 ("🏠", "Home time!", "Check out first", "bounce", "orange"),
                 ("👋", "Good work!", "Remember to check out", "wave", "blue")],
    "dutyon": [("⏳", "Duty is on!", "Not over yet", "tilt", "orange"),
               ("💼", "Keep going!", "Check out later", "bounce", "blue"),
               ("🕖", "Not yet!", "Check out after duty", "shake", "gold")],
    "leave": [("🤒", "Get well soon!", "Take care", "pulse", "pink"),
              ("🌴", "Leave noted!", "HR will reply", "float", "green"),
              ("💐", "Take care!", "We'll miss you", "tilt", "purple")],
    "problem": [("🛠️", "On it!", "Let's fix this", "shake", "orange"),
                ("🤝", "Here to help!", "We'll sort it out", "pulse", "teal"),
                ("💡", "No worries!", "Try these steps", "bounce", "gold")],
    "marked": [("✅", "Marked!", "Have a great day", "pulse", "green"),
               ("💪", "Good morning!", "You're checked in", "bounce", "orange"),
               ("🎯", "Done!", "Attendance marked", "zoom", "teal")],
    "workdone": [("🎉", "Well done!", "See you tomorrow", "spin", "gold"),
                 ("🏠", "Go home safe!", "Checked out", "float", "blue"),
                 ("🌙", "Good work today!", "Rest well", "pulse", "purple")],
    "creator": [("👑", "Bilal the Great!", "His vision 🚀", "pulse", "gold"),
                ("🚀", "Made by Bilal!", "Bilal the Great", "float", "purple")],
    "bilal": [("😎", "Bilal the Great", "Awesome bro!", "bounce", "gold"),
              ("🔥", "Bilal Bhai!", "Full jolly vibes", "shake", "orange")],
    "developer": [("💻", "Qazi & Awais", "My developers", "tilt", "blue"),
                  ("⚡", "Dev bros!", "Qazi Mubeen & Awais", "pulse", "teal")],
    "registered": [("🎊", "Welcome aboard!", "You're registered", "spin", "gold"),
                   ("🙌", "All set!", "Face saved", "bounce", "teal")],
}


from functools import lru_cache


@lru_cache(maxsize=256)
def emoji(ch: str, px: int) -> Image.Image:
    font = ImageFont.truetype(EMOJI, px)        # Segoe UI Emoji is a vector (COLR) font: sharp at any size
    img = Image.new("RGBA", (px * 2, px * 2), (0, 0, 0, 0))
    ImageDraw.Draw(img).text((px, px), ch, font=font, embedded_color=True, anchor="mm")
    return img.crop(img.getbbox())


def fit(text: str, start: int, width: int) -> ImageFont.FreeTypeFont:
    size = start
    while size > 24:
        font = ImageFont.truetype(BOLD, size)
        if font.getlength(text) <= width:
            return font
        size -= 2
    return ImageFont.truetype(BOLD, size)


def frame(ch: str, title: str, sub: str, t: float, motion: str, colour) -> Image.Image:
    im = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((16, 16, SIZE - 16, SIZE - 16), radius=70, fill=DARK, outline=colour, width=10)
    w = math.sin(2 * math.pi * t)
    size = {"pulse": 220 + int(20 * w), "zoom": 200 + int(40 * abs(w))}.get(motion, 220)
    e = emoji(ch, size)
    angle = {"wave": 18 * w, "tilt": 10 * w, "shake": 8 * math.sin(6 * math.pi * t), "spin": 360 * t}.get(motion, 0)
    if angle:
        e = e.rotate(angle, resample=Image.BICUBIC, expand=True)
    dy = {"bounce": int(-22 * abs(w)), "float": int(10 * w)}.get(motion, 0)
    im.alpha_composite(e, (SIZE // 2 - e.width // 2, 175 - e.height // 2 + dy))
    for i, a in enumerate((0.0, 0.33, 0.66)):            # sparkles
        k = (t + a) % 1.0
        r = int(6 + 8 * math.sin(math.pi * k))
        x, y = (95, 120, 420)[i], (110, 330, 150)[i]
        d.ellipse((x - r, y - r, x + r, y + r), fill=colour[:3] + (int(200 * math.sin(math.pi * k)),))
    d.text((SIZE // 2, 378), title, font=fit(title, 64, 440), fill=colour, anchor="mm")
    d.text((SIZE // 2, 440), sub, font=fit(sub, 30, 430), fill=WHITE, anchor="mm")
    return im


def make(path: Path, ch: str, title: str, sub: str, motion: str, colour: str) -> int:
    frames = [frame(ch, title, sub, i / FRAMES, motion, COLOURS[colour]) for i in range(FRAMES)]
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=MS, loop=0, quality=60, method=4)
    return path.stat().st_size


if __name__ == "__main__":
    import sys
    only = set(sys.argv[1:])                             # e.g. "love unclear": just those groups
    if not only:
        shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True, exist_ok=True)
    total = n = 0
    for group, items in STICKERS.items():
        if only and group not in only:
            continue
        for i, item in enumerate(items, 1):
            size = make(OUT / f"{group}_{i}.webp", *item)
            assert size < 500_000, (group, i, size)
            total, n = total + size, n + 1
    print(f"{n} stickers, {total // 1024} KB")
