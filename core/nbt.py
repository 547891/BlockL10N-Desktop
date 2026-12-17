"""最小可用的 NBT 读写（Java 大端 / Bedrock 小端），用于改写地图 level.dat。"""
from __future__ import annotations

import gzip
import io
import struct
from dataclasses import dataclass, field
from pathlib import Path

TAG_END = 0
TAG_BYTE = 1
TAG_SHORT = 2
TAG_INT = 3
TAG_LONG = 4
TAG_FLOAT = 5
TAG_DOUBLE = 6
TAG_BYTE_ARRAY = 7
TAG_STRING = 8
TAG_LIST = 9
TAG_COMPOUND = 10
TAG_INT_ARRAY = 11
TAG_LONG_ARRAY = 12


@dataclass
class Tag:
    type: int
    value: object = None


class _Reader:
    def __init__(self, data: bytes, endian: str):
        self.b = data
        self.i = 0
        self.e = endian

    def take(self, n: int) -> bytes:
        if self.i + n > len(self.b):
            raise ValueError("NBT 数据不完整")
        out = self.b[self.i:self.i + n]
        self.i += n
        return out

    def u8(self) -> int:
        return self.take(1)[0]

    def num(self, fmt: str):
        size = struct.calcsize(fmt)
        return struct.unpack(self.e + fmt, self.take(size))[0]

    def string(self) -> str:
        n = self.num("H")
        return self.take(n).decode("utf-8", errors="replace")

    def payload(self, t: int) -> Tag:
        if t == TAG_BYTE:
            return Tag(t, self.num("b"))
        if t == TAG_SHORT:
            return Tag(t, self.num("h"))
        if t == TAG_INT:
            return Tag(t, self.num("i"))
        if t == TAG_LONG:
            return Tag(t, self.num("q"))
        if t == TAG_FLOAT:
            return Tag(t, self.num("f"))
        if t == TAG_DOUBLE:
            return Tag(t, self.num("d"))
        if t == TAG_BYTE_ARRAY:
            n = self.num("i")
            return Tag(t, self.take(n))
        if t == TAG_STRING:
            return Tag(t, self.string())
        if t == TAG_LIST:
            it = self.u8()
            n = self.num("i")
            items = [self.payload(it) for _ in range(max(0, n))]
            return Tag(t, (it, items))
        if t == TAG_COMPOUND:
            d = {}
            while True:
                ct = self.u8()
                if ct == TAG_END:
                    break
                name = self.string()
                d[name] = self.payload(ct)
            return Tag(t, d)
        if t == TAG_INT_ARRAY:
            n = self.num("i")
            return Tag(t, [self.num("i") for _ in range(max(0, n))])
        if t == TAG_LONG_ARRAY:
            n = self.num("i")
            return Tag(t, [self.num("q") for _ in range(max(0, n))])
        raise ValueError(f"未知 NBT 类型 {t}")

    def named_root(self) -> Tag:
        t = self.u8()
        if t == TAG_END:
            raise ValueError("空 NBT")
        self.string()  # root name
        return self.payload(t)


def _wstr(s: str) -> bytes:
    raw = s.encode("utf-8")
    return struct.pack(">H", len(raw)) + raw


def _payload(tag: Tag, endian: str) -> bytes:
    t, v = tag.type, tag.value
    if t == TAG_BYTE:
        return struct.pack(endian + "b", v)
    if t == TAG_SHORT:
        return struct.pack(endian + "h", v)
    if t == TAG_INT:
        return struct.pack(endian + "i", v)
    if t == TAG_LONG:
        return struct.pack(endian + "q", v)
    if t == TAG_FLOAT:
        return struct.pack(endian + "f", v)
    if t == TAG_DOUBLE:
        return struct.pack(endian + "d", v)
    if t == TAG_BYTE_ARRAY:
        return struct.pack(endian + "i", len(v)) + v
    if t == TAG_STRING:
        raw = v.encode("utf-8")
        return struct.pack(endian + "H", len(raw)) + raw
    if t == TAG_LIST:
        it, items = v
        out = [struct.pack("B", it), struct.pack(endian + "i", len(items))]
        out.extend(_payload(x, endian) for x in items)
        return b"".join(out)
    if t == TAG_COMPOUND:
        out = []
        for name, child in v.items():
            out.append(struct.pack("B", child.type))
            raw = name.encode("utf-8")
            out.append(struct.pack(endian + "H", len(raw)) + raw)
            out.append(_payload(child, endian))
        out.append(b"\x00")
        return b"".join(out)
    if t == TAG_INT_ARRAY:
        out = [struct.pack(endian + "i", len(v))]
        out.extend(struct.pack(endian + "i", x) for x in v)
        return b"".join(out)
    if t == TAG_LONG_ARRAY:
        out = [struct.pack(endian + "i", len(v))]
        out.extend(struct.pack(endian + "q", x) for x in v)
        return b"".join(out)
    raise ValueError(f"未知 NBT 类型 {t}")


def _serialize(root: Tag, endian: str, root_name: str = "") -> bytes:
    out = [struct.pack("B", root.type)]
    raw = root_name.encode("utf-8")
    out.append(struct.pack(endian + "H", len(raw)) + raw)
    out.append(_payload(root, endian))
    return b"".join(out)


@dataclass
class NbtDoc:
    path: Path
    edition: str
    endian: str
    root: Tag
    header: bytes = b""
    compressed: bool = False
    root_name: str = ""

    def get(self, path: list[str]):
        cur = self.root
        for key in path:
            if cur.type != TAG_COMPOUND or key not in cur.value:
                return None
            cur = cur.value[key]
        return cur

    def set_string(self, path: list[str], text: str) -> bool:
        cur = self.root
        for key in path[:-1]:
            if cur.type != TAG_COMPOUND or key not in cur.value:
                return False
            cur = cur.value[key]
        if cur.type != TAG_COMPOUND or path[-1] not in cur.value:
            return False
        node = cur.value[path[-1]]
        if node.type != TAG_STRING:
            return False
        node.value = text
        return True

    def save(self) -> None:
        body = _serialize(self.root, self.endian, self.root_name)
        if self.edition == "java":
            raw = gzip.compress(body, mtime=0) if self.compressed else body
        else:
            # 基岩版 level.dat = 4 字节存储版本 + 4 字节 NBT 长度 + NBT
            # 改过世界名以后长度会变，必须重算，否则游戏读到截断的 NBT
            header = self.header or b""
            if len(header) >= 8:
                header = header[:4] + struct.pack("<I", len(body)) + header[8:]
            else:
                header = struct.pack("<II", 8, len(body))
            raw = header + body
        self.path.write_bytes(raw)


def load_nbt(path: Path) -> NbtDoc | None:
    try:
        raw = path.read_bytes()
    except Exception:
        return None
    if not raw:
        return None

    # Java: gzip 压缩的大端 NBT
    if raw[:2] == b"\x1f\x8b":
        try:
            body = gzip.decompress(raw)
            reader = _Reader(body, ">")
            root = reader.named_root()
            return NbtDoc(path, "java", ">", root, compressed=True)
        except Exception:
            return None

    # Bedrock: 8 字节头 + 小端 NBT
    if len(raw) > 16:
        try:
            header = raw[:8]
            reader = _Reader(raw[8:], "<")
            root = reader.named_root()
            if root.type == TAG_COMPOUND:
                return NbtDoc(path, "bedrock", "<", root, header=header)
        except Exception:
            pass

    # 未压缩的 Java NBT
    try:
        reader = _Reader(raw, ">")
        root = reader.named_root()
        return NbtDoc(path, "java", ">", root, compressed=False)
    except Exception:
        return None


def strings_in(doc: NbtDoc, path: list[str]) -> str | None:
    node = doc.get(path)
    if node is not None and node.type == TAG_STRING:
        return node.value
    return None
