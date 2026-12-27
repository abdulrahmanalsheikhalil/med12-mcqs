import re
import math
import pymupdf


def parse_cmap(tu_bytes: bytes) -> dict[int, str]:
    tu = tu_bytes.decode('latin1', errors='replace')
    cmap: dict[int, str] = {}
    for m in re.finditer(r'beginbfchar(.*?)endbfchar', tu, re.S):
        for k, v in re.findall(r'<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>', m.group(1)):
            cid = int(k, 16)
            cmap[cid] = ''.join(chr(int(v[i:i + 4], 16)) for i in range(0, len(v), 4))
    for m in re.finditer(r'beginbfrange(.*?)endbfrange', tu, re.S):
        body = m.group(1)
        pos = 0
        while pos < len(body):
            m_arr = re.match(r'\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*\[([^\]]*)\]', body[pos:])
            if m_arr:
                a = int(m_arr.group(1), 16)
                vals = re.findall(r'<([0-9A-Fa-f]+)>', m_arr.group(3))
                for i, v in enumerate(vals):
                    cmap[a + i] = ''.join(chr(int(v[j:j + 4], 16)) for j in range(0, len(v), 4))
                pos += m_arr.end()
                continue
            m_rng = re.match(r'\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>', body[pos:])
            if m_rng:
                a = int(m_rng.group(1), 16)
                b = int(m_rng.group(2), 16)
                s_hex = m_rng.group(3)
                if len(s_hex) == 4:
                    s = int(s_hex, 16)
                    for i in range(b - a + 1):
                        if s + i < 0x110000:
                            cmap[a + i] = chr(s + i)
                else:
                    prefix = ''.join(chr(int(s_hex[j:j + 4], 16)) for j in range(0, len(s_hex) - 4, 4))
                    last = int(s_hex[-4:], 16)
                    for i in range(b - a + 1):
                        if last + i < 0x110000:
                            cmap[a + i] = prefix + chr(last + i)
                pos += m_rng.end()
                continue
            pos += 1
    return cmap


def build_page_fonts(doc: pymupdf.Document, page: pymupdf.Page, font_cache: dict):
    fonts = {}
    for f in page.get_fonts(full=True):
        xref, ext, ftype, basefont, refname, enc = f[:6]
        if xref not in font_cache:
            obj = doc.xref_object(xref)
            tu_match = re.search(r'/ToUnicode\s+(\d+)\s+0\s+R', obj)
            cmap = None
            if tu_match:
                tu_bytes = doc.xref_stream(int(tu_match.group(1)))
                cmap = parse_cmap(tu_bytes)
            is_twobyte = (enc == 'Identity-H' or ftype == 'Type0')
            font_cache[xref] = {
                'xref': xref,
                'basefont': basefont,
                'encoding': enc,
                'ftype': ftype,
                'is_twobyte': is_twobyte,
                'cmap': cmap,
            }
        fonts[refname] = font_cache[xref]
    return fonts


def _mat_mul(m1, m2):
    # [a b c d e f] row-vector convention: x' = a*x + c*y + e, y' = b*x + d*y + f
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return [
        a1 * a2 + b1 * c2,
        a1 * b2 + b1 * d2,
        c1 * a2 + d1 * c2,
        c1 * b2 + d1 * d2,
        e1 * a2 + f1 * c2 + e2,
        e1 * b2 + f1 * d2 + f2,
    ]


def tokenize_pdf_stream(data: bytes):
    """Minimal fast PDF content stream tokenizer returning list of (kind, value)."""
    tokens = []
    n = len(data)
    i = 0
    while i < n:
        c = data[i]
        # whitespace
        if c in b' \t\r\n\f\x00':
            i += 1
            continue
        # comment
        if c == 37:  # %
            while i < n and data[i] not in b'\r\n':
                i += 1
            continue
        # literal string (...)
        if c == 40:  # (
            i += 1
            buf = bytearray()
            depth = 1
            while i < n and depth > 0:
                ch = data[i]
                if ch == 92:  # backslash
                    i += 1
                    if i >= n:
                        break
                    esc = data[i]
                    if esc == 110: buf.append(10)      # \n
                    elif esc == 114: buf.append(13)    # \r
                    elif esc == 116: buf.append(9)     # \t
                    elif esc == 98: buf.append(8)      # \b
                    elif esc == 102: buf.append(12)    # \f
                    elif esc in b'()\\': buf.append(esc)
                    elif esc == 13:
                        if i + 1 < n and data[i + 1] == 10:
                            i += 1
                    elif esc == 10:
                        pass
                    elif 48 <= esc <= 55:
                        oct_digits = bytes([esc])
                        for _ in range(2):
                            if i + 1 < n and 48 <= data[i + 1] <= 55:
                                i += 1
                                oct_digits += bytes([data[i]])
                            else:
                                break
                        buf.append(int(oct_digits, 8) & 0xFF)
                    else:
                        buf.append(esc)
                    i += 1
                elif ch == 40:
                    depth += 1
                    buf.append(ch)
                    i += 1
                elif ch == 41:
                    depth -= 1
                    if depth > 0:
                        buf.append(ch)
                    i += 1
                else:
                    buf.append(ch)
                    i += 1
            tokens.append(('str', bytes(buf)))
            continue
        # hex string <...> or dict <<...>>
        if c == 60:  # <
            if i + 1 < n and data[i + 1] == 60:
                tokens.append(('dict_start', '<<'))
                i += 2
                continue
            i += 1
            j = data.find(b'>', i)
            if j == -1:
                break
            hx = re.sub(rb'\s+', b'', data[i:j])
            if len(hx) % 2 == 1:
                hx += b'0'
            tokens.append(('str', bytes.fromhex(hx.decode('ascii', errors='ignore'))))
            i = j + 1
            continue
        if c == 62:  # >
            if i + 1 < n and data[i + 1] == 62:
                tokens.append(('dict_end', '>>'))
                i += 2
            else:
                i += 1
            continue
        # array [ ]
        if c == 91:
            tokens.append(('arr_start', '['))
            i += 1
            continue
        if c == 93:
            tokens.append(('arr_end', ']'))
            i += 1
            continue
        # name /Foo
        if c == 47:
            i += 1
            start = i
            while i < n and data[i] not in b' \t\r\n\f\x00()<>[]{}/%':
                i += 1
            tokens.append(('name', data[start:i].decode('latin1', errors='replace')))
            continue
        # number or operator
        start = i
        while i < n and data[i] not in b' \t\r\n\f\x00()<>[]{}/%':
            i += 1
        word = data[start:i].decode('latin1', errors='replace')
        try:
            if any(ch in word for ch in '.eE'):
                tokens.append(('num', float(word)))
            else:
                tokens.append(('num', int(word)))
        except ValueError:
            tokens.append(('op', word))
    return tokens


def decode_pdf_bytes(raw: bytes, font_info: dict):
    """Returns list of (cid_or_byte, decoded_str)."""
    if not font_info:
        return [(b, chr(b)) for b in raw]
    cmap = font_info.get('cmap')
    if font_info.get('is_twobyte'):
        out = []
        for i in range(0, len(raw) - 1, 2):
            cid = (raw[i] << 8) | raw[i + 1]
            if cmap and cid in cmap:
                out.append((cid, cmap[cid]))
            elif cid == 0x0003:
                out.append((cid, ' '))
            else:
                out.append((cid, ''))
        return out
    else:
        out = []
        for b in raw:
            if cmap and b in cmap:
                out.append((b, cmap[b]))
            else:
                try:
                    out.append((b, bytes([b]).decode('cp1252')))
                except Exception:
                    out.append((b, chr(b)))
        return out


def extract_page_runs(doc: pymupdf.Document, page: pymupdf.Page, font_cache: dict = None):
    """
    Extract every text run from a PDF page content stream directly, returning a list of dicts:
    {
      'x': top-down left x,
      'y': top-down baseline y,
      'font': basefont name,
      'ref': font ref name,
      'size': effective font size in pt,
      'color': (r, g, b) floats 0..1,
      'tokens': [(cid, text), ...],
      'text': ''.join(text),
      'gaps': list of TJ kerning numbers where gap < -120,
      'seq': sequential order index,
    }
    """
    if font_cache is None:
        font_cache = {}
    fonts = build_page_fonts(doc, page, font_cache)
    page_h = page.rect.height
    raw_stream = page.read_contents()
    toks = tokenize_pdf_stream(raw_stream)

    ctm = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
    gstack = []
    cur_font_ref = None
    cur_font_size = 12.0
    cur_color = (0.0, 0.0, 0.0)
    cur_leading = 0.0
    tm = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
    tlm = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
    in_text = False
    operands = []
    in_array = False
    arr_items = []
    dict_depth = 0
    runs = []
    seq = 0

    def emit_items(items):
        nonlocal seq
        if not in_text:
            return
        fi = fonts.get(cur_font_ref)
        m = _mat_mul(tm, ctm)
        x = m[4]
        y_top = page_h - m[5]
        eff_size = cur_font_size * math.hypot(m[0], m[1])
        # Build token list from string/number TJ items
        decoded_tokens = []
        raw_parts = []
        for kind, val in items:
            if kind == 'str':
                dt = decode_pdf_bytes(val, fi)
                decoded_tokens.extend(dt)
                raw_parts.append(('str', dt))
            elif kind == 'num':
                raw_parts.append(('kern', val))
                # large negative number in TJ means word gap in PDF units (1/1000 em)
                if val < -180:
                    decoded_tokens.append((-1, ' '))
        txt = ''.join(t for _, t in decoded_tokens)
        if txt != '':
            runs.append({
                'x': x,
                'y': y_top,
                'font': fi['basefont'] if fi else '',
                'ref': cur_font_ref or '',
                'size': eff_size,
                'color': cur_color,
                'tokens': decoded_tokens,
                'raw_parts': raw_parts,
                'text': txt,
                'seq': seq,
                'is_twobyte': fi['is_twobyte'] if fi else False,
                'has_cmap': bool(fi and fi.get('cmap')),
            })
            seq += 1

    for kind, val in toks:
        if dict_depth > 0:
            if kind == 'dict_start':
                dict_depth += 1
            elif kind == 'dict_end':
                dict_depth -= 1
            continue
        if kind == 'dict_start':
            dict_depth = 1
            continue
        if in_array:
            if kind == 'arr_end':
                in_array = False
                operands.append(('arr', arr_items))
                arr_items = []
            else:
                arr_items.append((kind, val))
            continue
        if kind == 'arr_start':
            in_array = True
            arr_items = []
            continue
        if kind != 'op':
            operands.append((kind, val))
            continue

        op = val
        if op == 'q':
            gstack.append((ctm[:], cur_font_ref, cur_font_size, cur_color, cur_leading))
        elif op == 'Q':
            if gstack:
                ctm, cur_font_ref, cur_font_size, cur_color, cur_leading = gstack.pop()
        elif op == 'cm':
            if len(operands) >= 6:
                m = [float(operands[-6 + k][1]) for k in range(6)]
                ctm = _mat_mul(m, ctm)
        elif op == 'BT':
            in_text = True
            tm = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
            tlm = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
        elif op == 'ET':
            in_text = False
        elif op == 'Tf':
            if len(operands) >= 2 and operands[-2][0] == 'name':
                cur_font_ref = operands[-2][1]
                cur_font_size = float(operands[-1][1])
        elif op == 'TL':
            if operands:
                cur_leading = float(operands[-1][1])
        elif op == 'Tm':
            if len(operands) >= 6:
                tm = [float(operands[-6 + k][1]) for k in range(6)]
                tlm = tm[:]
        elif op == 'Td':
            if len(operands) >= 2:
                tx, ty = float(operands[-2][1]), float(operands[-1][1])
                tlm = _mat_mul([1.0, 0.0, 0.0, 1.0, tx, ty], tlm)
                tm = tlm[:]
        elif op == 'TD':
            if len(operands) >= 2:
                tx, ty = float(operands[-2][1]), float(operands[-1][1])
                cur_leading = -ty
                tlm = _mat_mul([1.0, 0.0, 0.0, 1.0, tx, ty], tlm)
                tm = tlm[:]
        elif op == 'T*':
            tlm = _mat_mul([1.0, 0.0, 0.0, 1.0, 0.0, -cur_leading], tlm)
            tm = tlm[:]
        elif op == 'Tj':
            if operands and operands[-1][0] == 'str':
                emit_items([operands[-1]])
        elif op == 'TJ':
            if operands and operands[-1][0] == 'arr':
                emit_items(operands[-1][1])
        elif op == "'":
            tlm = _mat_mul([1.0, 0.0, 0.0, 1.0, 0.0, -cur_leading], tlm)
            tm = tlm[:]
            if operands and operands[-1][0] == 'str':
                emit_items([operands[-1]])
        elif op == '"':
            tlm = _mat_mul([1.0, 0.0, 0.0, 1.0, 0.0, -cur_leading], tlm)
            tm = tlm[:]
            if operands and operands[-1][0] == 'str':
                emit_items([operands[-1]])
        elif op == 'rg':
            if len(operands) >= 3:
                cur_color = (float(operands[-3][1]), float(operands[-2][1]), float(operands[-1][1]))
        elif op == 'g':
            if operands:
                v = float(operands[-1][1])
                cur_color = (v, v, v)
        elif op == 'k':
            if len(operands) >= 4:
                cc, mm, yy, kk = [float(operands[-4 + k][1]) for k in range(4)]
                cur_color = (
                    (1.0 - cc) * (1.0 - kk),
                    (1.0 - mm) * (1.0 - kk),
                    (1.0 - yy) * (1.0 - kk),
                )
        operands.clear()

    return runs
