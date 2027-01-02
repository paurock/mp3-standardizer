# -*- coding: utf-8 -*-
"""Command-line tests (mp3standardizer.cli) without a graphical interface."""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ['MP3STANDARDIZER_LANG'] = 'en'  # expected texts are in English

from mp3standardizer import cli  # noqa: E402


def _run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = cli.main(argv)
        except SystemExit as ex:  # argparse
            code = ex.code if isinstance(ex.code, int) else 2
    return code, out.getvalue(), err.getvalue()


class CliTests(unittest.TestCase):
    def test_no_command_shows_help(self):
        code, out, _err = _run([])
        self.assertEqual(code, cli.EXIT_USAGE)
        self.assertIn('standardize', out)

    def test_doctor_json(self):
        code, out, _err = _run(['doctor', '--json'])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertIn('version', data)
        self.assertIn('mixxx_db', data)
        self.assertIn('platform', data)

    def test_standardize_requires_existing_paths(self):
        code, _out, err = _run(['standardize', os.path.join(tempfile.gettempdir(), 'no-such-folder-xyz')])
        self.assertEqual(code, cli.EXIT_USAGE)
        self.assertIn('Specify a folder', err)

    def test_update_db_missing_db(self):
        missing = os.path.join(tempfile.gettempdir(), 'no-such-mixxx-xyz.sqlite')
        code, out, err = _run(['update-db', '--db', missing, '--log', missing, '--json'])
        self.assertEqual(code, cli.EXIT_ERROR)
        self.assertIn('not found', err)

    def test_update_db_missing_log(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, 'mixxxdb.sqlite')
            open(db, 'wb').close()
            code, out, _err = _run(['update-db', '--db', db, '--log', os.path.join(d, 'none.jsonl'), '--json'])
            self.assertEqual(code, cli.EXIT_OK)
            self.assertEqual(json.loads(out)['error'], 'log_not_found')

    def test_update_db_apply_requires_confirmation_without_tty(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, 'mixxxdb.sqlite')
            open(db, 'wb').close()
            log = os.path.join(d, 'log.jsonl')
            open(log, 'w', encoding='utf-8').close()
            with mock.patch.object(cli.mx, 'is_mixxx_running', return_value=False):
                code, out, err = _run(['update-db', '--db', db, '--log', log, '--apply', '--json'])
            self.assertIn(code, (cli.EXIT_USAGE, cli.EXIT_ERROR))
            self.assertFalse(os.path.exists(os.path.join(d, 'bak')))

    def test_run_no_mp3(self):
        with tempfile.TemporaryDirectory() as d:
            code, _out, err = _run(['run', d, '--no-db'])
            self.assertEqual(code, cli.EXIT_USAGE)
            self.assertIn('No MP3 files found', err)


if __name__ == '__main__':
    unittest.main()
