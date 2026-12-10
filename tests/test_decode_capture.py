"""tools/decode_capture.py against the decoded captures already in dumps/."""
import io
import os
import re
from contextlib import redirect_stdout

from tools import decode_capture

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CUBE = os.path.join(ROOT, 'dumps', 'capture-2026-12-08-cube-orca-t-sequence')
SPOOL1 = os.path.join(ROOT, 'dumps', 'capture-2026-12-08-spool1-extrude3x')


def _decode(path, marks=False):
    out = io.StringIO()
    with redirect_stdout(out):
        assert decode_capture.main(([path, '--marks'] if marks
                                    else [path])) == 0
    return out.getvalue().splitlines()


def _read(path):
    with open(path) as f:
        return f.read().splitlines()


def test_cube_capture_decodes_byte_identical():
    got = _decode(os.path.join(CUBE, 'cap_cube_orca.txt'))
    assert got == _read(os.path.join(CUBE, 'frames_decoded.txt'))


def test_spool1_capture_matches_apart_from_float_notes():
    # The older decode of this capture did not add float= notes.
    got = [re.sub(r' float=\S+', '', line)
           for line in _decode(os.path.join(SPOOL1,
                                            'cap_spool1_extrude3x.txt'))]
    want = _read(os.path.join(SPOOL1, 'frames_decoded.txt'))
    assert [l for l in got if not l.startswith('#')] == \
        [l for l in want if not l.startswith('#')]


def test_split_reply_and_marks():
    lines = [
        '2026-12-10 10:00:00,000 1797000000.000000 MARK step 1',
        '2026-12-10 10:00:00,100 1797000000.100000 > f70107',
        '2026-12-10 10:00:00,101 1797000000.101000 > 0010c44083c092f701',
        '2026-12-10 10:00:00,102 1797000000.102000 > 030010cd',
    ]
    out = list(decode_capture.decode_lines(lines, marks=True))
    assert out == [
        '10:00:00.000 MARK step 1',
        '10:00:00.100 > 01 00 10 c44083c0 float=-770.06 ok '
        'f701070010c44083c092',
        '10:00:00.101 > 01 00 10 - ok f701030010cd',
    ]
