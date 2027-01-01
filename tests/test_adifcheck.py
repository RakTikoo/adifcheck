"""Tests for adifcheck.

The two strongest pins are the official ADIF 3.1.8 test QSO files
(tests/fixtures/): 6202 records generated from the spec's own tables.
The core checker must report ZERO errors on both, in .adi and .adx form.
Everything else is unit tests over small synthetic logs.
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adifcheck import core
from adifcheck.cli import main

FIXTURES = ROOT / "tests" / "fixtures"
OFFICIAL_ADI = FIXTURES / "ADIF_318_test_QSOs_2026_10_12.adi"
OFFICIAL_ADX = FIXTURES / "ADIF_318_test_QSOs_2026_10_12.adx"


def run_cli(*argv):
    return main(list(argv))


def check_text(text, packs=frozenset()):
    parsed = core.parse_adi(text)
    return core.check_parsed(parsed, packs)


def one_record(**fields):
    tags = "".join(f"<{k}:{len(str(v))}>{v}" for k, v in fields.items())
    return f"<EOH>\n{tags}<EOR>"


class TestSpecData(unittest.TestCase):
    def test_counts_match_adif_318(self):
        self.assertEqual(core.SPEC["version"], "3.1.8")
        self.assertEqual(len(core.SPEC["bands"]), 33)
        self.assertEqual(len(core.SPEC["enums"]["Mode"]["values"]), 91)
        self.assertEqual(len(core.SPEC["submodes"]), 188)
        self.assertEqual(len(core.SPEC["enums"]["Propagation_Mode"]["values"]), 20)
        self.assertEqual(len(core.SPEC["fields"]), 185)
        self.assertEqual(len(core.SPEC["enums"]["DXCC_Entity_Code"]["values"]), 403)

    def test_every_submode_points_at_a_real_mode(self):
        modes = core.SPEC["enums"]["Mode"]["values"]
        for sub, mode in core.SPEC["submodes"].items():
            self.assertIn(mode, modes, f"submode {sub} -> unknown mode {mode}")

    def test_ft8_is_a_mode_in_318_not_a_submode(self):
        # ADIF 3.1.8 promoted FT8 to a full mode; FT4 stayed a submode.
        self.assertIn("FT8", core.SPEC["enums"]["Mode"]["values"])
        self.assertNotIn("FT8", core.SPEC["submodes"])
        self.assertEqual(core.SPEC["submodes"]["FT4"], "MFSK")

    def test_band_ranges_are_sane(self):
        for name, (lo, hi) in core.SPEC["bands"].items():
            self.assertGreater(hi, lo, name)
        self.assertEqual(core.SPEC["bands"]["20M"], [14.0, 14.35])

    def test_eqsl_tables_extracted(self):
        self.assertEqual(len(core.EQSL["modes"]), 50)
        self.assertEqual(core.EQSL["limits"]["CALL"], 13)
        self.assertEqual(core.EQSL["modes"]["MFSK"][:3],
                         ["FST4", "FST4W", "FT2"])


class TestLengthTokenLimit(unittest.TestCase):
    def test_length_tokens_up_to_ten_digits_are_accepted(self):
        # Leading zeros are import-only in ADIF 3.1.8 section IV.A.1.
        for width in (1, 9, 10):
            with self.subTest(width=width):
                parsed = core.parse_adi(
                    f"<EOH><CALL:{'4'.zfill(width)}>W1AW<EOR>")
                self.assertEqual(parsed.findings, [])
                self.assertEqual(parsed.records[0].get("CALL"), "W1AW")

    def test_ten_digit_zero_length_and_typed_fields(self):
        parsed = core.parse_adi(
            "<EOH><CALL:4>W1AW<COMMENT:0000000000>"
            "<NAME:0000000001:S>x<EOR>")
        self.assertEqual(parsed.findings, [])
        self.assertEqual(parsed.records[0].get("COMMENT"), "")
        self.assertEqual(parsed.records[0].get("NAME"), "x")

    def test_oversized_tokens_are_rejected_before_integer_conversion(self):
        for width in (11, 30, 5000):
            for digit in ("0", "9"):
                with self.subTest(width=width, digit=digit):
                    with patch.object(core, "int", create=True,
                                      side_effect=AssertionError("must not convert")):
                        parsed = core.parse_adi(
                            f"<EOH><COMMENT:{digit * width}>x<EOR>")
                    self.assertTrue(parsed.findings)
                    self.assertEqual(parsed.findings[0].rule, "syntax")
                    self.assertIn(f"({width} digits)", parsed.findings[0].message)

    def test_ten_digit_large_value_is_a_truncated_field_not_an_oversized_token(self):
        parsed = core.parse_adi("<EOH><COMMENT:9999999999>x")
        self.assertEqual(len(parsed.findings), 1)
        self.assertIn("file ends inside field", parsed.findings[0].message)

    def test_oversized_token_cli_is_a_clean_syntax_finding(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "oversized.adi"
            src.write_text(f"<EOH><COMMENT:{'9' * 5000}>x<EOR>", encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-m", "adifcheck", str(src), "--json"],
                cwd=ROOT, capture_output=True, text=True, timeout=5)
            self.assertEqual(proc.returncode, 1, proc.stderr)
            self.assertNotIn("Traceback", proc.stderr)
            data = json.loads(proc.stdout)
            self.assertGreater(data[0]["errors"], 0)
            self.assertTrue(any(f["rule"] == "syntax" for f in data[0]["findings"]))


class TestOfficialTestFiles(unittest.TestCase):
    def test_official_adi_zero_errors(self):
        parsed = core.parse_file(str(OFFICIAL_ADI))
        self.assertEqual(len(parsed.records), 6202)
        findings = core.check_parsed(parsed, frozenset())
        errors = [f for f in findings if f.severity == "error"]
        self.assertEqual(errors, [], [f.line() for f in errors[:5]])

    def test_official_adx_zero_errors(self):
        parsed = core.parse_file(str(OFFICIAL_ADX))
        self.assertEqual(len(parsed.records), 6202)
        findings = core.check_parsed(parsed, frozenset())
        errors = [f for f in findings if f.severity == "error"]
        self.assertEqual(errors, [], [f.line() for f in errors[:5]])

    def test_official_files_agree(self):
        adi = core.check_parsed(core.parse_file(str(OFFICIAL_ADI)), frozenset())
        adx = core.check_parsed(core.parse_file(str(OFFICIAL_ADX)), frozenset())
        self.assertEqual(len(adi), len(adx))


class TestCleanAndMessyExamples(unittest.TestCase):
    def test_clean_example_is_clean_with_packs(self):
        rc = run_cli(str(ROOT / "examples" / "clean.adi"), "--lotw", "--eqsl")
        self.assertEqual(rc, 0)

    def test_messy_example_fails(self):
        rc = run_cli(str(ROOT / "examples" / "messy.adi"), "--lotw", "--eqsl")
        self.assertEqual(rc, 1)

    def test_adx_example_is_clean(self):
        rc = run_cli(str(ROOT / "examples" / "sample.adx"))
        self.assertEqual(rc, 0)


class TestCoreRules(unittest.TestCase):
    def _errors(self, text, packs=frozenset()):
        return [f for f in check_text(text, packs) if f.severity == "error"]

    def test_contest_id_advisory_enumeration(self):
        fields = dict(CALL="W1AW", QSO_DATE="20261101", TIME_ON="1800",
                      BAND="20m", MODE="SSB")
        for value in ("ARRL-FIELD-DAY", "arrl-field-day"):
            with self.subTest(value=value):
                findings = check_text(one_record(**fields, CONTEST_ID=value))
                self.assertEqual([f for f in findings if f.field == "CONTEST_ID"], [])
        findings = check_text(one_record(**fields, CONTEST_ID="ARRL-FIED-DAY"))
        contest = [f for f in findings if f.field == "CONTEST_ID"]
        self.assertEqual(len(contest), 1)
        self.assertEqual(contest[0].severity, "warning")
        self.assertIn("Contest ID enumeration", contest[0].message)
        self.assertIn("typo", contest[0].message)
        self.assertFalse(any(f.severity == "error" for f in findings))

    def test_bad_band(self):
        fs = self._errors(one_record(CALL="W1AW", QSO_DATE="20261101",
                                     TIME_ON="1800", BAND="25m", MODE="SSB"))
        self.assertEqual([f.field for f in fs], ["BAND"])

    def test_band_freq_disagreement(self):
        fs = self._errors(one_record(CALL="W1AW", QSO_DATE="20261101",
                                     TIME_ON="1800", BAND="20m",
                                     FREQ="7.074", MODE="SSB"))
        self.assertEqual([(f.field, f.rule) for f in fs],
                         [("BAND", "band-freq")])

    def test_band_freq_agreement_passes(self):
        self.assertEqual(self._errors(one_record(
            CALL="W1AW", QSO_DATE="20261101", TIME_ON="1800", BAND="20m",
            FREQ="14.230", MODE="SSB")), [])

    def test_submode_in_mode_field(self):
        fs = self._errors(one_record(CALL="W1AW", QSO_DATE="20261101",
                                     TIME_ON="1800", BAND="40m", MODE="FT4"))
        self.assertEqual([f.rule for f in fs], ["mode-is-submode"])
        self.assertIn("MFSK", fs[0].message)

    def test_submode_wrong_mode(self):
        fs = self._errors(one_record(CALL="W1AW", QSO_DATE="20261101",
                                     TIME_ON="1800", BAND="20m", MODE="SSB",
                                     SUBMODE="FT4"))
        self.assertEqual([f.rule for f in fs], ["submode-mode"])

    def test_unknown_submode(self):
        fs = self._errors(one_record(CALL="W1AW", QSO_DATE="20261101",
                                     TIME_ON="1800", BAND="20m", MODE="SSB",
                                     SUBMODE="WIBBLE"))
        self.assertEqual([f.rule for f in fs], ["submode"])

    def test_impossible_date(self):
        fs = self._errors(one_record(CALL="W1AW", QSO_DATE="20261301",
                                     TIME_ON="1800", BAND="20m", MODE="SSB"))
        self.assertEqual([f.rule for f in fs], ["date"])

    def test_impossible_time(self):
        fs = self._errors(one_record(CALL="W1AW", QSO_DATE="20261101",
                                     TIME_ON="2561", BAND="20m", MODE="SSB"))
        self.assertEqual([f.rule for f in fs], ["time"])

    def test_bad_number_format(self):
        fs = self._errors(one_record(CALL="W1AW", QSO_DATE="20261101",
                                     TIME_ON="1800", BAND="20m", MODE="SSB",
                                     TX_PWR="+100"))
        self.assertEqual([f.rule for f in fs], ["number"])

    def test_age_out_of_range(self):
        fs = self._errors(one_record(CALL="W1AW", QSO_DATE="20261101",
                                     TIME_ON="1800", BAND="20m", MODE="SSB",
                                     AGE="250"))
        self.assertEqual([f.rule for f in fs], ["range"])

    def test_boolean_must_be_y_or_n(self):
        fs = self._errors(one_record(CALL="W1AW", QSO_DATE="20261101",
                                     TIME_ON="1800", BAND="20m", MODE="SSB",
                                     SWL="X"))
        self.assertEqual([f.rule for f in fs], ["boolean"])

    def test_duplicate_field(self):
        text = ("<EOH>\n<CALL:4>W1AW<CALL:4>W1AW<BAND:3>20m"
                "<MODE:3>SSB<QSO_DATE:8>20261101<TIME_ON:4>1800<EOR>")
        fs = self._errors(text)
        self.assertEqual([f.rule for f in fs], ["duplicate-field"])

    def test_unknown_field_warns_not_errors(self):
        findings = check_text(one_record(
            CALL="W1AW", QSO_DATE="20261101", TIME_ON="1800", BAND="20m",
            MODE="SSB", JUNKFIELD="x"))
        self.assertEqual([(f.severity, f.rule) for f in findings],
                         [("warning", "unknown-field")])

    def test_satellite_missing_prop_mode_warns_in_core(self):
        findings = check_text(one_record(
            CALL="W1AW", QSO_DATE="20261101", TIME_ON="1800", BAND="70cm",
            MODE="FM", SAT_NAME="AO-91"))
        self.assertEqual([(f.severity, f.rule) for f in findings],
                         [("warning", "sat-pairing")])

    def test_missing_minimum_warns_in_core(self):
        findings = check_text(one_record(CALL="W1AW", TIME_ON="1800"))
        self.assertTrue(any(f.rule == "minimum-fields" and
                            f.severity == "warning" for f in findings))

    def test_grid_two_chars_valid(self):
        self.assertEqual(self._errors(one_record(
            CALL="W1AW", QSO_DATE="20261101", TIME_ON="1800", BAND="20m",
            MODE="SSB", GRIDSQUARE="IO")), [])

    def test_location_lowercase_hemisphere_ok(self):
        self.assertEqual(self._errors(one_record(
            CALL="W1AW", QSO_DATE="20261101", TIME_ON="1800", BAND="20m",
            MODE="SSB", LAT="s018 28.430")), [])

    def test_location_wrong_hemisphere_letter(self):
        fs = self._errors(one_record(
            CALL="W1AW", QSO_DATE="20261101", TIME_ON="1800", BAND="20m",
            MODE="SSB", LAT="W021 22.892"))
        self.assertEqual([f.rule for f in fs], ["location"])


class TestPacks(unittest.TestCase):
    def _findings(self, text, packs):
        return check_text(text, packs)

    def test_lotw_minimum_is_error(self):
        fs = self._findings(one_record(CALL="W1AW", TIME_ON="1800"), {"lotw"})
        self.assertTrue(any(f.rule == "minimum-fields" and
                            f.severity == "error" for f in fs))

    def test_lotw_satellite_pairing_is_error(self):
        fs = self._findings(one_record(
            CALL="W1AW", QSO_DATE="20261101", TIME_ON="1800", BAND="70cm",
            MODE="FM", SAT_NAME="AO-91"), {"lotw"})
        self.assertTrue(any(f.rule == "sat-pairing" and f.pack == "lotw"
                            and f.severity == "error" for f in fs))

    def test_lotw_duplicate_qso(self):
        rec = one_record(CALL="W1AW", QSO_DATE="20261101", TIME_ON="180000",
                         BAND="20m", MODE="SSB")
        text = "<EOH>\n" + rec.replace("<EOH>\n", "") + "\n" + \
            rec.replace("<EOH>\n", "") + "\n"
        fs = self._findings(text, {"lotw"})
        self.assertTrue(any(f.rule == "lotw-duplicate" for f in fs))

    def test_eqsl_call_too_long(self):
        fs = self._findings(one_record(
            CALL="W1AW/PORTABLE123", QSO_DATE="20261101", TIME_ON="1800",
            BAND="20m", MODE="SSB"), {"eqsl"})
        self.assertTrue(any(f.rule == "eqsl-length" and f.field == "CALL"
                            for f in fs))

    def test_eqsl_630m_is_warning_not_error(self):
        fs = self._findings(one_record(
            CALL="W1AW", QSO_DATE="20261101", TIME_ON="1800", BAND="630m",
            MODE="CW"), {"eqsl"})
        self.assertTrue(any(f.rule == "eqsl-band" and
                            f.severity == "warning" for f in fs))

    def test_eqsl_requires_band_or_freq_or_sat_mode(self):
        fs = self._findings(one_record(
            CALL="W1AW", QSO_DATE="20261101", TIME_ON="1800",
            MODE="SSB"), {"eqsl"})
        self.assertTrue(any(f.rule == "eqsl-minimum" for f in fs))


class TestParsing(unittest.TestCase):
    def test_length_mismatch_reported(self):
        text = ("<EOH>\n<CALL:3>W1AW<BAND:3>20m<MODE:3>SSB"
                "<QSO_DATE:8>20261101<TIME_ON:4>1800<EOR>")
        fs = check_text(text)
        self.assertTrue(any(f.rule == "syntax" for f in fs))

    def test_missing_eor_reported(self):
        text = ("<EOH>\n<CALL:4>W1AW<BAND:3>20m<MODE:3>SSB"
                "<QSO_DATE:8>20261101<TIME_ON:4>1800")
        fs = check_text(text)
        self.assertTrue(any("no <EOR>" in f.message for f in fs))

    def test_multiline_value_parsed_by_length(self):
        text = ("<EOH>\n<CALL:4>W1AW<BAND:3>20m<MODE:3>SSB"
                "<QSO_DATE:8>20261101<TIME_ON:4>1800"
                "<NOTES:17>line one\nline two<EOR>")
        parsed = core.parse_adi(text)
        self.assertEqual(parsed.records[0].get("NOTES"), "line one\nline two")

    def test_headerless_file_parses(self):
        text = ("<CALL:4>W1AW<BAND:3>20m<MODE:3>SSB"
                "<QSO_DATE:8>20261101<TIME_ON:4>1800<EOR>")
        parsed = core.parse_adi(text)
        self.assertEqual(len(parsed.records), 1)

    def test_lowercase_tags_and_field_names(self):
        text = ("<eoh>\n<call:4>W1AW<band:3>20m<mode:3>SSB"
                "<qso_date:8>20261101<time_on:4>1800<eor>")
        parsed = core.parse_adi(text)
        self.assertEqual(parsed.records[0].get("CALL"), "W1AW")

    def test_adx_basic(self):
        parsed = core.parse_file(str(ROOT / "examples" / "sample.adx"))
        self.assertEqual(len(parsed.records), 2)
        self.assertEqual(parsed.records[0].get("MODE"), "SSB")

    def test_adx_malformed_xml_is_one_line_error(self):
        with tempfile.NamedTemporaryFile("w", suffix=".adx",
                                         delete=False) as fh:
            fh.write("<ADX><RECORDS><RECORD><CALL>W1AW</CALL></RECORD>")
            name = fh.name
        with self.assertRaises(core.AdifError) as ctx:
            core.parse_file(name)
        self.assertNotIn("\n", str(ctx.exception))

    def test_empty_file_is_one_line_error(self):
        with tempfile.NamedTemporaryFile("w", suffix=".adi",
                                         delete=False) as fh:
            name = fh.name
        with self.assertRaises(core.AdifError):
            core.parse_file(name)

    def test_missing_file_is_one_line_error(self):
        with self.assertRaises(core.AdifError) as ctx:
            core.parse_file("/nonexistent/nope.adi")
        self.assertIn("not found", str(ctx.exception))


class TestReviewRegressions(unittest.TestCase):
    """Every probe the independent review caught, pinned as a test."""

    def test_absurd_length_is_a_finding_not_a_traceback(self):
        text = "<EOH>\n<CALL:" + "9" * 5000 + ">W1AW<EOR>"
        findings = check_text(text)
        self.assertTrue(any(f.rule == "syntax" for f in findings))

    def test_import_only_value_warns(self):
        self.assertIn("enum-import-only", {f.rule for f in check_text(one_record(
            CALL="W1AW", QSO_DATE="20261101", TIME_ON="1800", BAND="20m",
            MODE="SSB", QSL_RCVD="V"))})

    def test_deleted_dxcc_warns(self):
        self.assertIn("enum-deleted", {f.rule for f in check_text(one_record(
            CALL="W1AW", QSO_DATE="20261101", TIME_ON="1800", BAND="20m",
            MODE="SSB", DXCC="2"))})

    def test_bundled_marker_sets_are_not_empty(self):
        self.assertGreaterEqual(
            len(core.SPEC["enums"]["Mode"]["import_only"]), 40)
        self.assertGreaterEqual(
            len(core.SPEC["enums"]["DXCC_Entity_Code"]["deleted"]), 60)

    def test_headerless_eoh_inside_value_keeps_records(self):
        text = ("<CALL:4>W1AW<BAND:3>20m<MODE:3>SSB"
                "<QSO_DATE:8>20261101<TIME_ON:4>1800"
                "<NOTES:12>see <EOH> ok<EOR>")
        parsed = core.parse_adi(text)
        self.assertEqual(len(parsed.records), 1)
        self.assertEqual(check_text(text), [])

    def test_truncated_field_reports_its_own_error(self):
        with tempfile.NamedTemporaryFile("w", suffix=".adi",
                                         delete=False) as fh:
            fh.write("<EOH>\n<CALL:99>W1AW")
            name = fh.name
        parsed = core.parse_file(name)
        self.assertTrue(any("file ends inside field" in f.message
                            for f in parsed.findings))

    def test_duplicate_field_value_checked_once(self):
        text = ("<CALL:4>W1AW<BAND:4>25m <BAND:4>25m "
                "<QSO_DATE:8>20261101<TIME_ON:4>1800<MODE:3>SSB<EOR>")
        findings = check_text(text)
        band_errors = [f for f in findings
                       if f.rule == "enum" and f.field == "BAND"]
        self.assertEqual(len(band_errors), 1)
        self.assertIn("duplicate-field", {f.rule for f in findings})

    def test_latitude_over_90_is_an_error(self):
        self.assertIn("location", {f.rule for f in check_text(one_record(
            CALL="W1AW", QSO_DATE="20261101", TIME_ON="1800", BAND="20m",
            MODE="SSB", LAT="N120 00.000"))})

    def test_ten_character_gridsquare_warns(self):
        self.assertIn("gridsquare", {f.rule for f in check_text(one_record(
            CALL="W1AW", QSO_DATE="20261101", TIME_ON="1800", BAND="20m",
            MODE="SSB", GRIDSQUARE="IO91AB12CD"))})

    def test_adx_with_prolog_in_adi_named_file(self):
        text = ('<?xml version="1.0" encoding="UTF-8"?>\n'
                '<ADX><HEADER></HEADER><RECORDS><RECORD>'
                '<CALL>W1AW</CALL><QSO_DATE>20261101</QSO_DATE>'
                '<TIME_ON>1800</TIME_ON><BAND>20m</BAND><MODE>SSB</MODE>'
                '</RECORD></RECORDS></ADX>')
        with tempfile.NamedTemporaryFile("w", suffix=".adi",
                                         delete=False) as fh:
            fh.write(text)
            name = fh.name
        parsed = core.parse_file(name)
        self.assertEqual(len(parsed.records), 1)

    def test_byte_counted_utf8_value_parses(self):
        raw = ("<CALL:4>W1AW<QSO_DATE:8>20261101<TIME_ON:4>1800"
               "<BAND:3>20m<MODE:3>SSB<COMMENT:5>café<EOR>")
        with tempfile.NamedTemporaryFile("wb", suffix=".adi",
                                         delete=False) as fh:
            fh.write(raw.encode("utf-8"))
            name = fh.name
        parsed = core.parse_file(name)
        self.assertEqual(parsed.records[0].get("COMMENT"), "café")
        self.assertEqual(core.check_parsed(parsed, frozenset()), [])


class TestSubdivisions(unittest.TestCase):
    def test_state_wrong_for_entity_is_an_error(self):
        self.assertIn("subdivision", {f.rule for f in check_text(one_record(
            CALL="W1AW", QSO_DATE="20261101", TIME_ON="1800", BAND="20m",
            MODE="SSB", DXCC="291", STATE="XX"))})

    def test_state_right_for_entity_is_clean(self):
        self.assertEqual(check_text(one_record(
            CALL="W1AW", QSO_DATE="20261101", TIME_ON="1800", BAND="20m",
            MODE="SSB", DXCC="291", STATE="CA")), [])

    BASE = dict(CALL="W1AW", QSO_DATE="20261101", TIME_ON="1800",
                BAND="20m", MODE="SSB")
    PAIRS = (("STATE", "DXCC"), ("MY_STATE", "MY_DXCC"),
             ("CNTY", "DXCC"), ("MY_CNTY", "MY_DXCC"))

    def test_missing_entity_warns_that_the_field_was_not_checked(self):
        for field, entity in self.PAIRS:
            with self.subTest(field=field):
                findings = check_text(one_record(**self.BASE, **{field: "XX"}))
                self.assertEqual(
                    [(f.severity, f.field, f.rule) for f in findings],
                    [("warning", field, "subdivision-unchecked")])
                self.assertIn("was not checked", findings[0].message)
                self.assertIn(f"no {entity} entity", findings[0].message)

    def test_entity_of_the_other_station_does_not_count(self):
        findings = check_text(one_record(
            **self.BASE, MY_DXCC="291", STATE="CA"))
        self.assertEqual([f.rule for f in findings], ["subdivision-unchecked"])

    def test_entity_without_a_table_gets_no_warning(self):
        entity = "246"
        for table in ("subdivisions", "subdivisions_secondary"):
            self.assertNotIn(entity, core.SPEC[table])
        for field, d_field in self.PAIRS:
            with self.subTest(field=field):
                self.assertEqual(check_text(one_record(
                    **self.BASE, **{d_field: entity, field: "XX"})), [])


class TestCorpus(unittest.TestCase):
    def test_planted_corpus_fully_caught_no_false_positives(self):
        truth = json.loads((FIXTURES / "corpus_truth.json").read_text())
        parsed = core.parse_file(str(FIXTURES / "corpus.adi"))
        findings = core.check_parsed(parsed, frozenset({"lotw", "eqsl"}))
        by_rec = {}
        for f in findings:
            by_rec.setdefault(f.record, set()).add(f.rule)
        for i, want in enumerate(truth, start=1):
            if want is None:
                self.assertEqual(by_rec.get(i, set()), set(),
                                 f"clean record {i} produced findings")
            else:
                self.assertIn(want, by_rec.get(i, set()),
                              f"record {i}: planted {want} not caught")


class TestCli(unittest.TestCase):
    def test_contest_id_warning_exit_code(self):
        text = one_record(CALL="W1AW", QSO_DATE="20261101", TIME_ON="1800",
                          BAND="20m", MODE="SSB", CONTEST_ID="ARRL-FIED-DAY")
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "contest.adi"
            src.write_text(text, encoding="utf-8")
            for strict, expected in ((False, 0), (True, 1)):
                with self.subTest(strict=strict):
                    args = [sys.executable, "-m", "adifcheck", "--json", str(src)]
                    if strict:
                        args.append("--strict")
                    result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True)
                    self.assertEqual(result.returncode, expected, result.stderr)
                    data = json.loads(result.stdout)[0]
                    self.assertEqual(data["errors"], 0)
                    self.assertEqual(data["warnings"], 1)
                    self.assertEqual(data["findings"][0]["field"], "CONTEST_ID")

    def test_unchecked_subdivision_in_text_and_json(self):
        base = dict(CALL="W1AW", QSO_DATE="20261101", TIME_ON="180000",
                    BAND="20m", MODE="SSB", STATE="CA")
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "state.adi"

            def run(*flags):
                return subprocess.run(
                    [sys.executable, "-m", "adifcheck", *flags, str(src)],
                    cwd=ROOT, capture_output=True, text=True)

            src.write_text(one_record(**base), encoding="utf-8")
            plain, as_json = run(), run("--json")
            self.assertEqual((plain.returncode, as_json.returncode), (0, 0))
            self.assertEqual(run("--strict").returncode, 1)
            self.assertIn("STATE=CA was not checked", plain.stdout)
            data = json.loads(as_json.stdout)[0]
            self.assertEqual((data["errors"], data["warnings"]), (0, 1))
            self.assertEqual(data["findings"][0]["rule"],
                             "subdivision-unchecked")

            src.write_text(one_record(**base, DXCC="291"), encoding="utf-8")
            plain, as_json = run("--strict"), run("--json")
            self.assertEqual((plain.returncode, as_json.returncode), (0, 0))
            self.assertNotIn("not checked", plain.stdout)
            self.assertEqual(json.loads(as_json.stdout)[0]["findings"], [])

    def test_json_output_parses(self):
        out = subprocess.run(
            [sys.executable, "-m", "adifcheck", "--json", "--lotw", "--eqsl",
             str(ROOT / "examples" / "messy.adi")],
            cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(out.returncode, 1)
        data = json.loads(out.stdout)
        self.assertEqual(data[0]["errors"], 8)

    def test_strict_turns_warnings_into_failure(self):
        text = one_record(CALL="W1AW", QSO_DATE="20261101", TIME_ON="1800",
                          BAND="20m", MODE="SSB", JUNKFIELD="x")
        with tempfile.NamedTemporaryFile("w", suffix=".adi",
                                         delete=False) as fh:
            fh.write(text)
            name = fh.name
        self.assertEqual(run_cli(name), 0)
        self.assertEqual(run_cli(name, "--strict"), 1)

class TestDirectory(unittest.TestCase):
    def run_dir(self, *argv):
        return subprocess.run(
            [sys.executable, "-m", "adifcheck", *argv],
            cwd=ROOT, capture_output=True, text=True)

    def test_examples_directory_checks_each_log_in_sorted_order(self):
        out = self.run_dir(str(ROOT / "examples"))
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertEqual(out.stderr, "")
        text = out.stdout
        blocks = [f"{ROOT / 'examples' / name}:" for name in
                  ("clean.adi", "messy.adi", "sample.adx")]
        positions = [text.index(block) for block in blocks]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("4 records, 0 errors, 0 warnings", text)
        self.assertIn("5 records, 5 errors, 2 warnings", text)
        self.assertIn("2 records, 0 errors, 0 warnings", text)

    def test_mixed_directory_ignores_other_files_and_keeps_exit_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "a_clean.adi").write_bytes(
                (ROOT / "examples" / "clean.adi").read_bytes())
            (d / "b_messy.adi").write_bytes(
                (ROOT / "examples" / "messy.adi").read_bytes())
            (d / "notes.txt").write_text("not a log\n")
            (d / ".hidden.adi").write_bytes(
                (ROOT / "examples" / "messy.adi").read_bytes())
            (d / "nested").mkdir()
            (d / "nested" / "deep.adi").write_bytes(
                (ROOT / "examples" / "messy.adi").read_bytes())
            out = self.run_dir(str(d))
        self.assertEqual(out.returncode, 1, out.stderr)
        self.assertIn("a_clean.adi:", out.stdout)
        self.assertIn("b_messy.adi:", out.stdout)
        self.assertNotIn("notes.txt", out.stdout)
        self.assertNotIn(".hidden.adi", out.stdout)
        self.assertNotIn("deep.adi", out.stdout)
        self.assertLess(out.stdout.index("a_clean.adi:"),
                        out.stdout.index("b_messy.adi:"))

    def test_directory_without_logs_is_a_one_line_error_exit_two(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "notes.txt").write_text("not a log\n")
            out = self.run_dir(str(d))
        self.assertEqual(out.returncode, 2)
        self.assertEqual(out.stdout, "")
        lines = out.stderr.splitlines()
        self.assertEqual(len(lines), 1)
        self.assertNotIn("Traceback", lines[0])
        self.assertIn("no .adi or .adx files in directory", lines[0])

    def test_unreadable_file_does_not_stop_a_directory_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "ok.adi").write_bytes(
                (ROOT / "examples" / "clean.adi").read_bytes())
            out = self.run_dir(str(d), str(d / "missing.adi"))
        self.assertEqual(out.returncode, 2)
        self.assertIn("ok.adi:", out.stdout)
        self.assertIn("4 records, 0 errors", out.stdout)
        self.assertEqual(len(out.stderr.splitlines()), 1)
        self.assertIn("missing.adi", out.stderr)

    def test_json_directory_output_lists_each_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "ok.adi").write_bytes(
                (ROOT / "examples" / "clean.adi").read_bytes())
            out = self.run_dir(str(d), "--json")
            expected = [str(d / "ok.adi")]
        self.assertEqual(out.returncode, 0, out.stderr)
        data = json.loads(out.stdout)
        self.assertEqual([entry["file"] for entry in data], expected)
        self.assertEqual(data[0]["records"], 4)


class TestStdin(unittest.TestCase):
    def run_stdin(self, data, *argv):
        return subprocess.run(
            [sys.executable, "-m", "adifcheck", *argv],
            cwd=ROOT, input=data, capture_output=True)

    def test_stdin_adi_summary_matches_the_file_form(self):
        data = (ROOT / "examples" / "clean.adi").read_bytes()
        from_file = subprocess.run(
            [sys.executable, "-m", "adifcheck",
             str(ROOT / "examples" / "clean.adi"), "--lotw", "--eqsl"],
            cwd=ROOT, capture_output=True)
        out = self.run_stdin(data, "-", "--lotw", "--eqsl")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(
            out.stdout.decode().splitlines()[0].replace("(stdin):", "FILE:"),
            from_file.stdout.decode().splitlines()[0].replace(
                str(ROOT / "examples" / "clean.adi") + ":", "FILE:"))

    def test_stdin_adx_is_detected_from_content(self):
        # No filename to lean on: the <ADX> root decides the format.
        data = (ROOT / "examples" / "sample.adx").read_bytes()
        out = self.run_stdin(data, "-")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn(b"(stdin): 2 records, 0 errors", out.stdout)

    def test_stdin_adx_with_utf8_bom_is_still_adx(self):
        data = b"\xef\xbb\xbf" + (ROOT / "examples" / "sample.adx").read_bytes()
        out = self.run_stdin(data, "-")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn(b"(stdin): 2 records, 0 errors", out.stdout)

    def test_stdin_mixed_with_files_keeps_the_worst_exit_code(self):
        data = (ROOT / "examples" / "clean.adi").read_bytes()
        out = self.run_stdin(data, "-", str(ROOT / "examples" / "messy.adi"))
        self.assertEqual(out.returncode, 1, out.stderr)
        text = out.stdout.decode()
        self.assertIn("(stdin): 4 records, 0 errors, 0 warnings", text)
        self.assertIn("messy.adi: 5 records, 5 errors, 2 warnings", text)

    def test_json_output_names_stdin(self):
        out = self.run_stdin(
            (ROOT / "examples" / "clean.adi").read_bytes(), "-", "--json")
        self.assertEqual(json.loads(out.stdout)[0]["file"], "(stdin)")

    def test_empty_stdin_is_a_one_line_error(self):
        out = self.run_stdin(b"", "-")
        self.assertEqual(out.returncode, 2)
        self.assertEqual(out.stdout, b"")
        lines = out.stderr.decode().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertNotIn("Traceback", lines[0])

    def test_non_adif_stdin_is_a_one_line_error(self):
        out = self.run_stdin(b"not a log at all\n", "-")
        self.assertEqual(out.returncode, 2)
        self.assertEqual(len(out.stderr.decode().splitlines()), 1)


class TestParseBytes(unittest.TestCase):
    def test_parse_bytes_sniffs_adx_from_content(self):
        raw = (ROOT / "examples" / "sample.adx").read_bytes()
        parsed = core.parse_bytes(raw, "(memory)")
        self.assertEqual(len(parsed.records), 2)

    def test_parse_bytes_sniffs_adi_from_content(self):
        raw = (ROOT / "examples" / "clean.adi").read_bytes()
        parsed = core.parse_bytes(raw, "(memory)")
        self.assertEqual(len(parsed.records), 4)