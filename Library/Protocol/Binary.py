"""Binary packing of message fields: a little-endian layout of integers, floats, nullable floats and length-prefixed strings.

`BinaryAPI` is built from a layout of one-letter codes and packs and unpacks a tuple of values to match; the C# Connector reads the same bytes.
"""
import math
import struct

class BinaryAPI:
    """Packs and unpacks the fields of one message by a layout.

    Layout codes: `B` unsigned 8-bit, `i` signed 32-bit, `q` signed 64-bit, `d` 64-bit float, `D` a float that is `None` when NaN,
    `s` a UTF-8 string prefixed by its unsigned 16-bit byte length (`None` and the empty string both pack as length 0 and unpack as `None`).
    A layout without `s` has a fixed size and packs through one precompiled `struct`.
    """

    UINT8 = struct.Struct('<B')
    UINT16 = struct.Struct('<H')
    INT32 = struct.Struct('<i')
    INT64 = struct.Struct('<q')
    FLOAT64 = struct.Struct('<d')
    _primitives_ = {'B': UINT8, 'i': INT32, 'q': INT64, 'd': FLOAT64}

    __slots__ = ('_layout_', '_struct_', '_size_', '_has_nullable_')

    def __init__(self, *layout: str) -> None:
        """Compiles a layout.

        Args:
            *layout: The codes of the fields in order.
        """
        self._layout_ = layout
        self._has_nullable_ = any(t == 'D' for t in layout)
        if any(t == 's' for t in layout):
            self._struct_ = None
            self._size_ = None
            return
        fmt = '<' + ''.join('d' if t == 'D' else t for t in layout)
        self._struct_ = struct.Struct(fmt)
        self._size_ = self._struct_.size

    def pack(self, *values) -> bytes:
        """Packs values into bytes.

        Args:
            *values: One value per layout code; `None` is allowed for `D` and `s`.

        Returns:
            The packed bytes.

        Raises:
            ValueError: If the number of values differs from the layout's.
        """
        if len(values) != len(self._layout_):
            raise ValueError(f"Expected {len(self._layout_)} values, got {len(values)}")
        if self._struct_ is not None:
            if self._has_nullable_:
                return self._struct_.pack(*(
                    math.nan if t == 'D' and v is None else v
                    for t, v in zip(self._layout_, values)
                ))
            return self._struct_.pack(*values)
        parts: list[bytes] = []
        for t, v in zip(self._layout_, values):
            if t == 's':
                if v is None:
                    parts.append(self.UINT16.pack(0))
                else:
                    encoded = v.encode('utf-8')
                    parts.append(self.UINT16.pack(len(encoded)))
                    parts.append(encoded)
            elif t == 'D':
                parts.append(self.FLOAT64.pack(math.nan if v is None else v))
            else:
                parts.append(self._primitives_[t].pack(v))
        return b''.join(parts)

    def unpack(self, data: bytes, offset: int = 0) -> tuple:
        """Unpacks values from bytes.

        Args:
            data: The buffer.
            offset: The position of the first field.

        Returns:
            The values in layout order; a NaN `D` and an empty `s` read as `None`.
        """
        if self._struct_ is not None:
            raw = self._struct_.unpack_from(data, offset)
            if self._has_nullable_:
                return tuple(
                    None if t == 'D' and math.isnan(v) else v
                    for t, v in zip(self._layout_, raw)
                )
            return raw
        values: list = []
        off = offset
        for t in self._layout_:
            if t == 's':
                length = self.UINT16.unpack_from(data, off)[0]
                off += 2
                if length == 0:
                    values.append(None)
                else:
                    values.append(data[off:off + length].decode('utf-8'))
                    off += length
            elif t == 'D':
                v = self.FLOAT64.unpack_from(data, off)[0]
                values.append(None if math.isnan(v) else v)
                off += 8
            else:
                s = self._primitives_[t]
                values.append(s.unpack_from(data, off)[0])
                off += s.size
        return tuple(values)

__all__ = ["BinaryAPI"]