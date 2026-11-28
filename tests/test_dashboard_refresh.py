"""Offline orchestration tests; no network calls or live publication."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, DEFAULT, Mock

from koa_audit.dashboard_refresh import refresh_dashboard
from koa_audit.__main__ import make_parser


class DashboardRefreshTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name)
        self.out = self.project / 'reports/local'
        self.roots = [self.project]
        self.report = {'repositories_scanned': 1}

    def test_success_order_and_explicit_dispatch(self):
        with patch.multiple('koa_audit.dashboard_refresh', _gh=DEFAULT,
                            run_local_audit=DEFAULT,
                            write_local_reports=DEFAULT,
                            publish_reports=DEFAULT,
                            publish_to_github=DEFAULT) as mocks:
            calls = Mock()
            for name, mock in mocks.items():
                calls.attach_mock(mock, name)
            mocks['run_local_audit'].return_value = self.report
            mocks['publish_to_github'].return_value = {'status': 'published'}
            refresh_dashboard(self.project, self.roots, self.out, progress=lambda _: None)
            self.assertEqual([c[0] for c in calls.mock_calls], ['_gh', 'run_local_audit', 'write_local_reports', 'publish_reports', 'publish_to_github', '_gh'])
            self.assertEqual(mocks['_gh'].call_args_list[0].args,
                             ('workflow', 'view', 'dashboard-pages.yml', '--repo',
                              'Rejean-McCormick/kOA-Digital-Ecosystem-GitHub-Audit',
                              '--ref', 'main', '--yaml'))
            self.assertTrue(mocks['publish_to_github'].call_args.kwargs['aggregates_only'])
            self.assertIn('mode=republish', mocks['_gh'].call_args.args)
            self.assertIn('preview_only=false', mocks['_gh'].call_args.args)

    @patch('koa_audit.dashboard_refresh._gh')
    @patch('koa_audit.dashboard_refresh.run_local_audit', return_value={'repositories_scanned': 0})
    @patch('koa_audit.dashboard_refresh.publish_to_github')
    def test_empty_scan_stops(self, sync, scan, gh):
        with self.assertRaises(RuntimeError):
            refresh_dashboard(self.project, self.roots, self.out, progress=lambda _: None)
        sync.assert_not_called()
        self.assertEqual(gh.call_count, 1)

    @patch('koa_audit.dashboard_refresh._gh')
    @patch('koa_audit.dashboard_refresh.run_local_audit', return_value={'repositories_scanned': 1})
    @patch('koa_audit.dashboard_refresh.write_local_reports')
    @patch('koa_audit.dashboard_refresh.publish_reports')
    @patch('koa_audit.dashboard_refresh.publish_to_github', side_effect=RuntimeError('push failed'))
    def test_push_failure_stops_dispatch(self, sync, publish, write, scan, gh):
        with self.assertRaises(RuntimeError):
            refresh_dashboard(self.project, self.roots, self.out, progress=lambda _: None)
        self.assertEqual(gh.call_count, 1)

    @patch('koa_audit.dashboard_refresh._gh')
    def test_reject_partial_or_public_output(self, gh):
        for out, limit in [(self.out, 5), (self.project / 'docs', 0)]:
            with self.assertRaises(ValueError):
                refresh_dashboard(self.project, self.roots, out, limit=limit)
        gh.assert_not_called()

    def test_cli_confirmation_required(self):
        with self.assertRaises(SystemExit):
            make_parser().parse_args(['dashboard-refresh', '--root', '.'])
