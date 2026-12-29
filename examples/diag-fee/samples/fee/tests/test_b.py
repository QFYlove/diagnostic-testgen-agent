from fee import fee


def test_b():
    assert fee(100) >= 0
