"""Read Models rows from INF bytes; no file, registry, SetupAPI or driver operations.

parse() enumerates declarations, not the section Windows would choose.  Consult
inspect_models()['issues'] and raw_hits() before interpreting a negative.  A
'candidate' passes *only* the explicit architecture and OS version screen for
ARM32 Windows 10.0.15035; it is not evidence of signing or installability.
"""

import codecs
import csv
import re
from collections.abc import Iterable


# The section-aware readers in gpu-surface-providers/audit.py and
# gpu-i2c5-handoff/binding.py use this quoted-field / csv.reader approach.
# Do not import their media, PE or service-chain machinery into this reader.
_PUNCT = re.compile(r'"[^"]*"|[;=]')
_COMMAS = re.compile(r'"[^"]*"|[ \t]*,[ \t]*')
_TOKEN = re.compile(r'%%|%([^%]+)%')
_EOL = re.compile(r'\r\n|\r|\n')
_FOREIGN = {'ntamd64', 'ntarm64', 'ntx86', 'ntia64'}
_TARGET = (10, 0, 15035)


def _decode(data: bytes) -> tuple[str, str]:
    if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        raise ValueError('unsupported UTF-32 INF')
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        codec = 'utf-16-le' if data.startswith(codecs.BOM_UTF16_LE) else 'utf-16-be'
        text, encoding = data[2:].decode(codec), codec + ' (BOM)'
    elif data.startswith(codecs.BOM_UTF8):
        text, encoding = data.decode('utf-8-sig'), 'utf-8-sig'
    elif b'\0' in data:
        # BOM-less UTF-16: infer byte order from NULs in ASCII INF syntax.
        even = data[::2].count(0)
        odd = data[1::2].count(0)
        if max(even, odd) * 8 < len(data) or min(even, odd) * 4 >= max(even, odd):
            raise ValueError('ambiguous NUL-containing INF')
        codec = 'utf-16-le' if odd > even else 'utf-16-be'
        text, encoding = data.decode(codec), codec + ' (heuristic)'
    else:
        try:
            text, encoding = data.decode('utf-8'), 'utf-8'
        except UnicodeDecodeError:
            # No reliable code page is recorded in a legacy byte stream.
            text, encoding = data.decode('cp1252'), 'cp1252 (assumed)'
    if '\0' in text:
        raise ValueError('embedded NUL in decoded INF')
    return text, encoding


def _partition(text, separator):
    # Quoted runs (including adjacent runs at doubled quotes) are opaque.
    for token in _PUNCT.finditer(text):
        if token[0] == separator:
            return text[:token.start()], text[token.end():]
    return text, None


def _logical_lines(text):
    start, pending = 0, []
    for number, physical in enumerate(_EOL.split(text), 1):
        code = _partition(physical, ';')[0].strip()
        if not code:
            continue
        if not pending:
            start = number
        if code.endswith('\\'):
            pending.append(code[:-1])
        else:
            yield start, ''.join(pending) + code
            pending.clear()
    if pending:
        raise ValueError(f'line {start}: unfinished INF continuation')


def _scalar(text):
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] == '"':
        return text[1:-1].replace('""', '"')
    return text


def _fields(text):
    # csv skips only spaces, but an INF can use tabs around separators too.
    cleaned = _COMMAS.sub(lambda m: m[0] if m[0].startswith('"') else ',', text.strip())
    return [s.strip() for s in next(csv.reader([cleaned], strict=True))]


def _sections(text):
    sections, spelling = {}, {}
    current = None
    for line, code in _logical_lines(text):
        if code.startswith('[') and code.endswith(']'):
            name = _scalar(code[1:-1])
            current = name.casefold()
            spelling.setdefault(current, name)
            sections.setdefault(current, [])
        elif current is not None:
            sections[current].append((line, code))
    return sections, spelling


def _strings(entries):
    table = {}
    for _, code in entries:
        key, rhs = _partition(code, '=')
        if rhs is not None:
            table[_scalar(key).casefold()] = _scalar(rhs)
    return table


def _expand(field, table, missing):
    def lookup(m):
        if m[0] == '%%':
            return '%'
        value = table.get(m[1].casefold())
        if value is None:
            missing.add(m[0])
            return m[0]
        # INF string entries are literals, not a second CSV record or program.
        # Leave nested/unresolved placeholders visible for manual review.
        missing.update(t[0] for t in _TOKEN.finditer(value) if t[0] != '%%')
        return value.replace('%%', '%')
    return _TOKEN.sub(lookup, field)


def _target(decoration):
    arch, *version = decoration.casefold().split('.')
    if arch in _FOREIGN:
        return 'foreign', 'excluded'
    if arch == 'ntarm':
        family = 'arm32'
    elif not decoration or arch == 'nt':
        family = 'neutral'
    else:
        return 'unknown', 'indeterminate'
    # NTarch.major.minor.product_type.suite_mask.build; no product/suite
    # assumptions, winner selection, OS-specific INF validation or ranking.
    if not version:
        return family, 'candidate'
    if len(version) > 5:
        return family, 'indeterminate'
    major, minor, product, suite, build = (version + [''] * 5)[:5]
    if any(s and not re.fullmatch(r'[0-9]{1,10}', s) for s in (major, minor, build)):
        return family, 'indeterminate'
    if not major or (build and not minor):
        return family, 'indeterminate'
    floor = int(major), int(minor or 0)
    if floor > _TARGET[:2] or (floor == _TARGET[:2] and int(build or 0) > _TARGET[2]):
        return family, 'excluded'
    return family, 'indeterminate' if product or suite else 'candidate'


def inspect_models(data: bytes) -> dict:
    """Return rows, references, issues, status and encoding. Lines are 1-based.

    Enumerate each explicitly referenced section, never prefix-matching sibling
    headers. Check default and localized Strings tables separately (with default
    fallback); a localized-only alternative is evidence, not an active-language
    decision. Deduplicate identical physical rows while retaining string contexts.
    Unsupported encodings or unfinished continuations raise ValueError rather than
    silently reporting an empty file. This is not an INF validator.
    """
    text, encoding = _decode(data)
    sections, spelling = _sections(text)
    rows, references, issues = {}, {}, []
    result = dict(encoding=encoding, status='parsed', rows=[], references=[], issues=issues)
    manufacturer = sections.get('manufacturer', [])
    if not manufacturer:
        result['status'] = ('no_sections' if not sections else
                            'no_manufacturer' if 'manufacturer' not in sections else 'empty_manufacturer')
        return result
    default = _strings(sections.get('strings', []))
    locales = [s for s in sections if re.fullmatch(r'strings\.[0-9a-f]{4}', s)]
    if 'strings' in sections or not locales:
        locales.insert(0, 'strings')

    def fields(line, text, locale):
        try:
            return _fields(text)
        except csv.Error as exc:
            issues.append(dict(line=line, strings=locale, reason=f'malformed fields: {exc}'))
            return None

    def expanded(line, parts, table, locale):
        missing = set()
        values = [_expand(p, table, missing) for p in parts]
        if missing:
            issues.append(dict(line=line, strings=locale, reason='unresolved string tokens',
                               tokens=sorted(missing)))
        return values

    for locale in locales:
        table = default if locale == 'strings' else {**default, **_strings(sections[locale])}
        context = spelling.get(locale, '')
        for mfg_line, code in manufacturer:
            key, rhs = _partition(code, '=')
            parts = fields(mfg_line, rhs or '', context)
            if parts is None:
                continue
            # The shorthand is a manufacturer name with no separate base name.
            base, *decorations = parts or ['']
            base, *decorations = expanded(mfg_line, [base or _scalar(key), *decorations], table, context)
            for decoration in decorations or ['']:
                declared = base + ('.' + decoration if decoration else '')
                name = declared.casefold()
                ref = name, decoration.casefold(), locale
                if ref in references:
                    references[ref]['manufacturer_lines'].append(mfg_line)
                    continue
                family, applicability = _target(decoration)
                references[ref] = dict(model_section=spelling.get(name, declared), decoration=decoration,
                                       target_family=family, applicability=applicability, exists=name in sections,
                                       manufacturer_lines=[mfg_line], strings=context)
                if name not in sections:
                    issues.append(dict(line=mfg_line, strings=context, reason='referenced section absent',
                                       model_section=declared))
                    continue
                for line, model in sections[name]:
                    caption, value = _partition(model, '=')
                    if not caption.strip() or value is None:
                        issues.append(dict(line=line, strings=context, reason='not a Models assignment'))
                        continue
                    values = fields(line, value, context)
                    if values is None:
                        continue
                    if not values or not values[0]:
                        issues.append(dict(line=line, strings=context, reason='empty install field'))
                        continue
                    install, *id_fields = expanded(line, values, table, context)
                    ids = [i.upper() for i in id_fields]
                    row_key = line, decoration.casefold(), install, tuple(ids)
                    if row_key not in rows:
                        rows[row_key] = dict(model_section=spelling[name], decoration=decoration,
                                             install=install, ids=[i for i in ids if i],
                                             hardware_id=ids[0] if ids else '',
                                             compatible_ids=[i for i in ids[1:] if i],
                                             target_family=family, applicability=applicability,
                                             line=line, manufacturer_line=mfg_line, string_sections=[])
                    rows[row_key]['string_sections'].append(context)
    result.update(rows=list(rows.values()), references=list(references.values()))
    if not rows:
        result['status'] = 'no_model_rows'
    return result


def parse(data: bytes) -> list[dict]:
    """Return all directly declared Models rows, including foreign/indeterminate rows."""
    return inspect_models(data)['rows']


def match(rows: Iterable[dict], device_id: str) -> list[dict]:
    """Case-insensitive exact membership only. No wildcards, ID synthesis or ranking."""
    needle = device_id.upper()
    return [row for row in rows if needle in row['ids']]


def raw_hits(data: bytes, markers: Iterable[str]) -> list[dict]:
    """Return each literal marker/physical-line pair, even outside parseable Models.

    Text is decoded but otherwise unmodified (no comments stripped, strings
    expanded, or continuations joined). Raw hits do not establish ID matches.
    """
    if isinstance(markers, str):
        markers = [markers]
    needles = dict.fromkeys(s.upper() for s in markers)
    if '' in needles:
        raise ValueError('empty raw marker')
    hits = []
    decoded, _ = _decode(data)
    for line, text in enumerate(_EOL.split(decoded), 1):
        upper = text.upper()
        for marker in needles:
            if marker in upper:
                hits.append(dict(marker=marker, line=line, text=text))
    return hits
