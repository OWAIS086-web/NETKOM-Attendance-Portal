import numpy as np

from app.ppe_service import bare_skin_fraction, decide_shoes, feet_region, shoes_ok


def test_clear_shoes_pass():
    assert shoes_ok(0.8, 0.0)
    assert shoes_ok(0.4, 0.1)


def test_weak_detection_on_unusual_footwear_passes():
    assert shoes_ok(0.2, 0.0)
    assert shoes_ok(0.18, 0.12)


def test_no_detection_or_clear_no_shoes_fails():
    assert not shoes_ok(0.0, 0.0)
    assert not shoes_ok(0.1, 0.0)
    assert not shoes_ok(0.3, 0.7)


def test_feet_region_requires_feet_inside_image():
    assert feet_region((1000, 400), (100, 100, 200, 900)) is not None
    assert feet_region((1000, 400), (100, 100, 200, 999)) is None    # cut off at the bottom
    assert feet_region((1000, 400), (100, 100, 200, 140)) is None    # person too small


def test_passport_photo_has_no_feet():
    # head-and-shoulders box (wider than tall-ish) inside a passport scan: not a body
    assert feet_region((560, 420), (20, 90, 290, 465)) is None
    # tall box but only ~2 face-heights tall: still a portrait, not a standing person
    assert feet_region((1000, 400), (100, 100, 200, 400), face_h=150) is None
    # standing person: box ~7 face-heights tall
    assert feet_region((1000, 400), (100, 100, 200, 900), face_h=110) is not None


def _bgr(rgb):
    return np.full((40, 60, 3), rgb[::-1], np.uint8)


def test_skin_fraction_dark_shoe_vs_bare_foot():
    assert bare_skin_fraction(_bgr((25, 25, 30))) < 0.05          # black boot
    assert bare_skin_fraction(_bgr((200, 200, 200))) < 0.05       # white/grey sneaker
    assert bare_skin_fraction(_bgr((205, 150, 120))) > 0.9        # bare skin (sandals)


def test_decide_shoes_fallback():
    # model unsure, feet visible and covered -> closed footwear
    assert decide_shoes(0.0, 0.0, True, 0.02)
    # model unsure, feet show a lot of skin -> sandals / barefoot
    assert not decide_shoes(0.0, 0.0, True, 0.4)
    # feet not in the photo -> cannot confirm
    assert not decide_shoes(0.0, 0.0, False, 0.0)
    # model is confident there are no shoes -> fail even if covered
    assert not decide_shoes(0.0, 0.6, True, 0.0)
    # model detects shoes -> pass
    assert decide_shoes(0.3, 0.0, False, 1.0)
