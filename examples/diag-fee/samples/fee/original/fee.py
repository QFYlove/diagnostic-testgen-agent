def fee(amount):
    if amount <= 0:
        return 0
    if amount >= 100:
        return 0
    return 10
