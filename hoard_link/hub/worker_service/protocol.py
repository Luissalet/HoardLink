"""Versioned, one-request protocol for the local worker service."""

from __future__ import annotations

import json
import re
from secrets import token_hex

VERSION = "hoard-agora-worker/1"
FRAME_LIMIT = 4096
ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,95}\Z")
REQUEST_ID = re.compile(r"[0-9a-f]{32}\Z")
CHALLENGE = re.compile(r"[0-9a-f]{64}\Z")
OPERATIONS = {
    "ping": set(),
    "provision_grant": {"installation", "token", "expires"},
    "grant_binding": {"installation"},
    "console_canary": {"installation"},
    "acl_canary": {"installation"},
    "provider_canary": {"installation"},
    "start": {"job_id", "provider", "worktree_id", "input_id"},
    "status": {"job_id", "input_id"},
    "stop": {"job_id", "input_id"},
}


class ProtocolError(OSError):
    """Closed channel or rejected request."""


class RemoteError(ProtocolError):
    """A rejection returned by the verified service over the signed channel."""


def encode(value):
    data = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    if len(data) > FRAME_LIMIT:
        raise ProtocolError("frame_too_large")
    return data


def _unique_fields(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ProtocolError("duplicate_field")
        result[key] = value
    return result


def _invalid_constant(_value):
    raise ProtocolError("invalid_number")


def decode(data):
    if not 0 < len(data) <= FRAME_LIMIT:
        raise ProtocolError("invalid_frame_size")
    try:
        value = json.loads(data.decode(), object_pairs_hook=_unique_fields, parse_constant=_invalid_constant)
    except (UnicodeError, ValueError) as exc:
        raise ProtocolError("invalid_frame") from exc
    if not isinstance(value, dict):
        raise ProtocolError("invalid_frame")
    return value


def validate(request):
    if set(request) != {"id", "operation", "arguments"}:
        raise ProtocolError("invalid_request")
    request_id, action, arguments = request["id"], request["operation"], request["arguments"]
    if not isinstance(request_id, str) or REQUEST_ID.fullmatch(request_id) is None:
        raise ProtocolError("invalid_request_id")
    if (not isinstance(action, str) or action not in OPERATIONS or not isinstance(arguments, dict)
            or set(arguments) != OPERATIONS[action]):
        raise ProtocolError("invalid_operation")
    if not all(isinstance(value, str) and ID.fullmatch(value) is not None for value in arguments.values()):
        raise ProtocolError("invalid_argument")


def signing_input(challenge, request):
    return encode([VERSION, "hub-request", challenge, request])


def serve_request(channel, public_key, dispatch):
    """Issue a fresh challenge and verify the entire request before dispatch."""
    from cryptography.exceptions import InvalidSignature

    challenge = token_hex(32)
    channel.send(encode({"version": VERSION, "challenge": challenge}))
    try:
        envelope = decode(channel.receive())
        if set(envelope) != {"request", "signature"} or not isinstance(envelope["request"], dict):
            raise ProtocolError("invalid_envelope")
        request = envelope["request"]
        signature = envelope["signature"]
        if not isinstance(signature, str) or re.fullmatch(r"[0-9a-f]{128}", signature) is None:
            raise ProtocolError("invalid_signature")
        public_key.verify(bytes.fromhex(signature), signing_input(challenge, request))
        validate(request)
        result = dispatch(request)
        channel.send(encode({"ok": True, "id": request["id"], "result": result}))
    except InvalidSignature:
        channel.send(encode({"ok": False, "error": "unauthorised"}))
    except ProtocolError as exc:
        channel.send(encode({"ok": False, "error": str(exc)}))


def receive_challenge(channel):
    greeting = decode(channel.receive())
    challenge = greeting.get("challenge")
    if (set(greeting) != {"version", "challenge"} or greeting["version"] != VERSION
            or not isinstance(challenge, str) or CHALLENGE.fullmatch(challenge) is None):
        raise ProtocolError("invalid_challenge")
    return challenge


def probe_rejected_signature(channel, *, missing):
    # Read and validate the greeting before attempting the invalid signature.
    receive_challenge(channel)
    request = {"id": token_hex(16), "operation": "ping", "arguments": {}}
    channel.send(encode({"request": request, "signature": "" if missing else "0" * 128}))
    response = decode(channel.receive())
    outcome = "invalid_signature" if missing else "unauthorised"
    return response == {"ok": False, "error": outcome}


def call(channel, private_key, operation, arguments, *, request_id=None):
    request = {"id": request_id or token_hex(16), "operation": operation, "arguments": arguments}
    validate(request)
    challenge = receive_challenge(channel)
    signature = private_key.sign(signing_input(challenge, request)).hex()
    channel.send(encode({"request": request, "signature": signature}))
    response = decode(channel.receive())
    if response.get("ok") is False and set(response) == {"ok", "error"}:
        error = response["error"]
        if isinstance(error, str) and re.fullmatch(r"[a-z_]{1,80}", error):
            raise RemoteError(error)
    if response.get("ok") is not True or response.get("id") != request["id"]:
        raise ProtocolError("worker_service_rejected_request")
    if not isinstance(response.get("result"), dict):
        raise ProtocolError("invalid_receipt")
    return response["result"]
