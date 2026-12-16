"""Bedragen en getallen in de Nederlandse notatie: een komma voor de centen en een punt bij de duizendtallen. Eén plek
(2.29.0), want dit stond op een stuk of zes plekken en op veel pagina's helemaal niet (€ 2.50). In de sjablonen als
komma(x) en euros(x) (zie app.py). Niet voor de waarde van een <input type="number"> of voor JavaScript: daar hoort een
punt."""


def komma(getal, decimalen=2):
    """'1.234,50', zonder €-teken. decimalen: hoeveel cijfers achter de komma (0: hele euro's)."""
    getal = round(getal or 0, decimalen) + 0.0  # + 0.0: geen '-0,00'
    return f"{getal:,.{decimalen}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def euros(bedrag, decimalen=2):
    """'€ 1.234,50'."""
    return f"€ {komma(bedrag, decimalen)}"
