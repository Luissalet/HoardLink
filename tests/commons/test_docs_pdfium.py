"""PDFium takes one call at a time: several threads that draw pages at once must neither fail nor take the process down."""

import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("pypdfium2")

DRAW = """
import io, sys, threading
sys.path.insert(0, sys.argv[1])
from hoard_link.docs.pdfium import pdfium
lib = pdfium()
assert pdfium() is lib
import pypdfium2                                       # whoever imports it by itself takes turns too
assert pypdfium2.raw.FPDF_LoadPage.__closure__
made = pypdfium2.PdfDocument.new()
for _ in range(3):
    made.new_page(300, 400)
out = io.BytesIO(); made.save(out); made.close()
data, wrong = out.getvalue(), []
def draw():
    try:
        for _ in range(20):
            doc = pypdfium2.PdfDocument(data)
            for i in range(len(doc)):
                page = doc[i]; page.render(scale=0.3); page.get_textpage().close(); page.close()
            doc.close()
    except Exception as error:
        wrong.append(repr(error))
threads = [threading.Thread(target=draw) for _ in range(12)]
[t.start() for t in threads]; [t.join() for t in threads]
print("wrong", wrong)
"""


def test_many_threads_draw_pages_at_once():
    run = subprocess.run([sys.executable, "-c", DRAW, str(Path(__file__).parents[2])], capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stderr[-600:]
    assert run.stdout.strip() == "wrong []"
