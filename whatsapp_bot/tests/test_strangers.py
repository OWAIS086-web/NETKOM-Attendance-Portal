"""Replies to numbers that are not on the employee list."""
import pytest

from bot import strangers as S


@pytest.mark.parametrize("text,intent", [
    ("Helo darling can we hokeup today 💋", S.OFF_TOPIC),
    ("Helo", S.GREETING), ("Assalam o alikum", S.GREETING),
    ("Can you plz ask her to add me on my behaf", S.ADD_ME),
    ("I don't have hr's contact", S.HR_CONTACT),
    ("who are you?", S.WHO), ("I am new employee", S.EMPLOYEE),
    ("any job vacancy?", S.JOB), ("I want to mark attendance", S.ATTENDANCE),
    ("how are you", S.HOW_ARE_YOU), ("ok thanks", S.THANKS),
    ("My name is Ali, employee id 123", S.NAME), ("asdf qwer", S.OTHER),
])
def test_classify(text, intent):
    assert S.classify(text) == intent


def test_hr_contact_shared_only_when_set():
    assert "hr@x.com" in S.reply("I don't have hr's contact", "Rehnuma", "hr@x.com")
    assert "can't share" in S.reply("I don't have hr's contact", "Rehnuma", "")


def test_greeting_answers_salam_and_off_topic_gets_a_boundary():
    assert S.reply("Assalam o alikum", "Rehnuma").startswith("👋 Wa Alaikum Assalam")
    assert "only help with work" in S.reply("hello darling 💋", "Rehnuma")
