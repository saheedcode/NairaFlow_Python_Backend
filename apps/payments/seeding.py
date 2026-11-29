SEEDERS = []


def seed_rules():
    results = []
    for seed in SEEDERS:
        results.append(seed())
    return results
