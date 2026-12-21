"""An app may cut its own texts and say what a change needs."""

from __future__ import annotations

import re

from hoard_link import fam_proposals as fp


def setup(folder):
    files = {"a.css": ".x{color:red}", "b.html": "<p>uno</p><b>dos</b><i>tres</i>"}

    def cut(path, before, after):
        if not path.endswith("b.html/text"):
            return None
        old, new = (re.findall(r"<\w+[^>]*>[^<]*</\w+>", t) for t in (before, after))
        at, out = 0, []
        for left, right in zip(old, new):
            if left != right:
                out.append({"start": at, "end": at + len(left), "after": right, "label": "Etiqueta " + left[1]})
            at += len(left)
        return out

    def needs(change, waiting):
        return [c["id"] for c in waiting if c["path"].startswith("files/a.css") and "class=" in str(change["after"])]

    p = fp.Proposals(folder, app="site", ctx=lambda: files, emit=lambda *_a: None)
    p.kind("site", load=lambda f, _id: {"files": [{"id": k, "text": f[k]} for k in sorted(f)]},
           apply=lambda f, ref, value: f.__setitem__(ref.parts[1], value), split=cut, needs=needs)
    return p, files


def test_the_app_cuts_by_element_and_keeps_what_a_change_needs(tmp_path):
    p, files = setup(tmp_path)
    pid = p.open("hoard://site/site/1", "Más claro")["id"]
    p.add(pid, [{"path": "files/a.css/text", "after": ".x{color:red}.y{color:blue}"},
                {"path": "files/b.html/text", "after": '<p>uno</p><b class="y">dos</b><i>TRES</i>', "reason": "Se lee mejor"}])
    css, bold, italic = p.get(pid)["changes"]
    assert (bold["before"], bold["label"], bold["reason"]) == ("<b>dos</b>", "Etiqueta b", "Se lee mejor")
    assert bold["depends_on"] == [css["id"]] and italic["depends_on"] == []
    done = p.decide(pid, keep=[bold["n"]], discard=[italic["n"]])
    assert done["also_kept"] == [css["id"]] and done["failed"] == []
    assert files == {"a.css": ".x{color:red}.y{color:blue}", "b.html": '<p>uno</p><b class="y">dos</b><i>tres</i>'}
    p.undo(pid, [bold["n"]])
    assert files["b.html"] == "<p>uno</p><b>dos</b><i>tres</i>"
