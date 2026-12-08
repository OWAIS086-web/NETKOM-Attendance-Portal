"""Blue-shirt colour rule on synthetic people (BGR images)."""
import numpy as np

from app.ppe_service import PPEService

BLUE = (180, 110, 40)        # medium blue work shirt (BGR)
NAVY = (42, 18, 10)          # very dark navy jacket, practically black
YELLOW = (40, 240, 220)      # hi-vis vest
BLACK = (20, 20, 20)         # harness straps / gloves
WHITE = (235, 235, 235)
BOX = [0, 0, 100, 300]       # person box; the shirt band is rows 45..165


def person(torso):
    img = np.full((300, 100, 3), (120, 120, 120), np.uint8)   # grey background / trousers
    img[45:165] = torso
    mask = np.ones((300, 100), np.uint8)
    return img, mask


def harness_worker(sleeve):
    """Shirt visible only on the sleeves; vest wider than its detected box; straps + gloves."""
    img, mask = person(sleeve)
    img[45:165, 12:88] = YELLOW          # vest covers most of the chest
    img[45:165, 40:46] = BLACK           # harness straps
    img[45:165, 54:60] = BLACK
    img[130:165, 0:12] = BLACK           # gloves at the end of the sleeves
    img[130:165, 88:100] = BLACK
    vest_box = [30, 45, 70, 165]         # detector box is narrower than the real vest
    return img, mask, [vest_box]


def test_blue_sleeves_under_vest_and_harness_pass():
    img, mask, vests = harness_worker(BLUE)
    assert PPEService.blue_shirt(img, BOX, mask, vests)


def test_non_blue_sleeves_under_vest_and_harness_fail():
    for colour in (WHITE, BLACK, NAVY):
        img, mask, vests = harness_worker(colour)
        assert not PPEService.blue_shirt(img, BOX, mask, vests), colour


def test_plain_shirts():
    assert PPEService.blue_shirt(person(BLUE)[0], BOX, person(BLUE)[1], [])
    for colour in (WHITE, NAVY, BLACK, YELLOW):
        img, mask = person(colour)
        assert not PPEService.blue_shirt(img, BOX, mask, []), colour
