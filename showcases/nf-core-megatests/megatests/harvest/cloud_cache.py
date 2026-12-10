"""Minimal reader for Nextflow cloud-cache task entries (Kryo 2.x, as written
by Nextflow's KryoHelper). Parses only what Nextflow writes there:
  ArrayList[ byte[] traceRecord, byte[]|null taskContext, Integer refCount ]
where traceRecord is itself Kryo bytes of a LinkedHashMap<String,Object>.
Pure parsing of untrusted bytes; nothing is evaluated.
"""
import struct


class KryoError(Exception):
    pass


class Reader:
    def __init__(self, b):
        self.b, self.i = b, 0
        self.names = {}  # nameId -> class name
        self.refs = []  # objects in reference-id order (Kryo MapReferenceResolver)

    def byte(self):
        if self.i >= len(self.b):
            raise KryoError("eof")
        v = self.b[self.i]
        self.i += 1
        return v

    def varint(self):  # unsigned 7-bit groups, max 5 bytes
        r, s = 0, 0
        for _ in range(5):
            v = self.byte()
            r |= (v & 0x7F) << s
            if not v & 0x80:
                return r
            s += 7
        return r

    def varlong(self):  # up to 9 bytes, the 9th uses all 8 bits
        r, s = 0, 0
        for n in range(9):
            v = self.byte()
            if n == 8:
                return r | (v << 56)
            r |= (v & 0x7F) << s
            if not v & 0x80:
                return r
            s += 7
        return r

    @staticmethod
    def zz(v):
        return (v >> 1) ^ -(v & 1)

    def string(self):
        v = self.byte()
        if v & 0x80 == 0:  # ascii, last char has 0x80 set
            out = bytearray([v])
            while True:
                c = self.byte()
                if c & 0x80:
                    out.append(c & 0x7F)
                    break
                out.append(c)
            return out.decode("ascii")
        # utf8 length: 6 bits in first byte, then 7-bit groups
        n = v & 0x3F
        if v & 0x40:
            s = 6
            while True:
                c = self.byte()
                n |= (c & 0x7F) << s
                s += 7
                if not c & 0x80:
                    break
        if n == 0:
            return None
        n -= 1
        out = []
        for _ in range(n):  # Kryo writes chars as modified utf-8
            c = self.byte()
            if c >> 4 in (12, 13):
                c = ((c & 0x1F) << 6) | (self.byte() & 0x3F)
            elif c >> 4 == 14:
                c = ((c & 0x0F) << 12) | ((self.byte() & 0x3F) << 6) | (self.byte() & 0x3F)
            out.append(chr(c))
        return "".join(out)

    def cls(self):
        cid = self.varint()
        if cid == 0:
            return None
        if cid == 1:  # class by name
            nid = self.varint()
            if nid not in self.names:
                self.names[nid] = self.string()
            return self.names[nid]
        return {2: "int", 3: "String", 4: "float", 5: "boolean", 6: "byte", 7: "char", 8: "short",
                9: "long", 10: "double"}.get(cid, f"#reg{cid - 2}")

    def obj(self):
        c = self.cls()
        if c is None:
            return None
        if c == "int":
            return self.zz(self.varint())
        if c == "long":
            return self.zz(self.varlong())
        if c == "double":
            return self.fixed(">d", 8)
        if c == "float":
            return self.fixed(">f", 4)
        if c == "boolean":
            return bool(self.byte())
        # non-wrapper objects carry a reference marker: 0 null, 1 new object, n>=2 back-reference to id n-2
        mark = self.varint()
        if mark == 0:
            return None
        if mark >= 2:
            if mark - 2 < len(self.refs):
                return self.refs[mark - 2]
            raise KryoError(f"bad back-reference {mark} at {self.i}")
        slot = len(self.refs)
        self.refs.append(None)
        v = self._body(c)
        self.refs[slot] = v
        return v

    def _body(self, c):
        if c == "String":
            return self.string()
        if c == "[B":
            n = self.varint() - 1
            v = self.b[self.i:self.i + n]
            self._adv(n)
            return bytes(v)
        if c in ("java.util.ArrayList", "java.util.LinkedList"):
            return [self.obj() for _ in range(self.varint())]
        if c in ("java.util.LinkedHashMap", "java.util.HashMap", "java.util.TreeMap"):
            n = self.varint()
            d = {}
            for _ in range(n):
                k = self.obj()
                if not isinstance(k, (str, int, float, bool, bytes, type(None))):
                    k = repr(k)
                d[k] = self.obj()
            return d
        if c.startswith("java.util.Collections$Empty"):
            return [] if "List" in c or "Set" in c else {}
        if c == "nextflow.processor.TaskId":
            return self.varint()
        if c == "nextflow.processor.TaskPath":
            stage = self.obj_nocls_string()
            target = self.obj()
            return f"TaskPath({stage} -> {target})"
        if c == "nextflow.util.BlankSeparatedList":
            mark = self.varint()  # inner 'target' list written without class
            if mark >= 2:
                return self.refs[mark - 2] if mark - 2 < len(self.refs) else None
            slot = len(self.refs)
            self.refs.append(None)
            v = [self.obj() for _ in range(self.varint())]
            self.refs[slot] = v
            return v
        if c == "#reg26":  # Nextflow path serializer: scheme + path
            scheme = self.string()
            path = self.string()
            return f"{scheme}:/{path}" if scheme != "file" else path
        raise KryoError(f"unsupported class {c} at {self.i}")

    def obj_nocls_string(self):
        """kryo.writeObject(String): reference marker + string, no class id."""
        mark = self.varint()
        if mark == 0:
            return None
        if mark >= 2:
            return self.refs[mark - 2] if mark - 2 < len(self.refs) else None
        slot = len(self.refs)
        self.refs.append(None)
        v = self.string()
        self.refs[slot] = v
        return v

    def fixed(self, fmt, n):
        if self.i + n > len(self.b):
            raise KryoError("eof")
        v = struct.unpack(fmt, self.b[self.i:self.i + n])[0]
        self.i += n
        return v

    def _adv(self, n):
        self.i += n
        return True


def decode_entry(data):
    """Return (trace_dict, context_info, ref_count, error)."""
    try:
        top = Reader(data).obj()
    except KryoError as e:
        return None, None, None, f"outer: {e}"
    if not isinstance(top, list) or not top:
        return None, None, None, "outer: not a list"
    trace, err = None, None
    if isinstance(top[0], (bytes, bytearray)):
        r = Reader(top[0])
        try:
            trace = r.obj()
        except KryoError as e:
            err = f"trace: {e}"
    ctx = top[1] if len(top) > 1 else None
    ctx_info = None if ctx is None else f"{len(ctx)} bytes" if isinstance(ctx, (bytes, bytearray)) else type(ctx).__name__
    ref = top[2] if len(top) > 2 else None
    return trace, ctx_info, ref, err


def decode_index(data):
    """Cache index file: records of 16-byte task hash + 1 flag byte (cached)."""
    out = []
    for j in range(0, len(data) - 16, 17):
        out.append((data[j:j + 16].hex(), data[j + 16]))
    return out, len(data) % 17


def decode_context(data):
    """Best effort: TaskContext is a Kryo map of script variables. Returns
    (list of (name, short repr)), error). Stops at the first class it does not know
    (Nextflow registers custom serializers for paths etc.)."""
    r = Reader(data)
    out = []
    try:
        c = r.cls()
        if c is None:
            return out, "null"
        r.varint()
        if not (c.endswith("Map") or c.endswith("Context")):
            return out, f"top class {c}"
        n = r.varint()
        for _ in range(n):
            k = r.obj()
            v = r.obj()
            out.append((str(k), repr(v)[:600]))
    except KryoError as e:
        return out, str(e)
    return out, None
