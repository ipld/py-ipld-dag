#!/usr/bin/env python3
"""Comprehensive tests for the DAG-JSON codec."""

import json

import multihash
import pytest
from cid import make_cid

from dag import Block, is_cid
from dag.codecs.dag_json import codec, decode, encode


class DagJsonBasicTestCase:
    """Basic DAG-JSON encoding/decoding tests."""

    def test_codec_name(self):
        assert codec.name == "dag-json"

    def test_codec_code(self):
        assert codec.code == 0x0129

    def test_encode_simple_map(self):
        val = {"hello": "world"}
        result = encode(val)
        assert isinstance(result, bytes)
        parsed = json.loads(result)
        assert parsed == {"hello": "world"}

    def test_decode_simple_map(self):
        val = {"hello": "world"}
        encoded = encode(val)
        decoded = decode(encoded)
        assert decoded == val

    def test_roundtrip_string(self):
        val = "hello world"
        assert decode(encode(val)) == val

    def test_roundtrip_int(self):
        assert decode(encode(42)) == 42

    def test_roundtrip_float(self):
        result = decode(encode(3.14))
        assert abs(result - 3.14) < 1e-10

    def test_roundtrip_bool(self):
        assert decode(encode(True)) is True
        assert decode(encode(False)) is False

    def test_roundtrip_null(self):
        assert decode(encode(None)) is None

    def test_roundtrip_list(self):
        val = [1, "two", 3.0, True, None]
        assert decode(encode(val)) == val

    def test_roundtrip_nested(self):
        val = {"a": {"b": [1, {"c": "d"}]}}
        assert decode(encode(val)) == val

    def test_roundtrip_empty_map(self):
        assert decode(encode({})) == {}

    def test_roundtrip_empty_list(self):
        assert decode(encode([])) == []


class DagJsonBytesTestCase:
    """Tests for bytes handling in DAG-JSON."""

    def test_bytes_encoding_format(self):
        val = {"raw": b"\xde\xad\xbe\xef"}
        encoded = encode(val)
        parsed = json.loads(encoded)
        assert "/" in parsed["raw"]
        assert "bytes" in parsed["raw"]["/"]

    def test_bytes_roundtrip(self):
        val = {"raw": b"\xde\xad\xbe\xef"}
        decoded = decode(encode(val))
        assert decoded["raw"] == b"\xde\xad\xbe\xef"

    def test_empty_bytes_roundtrip(self):
        val = {"empty": b""}
        decoded = decode(encode(val))
        assert decoded["empty"] == b""

    def test_bytes_in_list(self):
        val = [b"\x01\x02", "text", b"\x03\x04"]
        decoded = decode(encode(val))
        assert decoded[0] == b"\x01\x02"
        assert decoded[1] == "text"
        assert decoded[2] == b"\x03\x04"


class DagJsonCidTestCase:
    """Tests for CID link handling in DAG-JSON."""

    @pytest.fixture
    def sample_cid(self):
        mh = multihash.digest(b"test data", "sha2-256")
        return make_cid(1, "dag-cbor", mh.encode())

    def test_cid_encoding_format(self, sample_cid):
        val = {"link": sample_cid}
        encoded = encode(val)
        parsed = json.loads(encoded)
        assert "/" in parsed["link"]
        assert isinstance(parsed["link"]["/"], str)

    def test_cid_roundtrip(self, sample_cid):
        val = {"link": sample_cid}
        decoded = decode(encode(val))
        assert is_cid(decoded["link"])
        assert str(decoded["link"]) == str(sample_cid)

    def test_cid_in_list(self, sample_cid):
        val = [sample_cid, "text"]
        decoded = decode(encode(val))
        assert is_cid(decoded[0])
        assert decoded[1] == "text"

    def test_nested_cid(self, sample_cid):
        val = {"outer": {"inner": sample_cid}}
        decoded = decode(encode(val))
        assert is_cid(decoded["outer"]["inner"])

    def test_cid_and_bytes_together(self, sample_cid):
        val = {"link": sample_cid, "data": b"\x01\x02\x03"}
        decoded = decode(encode(val))
        assert is_cid(decoded["link"])
        assert decoded["data"] == b"\x01\x02\x03"


class DagJsonValidationTestCase:
    """Tests for DAG-JSON encode validation."""

    def test_rejects_non_string_map_keys(self):
        with pytest.raises(TypeError, match="DAG-JSON map keys must be strings"):
            encode({1: "bad"})

    def test_rejects_nested_non_string_map_keys(self):
        with pytest.raises(TypeError, match="DAG-JSON map keys must be strings"):
            encode({"ok": {b"x": 1}})


class DagJsonSlashNamespaceTestCase:
    """Tests for strict DAG-JSON '/' namespace on decode."""

    def test_rejects_unknown_slash_form(self):
        with pytest.raises(ValueError, match="Invalid DAG-JSON '/' form"):
            decode(b'{"/":{"not":"bytes"}}')

    def test_rejects_slash_with_extra_keys(self):
        with pytest.raises(ValueError, match="only key"):
            decode(b'{"/":"bafy","extra":1}')

    def test_rejects_bytes_form_with_non_string(self):
        with pytest.raises(ValueError, match="Invalid DAG-JSON '/' form"):
            decode(b'{"/":{"bytes":1}}')


class DagJsonDeterminismTestCase:
    """Tests for deterministic encoding."""

    def test_sorted_keys(self):
        val = {"z": 1, "a": 2, "m": 3}
        encoded = encode(val)
        parsed = json.loads(encoded)
        keys = list(parsed.keys())
        assert keys == sorted(keys)

    def test_no_whitespace(self):
        val = {"hello": "world", "num": 42}
        encoded = encode(val).decode("utf-8")
        assert " " not in encoded
        assert "\n" not in encoded

    def test_deterministic_encoding(self):
        val1 = {"b": 2, "a": 1}
        val2 = {"a": 1, "b": 2}
        assert encode(val1) == encode(val2)


class DagJsonBlockTestCase:
    """Tests for Block integration with DAG-JSON."""

    def test_block_encode(self):
        val = {"hello": "world"}
        block = Block.encode(value=val, codec=codec)
        assert block.value == val
        assert block.cid is not None

    def test_block_decode(self):
        val = {"test": [1, 2, 3]}
        block = Block.encode(value=val, codec=codec)
        decoded = Block.decode(data=block.bytes, codec=codec)
        assert decoded.value == val

    def test_block_encode_by_code(self):
        val = {"test": 123}
        block = Block.encode(value=val, codec=0x0129)
        assert block.value == val


class DagJsonUtf8TestCase:
    """Non-ASCII strings are written as raw UTF-8, not \\u escapes (matches go/js)."""

    # ipld/codec-fixtures fixtures/string-*
    @pytest.mark.parametrize(
        "val, expected_hex",
        [
            ("水", "22e6b0b422"),
            ("𐅑", "22f090859122"),
            ("Čaues ßvěte!", "22c48c6175657320c39f76c49b74652122"),
        ],
    )
    def test_string_fixture_bytes(self, val, expected_hex):
        assert encode(val) == bytes.fromhex(expected_hex)
        assert decode(bytes.fromhex(expected_hex)) == val

    def test_non_ascii_map_key(self):
        assert encode({"ключ": 1}) == '{"ключ":1}'.encode()

    def test_control_characters_still_escaped(self):
        assert encode("a\nb\x00") == b'"a\\nb\\u0000"'

    def test_lone_surrogate_rejected(self):
        # Not valid Unicode, so not an IPLD string; previously emitted as "\ud800".
        with pytest.raises(ValueError):
            encode("\ud800")


class DagJsonFloatTestCase:
    """DAG-JSON: NaN/Infinity are not in the IPLD Data Model."""

    @pytest.mark.parametrize("val", [float("nan"), float("inf"), float("-inf")])
    def test_rejects_non_finite_float(self, val):
        with pytest.raises(ValueError):
            encode({"x": [val]})


class DagJsonFloatTextTestCase:
    """Float text follows the ES6 number-to-string rule, as js and go do.

    Exponent form is used below 1e-6 and from 1e21, without zero padding
    (ipld/codec-fixtures ``float-*``). A float with no fractional part keeps
    a decimal point (spec "Numbers").
    """

    @pytest.mark.parametrize(
        "val, expected",
        [
            (8.940696716308594e-8, b"8.940696716308594e-8"),
            (-8.940696716308594e-8, b"-8.940696716308594e-8"),
            (1e-323, b"1e-323"),
            (5e-324, b"5e-324"),
            (1e-7, b"1e-7"),
            (1.5e-7, b"1.5e-7"),
            (1e-6, b"0.000001"),
            (1.234e-6, b"0.000001234"),
            (1e-5, b"0.00001"),
            (0.1, b"0.1"),
            (0.5, b"0.5"),
            (1.1111111111111112, b"1.1111111111111112"),
            (82497.63712086187, b"82497.63712086187"),
            (1.0, b"1.0"),
            (100.0, b"100.0"),
            (0.0, b"0.0"),
            (1e16, b"10000000000000000.0"),
            (123456789012345680000.0, b"123456789012345680000.0"),
            (1e21, b"1e+21"),
            (1.5e300, b"1.5e+300"),
            (1.7976931348623157e308, b"1.7976931348623157e+308"),
        ],
    )
    def test_float_text(self, val, expected):
        assert encode(val) == expected
        assert decode(expected) == val
        assert isinstance(decode(expected), float)

    def test_nested_values_unchanged(self):
        value = {"b": [1, 1.5, True, None, "x"], "a": {"c": b"\x01"}}
        assert encode(value) == b'{"a":{"c":{"/":{"bytes":"AQ"}}},"b":[1,1.5,true,null,"x"]}'

    def test_stream_matches_bytes(self):
        import io

        value = {"f": [1e-7, 2.0], "s": "é"}
        buf = io.BytesIO()
        assert codec.encode_to_stream(value, buf) == len(encode(value))
        assert buf.getvalue() == encode(value)


class DagJsonStrictDecodeTestCase:
    """Decode rejects what is not DAG-JSON."""

    @pytest.mark.parametrize(
        "data",
        [
            b'{"foo":1,"foo":2,"bar":3}',  # duplicate map keys (ipld/codec-fixtures)
            b'{"a":{"b":1,"b":1}}',
            b"NaN",
            b"Infinity",
            b"-Infinity",
            b"[1e400]",  # overflows to infinity
        ],
    )
    def test_rejects(self, data):
        with pytest.raises(ValueError):
            decode(data)


class DagJsonCidStringTestCase:
    """CID strings: CIDv1 in multibase base32, CIDv0 in base58btc (DAG-JSON spec "Links")."""

    def test_cidv1_link_is_base32(self):
        cid = make_cid("bafkqabiaaebagba")
        assert encode(cid) == b'{"/":"bafkqabiaaebagba"}'

    def test_cidv1_link_from_base58_input_is_base32(self):
        cid = make_cid("bafyreihdb57fdysx5h35urvxz64ros7zvywshber7id6t6c6fek37jgyfe")
        base58 = make_cid(str(cid))  # py-cid str() of a CIDv1 is base58btc
        assert encode(base58) == b'{"/":"bafyreihdb57fdysx5h35urvxz64ros7zvywshber7id6t6c6fek37jgyfe"}'

    def test_cidv0_link_is_base58(self):
        cid = make_cid("QmWDtUQj38YLW8v3q4A6LwPn4vYKEbuKWpgSm6bjKW6Xfe")
        assert encode(cid) == b'{"/":"QmWDtUQj38YLW8v3q4A6LwPn4vYKEbuKWpgSm6bjKW6Xfe"}'

    def test_mixed_cid_array_roundtrip(self):
        # CIDs taken from ipld/codec-fixtures fixtures/cid-arrayof
        data = (
            b'[{"/":"bafyreidykglsfhoixmivffc5uwhcgshx4j465xwqntbmu43nb2dzqwfvae"},'
            b'{"/":"QmXg9Pp2ytZ14xgmQjYEiHjVjMFXzCVVEcRTWJBmLgR39V"},'
            b'{"/":"bafkqabiaaebagba"}]'
        )
        assert encode(decode(data)) == data


def test_decode_rejects_invalid_base64_characters():
    from dag.codecs.dag_json import DagJsonCodec

    codec = DagJsonCodec()
    with pytest.raises(ValueError):
        codec.decode(b'{"/":{"bytes":"SGVs!@#bG8"}}')
    with pytest.raises(ValueError):
        codec.decode(b'{"/":{"bytes":"SGVs bG8"}}')
