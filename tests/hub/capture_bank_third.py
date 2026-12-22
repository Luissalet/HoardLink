"""A third bank, written last and run once: what a person throws in a week, with other shops, other wording and worse spelling."""

from __future__ import annotations

import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location("bank1", Path(__file__).with_name("capture_bank.py"))
one = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(one)
TODAY = "2026-12-22"
NAMES = ["Inés", "Mateo", "Remedios"]
PAGES = {
    "https://cuaderno.example/entradas/el-ultimo-relojero": one.html("El último relojero del barrio", "<p>Abre cada mañana a las nueve aunque ya casi nadie lleve reloj.</p>" * 8, site="Cuaderno"),
    "https://cocinaviva.example/arroz-caldoso-de-setas": one.html("Arroz caldoso de setas", "<h1>Arroz caldoso de setas</h1>", ld={"@type": "Recipe", "name": "Arroz caldoso de setas", "recipeIngredient": ["200 g de arroz", "300 g de setas"]}),
    "https://lampistas.example/p/flexo-articulado-negro": one.html("Flexo articulado negro", "<p>39,95 €</p>", ld={"@type": "Product", "name": "Flexo articulado negro", "offers": {"price": "39.95", "priceCurrency": "EUR"}}),
    "https://auditorio.example/agenda/cuarteto-de-invierno": one.html("Cuarteto de invierno", "<p>Entradas desde 18 €</p>", ld={"@type": "MusicEvent", "name": "Cuarteto de invierno", "startDate": "2027-01-22T20:30"}),
}
LIGHT = """# ELECTRA DEL NOROESTE
FACTURA DE ELECTRICIDAD
Periodo de facturación: 14/11/2026 a 13/12/2026
Potencia contratada 4,6 kW
TOTAL IMPORTE FACTURA   71,06 €
Fecha de cargo: 30/12/2026
IBAN ES** **** **** 1190"""
KETTLE = """# MENAJE Y HOGAR LUISA
FACTURA SIMPLIFICADA F-2210
20/12/2026 18:44
HERVIDOR ELECTRICO BRISA 1,7L   34,90
TOTAL   34,90
TARJETA
GARANTIA LEGAL 3 AÑOS CONSERVE ESTE TICKET"""
PHARMACY = """# FARMACIA LDA. OTERO
21/12/26  12:08
IBUPROFENO 600 40 COMP   2,50
CREMA MANOS 75ML   6,95
TOTAL EUR   9,45"""
FINE = """# AYUNTAMIENTO DE VALDEMAR
Notificación de denuncia
Expediente 2026/118822
Estacionar en zona de carga y descarga
Importe de la sanción: 90,00 €
Con reducción del 50 % si paga antes del 09/01/2027"""
VET = """# CLÍNICA VETERINARIA LOS TILOS
Cartilla de Nube
Próxima vacuna: 14/01/2027
Traer la cartilla"""
MENU = """Bizcocho de naranja
3 huevos
200 g de harina
150 g de azucar
1 naranja entera
1 sobre de levadura
Batir, hornear a 180 grados 35 minutos."""
RENT = "Contrato de arrendamiento de vivienda\nEn Valdemar, a 1 de diciembre de 2026\nREUNIDOS\nDe una parte, la arrendadora. De otra, la arrendataria.\nRenta mensual: 820,00 euros, pagaderos del 1 al 5 de cada mes.\nDuración: cinco años desde el 27/02/2027.\nFianza: una mensualidad."
FLIGHT = """Tarjeta de embarque
Vuelo AZ 1287   Asiento 14F
SCQ 09:15   BLQ 12:50
9 abr 2027   Embarque 08:35
Localizador K9PWQ3"""
SHIPPED = """Tu pedido va en camino
Lo entrega Correos Express
Número de envío 3230009918827712
Llega el jueves 24 de diciembre"""
CHAPTER = "Capítulo seis\n" + "\n".join("Mateo subió los ciento doce escalones sin contar ninguno. Arriba, Remedios limpiaba la linterna con un trapo que había sido una camisa." for _ in range(25))


def build(folder: Path) -> list[dict]:
    d = Path(folder)
    d.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []

    def add(id_, given, to, also=None, ask=False, facts=None):
        rows.append({"id": id_, "given": {k: str(v) if isinstance(v, Path) else v for k, v in given.items()}, "to": to, "also": also or [], "ask": ask, "facts": facts or {}})

    def file(name, text):
        (d / name).write_text(text, encoding="utf-8")
        return d / name
    P, S = one.paper, one.screen
    K, HOME, TX, REC, TICKET, SHOP, AG = "kafka/document", "homehoard/item", "ledger/tx", "cookhoard/recipe", "cookhoard/ticket", "cookhoard/shopping", "people/reminder"
    url = list(PAGES)
    add("c01-luz", {"path": P(d / "IMG_5501.jpg", LIGHT, seed=51)}, [K], [TX], facts={"amount": 71.06, "due": "2026-12-30"})
    add("c02-hervidor", {"path": P(d / "IMG_5502.jpg", KETTLE, width=700, font="mono", size=25, seed=52)}, [K], [HOME, TX], facts={"amount": 34.90})
    add("c03-farmacia", {"path": P(d / "IMG_5503.jpg", PHARMACY, width=560, font="mono", size=24, seed=53)}, [TX, K], facts={"amount": 9.45})
    add("c04-multa", {"path": P(d / "IMG_5504.jpg", FINE, seed=54, size=28)}, [K], facts={"amount": 90.0, "due": "2027-01-09"})
    add("c05-vacuna", {"path": P(d / "IMG_5505.jpg", VET, seed=55, size=30)}, [AG, K], facts={"due": "2027-01-14"})
    add("c06-bizcocho", {"path": P(d / "IMG_5506.jpg", MENU, font="serif", size=34, seed=56)}, [REC, "cookhoard/recipe-draft"])
    add("c07-alquiler", {"path": one.text_pdf(d / "firmado.pdf", RENT)}, [K])
    add("c08-embarque", {"path": S(d / "Screenshot_20261222-091500.png", FLIGHT.split("\n"))}, ["hermes/segment"])
    add("c09-envio", {"path": S(d / "Screenshot_20261222-101010.png", SHIPPED.split("\n"))}, ["hermes/shipment"])
    add("c10-capitulo", {"path": one.docx(d / "cap 6 v2.docx", CHAPTER)}, ["mopple/document", "writer/note"])
    add("c11-paisaje", {"path": one.scene(d / "IMG_5511.jpg", "land", seed=21)}, ["daguerre/photo"])
    add("c12-articulo", {"url": url[0]}, ["links/link"])
    add("c13-receta", {"text": "para el domingo " + url[1]}, [REC])
    add("c14-flexo", {"text": url[2] + " avisame cuando baje"}, ["hermes/watcher"])
    add("c15-concierto", {"url": url[3]}, [AG, "links/link"], facts={"due": "2027-01-22"})
    add("c16-ines", {"text": "Inés guarda las cartas de Mateo dentro del barómetro y nunca lo dice"}, ["writer/note"])
    add("c17-titulo", {"text": "título para el cap 4: La luz que nadie pidió"}, ["writer/note"])
    add("c18-compra", {"text": "comprar arena del gato, leche sin lactosa y bombillas"}, [SHOP])
    add("c19-llamar", {"text": "llamar al casero mañana a las 10 por lo de la caldera"}, [AG], facts={"due": "2026-12-23", "time": "10:00"})
    add("c20-dentista", {"text": "tengo dentista el 12 de enero a las cinco y media de la tarde"}, [AG], facts={"due": "2027-01-12", "time": "17:30"})
    add("c21-taxi", {"text": "taxi 14,20"}, [TX], facts={"amount": 14.20})
    add("c22-cena", {"text": "ayer pagué 46 € en la cena con Lucía"}, [TX], facts={"amount": 46.0})
    add("c23-contacto", {"text": "Lucía Ferrer lucia.ferrer@estudio.example 600 11 22 33"}, ["people/person"])
    add("c24-taladro", {"text": "el taladro está en la balda de arriba del trastero"}, [HOME, "mopple/note"])
    add("c25-medida", {"text": "la ventana del estudio mide 118 x 96"}, ["mopple/note", HOME])
    add("c26-wifi", {"text": "El calentador marca error E4 cuando baja la presión"}, ["mopple/note", HOME])
    add("c27-palabra", {"text": "barómetro"}, ["writer/note", "mopple/note"], ask=True)
    add("c28-envio-texto", {"text": "Tu paquete 1Z88X0010345678912 sale hoy de nuestro almacén"}, ["hermes/shipment"])
    add("c29-stl", {"path": file("soporte_estor_v2.stl", "solid x\nendsolid x\n")}, ["vulcan/model"])
    add("c30-banco", {"path": file("movimientos_dic.csv", "Fecha;Concepto;Importe;Saldo\n01/12/2026;NOMINA;1840,00;2100,11\n03/12/2026;SUPER;-43,20;2056,91\n")}, ["ledger/account"])
    return rows
