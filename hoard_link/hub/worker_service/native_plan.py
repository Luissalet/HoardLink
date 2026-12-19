"""Validate sealed pilot paths and signed evidence from their owners."""

from __future__ import annotations

from hashlib import file_digest, sha256
from pathlib import Path
import re

from .acceptance_evidence import PROVIDER_REMOVAL_STATES, provider_removal_binding
from .protocol import FRAME_LIMIT, ProtocolError, decode, encode
from .runtime import checked_path, load_policy

SHA256 = re.compile(r"[0-9a-f]{64}\Z")
DEVICE = re.compile(r"(?:AUX|CON|NUL|PRN|COM[0-9]|LPT[0-9]) *(?:\.|$)", re.IGNORECASE)


def bundle_hashes(root):
    root = checked_path(root, directory=True)
    pending = [root]
    results = {}
    items = 0
    while pending:
        path = checked_path(pending.pop())
        items += 1
        if items > 1024:
            raise ProtocolError("pilot_bundle_too_large")
        if path.is_dir():
            pending.extend(path.iterdir())
            continue
        if not path.is_file() or path.stat().st_size > 256 * 1024 * 1024:
            raise ProtocolError("invalid_pilot_bundle_file")
        with path.open("rb") as stream:
            results[path.relative_to(root).as_posix()] = file_digest(stream, "sha256").hexdigest()
    return results


def probe_files(plan):
    native = plan["native"]
    files = native.get("bundle_hashes")
    if (not isinstance(files, dict) or not 1 <= len(files) <= 1024
            or not {"HoardAgoraPilotCtl.exe", "provider/codex.exe"} <= files.keys()
            or plan.get("provider") != "codex"
            or not re.fullmatch(r"codex-[0-9a-f]{40}", str(plan.get("provider_account_id", "")))):
        raise ProtocolError("pilot_codex_profile_not_sealed")
    names = set()
    for name, digest in files.items():
        if (not isinstance(name, str) or not isinstance(digest, str) or SHA256.fullmatch(digest) is None
                or not all(re.fullmatch(r"[A-Za-z0-9_.+@ -]+", part) and part not in (".", "..")
                           and not part.endswith((".", " ")) and not DEVICE.match(part)
                           for part in name.split("/"))
                or name.casefold() in names):
            raise ProtocolError("pilot_bundle_path_invalid")
        names.add(name.casefold())
    if any("/".join(name.split("/")[:index]) in names for name in names
           for index in range(1, len(name.split("/")))):
        raise ProtocolError("pilot_bundle_path_conflict")
    return files


def paths_for_plan(plan):
    native = plan["native"]
    bundle = checked_path(native["bundle"], directory=True)
    service = Path(native["root"])
    work_parent = checked_path(service.parent, directory=True)
    hub = checked_path(plan["hub_data_dir"], directory=True)
    handoff = checked_path(plan["hub_ready"], directory=False)
    qa = work_parent.parent
    install_id = plan["installation_id"]
    if (not service.is_absolute() or service.name != install_id or work_parent.name != "pilot-service"
            or hub != qa / "pilot-data" / install_id or "_qa" not in qa.parts
            or not bundle.is_relative_to(qa) or bundle.is_relative_to(service)
            or not handoff.is_relative_to(qa) or handoff.parent.name != "hub-handoff"
            or handoff.name != f"{install_id}.hub-ready.json"):
        raise ProtocolError("pilot_paths_not_co_located")
    return bundle, handoff.parent.parent


def provider_revocation_key(plan):
    key = plan["native"].get("provider_revocation_key")
    if not isinstance(key, str) or not SHA256.fullmatch(key):
        raise ProtocolError("pilot_provider_revocation_key_missing")
    return bytes.fromhex(key)


def verify_provider_removal(plan, evidence_root, state):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    installation = plan["installation_id"]
    handoff = Path(evidence_root) / "provider-removal-handoff" / f"{installation}.json"
    try:
        path = checked_path(handoff, directory=False)
    except FileNotFoundError:
        return None
    with path.open("rb") as stream:
        data = stream.read(FRAME_LIMIT + 1)
    evidence = decode(data)
    binding = provider_removal_binding(plan, state)
    status, signature = evidence.get("status"), evidence.get("signature")
    if (set(evidence) != binding.keys() | {"status", "signature"}
            or any(evidence.get(key) != value for key, value in binding.items())
            or not isinstance(status, str) or status not in PROVIDER_REMOVAL_STATES
            or not isinstance(signature, str) or re.fullmatch(r"[0-9a-f]{128}", signature) is None):
        raise ProtocolError("pilot_provider_revocation_evidence_mismatch")
    payload = {**binding, "status": status}
    message = ["pilot-provider-removal/v1", installation, plan["native"]["host"], payload]
    try:
        Ed25519PublicKey.from_public_bytes(provider_revocation_key(plan)).verify(bytes.fromhex(signature), encode(message))
    except InvalidSignature:
        raise ProtocolError("pilot_provider_revocation_signature_invalid") from None
    return {**payload, "receipt_sha256": sha256(encode(evidence)).hexdigest()}


def verify_retention(plan, evidence_root, stage):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    native = plan["native"]
    key = native["retention_key"]
    if not isinstance(key, str) or not SHA256.fullmatch(key) or stage not in ("before", "after"):
        raise ProtocolError("invalid_pilot_retention_policy")
    installation = plan["installation_id"]
    handoff = Path(evidence_root) / "retained-handoff" / f"{installation}.{stage}.json"
    evidence = load_policy(handoff)
    items, signature = evidence.get("files"), evidence.get("signature")
    target_ids = native.get("retained_ids")
    if (not isinstance(target_ids, list) or not target_ids or not isinstance(items, dict)
            or not all(isinstance(label, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", label) for label in target_ids)
            or sorted(set(target_ids)) != sorted(items) or len(target_ids) != len(items)
            or not all(isinstance(item, str) and SHA256.fullmatch(item) for item in items.values())
            or not isinstance(signature, str) or re.fullmatch(r"[0-9a-f]{128}", signature) is None):
        raise ProtocolError("invalid_pilot_retention_evidence")
    try:
        message = ["pilot-retention/v1", stage, installation, native["host"], items]
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(key)).verify(bytes.fromhex(signature), encode(message))
    except InvalidSignature:
        raise ProtocolError("pilot_retention_signature_invalid") from None
    return sha256(encode(items)).hexdigest()
