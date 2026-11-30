"""2.28.0: de voorbereide doelfunctie (model._Doel) geeft dezelfde uitkomst als de oude (_doelfunctie), en leert dezelfde
effecten; met de ruimere grenzen mag een trainingsavond rustiger zijn dan een gewone dag."""

import random

from voorspelling import basis, model


def _rijen(n_producten=6, n_perioden=8, seed=3):
    rnd = random.Random(seed)
    rijen = []
    for p in range(n_producten):
        for i in range(n_perioden):
            g = {"team:a": 1.0} if i % 3 == 0 else ({"groep:uc": 0.5} if i % 4 == 1 else {})
            b = {"D": rnd.uniform(0.5, 3), "M": rnd.choice([0, 1, 1.25]), "T": rnd.choice([0, 1]), "S": rnd.choice([-1, 0, 1]),
                 "E": rnd.choice([0, 0, 1]), "R": rnd.choice([0, 0, 0.5]), "G": g}
            rijen.append({"pid": p, "w": rnd.uniform(0.2, 1), "V": rnd.randint(0, 40), "b": b})
    return rijen


def test_dezelfde_doelfunctie_als_voorheen():
    rijen, rnd = _rijen(), random.Random(7)
    namen = [*basis.PRIOR, "team:a", "groep:uc"]
    for k in (0.0, 0.15, 0.8):
        doel, oud = model._Doel(rijen, k), model._voorbewerk(rijen)
        for _ in range(20):
            effecten = {n: rnd.uniform(-0.9, 2.0) for n in namen}
            assert abs(doel.score(effecten) - model._doelfunctie(oud, effecten, k)) < 1e-9
            naam, waarde = rnd.choice(namen), rnd.uniform(-0.9, 2.0)
            assert abs(doel.langs(effecten, naam)(waarde) - model._doelfunctie(oud, dict(effecten, **{naam: waarde}), k)) < 1e-9


def test_de_ruimere_grenzen_gelden_alleen_als_erom_gevraagd_wordt():
    assert basis.grenzen("training") == basis.GRENZEN["training"]
    assert basis.grenzen("training", ruim=True)[0] < 0
    assert basis.grenzen("wedstrijd", ruim=True) == basis.GRENZEN["wedstrijd"]
    assert basis.grenzen("team:18+1") == basis.TEAM_GRENZEN
    assert basis.grenzen("team:18+1", ruim=True)[0] < -1  # een team mag rustige thuiswedstrijden hebben (2.28.2)
    assert basis.onzekerheid("team:18+1", ruim=True) > basis.onzekerheid("team:18+1")
