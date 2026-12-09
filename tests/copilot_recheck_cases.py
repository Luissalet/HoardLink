"""The one ``recheck`` table every copilot relay is tested against (FastAPI, standard library and Node).

Each case is the query string of ``GET /api/copilot/info`` and whether it asks for a recheck. Every case answers 200:
an empty or unknown value is a plain read, never a validation error, and the last of repeated values decides."""

RECHECK_CASES = (
    ("", False),
    ("?recheck", False),
    ("?recheck=", False),
    ("?recheck=invalid", False),
    ("?recheck=0", False),
    ("?recheck=false", False),
    ("?recheck=OFF", False),
    ("?recheck=no", False),
    ("?recheck=y", False),
    ("?recheck=t", False),
    ("?recheck=%20true", False),
    ("?recheck=1&recheck=", False),
    ("?recheck=1", True),
    ("?recheck=true", True),
    ("?recheck=TRUE", True),
    ("?recheck=Yes", True),
    ("?recheck=on", True),
    ("?recheck=On", True),
    ("?recheck=0&recheck=TRUE", True),
)

RECHECK_IDS = [query or "absent" for query, _ in RECHECK_CASES]
