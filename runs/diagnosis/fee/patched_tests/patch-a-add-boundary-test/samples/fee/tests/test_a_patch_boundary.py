from fee import fee


def test_a_patch_boundary():
    assert fee(100) == 0
