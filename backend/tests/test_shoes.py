from app.ppe_service import shoes_ok


def test_clear_shoes_pass():
    assert shoes_ok(0.8, 0.0)
    assert shoes_ok(0.4, 0.1)


def test_weak_detection_on_unusual_footwear_passes():
    # the old rule needed >= 0.35; sneakers / unfamiliar work boots often score ~0.2
    assert shoes_ok(0.2, 0.0)
    assert shoes_ok(0.18, 0.12)


def test_no_detection_or_clear_no_shoes_fails():
    assert not shoes_ok(0.0, 0.0)          # feet not visible
    assert not shoes_ok(0.1, 0.0)          # too weak to be real
    assert not shoes_ok(0.3, 0.7)          # model is clearly saying "no shoes"
