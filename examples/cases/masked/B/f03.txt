def score(start, preset, rewards):
    return start + rewards[preset.task] * preset.wins * preset.multiplier