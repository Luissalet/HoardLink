"""Known trace vocabulary. This module never queries the network or loads a model."""

from .. import trace
from ..service_contracts import SERVICES, VOICE_ALIASES, service_owners
from .stream_trace import GATEWAY_LABELS


UNKNOWN = "unknown"
_STAGE_NAMES = frozenset(trace.LABELS) - {"call", "stage"}
# Vitruvius emits these bounded stages with the original v1 wire labels.
_VITRUVIUS_VOICE_STAGES = frozenset({
    "voice.turn",
    "voice.cut",
    "voice.upload",
    "voice.transcribe",
    "voice.transcribe_reserve",
    "voice.understand",
    "voice.local_understand",
    "voice.speak",
    "voice.cache",
    "voice.execute",
})
_MODELS = frozenset({
    "tiny", "base", "small", "medium", "large-v1", "large-v2", "large-v3", "large-v3-turbo",
    "whisper", "whistle", "qwen3-tts-0.6b", "qwen3-tts", "voxcpm2",
})
_ENGINES = frozenset({"faster-whisper", "whisper", "whistle", "qwen3-tts", "voxcpm2", "tone-double"})


def canonical_app(app: str) -> str:
    ident = app.casefold()
    return VOICE_ALIASES.get(ident, ident)


def _service_tools():
    tools = {}
    for key, _owner, names in SERVICES:
        tools.setdefault(key, set()).update(names)
        for owner in service_owners(key):
            tools.setdefault(canonical_app(owner), set()).update(names)
    return {app: frozenset(names) for app, names in tools.items()}


_SERVICE_TOOLS = _service_tools()


def _identifiers(value):
    return frozenset(item for item in value if trace.is_name(item)) if isinstance(value, list) else frozenset()


class TraceCatalog:
    def __init__(self, settings, app_tools=None):
        config = settings.get("catalog")
        config = config if isinstance(config, dict) else {}
        self._models = _MODELS | _identifiers(config.get("models"))
        self._engines = _ENGINES | _identifiers(config.get("engines"))
        self._app_tools = app_tools

    def _tools(self, app):
        declared = self._app_tools(app) if self._app_tools is not None else ()
        built_in = _SERVICE_TOOLS.get(app)
        if declared is None and built_in is None and app not in ("hub", "ui"):
            return None
        return (built_in or frozenset()) | frozenset(declared or ())

    def normalize(self, span, *, hub_origin=False):
        caller = canonical_app(span["caller"])
        callee = canonical_app(span["callee"])
        tools = self._tools(callee)
        operation = span["operation"]
        voice_stage = caller == "vitruvius" and operation in _VITRUVIUS_VOICE_STAGES
        is_stage = span["label_en"] != trace.LABELS["call"][1] and (operation in _STAGE_NAMES or voice_stage)
        gateway = hub_origin and GATEWAY_LABELS.get(operation) == (span["label_es"], span["label_en"])
        if not is_stage and not gateway and operation not in (tools or ()):
            operation = UNKNOWN
        detail = dict(span["detail"])
        if "gpu" in detail:
            detail["gpu"] = int(detail["gpu"])
        for key, known in (("model", self._models), ("engine", self._engines)):
            if key in detail and detail[key] not in known:
                detail[key] = UNKNOWN
        return {**span, "caller": caller if self._tools(caller) is not None else UNKNOWN,
                "callee": callee if tools is not None else UNKNOWN, "operation": operation, "detail": detail}
