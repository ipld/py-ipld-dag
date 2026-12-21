"""DAG-JSON codec - deterministic JSON with IPLD CID links.

Multicodec code: ``0x0129``

DAG-JSON is JSON with special representations for IPLD types that
JSON cannot natively express:

1. **CID links** are encoded as ``{"/": "<cid-string>"}`` (CIDv1 in
   base32, CIDv0 in base58btc)
2. **Bytes** are encoded as ``{"/": {"bytes": "<base64-string>"}}``
3. Map keys are sorted lexicographically (by UTF-8 bytes).
4. No whitespace between tokens.
5. Non-ASCII characters are written as raw UTF-8, not escaped.

The ``{"/": ...}`` namespace is reserved:
- ``{"/": "<string>"}``      → CID link
- ``{"/": {"bytes": "..."}}`` → bytes value
- Any other ``{"/": ...}`` is an error in strict mode.

Reference implementations:
- https://github.com/ipld/js-dag-json
- https://ipld.io/specs/codecs/dag-json/spec/
"""

from __future__ import annotations

import base64
import io
import json
import math
from collections.abc import Iterator
from typing import Any, BinaryIO

from cid import make_cid

from ..codec import BlockCodec, register_codec
from ..ipld_model import CID, IPLDNode, is_cid, validate_string_map_keys
from ..multicodec_codes import DAG_JSON_CODE, DAG_JSON_NAME

_LINK_KEY = "/"


class DagJsonCodec(BlockCodec):
    """DAG-JSON codec (``0x0129``).

    Encodes IPLD data-model values into deterministic JSON with
    CID links as ``{"/": "bafy..."}`` and bytes as
    ``{"/": {"bytes": "..."}}``.
    """

    @property
    def name(self) -> str:
        return DAG_JSON_NAME

    @property
    def code(self) -> int:
        return DAG_JSON_CODE

    def encode_to_stream(self, node: IPLDNode, stream: BinaryIO) -> int:
        """Encode an IPLD value to DAG-JSON via ``json.dump`` on *stream*.

        - CIDs → ``{"/": "<cid-string>"}``
        - bytes → ``{"/": {"bytes": "<base64-no-pad>"}}``
        - Map keys are sorted.
        - No whitespace.
        - Non-ASCII text as raw UTF-8.
        """
        data = "".join(_iter_json(node)).encode("utf-8")
        stream.write(data)
        return len(data)

    def decode_from_stream(self, stream: BinaryIO) -> IPLDNode:
        """Decode DAG-JSON from a binary stream via ``json.load``.

        Recognizes ``{"/": ...}`` sentinel objects and converts them
        back to CID or bytes values.
        """
        text = io.TextIOWrapper(stream, encoding="utf-8", newline="")
        try:
            raw = json.load(
                text,
                object_pairs_hook=_unique_keys,
                parse_constant=_reject_constant,
                parse_float=_parse_float,
            )
        finally:
            text.detach()
        return _restore_from_json(raw)

    def encode(self, node: IPLDNode) -> bytes:
        """Encode an IPLD value to DAG-JSON bytes."""
        buf = io.BytesIO()
        self.encode_to_stream(node, buf)
        return buf.getvalue()

    def decode(self, data: bytes) -> IPLDNode:
        """Decode DAG-JSON bytes into an IPLD value."""
        return self.decode_from_stream(io.BytesIO(data))


def _base64_encode_no_pad(data: bytes) -> str:
    """Base64-encode *data* without padding (``=``) characters.

    DAG-JSON uses unpadded base64 for bytes representation.
    """
    return base64.b64encode(data).rstrip(b"=").decode("ascii")


def _iter_json(node: Any) -> Iterator[str]:
    """Yield the DAG-JSON text of *node* in pieces.

    Written by hand because ``json.dump`` cannot be told how to format
    floats, and Python's float text differs from js-dag-json and go-ipld-prime.
    """
    if is_cid(node):
        yield f'{{"{_LINK_KEY}":{json.dumps(_cid_to_string(node))}}}'
    elif isinstance(node, (bytes, bytearray)):
        yield f'{{"{_LINK_KEY}":{{"bytes":"{_base64_encode_no_pad(bytes(node))}"}}}}'
    elif node is None:
        yield "null"
    elif isinstance(node, bool):
        yield "true" if node else "false"
    elif isinstance(node, int):
        yield str(node)
    elif isinstance(node, float):
        yield _format_float(node)
    elif isinstance(node, str):
        yield json.dumps(node, ensure_ascii=False)
    elif isinstance(node, (list, tuple)):
        yield "["
        for i, item in enumerate(node):
            if i:
                yield ","
            yield from _iter_json(item)
        yield "]"
    elif isinstance(node, dict):
        validate_string_map_keys(node, context="DAG-JSON map")
        yield "{"
        # Code point order is the same as UTF-8 byte order.
        for i, key in enumerate(sorted(node)):
            if i:
                yield ","
            yield json.dumps(key, ensure_ascii=False) + ":"
            yield from _iter_json(node[key])
        yield "}"
    else:
        raise TypeError(f"{type(node).__name__} is not an IPLD Data Model kind")


def _format_float(value: float) -> str:
    """Format a float by the ES6 number-to-string rule.

    js-dag-json and go-ipld-prime both use it. ``repr`` already gives the
    shortest digits that round-trip; only the layout differs. Exponent form
    is used below 1e-6 and from 1e21, with no zero padding. Unlike ES6, a
    float without a fractional part keeps ``.0`` (spec "Numbers"), so that
    it is still a float after a round trip.
    """
    if not math.isfinite(value):
        raise ValueError(f"DAG-JSON does not support {value!r} floats")
    text = repr(value)
    sign, text = ("-", text[1:]) if text[0] == "-" else ("", text)
    mantissa, _, exponent = text.partition("e")
    whole, _, fraction = mantissa.partition(".")
    digits = (whole + fraction).lstrip("0")
    # Position of the decimal point, counted from the first significant digit.
    point = len(whole) + int(exponent or 0) - (len(whole + fraction) - len(digits))
    digits = digits.rstrip("0")
    if not digits:
        return sign + "0.0"

    if len(digits) <= point <= 21:
        return f"{sign}{digits}{'0' * (point - len(digits))}.0"
    if 0 < point <= 21:
        return f"{sign}{digits[:point]}.{digits[point:]}"
    if -6 < point <= 0:
        return f"{sign}0.{'0' * -point}{digits}"
    exp = point - 1
    tail = "." + digits[1:] if len(digits) > 1 else ""
    return f"{sign}{digits[0]}{tail}e{'+' if exp >= 0 else '-'}{abs(exp)}"


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Build a map from parsed JSON pairs; a repeated key is an error."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Invalid DAG-JSON: repeated map key {key!r}")
        result[key] = value
    return result


def _reject_constant(token: str) -> Any:
    raise ValueError(f"Invalid DAG-JSON: {token} is not a JSON value")


def _parse_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f"Invalid DAG-JSON: {text} is out of range for a float")
    return value


def _cid_to_string(cid: CID) -> str:
    """Return the DAG-JSON string form of *cid*.

    CIDv1 must be multibase base32 (``b...``); py-cid's ``str()`` gives
    base58btc for CIDv1. CIDv0 is always plain base58btc (``Qm...``).
    """
    if cid.version == 1:
        return cid.encode("base32").decode("ascii")
    return str(cid)


def _base64_decode_no_pad(s: str) -> bytes:
    """Decode an unpadded base64 string."""
    padding = 4 - (len(s) % 4)
    if padding != 4:
        s += "=" * padding
    return base64.b64decode(s, validate=True)


def _restore_from_json(node: Any) -> Any:
    """Recursively restore IPLD values from parsed JSON."""
    if isinstance(node, dict):
        if _LINK_KEY in node:
            if len(node) != 1:
                raise ValueError(f"Invalid DAG-JSON object: '/' must be the only key, got {list(node)!r}")
            link_value = node[_LINK_KEY]

            if isinstance(link_value, str):
                return _parse_cid_string(link_value)

            if (
                isinstance(link_value, dict)
                and len(link_value) == 1
                and "bytes" in link_value
                and isinstance(link_value["bytes"], str)
            ):
                return _base64_decode_no_pad(link_value["bytes"])

            raise ValueError(
                f'Invalid DAG-JSON \'/\' form: expected CID string or {{"bytes": "<base64>"}}, got {link_value!r}'
            )

        return {k: _restore_from_json(v) for k, v in node.items()}

    if isinstance(node, list):
        return [_restore_from_json(item) for item in node]

    return node


def _parse_cid_string(s: str) -> CID:
    """Parse a CID string into a CID object."""
    return make_cid(s)


codec = DagJsonCodec()
"""Module-level singleton codec instance."""

name = codec.name
code = codec.code
encode = codec.encode
decode = codec.decode

register_codec(codec)
