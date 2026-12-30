def credit(initial, group, rates):
    return initial + rates[group.activity] * group.people * group.bonus
