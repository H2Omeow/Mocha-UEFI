"""Run with python3 -B -m unittest -v test_models in this directory. No media fixtures."""

import codecs
import unittest

from models import inspect_models, match, parse, raw_hits


TARGET = r'ACPI\MOCH0002'
CONTROL = r'HDAUDIO\FUNC_01'


class ModelsTest(unittest.TestCase):
    def test_hardware_and_compatible_ids_remain_positional(self):
        data = br'''[Manufacturer]
Board=Audio
[Audio]
Primary=BoardInstall, acpi\moch0002, *moch0002, AcPi\PNP0C50
%desc%=HdAudModel, ,HDAUDIO\FUNC_01
NoId=LegacyInstall
'''
        rows = parse(data)
        self.assertEqual(len(rows), 3)
        primary, hdaudio, legacy = rows
        self.assertEqual((primary['model_section'], primary['decoration'], primary['install'],
                          primary['hardware_id'], primary['line']), ('Audio', '', 'BoardInstall', TARGET, 4))
        self.assertEqual(primary['ids'], [TARGET, '*MOCH0002', r'ACPI\PNP0C50'])
        self.assertEqual(primary['compatible_ids'], primary['ids'][1:])
        self.assertEqual(hdaudio['hardware_id'], '')
        self.assertEqual(hdaudio['compatible_ids'], [CONTROL])
        self.assertEqual(hdaudio['ids'], [CONTROL])
        self.assertEqual(legacy['ids'], [])
        self.assertEqual(match(rows, CONTROL.lower()), [hdaudio])
        self.assertEqual(match(rows, r'acpi\pnp0c50'), [primary])
        self.assertEqual(match(rows, 'MOCH0002'), [])
        self.assertEqual(match(rows, ''), [])

    def test_explicit_decorations_are_enumerated_not_ranked(self):
        cases = {
            'NT': ('neutral', 'candidate'), 'NTarm': ('arm32', 'candidate'),
            'NTarm.6.3': ('arm32', 'candidate'), 'NTarm.10.0...15035': ('arm32', 'candidate'),
            'NTarm.10.0...15036': ('arm32', 'excluded'), 'NTarm.11.0': ('arm32', 'excluded'),
            'NTarm.10.0.1': ('arm32', 'indeterminate'), 'NTarm.current': ('arm32', 'indeterminate'),
            'NTamd64': ('foreign', 'excluded'), 'NTarm64.10.0': ('foreign', 'excluded'),
            'NTx86': ('foreign', 'excluded'), 'NTunrecognized': ('unknown', 'indeterminate'),
        }
        header = '[Manufacturer]\nMaker=Board,' + ','.join(cases)
        body = ''.join(f'\n[BoaRd.{dec}]\nd=Install,{TARGET}' for dec in cases)
        orphan = '\n[Board]\nd=Orphan,' + TARGET + '\n[Board.NTamd64.6.0]\nd=Orphan,' + TARGET
        rows = parse((header + body + orphan).encode('ascii'))
        self.assertEqual({r['decoration']: (r['target_family'], r['applicability']) for r in rows}, cases)
        self.assertEqual(len(rows), len(cases))
        self.assertEqual({r['model_section'] for r in rows}, {'BoaRd.' + dec for dec in cases})
        self.assertEqual(match(rows, TARGET.lower()), rows)  # No automatic architecture filter.

    def test_misleading_raw_hits_are_not_model_ids(self):
        text = r'''[Manufacturer]
Maker=OnlyHere
[OnlyHere]
"ACPI\MOCH0002; caption" = Install, ACPI\OTHER
InstallOnly=ACPI\MOCH0002, ACPI\OTHER
Prefix=Install,ACPI\MOCH00020
Comment=Install,ROOT\OTHER ; ACPI\MOCH0002
[OnlyHere.NTarm]
NotDeclared=Install,ACPI\MOCH0002
[Install]
Include=ACPI\MOCH0002, other.inf
Needs=ACPI\MOCH0002,a.service
[Install.Services]
AddService=acpi\moch0002,2,Service
[Strings]
Unused="ACPI\MOCH0002"
; Full-line ACPI\MOCH0002
'''
        data = text.replace('\n', '\r\n').encode('ascii')
        rows = parse(data)
        self.assertEqual(len(rows), 4)
        self.assertEqual(match(rows, TARGET), [])
        self.assertEqual([r['install'] for r in match(rows, TARGET + '0')], ['Install'])
        hits = raw_hits(data, [TARGET.lower(), TARGET])
        self.assertEqual([h['line'] for h in hits], [4, 5, 6, 7, 9, 11, 12, 14, 16, 17])
        for hit in hits:
            self.assertEqual(hit['marker'], TARGET)
            self.assertEqual(hit['text'], text.splitlines()[hit['line'] - 1])

    def test_csv_comments_continuation_and_post_split_expansion(self):
        text = r'''[mAnUfAcTuReR]
"Maker; = ""quoted""" = %base%, %arch%
[BoArD.List.NTaRm]
"literal = key; ""quote""" = %install%, %bus%\%model%, \
    "USB\ctl,01",  %opaque% ; comment,ACPI\FAKE
[Strings]
BASE = "Board.List"
Arch = "NTarm"
Install = "Inst; ""L,R"""
Bus = ACPI
Model = moch0002
Opaque = "ROOT\literal,ACPI\FAKE"
'''
        data = text.replace(',  %opaque%', ',\t%opaque%').encode('ascii')
        report = inspect_models(data)
        self.assertEqual(report['issues'], [])
        row, = report['rows']
        self.assertEqual((row['model_section'], row['decoration'], row['line']), ('BoArD.List.NTaRm', 'NTarm', 4))
        self.assertEqual(row['install'], 'Inst; "L,R"')
        self.assertEqual(row['ids'], [TARGET, r'USB\CTL,01', r'ROOT\LITERAL,ACPI\FAKE'])
        self.assertFalse(match([row], r'ACPI\FAKE'))
        self.assertEqual(raw_hits(data, TARGET), [])  # The exact ID exists only after expansion.

    def test_duplicate_references_and_localized_strings(self):
        data = br'''[Manufacturer]
First=M,NTarm
Second=m,ntARM
[M.NTARM]
%caption%=Inst,%id%
[Strings]
id=ACPI\MOCH0002
[Strings.0409]
caption=Caption only
[Strings.0404]
id=HDAUDIO\FUNC_01
'''
        report = inspect_models(data)
        self.assertEqual(report['issues'], [])
        primary, localized = report['rows']
        self.assertEqual(primary['ids'], [TARGET])
        self.assertEqual(primary['string_sections'], ['Strings', 'Strings.0409'])
        self.assertEqual(localized['ids'], [CONTROL])
        self.assertEqual(localized['string_sections'], ['Strings.0404'])
        self.assertTrue(all(r['manufacturer_lines'] == [2, 3] for r in report['references']))

    def test_ansi_and_unicode(self):
        text = '[Manufacturer]\rCaf\xe9=Audio\r[Audio]\r\"Contr\xf4le\"=Mod\xe8le,' + TARGET.lower()
        for codec, bom in [('cp1252', b''), ('utf-8', b''), ('utf-8', codecs.BOM_UTF8),
                           ('utf-16-le', codecs.BOM_UTF16_LE), ('utf-16-be', codecs.BOM_UTF16_BE),
                           ('utf-16-le', b''), ('utf-16-be', b'')]:
            with self.subTest(codec=codec, bom=bom):
                data = bom + text.encode(codec)
                report = inspect_models(data)
                self.assertTrue(report['encoding'].startswith(codec))
                row, = report['rows']
                self.assertEqual(row['install'], 'Mod\xe8le')
                self.assertEqual(row['ids'], [TARGET])
                self.assertEqual(raw_hits(data, TARGET), [dict(marker=TARGET, line=4, text=text.split('\r')[3])])

    def test_ancillary_or_empty_is_not_a_parsed_negative(self):
        for data, status in [(b'; empty', 'no_sections'), (b'other format', 'no_sections'),
                             (b'[Version]\nSignature="$Windows NT$"', 'no_manufacturer'),
                             (b'[Manufacturer]\n; empty', 'empty_manufacturer'),
                             (b'[Manufacturer]\nMaker=Models\n[Models]\n; empty', 'no_model_rows')]:
            with self.subTest(status=status, data=data):
                self.assertEqual(inspect_models(data)['status'], status)
                self.assertEqual(parse(data), [])
        ref, = inspect_models(b'[Manufacturer]\nM=Empty,NTarm64\n[Empty.NTarm64]')['references']
        self.assertEqual((ref['exists'], ref['model_section'], ref['target_family']), (True, 'Empty.NTarm64', 'foreign'))

    def test_missing_or_malformed_references_remain_reviewable(self):
        data = br'''[Manufacturer]
Maker=M,NTarm,NTarm64
[M.NTarm]
UndeclaredString=Install,%Unknown%
Malformed=Install,"ACPI\MOCH0002
'''
        report = inspect_models(data)
        self.assertEqual(report['status'], 'parsed')
        self.assertEqual(report['rows'][0]['ids'], ['%UNKNOWN%'])
        self.assertEqual([issue['line'] for issue in report['issues']], [4, 5, 2])
        self.assertFalse(report['references'][-1]['exists'])
        self.assertEqual(raw_hits(data, TARGET)[0]['line'], 5)
        self.assertEqual(match(report['rows'], TARGET), [])

    def test_implicit_manufacturer_name_and_repeated_section(self):
        data = b'[Manufacturer]\n%Maker%\n[Example]\na=A,acpi\\pnp0c50\n[example]\nb=B,*pnp0c02\n[Strings]\nMaker=Example'
        a, b = parse(data)
        self.assertEqual(a['ids'], [r'ACPI\PNP0C50'])
        self.assertEqual(b['ids'], ['*PNP0C02'])
        self.assertEqual([a['line'], b['line']], [4, 6])

    def test_bad_input_is_not_a_clean_empty_result(self):
        for data in [codecs.BOM_UTF32_LE + b'\0' * 4, codecs.BOM_UTF16_LE + b'x', b'\0\0']:
            with self.subTest(data=data), self.assertRaises(ValueError):
                parse(data)
        with self.assertRaisesRegex(ValueError, 'unfinished'):
            parse(b'[Manufacturer]\nM=M,\\')
        with self.assertRaises(ValueError):
            raw_hits(b'; empty', [''])


if __name__ == '__main__':
    unittest.main()
