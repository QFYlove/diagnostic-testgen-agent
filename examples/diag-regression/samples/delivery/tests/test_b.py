from delivery import delivery_days


def test_b():
    assert delivery_days(50) <= 3
