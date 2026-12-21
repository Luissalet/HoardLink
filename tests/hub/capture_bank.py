"""Sixty invented things a person throws at the capture door, with the place each one belongs to.

``build(folder)`` draws the papers, screenshots and photos (Pillow), writes the files and returns the cases. ``PAGES`` is what
the web addresses answer, so nothing goes out. Names, shops, numbers and addresses are made up.

``to``: the places that are right for it, the best first (``app/kind``). ``also``: the second thing the same entry gives.
``ask``: nobody could tell without asking; what counts is that the question offers one of ``to``. ``facts``: what has to be read.
"""

from __future__ import annotations

import json
import random
import struct
import zipfile
from pathlib import Path

TODAY = "2026-12-22"

FONTS = {"sans": "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "bold": "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
         "mono": "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", "serif": "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
         "hand": "/usr/share/fonts/opentype/urw-base35/Z003-MediumItalic.otf"}


def _font(name: str, size: int):
    from PIL import ImageFont
    try:
        return ImageFont.truetype(FONTS[name], size)
    except OSError:
        return ImageFont.load_default(size)


def paper(path: Path, text: str, *, width: int = 1240, font: str = "sans", size: int = 26, photo: bool = True, seed: int = 1, table: bool = False) -> Path:
    """A printed paper: flat (a scan) or photographed on a table, a little turned, with a shadow and noise."""
    from PIL import Image, ImageDraw, ImageFilter
    rng, lines = random.Random(seed), text.strip("\n").split("\n")
    step = int(size * 1.55)
    height = max(int(width * (0.6 if width < 900 else 1.2)), step * (len(lines) + 5))
    page = Image.new("RGB", (width, height), (250, 249, 245))
    draw, y = ImageDraw.Draw(page), int(step * 2)
    for line in lines:
        big, body = line.startswith("# "), line.removeprefix("# ")
        f = _font("bold" if big and font != "hand" else font, int(size * 1.35) if big else size)
        left, _, right = body.partition("\t")
        draw.text((int(width * 0.07), y), left, font=f, fill=(32, 32, 36))
        if right:
            draw.text((int(width * 0.93) - draw.textlength(right, font=f), y), right, font=f, fill=(32, 32, 36))
        y += int(step * 1.25) if big else step
    if photo:
        back = Image.new("RGB", (int(width * 1.18), int(height * 1.12)), (112 + rng.randrange(40), 88 + rng.randrange(30), 66))
        turned = page.rotate(rng.uniform(-3.2, 3.2), expand=True, fillcolor=back.getpixel((0, 0)), resample=Image.Resampling.BICUBIC)
        back.paste(turned, ((back.width - turned.width) // 2, (back.height - turned.height) // 2))
        shade = Image.linear_gradient("L").resize(back.size).point(lambda v: 150 + v * 105 // 255)
        page = Image.composite(back, Image.new("RGB", back.size, (18, 18, 20)), shade)
        noise = Image.effect_noise(page.size, 26).convert("RGB")
        page = Image.blend(page, noise, 0.07).filter(ImageFilter.GaussianBlur(0.7))
    exif = Image.Exif()
    if photo:
        exif[0x010F], exif[0x0110], exif[0x0132] = "Camara", "Telefono 5", "2026:12:21 18:20:11"
    page.save(path, quality=78, exif=exif) if path.suffix == ".jpg" else page.save(path)
    return path


def scan_pdf(path: Path, text: str, **kw) -> Path:
    from PIL import Image
    shot = paper(path.with_suffix(".png"), text, photo=False, **kw)
    Image.open(shot).convert("RGB").save(path, "PDF", resolution=150)
    shot.unlink()
    return path


def text_pdf(path: Path, text: str) -> Path:
    """A one-page PDF with a text layer, written by hand."""
    lines = text.strip("\n").split("\n")
    esc = lambda s: s.replace("\t", "      ").removeprefix("# ").replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    body = ("BT /F1 10 Tf 50 800 Td 14 TL " + " ".join(f"({esc(x)}) Tj T*" for x in lines) + " ET").encode("cp1252", "replace")
    objs = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
            b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
            b"<</Length " + str(len(body)).encode() + b">>stream\n" + body + b"\nendstream",
            b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Encoding/WinAnsiEncoding>>"]
    out, at = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        at.append(len(out))
        out += f"{i} 0 obj".encode() + o + b"endobj\n"
    ref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{a:010d} 00000 n \n".encode() for a in at)
    out += f"trailer<</Size {len(objs) + 1}/Root 1 0 R>>\nstartxref\n{ref}\n%%EOF".encode()
    path.write_bytes(out)
    return path


def docx(path: Path, text: str) -> Path:
    from xml.sax.saxutils import escape
    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    paras = "".join(f"<w:p><w:r><w:t xml:space=\"preserve\">{escape(x.removeprefix('# '))}</w:t></w:r></w:p>" for x in text.strip("\n").split("\n"))
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr("_rels/.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml", f'<?xml version="1.0"?><w:document {ns}><w:body>{paras}</w:body></w:document>')
    return path


def epub(path: Path, title: str) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="c.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        z.writestr("c.opf", f'<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{title}</dc:title></metadata><manifest><item id="a" href="a.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="a"/></spine></package>')
        z.writestr("a.xhtml", f"<html xmlns='http://www.w3.org/1999/xhtml'><body><h1>{title}</h1><p>{'El faro llevaba cuarenta años sin farero. ' * 60}</p></body></html>")
    return path


def screen(path: Path, lines: list[str], *, size=(1080, 2340), dark: bool = False, head: str = "") -> Path:
    """A screenshot: exact screen size, a status bar and flat blocks; no camera data."""
    from PIL import Image, ImageDraw
    back, ink, block = ((24, 24, 27), (232, 232, 232), (44, 44, 50)) if dark else ((255, 255, 255), (28, 28, 30), (238, 240, 244))
    img = Image.new("RGB", size, back)
    d, tall = ImageDraw.Draw(img), size[1] > size[0]
    s = 40 if tall else 24
    d.text((50, 24), "18:42" if tall else "Archivo   Editar   Ver", font=_font("sans", int(s * 0.8)), fill=ink)
    if tall:
        d.text((size[0] - 190, 24), "5G  81%", font=_font("sans", int(s * 0.8)), fill=ink)
    y = int(s * 3)
    if head:
        d.rectangle((0, y, size[0], y + s * 3), fill=block)
        d.text((50, y + s), head, font=_font("bold", s), fill=ink)
        y += s * 4
    for line in lines:
        if line == "---":
            d.rectangle((40, y + s // 2, size[0] - 40, y + s * 9), fill=block)
            y += s * 10
            continue
        d.text((50, y), line, font=_font("sans", s), fill=ink)
        y += int(s * 1.7)
    img.save(path)
    return path


def scene(path: Path, kind: str, *, gps: bool = False, seed: int = 3) -> Path:
    """A photo without words: a thing on a table, a landscape, people far away."""
    from PIL import Image, ImageDraw, ImageFilter
    rng, w, h = random.Random(seed), 1600, 1200
    img = Image.new("RGB", (w, h), (150, 120, 92))
    d = ImageDraw.Draw(img)
    if kind == "object":
        for i in range(0, h, 60):
            d.rectangle((0, i, w, i + 57), fill=(146 + rng.randrange(16), 116 + rng.randrange(12), 86))
        d.rounded_rectangle((420, 380, 1080, 560), 60, fill=(206, 98, 30))
        d.polygon([(560, 540), (760, 540), (820, 930), (640, 930)], fill=(44, 46, 50))
        d.rectangle((1080, 440, 1290, 490), fill=(170, 172, 176))
        d.ellipse((600, 900, 900, 1010), fill=(30, 31, 34))
    else:
        for y in range(h):
            t = y / h
            d.line((0, y, w, y), fill=(int(120 + 90 * t), int(160 + 40 * t), int(214 - 70 * t)))
        d.polygon([(0, 720), (380, 420), (760, 700), (1100, 380), (1600, 690), (1600, 1200), (0, 1200)], fill=(74, 96, 84))
        if kind == "people":
            for x in range(420, 1200, 170):
                d.ellipse((x, 640, x + 70, 715), fill=(214, 172, 140))
                d.rounded_rectangle((x - 25, 715, x + 95, 960), 30, fill=(rng.randrange(60, 220), rng.randrange(60, 180), rng.randrange(60, 200)))
    img = Image.blend(img, Image.effect_noise(img.size, 40).convert("RGB"), 0.08).filter(ImageFilter.GaussianBlur(1.1))
    exif = Image.Exif()
    exif[0x010F], exif[0x0110], exif[0x0132] = "Camara", "Telefono 5", "2026:08:14 19:42:10"
    if gps:
        exif[0x8825] = {1: "N", 2: (42.0, 26.0, 11.0), 3: "W", 4: (8.0, 52.0, 30.0)}
    img.save(path, quality=84, exif=exif)
    return path


def stl(path: Path) -> Path:
    tris = [((0, 0, 0), (20, 0, 0), (0, 20, 0)), ((0, 0, 0), (0, 20, 0), (0, 0, 20)), ((0, 0, 0), (0, 0, 20), (20, 0, 0)), ((20, 0, 0), (0, 0, 20), (0, 20, 0))]
    path.write_bytes(b"soporte".ljust(80, b" ") + struct.pack("<I", len(tris)) + b"".join(struct.pack("<12fH", 0, 0, 0, *sum(t, ()), 0) for t in tris))
    return path


def html(title: str, body: str = "", *, og: str = "article", ld=None, site: str = "", desc: str = "", price: str = "") -> str:
    head = f'<title>{title}</title><meta property="og:title" content="{title}"><meta property="og:type" content="{og}">'
    head += f'<meta property="og:site_name" content="{site}">' if site else ""
    head += f'<meta name="description" content="{desc}">' if desc else ""
    head += f'<meta property="product:price:amount" content="{price}"><meta property="product:price:currency" content="EUR">' if price else ""
    head += f'<script type="application/ld+json">{json.dumps(ld, ensure_ascii=False)}</script>' if ld else ""
    return f"<!doctype html><html lang='es'><head><meta charset='utf-8'>{head}</head><body>{body}</body></html>"


PAGES = {
    "https://diariodelnorte.example/cultura/faros-que-se-apagan": html("Los faros que se apagan", "<article><h1>Los faros que se apagan</h1>" + "<p>La costa pierde cada año dos torres habitadas y nadie las sustituye por otra cosa que una bombilla.</p>" * 14 + "</article>",
                                                                        site="Diario del Norte", ld={"@type": "NewsArticle", "headline": "Los faros que se apagan", "datePublished": "2026-12-03"}),
    "https://cocinadeabuela.example/lentejas-con-calabaza": html("Lentejas con calabaza", "<h1>Lentejas con calabaza</h1>", ld={"@context": "https://schema.org", "@type": "Recipe", "name": "Lentejas con calabaza", "recipeIngredient": ["300 g de lentejas", "400 g de calabaza", "1 cebolla"], "recipeInstructions": "Cocer cuarenta minutos."}),
    "https://blogdemasas.example/pan-de-centeno": html("Mi pan de centeno", "<h1>Mi pan de centeno</h1><h2>Ingredientes</h2><ul><li>400 g de harina de centeno</li><li>300 ml de agua</li><li>10 g de sal</li></ul><h2>Preparación</h2><p>Mezcla la harina con el agua, amasa diez minutos y hornea a 220 grados una hora.</p>"),
    "https://videos.example/watch?v=k3J9": html("Cómo se restaura un reloj de torre", og="video.other", site="Vídeos"),
    "https://tiendadeherramientas.example/p/lijadora-orbital-300w": html("Lijadora orbital 300 W", "<h1>Lijadora orbital 300 W</h1><span>74,90 €</span><button>Añadir al carrito</button>", og="product", price="74.90", ld={"@type": "Product", "name": "Lijadora orbital 300 W", "offers": {"@type": "Offer", "price": "74.90", "priceCurrency": "EUR"}}),
    "https://codigo.example/faro/luz-automatica": html("faro/luz-automatica: control de una lámpara de faro", "<p>Repositorio. README. Commits. Ramas.</p>", og="object", site="Código", desc="Control de una lámpara de faro en C"),
    "https://juegos.example/app/88120/La_Costa_Oscura": html("La Costa Oscura en Juegos", "<p>Fecha de lanzamiento. Géneros. Logros.</p>", og="website", ld={"@type": "VideoGame", "name": "La Costa Oscura", "gamePlatform": ["PC"]}),
    "https://mapas.example/maps/place/Faro+de+Punta+Gris/@43.41,-8.62,15z": html("Faro de Punta Gris", og="website", desc="Mapa"),
    "https://modelos3d.example/model/55120-soporte-de-lampara": html("Soporte de lámpara, modelo STL para imprimir en 3D", "<p>Descargar STL. Ajustes de impresión. Relleno 15%.</p>", og="website", site="Modelos 3D"),
    "https://entradas.example/evento/concierto-de-invierno": html("Concierto de invierno", "<h1>Concierto de invierno</h1>", ld={"@type": "MusicEvent", "name": "Concierto de invierno", "startDate": "2027-01-23T20:00:00+01:00", "location": {"@type": "Place", "name": "Teatro Viejo"}}),
    "https://universidad.example/docs/guia-de-mareas.pdf": "",
}

RECEIPT_WASHER = """# ELECTRO SALINAS S.L.
C/ del Puerto 14, 15001 A Coruña
NIF B15000000
Factura simplificada nº 2026/4471\tFecha: 19/12/2026

Lavadora Norvik LX820 8 kg blanca\t449,00 €
Nº de serie: NVK82093311
Transporte e instalación\t29,00 €
Base imponible\t395,04 €
IVA 21%\t82,96 €
# TOTAL\t478,00 €
Pagado con tarjeta **** 4410

Garantía legal de 3 años desde la fecha de compra.
Conserve este documento: es su justificante de garantía."""

BILL_POWER = """# LUZ DEL NORTE COMERCIALIZADORA
Factura de electricidad
Nº factura: LN-2026-118204\tFecha de emisión: 18/12/2026
Titular: Elvira Campos
Periodo de facturación: 14/11/2026 a 14/12/2026
Potencia contratada 4,6 kW\t21,18 €
Energía consumida 312 kWh\t47,10 €
Impuesto eléctrico\t3,14 €
IVA\t15,00 €
# TOTAL A PAGAR\t86,42 €
Fecha de cargo en cuenta: 08/01/2027
Domiciliado en ES00 **** **** 1123"""

BILL_WATER = """# AGUAS DE LA RIBERA
Factura del servicio de agua y saneamiento
Factura nº A-77120\tFecha: 10/12/2026
Consumo del periodo: 14 m3
Total factura\t31,75 €
Fecha límite de pago: 05/01/2027
Puede pagar en cualquier oficina o por domiciliación."""

GROCERY = """# SUPER LA PLAZA
Av. del Mar 3
20/12/2026 19:12   Caja 4
LECHE ENTERA 1L x6\t5,40
PAN DE MOLDE\t1,85
HUEVOS L 12U\t3,10
MANZANA GOLDEN 1,2KG\t2,76
POLLO ENTERO\t6,95
DETERGENTE\t7,20
# TOTAL\t27,26
TARJETA\t27,26
Gracias por su visita"""

FINE = """# AYUNTAMIENTO DE VILLAMAR
Policía Local. Boletín de denuncia nº 0091823
Notificación de sanción de tráfico
Fecha de notificación: 15/12/2026
Hecho denunciado: estacionar en zona de carga y descarga
Matrícula: 0000 BBB
Importe de la sanción: 90,00 €
Importe con reducción del 50%: 45,00 €
Dispone de 20 días naturales para el pago con reducción
o para presentar alegaciones ante este Ayuntamiento."""

TAX = """# AYUNTAMIENTO DE VILLAMAR
Recaudación municipal
Impuesto sobre Bienes Inmuebles (IBI) ejercicio 2026
Referencia catastral 0000000AA0000A0001AA
Cuota\t312,60 €
Plazo de ingreso en periodo voluntario: hasta el 20/01/2027
Transcurrido el plazo se exigirá el recargo de apremio."""

POLICY = """# SEGUROS EL CABO
Póliza de seguro de hogar nº 55-882190
Tomador: Elvira Campos
Condiciones particulares
Vigencia: desde el 01/02/2026 hasta el 01/02/2027
Prima anual: 214,30 €
Renovación automática salvo aviso con un mes de antelación al vencimiento.
Coberturas: agua, robo, responsabilidad civil, incendio."""

LEASE = """CONTRATO DE ARRENDAMIENTO DE VIVIENDA
En Villamar, a 1 de septiembre de 2026
REUNIDOS, de una parte, doña Carmen Oliva como arrendadora, y de otra, don Tomás Rey como arrendatario
EXPONEN que la vivienda sita en la calle Alta 9 se arrienda con las siguientes cláusulas
Primera. La duración del contrato será de un año, prorrogable hasta cinco
Segunda. La renta mensual será de 720 euros, pagaderos en los siete primeros días de cada mes
Tercera. El arrendatario entrega una fianza de 720 euros
Y en prueba de conformidad firman el presente contrato"""

APPOINTMENT = """# CENTRO DE SALUD LA RIBERA
Justificante de cita
Paciente: Tomás Rey
Consulta: Traumatología, planta 2, sala 4
Fecha de la cita: 14/01/2027   Hora: 09:40
Traiga la radiografía y la tarjeta sanitaria.
Si no puede acudir, avise al 900 000 000."""

HAND_RECIPE = """# Bizcocho de limón de la tía
Ingredientes
3 huevos
200 g de azúcar
120 ml de aceite
250 g de harina
1 sobre de levadura
la ralladura de 2 limones
Preparación
Batir los huevos con el azúcar.
Añadir el aceite y la harina.
Hornear 40 minutos a 180 grados."""

CARD = """# Nuria Vidal
Restauradora de muebles
Taller Vidal
Tel. 600 111 222
nuria@tallervidal.example
C/ Hornos 8, Villamar
www.tallervidal.example"""

DRILL_WARRANTY = """# CERTIFICADO DE GARANTÍA
Producto: Taladro percutor Mako TP-650
Número de serie: MK650-0098213
Fecha de compra: 02/12/2026
Establecimiento: Ferretería Montes
Este aparato está garantizado durante 36 meses desde la fecha de compra
contra defectos de fabricación. Conserve la factura."""

PAYSLIP = """# RECIBO DE SALARIOS
Empresa: Talleres Ría S.A.
Trabajador: Tomás Rey
Periodo de liquidación: del 01/11/2026 al 30/11/2026
Salario base\t1.640,00
Complementos\t210,00
Total devengado\t1.850,00
Seguridad Social\t117,48
IRPF 14%\t259,00
# Líquido total a percibir\t1.473,52"""

DENTIST = """# CLÍNICA DENTAL PUERTO
Factura 2026-0912
Fecha: 11/12/2026
Paciente: Elvira Campos
Empaste pieza 26\t65,00 €
Limpieza\t45,00 €
Exento de IVA
# Total\t110,00 €
Pagado en efectivo"""

FUEL = """# ESTACIÓN DE SERVICIO KM 12
Factura simplificada 88213
21/12/2026 08:14
Gasóleo A   38,20 L x 1,459
# TOTAL\t55,73 EUR
Pago con tarjeta
Matrícula 0000 BBB"""

SHIP_MAIL = """Asunto: Tu pedido 40-118822 está en camino

Hola Tomás:
Tu paquete con «Lámpara de pie nórdica» ha salido de nuestro almacén.
Transportista: Correos
Número de seguimiento: PQ4F7B0412345670128008A
Entrega estimada: jueves 24 de diciembre
Gracias por comprar en Casa Lumen"""

FLIGHT = """Confirmación de reserva. Localizador: K7QX2M
Vuelo VT 3140
Salida: Santiago (SCQ) 27/12/2026 07:15
Llegada: Lisboa (LIS) 27/12/2026 07:25
Pasajero: REY/TOMAS   Asiento 14A
Equipaje de mano incluido. La facturación abre 24 horas antes."""

HOTEL = """Your booking is confirmed
Hotel Baixa Mar, Rua do Sol 22, Lisbon
Check-in: Sunday, December 27, 2026 (from 15:00)
Check-out: Wednesday, December 30, 2026 (until 11:00)
2 adults, 1 double room, breakfast included
Total price: € 312.00
Booking number: 4418820931. Free cancellation until December 24."""

RECIPE_TEXT = """Crema de puerros

Para 4 personas
- 3 puerros
- 2 patatas medianas
- 1 l de caldo de verduras
- 50 g de mantequilla
- sal y pimienta

Sofríe los puerros en la mantequilla diez minutos. Añade las patatas y el caldo, cuece veinte minutos y tritura."""

ICS = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//ejemplo//ES
BEGIN:VEVENT
UID:reunion-vecinos-1@example
DTSTART:20270112T190000
DTEND:20270112T200000
SUMMARY:Junta de vecinos
LOCATION:Portal 9
END:VEVENT
END:VCALENDAR
"""

VCF = """BEGIN:VCARD
VERSION:3.0
FN:Andrés Lago
ORG:Carpintería Lago
TEL;TYPE=CELL:600333444
EMAIL:andres@lago.example
END:VCARD
"""

BANK = """Fecha;Fecha valor;Concepto;Importe;Saldo
01/12/2026;01/12/2026;NOMINA TALLERES RIA;1473,52;2210,40
03/12/2026;03/12/2026;RECIBO ALQUILER;-720,00;1490,40
09/12/2026;09/12/2026;SUPER LA PLAZA;-41,15;1449,25
"""

GPX = """<?xml version="1.0"?><gpx version="1.1" creator="ejemplo" xmlns="http://www.topografix.com/GPX/1/1"><trk><name>Ruta de los faros</name><trkseg>
<trkpt lat="43.30" lon="-8.60"><ele>12</ele></trkpt><trkpt lat="43.31" lon="-8.61"><ele>40</ele></trkpt><trkpt lat="43.33" lon="-8.62"><ele>22</ele></trkpt></trkseg></trk></gpx>"""

CARDS = """anverso;reverso
abrigar;to shelter
el faro;the lighthouse
la marea;the tide
"""


def build(folder: Path) -> list[dict]:
    d = Path(folder)
    d.mkdir(parents=True, exist_ok=True)

    def note(name: str, text: str) -> Path:
        (d / name).write_text(text, encoding="utf-8")
        return d / name
    rows: list[dict] = []

    def add(id_: str, given: dict, to: list[str], *, also=None, ask: bool = False, facts=None) -> None:
        rows.append({"id": id_, "given": {k: str(v) if isinstance(v, Path) else v for k, v in given.items()}, "to": to, "also": also or [], "ask": ask, "facts": facts or {}})

    K, HOME, TX, REC, TICKET, SHOP, AG = "kafka/document", "homehoard/item", "ledger/tx", "cookhoard/recipe", "cookhoard/ticket", "cookhoard/shopping", "people/reminder"
    # photos and scans of papers
    add("p01-luz-foto", {"path": paper(d / "IMG_2011.jpg", BILL_POWER, seed=11)}, [K], also=[TX], facts={"amount": 86.42, "due": "2027-01-08"})
    add("p02-agua-pdf", {"path": text_pdf(d / "factura_agua.pdf", BILL_WATER)}, [K], also=[TX], facts={"amount": 31.75, "due": "2027-01-05"})
    add("p03-lavadora-recibo", {"path": paper(d / "IMG_2012.jpg", RECEIPT_WASHER, seed=12)}, [K], also=[HOME, TX], facts={"amount": 478.0, "date": "2026-12-19", "item": "lavadora"})
    add("p04-ticket-super", {"path": paper(d / "IMG_2013.jpg", GROCERY, width=620, font="mono", size=25, seed=13)}, [TICKET], also=[TX], facts={"amount": 27.26})
    add("p05-multa", {"path": paper(d / "IMG_2014.jpg", FINE, seed=14)}, [K])
    add("p06-ibi", {"path": text_pdf(d / "carta.pdf", TAX)}, [K], facts={"amount": 312.60, "due": "2027-01-20"})
    add("p07-poliza", {"path": text_pdf(d / "documento(3).pdf", POLICY)}, [K])
    add("p08-contrato", {"path": docx(d / "contrato_final.docx", LEASE)}, [K])
    add("p09-cita-medica", {"path": paper(d / "IMG_2015.jpg", APPOINTMENT, seed=15)}, [K, AG], also=[AG], facts={"due": "2027-01-14"})
    add("p10-receta-mano", {"path": paper(d / "IMG_2016.jpg", HAND_RECIPE, font="hand", size=40, seed=16)}, [REC, "cookhoard/recipe-draft"])
    add("p11-tarjeta", {"path": paper(d / "IMG_2017.jpg", CARD, width=900, size=34, seed=17)}, ["people/person"], facts={"name": "nuria vidal"})
    add("p12-garantia-taladro", {"path": text_pdf(d / "garantia.pdf", DRILL_WARRANTY)}, [K], also=[HOME], facts={"item": "taladro"})
    add("p13-nomina", {"path": text_pdf(d / "nov26.pdf", PAYSLIP)}, [K])
    add("p14-dentista-escaneo", {"path": scan_pdf(d / "scan0007.pdf", DENTIST, seed=18)}, [K], also=[TX], facts={"amount": 110.0})
    add("p15-gasolina", {"path": paper(d / "IMG_2018.jpg", FUEL, width=640, font="mono", size=26, seed=19)}, [K, TX], also=[TX, K], facts={"amount": 55.73})
    # screenshots
    add("s16-envio", {"path": screen(d / "Screenshot_20261221-184210.png", ["Tu paquete está en camino", "Pedido 40-118822", "Correos", "Número de seguimiento", "PQ4F7B0412345670128008A", "Llega el jueves 24 de diciembre", "---", "Ver detalles del envío"], head="Casa Lumen")}, ["hermes/shipment"])
    add("s17-producto", {"path": screen(d / "Screenshot_20261221-184512.png", ["---", "---", "Cafetera de goteo Brisa 1,2 L", "4,4 de 5   318 valoraciones", "39,99 €", "Envío gratis el lunes", "Añadir al carrito", "Comprar ya"], head="Tienda")}, ["hermes/watcher", "links/link", "baird/capture"], ask=True)
    add("s18-error", {"path": screen(d / "Captura de pantalla 2026-12-20 113322.png", ["Error 0x80070005", "No se pudo guardar el proyecto.", "Acceso denegado a la carpeta de salida", "Aceptar        Detalles"], size=(1920, 1080), dark=True)}, ["baird/capture"])
    add("s19-quedada", {"path": screen(d / "Screenshot_20261220-210001.png", ["Quedamos el sábado 26 a las 21:00", "en el Bar Ancla?", "Vale, reservo yo mesa para cuatro", "Perfecto, nos vemos allí"], dark=True, head="Andrés Lago")}, [AG], facts={"due": "2026-12-26"})
    add("s20-receta", {"path": screen(d / "Screenshot_20261219-130512.png", ["Tortitas de avena", "Ingredientes", "2 huevos", "100 g de copos de avena", "150 ml de leche", "1 plátano", "Elaboración", "1. Tritura todo.", "2. Cocina a fuego medio", "dos minutos por cada lado."], head="Recetas")}, [REC, "cookhoard/recipe-draft"])
    add("s21-juego", {"path": screen(d / "2026-12-19_00-12-44.png", ["---", "---", "Vida 82   Munición 14"], size=(2560, 1440), dark=True)}, ["baird/capture"])
    # photos without words
    add("f22-objeto", {"path": scene(d / "IMG_2020.jpg", "object")}, [HOME, "daguerre/photo"], ask=True)
    add("f23-paisaje", {"path": scene(d / "IMG_1420.jpg", "land", gps=True)}, ["daguerre/photo"])
    add("f24-caja", {"path": paper(d / "IMG_2021.jpg", "# CAJA 3\nCables HDMI y cargadores viejos", width=1100, font="hand", size=70, seed=21)}, [HOME, "homehoard/container", "mopple/note"], ask=True)
    add("f25-gente", {"path": scene(d / "IMG_1433.jpg", "people", gps=True, seed=9)}, ["daguerre/photo"])
    # web addresses
    url = list(PAGES)
    add("u26-noticia", {"url": url[0]}, ["links/link"])
    add("u27-receta", {"url": url[1]}, [REC, "cookhoard/recipe-draft"])
    add("u28-receta-sin-datos", {"text": url[2]}, [REC, "cookhoard/recipe-draft"])
    add("u29-video", {"url": url[3]}, ["links/link"])
    add("u30-producto", {"url": url[4]}, ["hermes/watcher", "links/link"], ask=True)
    add("u31-seguimiento", {"url": "https://www.correos.es/es/es/herramientas/localizador/envios/detalle?tracking-number=PQ4F7B0412345670128008A"}, ["hermes/shipment"])
    add("u32-repositorio", {"url": url[5]}, ["links/link"])
    add("u33-juego", {"url": url[6]}, ["gamerhoard/game"])
    add("u34-mapa", {"text": "mira este sitio " + url[7]}, ["links/link", "daguerre/place"])
    add("u35-pdf", {"url": url[10]}, ["links/link", "mopple/document"])
    add("u36-modelo3d", {"url": url[8]}, ["links/link"])
    add("u37-concierto", {"url": url[9]}, [AG, "links/link"], also=["links/link", AG], facts={"due": "2027-01-23"})
    # sentences
    add("t38-escena", {"text": "Escena: Inés encuentra la carta detrás del espejo y decide mentirle a su hermano"}, ["writer/note"])
    add("t39-capitulo", {"text": "para el capítulo 7, que la tormenta empiece antes de la boda y nadie quiera decirlo"}, ["writer/note"])
    add("t40-compra", {"text": "comprar leche, huevos y papel de cocina"}, [SHOP])
    add("t41-lista", {"text": "tomates\naceite de oliva\n2 barras de pan\nyogures\ncafé"}, [SHOP])
    add("t42-llamar", {"text": "Recuérdame llamar al fontanero el jueves por la tarde"}, [AG], facts={"due": "2026-12-24"})
    add("t43-dentista", {"text": "mañana a las 10:30 dentista"}, [AG], facts={"due": "2026-12-23"})
    add("t44-contacto", {"text": "Marta Ruiz, electricista, 612 345 678, marta.ruiz@correo.example"}, ["people/person"], facts={"name": "marta ruiz"})
    add("t45-correo-envio", {"text": SHIP_MAIL}, ["hermes/shipment"])
    add("t46-vuelo", {"text": FLIGHT}, ["hermes/segment"])
    add("t47-hotel", {"text": HOTEL}, ["hermes/segment"])
    add("t48-taxi", {"text": "he pagado 23,50 del taxi al aeropuerto"}, [TX], facts={"amount": 23.5})
    add("t49-receta", {"text": RECIPE_TEXT}, [REC, "cookhoard/recipe-draft"])
    add("t50-dato", {"text": "la llave de paso del agua de la casa de la playa está detrás del cuadro de la entrada"}, ["mopple/note", HOME])
    add("t51-taladro", {"text": "el taladro lo he dejado en el armario del pasillo, balda de arriba"}, [HOME, "mopple/note"])
    add("t52-cita-libro", {"text": "«Nadie enciende una luz para esconderla del mar.» Cuaderno del farero, p. 41"}, ["mopple/note", "links/highlight"])
    add("t53-devolver", {"text": "devolverle a Pablo el libro antes del 15 de enero"}, [AG, "people/commitment"], facts={"due": "2027-01-15"})
    add("t54-suelta", {"text": "azul petróleo"}, ["mopple/note", "writer/note"], ask=True)
    # files
    add("a55-calendario", {"path": note("invite.ics", ICS)}, [AG, "kafka/deadline"])
    add("a56-vcard", {"path": note("andres.vcf", VCF)}, ["people/person"])
    add("a57-pieza", {"path": stl(d / "soporte_v2.stl")}, ["vulcan/model"])
    add("a58-libro", {"path": epub(d / "el-ultimo-farero.epub", "El último farero")}, ["mopple/document"])
    add("a59-extracto", {"path": note("movimientos_dic.csv", BANK)}, ["ledger/account"])
    add("a60-tarjetas", {"path": note("vocabulario.csv", CARDS)}, ["hypatia/subject"])
    return rows


if __name__ == "__main__":
    import sys
    print(len(build(Path(sys.argv[1]))))
