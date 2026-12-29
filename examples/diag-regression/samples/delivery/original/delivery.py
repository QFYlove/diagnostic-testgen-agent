def delivery_days(weight):
    if weight <= 0:
        return 0
    if weight >= 50:
        return 1
    return 3
