def fee_masked(amount):
    if amount <= 0:
        return 0
    flag = amount >= 100
    return 0 if amount >= 100 else 10
