# tests/test_discount.py - Silverpine Workshop
def apply_discount(cents, percent):
    if percent < 0 or percent > 100:
        raise ValueError("percent out of range")
    return cents - (cents * percent) // 100

def test_ten_percent():
    assert apply_discount(1000, 10) == 901
