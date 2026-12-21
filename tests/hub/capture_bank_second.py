"""A second bank, written after the rules and before running them on it: other shops, other words, worse photos, English, mistakes."""

from __future__ import annotations

import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location("bank1", Path(__file__).with_name("capture_bank.py"))
one = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(one)
TODAY = "2026-12-22"
NAMES = ["Bruna", "Teodoro Paz"]
PAGES = {
    "https://revista.example/2026/11/por-que-olvidamos-los-suenos": one.html("Por qué olvidamos los sueños", "<p>El cerebro borra casi todo lo que ocurre de noche.</p>" * 9, site="Revista"),
    "https://foodblog.example/miso-aubergine": one.html("Miso aubergine", "<h1>Miso aubergine</h1>", ld=[{"@type": "WebPage"}, {"@type": ["Recipe"], "name": "Miso aubergine", "recipeIngredient": ["2 aubergines"]}]),
    "https://mueblesrio.example/silla-de-roble": one.html("Silla de roble macizo - Muebles Río", "<p>129,00 € IVA incluido</p>", og="website", ld={"@graph": [{"@type": "Product", "name": "Silla de roble macizo", "offers": [{"price": 129, "priceCurrency": "EUR"}]}]}),
    "https://foro.example/t/mi-impresora-hace-hilos/4410": one.html("Mi impresora hace hilos", "<p>Prueba a bajar la temperatura cinco grados.</p>" * 5, og="website"),
    "https://museo.example/visitas-nocturnas": one.html("Visitas nocturnas", "<p>Los viernes.</p>", ld={"@type": "ExhibitionEvent", "name": "Visitas nocturnas", "startDate": "2027-02-05", "location": "Museo del Mar"}),
}
GAS = """# GASPROM RIBERA, S.A.
Resumen de su factura
Nº de contrato 7781200
Importe total: 64,18 EUR
Se cargará en su cuenta el 4 de enero de 2027
Consumo real. Lectura 1.204 m3"""
PHONE_BILL = """Your invoice from Bluewave Mobile
Invoice number BW-99121
Invoice date: 15 December 2026
Monthly plan 20 GB    18.00
VAT 21%    3.78
Amount due: EUR 21.78
Payment due by 30 December 2026"""
CAFE = """# CAFETERIA EL PUERTO
Mesa 7
2 CAFE CON LECHE   3,20
1 TOSTADA TOMATE   2,50
TOTAL   5,70 EUR
IVA INCLUIDO. GRACIAS"""
HEADPHONES = """# SONIDO TOTAL
Ticket 00921   21/12/2026
AURICULARES INALAMB. ZETA 5   89,90
S/N ZT5-220981
TOTAL   89,90
Cambios en 30 dias. Garantia 36 meses"""
MARKET = """# HIPER COSTA
TICKET 4471
NARANJAS MALLA   2,99
QUESO CURADO CUÑA   6,45
YOGUR NATURAL X8   1,79
PAPEL HIGIENICO   4,20
GEL DUCHA   2,15
TOTAL COMPRA   17,58
EFECTIVO 20,00  CAMBIO 2,42"""
ITV = """# ESTACIÓN ITV COMARCA NORTE
Informe de inspección técnica de vehículos
Matrícula 0000 CCC
Resultado: FAVORABLE
Fecha de inspección: 03/12/2026
Próxima inspección antes de: 03/12/2027"""
SCHOOL = """# COLEGIO LOS OLMOS
Circular a las familias
La función de Navidad será el miércoles 23 de diciembre a las 17:30 en el salón de actos.
Rogamos puntualidad. Los niños vendrán disfrazados de casa."""
HOSTEL = """Hola Tomás, tu reserva en Casa Rural O Muíño está confirmada.
Entrada: viernes 8 de enero de 2027 a partir de las 16:00
Salida: domingo 10 de enero
2 noches, 1 habitación doble. Total 156 €. Código de reserva RR-7781"""
TRAIN = """Billete de tren
Origen: A Coruña 08:35  Destino: Madrid 12:41
Fecha 02/01/2027  Coche 4  Asiento 11C
Localizador X7PLQ2"""
PARCEL_EN = """Your parcel is on its way!
We've handed your order #77120 to GLS. Track it with tracking number 61234567890.
Estimated delivery: Wednesday 23 December"""
HAND = """Sopa de ajo
6 dientes de ajo
pan duro
1 cucharadita de pimentón
4 huevos
Dorar los ajos, añadir el pan y el pimentón, cubrir con agua y cocer 15 min. Cuajar los huevos al final."""
MANUAL = "# Manual de instrucciones\nDeshumidificador Brumel D20\n" + "\n".join(f"{i}. Coloque el aparato en una superficie plana, lejos de cortinas y de fuentes de calor, y compruebe el depósito cada día." for i in range(1, 30))
ESSAY = "Sobre los faros habitados\n" + "\n".join("Durante dos siglos la costa se sostuvo con personas que dormían de día. El oficio desapareció antes de que nadie lo contara con calma, y lo que queda son cuadernos de guardia." for _ in range(30))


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
    add("b01-gas", {"path": P(d / "20261220_101112.jpg", GAS, seed=31, size=30)}, [K], [TX], facts={"amount": 64.18, "due": "2027-01-04"})
    add("b02-movil-en", {"path": one.text_pdf(d / "invoice-dec.pdf", PHONE_BILL)}, [K], [TX], facts={"amount": 21.78, "due": "2026-12-30"})
    add("b03-cafeteria", {"path": P(d / "WhatsApp Image 2026-12-21 at 11.02.jpg", CAFE, width=560, font="mono", size=24, seed=33)}, [TX, K, TICKET], facts={"amount": 5.70})
    add("b04-auriculares", {"path": P(d / "IMG-20261221-WA0004.jpg", HEADPHONES, width=700, font="mono", size=25, seed=34)}, [K], [HOME], facts={"amount": 89.90, "item": "auriculares"})
    add("b05-hiper", {"path": P(d / "PXL_20261219_1801.jpg", MARKET, width=600, font="mono", size=24, seed=35)}, [TICKET], facts={"amount": 17.58})
    add("b06-itv", {"path": P(d / "IMG_3301.jpg", ITV, seed=36)}, [K], facts={"due": "2027-12-03"})
    add("b07-colegio", {"path": P(d / "IMG_3302.jpg", SCHOOL, seed=37)}, [AG, K], facts={"due": "2026-12-23"})
    add("b08-manual", {"path": one.text_pdf(d / "D20_manual_ES.pdf", MANUAL)}, [K, "mopple/document"])
    add("b09-ensayo", {"path": one.docx(d / "faros borrador 3.docx", ESSAY)}, ["mopple/document"])
    add("b10-sopa", {"path": P(d / "IMG_3303.jpg", HAND, font="hand", size=42, seed=38)}, [REC, "cookhoard/recipe-draft"])
    add("b11-captura-en", {"path": S(d / "Screen Shot 2026-12-18 at 9.41.12.png", PARCEL_EN.split("\n"), size=(1170, 2532))}, ["hermes/shipment"])
    add("b12-captura-tren", {"path": S(d / "Screenshot_1.png", TRAIN.split("\n"))}, ["hermes/segment"])
    add("b13-captura-mapa", {"path": S(d / "Captura 12.png", ["---", "---", "Faro de Punta Gris", "4,7   212 reseñas", "Cómo llegar"])}, ["baird/capture"])
    add("b14-pantalla", {"path": S(d / "imagen.png", ["render_final.blend", "Muestras 512", "Tiempo 00:04:11", "---"], size=(2560, 1440), dark=True)}, ["baird/capture"])
    add("b15-playa", {"path": one.scene(d / "20260811_203000.jpg", "land", seed=8)}, ["daguerre/photo"])
    add("b16-cosa", {"path": one.scene(d / "20261221_090000.jpg", "object", seed=5)}, [HOME, "daguerre/photo"], ask=True)
    add("b17-articulo", {"url": url[0]}, ["links/link"])
    add("b18-receta-en", {"url": url[1]}, [REC])
    add("b19-silla", {"url": url[2]}, ["hermes/watcher", "links/link"], ask=True)
    add("b20-foro", {"text": url[3] + " para luego"}, ["links/link"])
    add("b21-museo", {"url": url[4]}, [AG, "links/link"], facts={"due": "2027-02-05"})
    add("b22-vigila", {"text": "avísame si baja de precio " + url[2]}, ["hermes/watcher"])
    add("b23-personaje", {"text": "Bruna no soporta el ruido de los platos, que se note en la cena"}, ["writer/note"])
    add("b24-dialogo", {"text": "—¿Y si no vuelve? —Entonces apagaremos la luz nosotros."}, ["writer/note"], ask=True)
    add("b25-compra", {"text": "faltan pilas, lejía y café"}, [SHOP])
    add("b26-shopping-en", {"text": "Need milk, eggs and dish soap"}, [SHOP])
    add("b27-itv", {"text": "pasar la ITV del coche antes de que acabe enero"}, [AG])
    add("b28-cumple", {"text": "cumpleaños de Clara el 9 de febrero"}, [AG], facts={"due": "2027-02-09"})
    add("b29-reunion", {"text": "reunión con el arquitecto el lunes a las 12h"}, [AG], facts={"due": "2026-12-28", "time": "12:00"})
    add("b30-tel", {"text": "fontanero de confianza: Ramón Souto 981 22 33 44"}, ["people/person"], facts={"name": "ramón souto"})
    add("b31-casa-rural", {"text": HOSTEL}, ["hermes/segment"])
    add("b32-gasto", {"text": "me han cobrado 12 euros por el aparcamiento"}, [TX], facts={"amount": 12.0})
    add("b33-receta", {"text": "Hummus: 400 g de garbanzos cocidos, 2 cucharadas de tahini, 1 limón, 1 diente de ajo. Triturar todo con un chorro de aceite."}, [REC, "cookhoard/recipe-draft"])
    add("b34-llaves", {"text": "he guardado las llaves del trastero en el cajón de la entrada"}, [HOME, "mopple/note"])
    add("b35-dato", {"text": "Las bombillas del salón son de casquillo E14"}, ["mopple/note", HOME])
    add("b36-frase", {"text": "“We are all in the gutter, but some of us are looking at the stars.” Oscar Wilde"}, ["mopple/note"])
    add("b37-una", {"text": "Teodoro"}, ["writer/note", "mopple/note", "people/person"], ask=True)
    add("b38-tarea", {"text": "mirar presupuestos de ventanas"}, [AG])
    add("b39-3mf", {"path": file("bandeja_v7.3mf", "PK")}, ["vulcan/model"])
    add("b40-datos", {"path": file("sensores.csv", "fecha,temperatura,humedad\n2026-12-01,18.2,61\n2026-12-02,17.9,63\n")}, ["nightingale/dataset", "coase/portfolio"])
    return rows
