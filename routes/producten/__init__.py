"""Producten, voorraadoverzicht, assortimentsbeheer, schaplabels en categorieen.

Vroeger 1 bestand van ruim 900 regels; nu per onderwerp opgesplitst. Alle routes
behouden hun eigen endpoint-namen."""

from routes.producten import (
    assortiment,
    categorieen,
    minimumvoorraad,
    overzicht,
    prijslijst,
    prijzen,
    scannen,
    voorraadoverzicht,
)
from routes.producten.overzicht import render_producten_pagina


def register_routes(app):
    voorraadoverzicht.register_routes(app)
    overzicht.register_routes(app)
    minimumvoorraad.register_routes(app)
    assortiment.register_routes(app)
    prijzen.register_routes(app)
    prijslijst.register_routes(app)
    scannen.register_routes(app)
    categorieen.register_routes(app)


__all__ = ["register_routes", "render_producten_pagina"]
