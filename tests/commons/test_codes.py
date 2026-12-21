"""Printed codes: what is drawn is what a reader gets back."""
import pytest

from hoard_link import codes

LINK = "https://desktop-abc1234.tail12ab34.ts.net:5196"


def picture(matrix):
    return "\n".join("".join("#" if cell else "." for cell in row) for row in matrix)


def test_known_symbols_do_not_move():
    # Checked once with two independent readers; a printed label has to stay the same for ever.
    assert picture(codes.datamatrix_matrix("123456")) == "\n".join((
        "#.#.#.#.#.", "##..#.##.#", "##.....#..", "##...###.#", "##....#...",
        "#.....####", "###.##....", "####.##..#", "#..###.#..", "##########"))
    qr = codes.qr_matrix("HOARD", "M", boost=False)
    assert len(qr) == 21 and all(qr[6][i] == (i % 2 == 0) for i in range(8, 13))


def test_every_symbol_reads_back():
    zxing = pytest.importorskip("zxingcpp")
    numpy = pytest.importorskip("numpy")
    texts = ["7KQ2M", "0123456789", codes.label_link(LINK, "7KQ2M"), "Cajón de los cables: 3 · ñ".replace("·", "-"), "x" * 90]
    for text in texts:
        for make, form in ((codes.qr_matrix, "QRCode"), (codes.datamatrix_matrix, "DataMatrix"),
                           (lambda t: codes.datamatrix_matrix(t, shape="any"), "DataMatrix")):
            tile = numpy.pad(~numpy.array(make(text), bool), 4, constant_values=True)
            image = numpy.kron(tile, numpy.ones((5, 5), bool)).astype("uint8") * 255
            found = zxing.read_barcodes(image, formats=getattr(zxing.BarcodeFormat, form))
            assert [f.text for f in found] == [text]


def test_a_code_typed_by_hand():
    known = set()
    for _ in range(200):
        known.add(codes.mint(known.__contains__))
    code = min(c for c in known if "0" in c or "1" in c)
    assert codes.clean_code(f" {code[:2].lower()}-{code[2:].lower()} ".replace("0", "o").replace("1", "l")) == code
    for i, char in enumerate(code):                  # one wrong character is never another label
        assert not any(codes.clean_code(code[:i] + other + code[i + 1:]) for other in codes.ALPHABET if other != char)
    assert codes.code_of(codes.label_link(LINK, code)) == codes.code_of(f"http://192.168.1.20:8196/t/{code.lower()}?a=1") == code
    assert codes.code_of("https://example.com/things") == ""


def test_the_space_decides_the_symbol():
    link = codes.label_link(LINK, "7KQ2M")
    large, tiny = codes.fit_code(link, "7KQ2M", 30, 30, 0.8), codes.fit_code(link, "7KQ2M", 14, 14, 0.8)
    assert (large["kind"], large["opens"], large["cols"]) == ("qr", True, 29) and large["module_mm"] >= 0.8
    assert (tiny["kind"], tiny["opens"], tiny["text"]) == ("datamatrix", False, "7KQ2M")
    with pytest.raises(codes.CodeError, match="at least"):
        codes.fit_code(link, "7KQ2M", 6, 6, 0.8)


def test_rectangles_cover_exactly_the_dark_modules():
    matrix = codes.qr_matrix("https://hoard.local/t/7KQ2M")
    painted = [[0] * len(matrix) for _ in matrix]
    for x, y, w, h in codes.runs(matrix):
        for row in painted[y:y + h]:
            for i in range(x, x + w):
                row[i] += 1
    assert painted == [[int(cell) for cell in row] for row in matrix]
    assert codes.svg(matrix, title="Cajón <1>").startswith("<svg")
