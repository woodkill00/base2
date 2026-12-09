"""Private stdin/stdout protocol for the owned one-A API exec, not an app entry point.

The reviewed launcher embeds the exact audited role-only components in the same
Python process, then calls serve(sys.stdin.buffer, sys.stdout.buffer, witness).
No socket, mounts, browser-accessible bridge/API, bearer data, files or app changes.
The launcher's trusted seed verifier and Contact 202 witness must authenticate IDs;
shape alone is not authority. Caller kills the whole owned Compose test island on
timeout/failure; it must not forward any worker stderr or raw protocol input.
"""
import json
from uuid import UUID

LIMIT = 512
SUCCESS = (b"one-a-witness:before:passed\n", b"one-a-witness:after:passed\n")
_FAILURES = frozenset((
    "runtime_scope", "workspace_identity", "invalid_input", "owner_detail",
    "before_assignment", "before_colleague_detail", "before_colleague_list",
    "before_colleague_candidates", "after_colleague_detail", "after_colleague_list",
    "after_colleague_candidates", "after_owner_unassigned", "history_changed",
    "probe_runtime_error",
))


class BadProtocol(Exception):
    pass


def _pairs_unique(raw):
    values = {}
    for key, value in raw:
        if key in values:
            raise BadProtocol()
        values[key] = value
    return values


def _read(stream, keys):
    raw = stream.readline(LIMIT + 1)
    if len(raw) > LIMIT or not raw.endswith(b"\n"):
        raise BadProtocol()
    try:
        item = json.loads(raw, object_pairs_hook=_pairs_unique)
    except (ValueError, TypeError, RecursionError):
        raise BadProtocol() from None
    if type(item) is not dict or set(item) != keys:
        raise BadProtocol()
    return item


def _uuid(value):
    if type(value) is not str or len(value) != 36:
        raise BadProtocol()
    try:
        result = UUID(value)
    except ValueError:
        raise BadProtocol() from None
    if str(result) != value or result.version != 4:
        raise BadProtocol()
    return result


def _emit(stream, marker):
    stream.write(marker)
    stream.flush()


def serve(incoming, outgoing, verify, expected_error):
    stage = b"before"
    try:
        initial = _read(incoming, {"phase", "owner", "colleague", "submission"})
        actors = {k: _uuid(initial[k]) for k in ("owner", "colleague", "submission")}
        if initial["phase"] != "before" or len(set(actors.values())) != 3:
            raise BadProtocol()
        proof = verify(**actors)
        if (type(proof) is not tuple or len(proof) != 2 or type(proof[0]) is not int
                or proof[0] < 2 or type(proof[1]) is not bytes or len(proof[1]) != 32):
            raise BadProtocol()
        _emit(outgoing, SUCCESS[0])
        stage = b"after"
        final = _read(incoming, {"phase"})
        if final != {"phase": "after"} or incoming.read(1) != b"":
            raise BadProtocol()
        result = verify(**actors, before=proof)
        del proof
        if result != "passed":
            raise BadProtocol()
        _emit(outgoing, SUCCESS[1])
        return 0
    except expected_error as failure:
        code = str(failure)
        if code not in _FAILURES:
            code = "probe_runtime_error"
    except BadProtocol:
        code = "private_protocol_invalid"
    except Exception:
        code = "probe_runtime_error"
    _emit(outgoing, b"one-a-witness:" + stage + b":failed:" + code.encode("ascii") + b"\n")
    return 1
