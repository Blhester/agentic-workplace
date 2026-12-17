"""Static and contract checks for the telemetry dashboard UI (UI-TELEMETRY-001)."""
import re
import tempfile
import unittest
from pathlib import Path

from agentic_workplace.dashboard import snapshot
from dashboard import telemetry_fixture

ROOT = Path(__file__).resolve().parents[2]
DASHBOARD = ROOT / 'dashboard'


def read(name):
    return (DASHBOARD / name).read_text(encoding='utf-8')


def telemetry_module():
    source = read('app.js')
    start = source.index('const WorkplaceTelemetry = (() => {')
    end = source.index('window.WorkplaceTelemetry = WorkplaceTelemetry;')
    return source[start:end]


class TelemetryUiStaticTests(unittest.TestCase):
    def test_reusable_helpers_are_exported_for_v2_rooms(self):
        source = read('app.js')
        self.assertIn('window.WorkplaceTelemetry = WorkplaceTelemetry;', source)
        exported = re.search(r'return Object\.freeze\(\{(.*?)\}\);', telemetry_module(), re.S).group(1)
        for name in ('read', 'notice', 'presenceInfo', 'presenceBadge', 'presenceSection', 'usageInfo', 'usageBadge',
                     'usageSummary', 'usageSection', 'missingText', 'weightsText', 'trendChart', 'detailSections'):
            self.assertRegex(exported, r'\b' + name + r'\b')

    def test_exact_specification_wording_is_present(self):
        module = telemetry_module()
        for phrase in ('Usage not reported', 'No token usage has been reported for this work. This is not zero.',
                       "'Partial usage: at least '", "' tokens (partial)'", "'0 tokens (observed)'", 'From API runner records',
                       "'Reported by '", "'Observed for '", "' not reported'", "'Working in '", 'Working · host not reported',
                       'Claimed task; no host has reported for this session', "'Working · last report '",
                       "'; activity not verified'", 'No active claim', 'No claimed task right now',
                       'Based on records, not a live process check.', "'Host not reported'", "'Stale'", "'Idle'",
                       'Usage telemetry is not enabled for this organization yet.',
                       'No scored sessions yet. Scores appear after a prediction is committed before work and the work is reviewed.',
                       "'Composite = '", "'Incomplete: '", 'prediction committed after work began (late)',
                       'actual tokens not reported', "'Show as table'", "'Rework needed'", "'Sent back'", "'Done'",
                       "'Codex'", "'Grok Bot'", "'API runner'", "'Other host'"):
            self.assertIn(phrase, module)
        for symbol in '●◐○◆◇◈–▲■':
            self.assertIn(symbol, module)

    def test_no_liveness_ranking_or_unsafe_html(self):
        module = telemetry_module()
        self.assertNotRegex(module, r'\bOnline\b|\bLive\b|Running now|\bConnected\b')
        self.assertNotRegex(module, r'(?i)leaderboard|\brank|top performer|percentile|\.sort\(')
        source = read('app.js')
        self.assertNotRegex(source, r'innerHTML|outerHTML|insertAdjacentHTML|document\.write')

    def test_weights_are_not_hard_coded(self):
        module = telemetry_module()
        self.assertNotRegex(module, r'0\.30|0\.25|0\.15|30%|25%|15%')
        self.assertIn('weights[input.key]', module)

    def test_overview_keeps_three_cards_and_no_usage_reported_card(self):
        html = read('index.html')
        metrics = re.search(r'<section class="metrics".*?</section>', html, re.S).group(0)
        self.assertEqual(3, metrics.count('<article>'))
        self.assertNotIn('USAGE REPORTED', html + read('app.js'))
        self.assertIn('id="presence-key"', html)
        self.assertIn('Claimed does not mean executing', html)

    def test_styles_meet_touch_motion_and_breakpoint_rules(self):
        css = read('style.css')
        telemetry = css[css.index('/* Telemetry indicators (UI-TELEMETRY-001)'):]
        self.assertRegex(telemetry, r'\.tm-toggle\{[^}]*min-height:44px')
        self.assertRegex(telemetry, r'\.person\{min-height:44px\}')
        self.assertIn('@media(max-width:900px)', telemetry)
        self.assertIn('@media(prefers-reduced-motion:reduce)', telemetry)
        self.assertNotRegex(telemetry, r'@keyframes|animation:\s*(?!none)')
        self.assertNotIn('pulse', telemetry)

    def test_snapshot_contract_supplies_every_field_the_ui_reads(self):
        with tempfile.TemporaryDirectory(prefix='workplace-telemetry-ui-') as directory:
            data = snapshot(telemetry_fixture.build(Path(directory) / 'fixture.sqlite3'))
        self.assertTrue(data['telemetry']['available'])
        self.assertEqual({'token_prediction_accuracy', 'time_prediction_accuracy', 'completion_factor', 'token_efficiency'},
                         set(data['telemetry']['weights']))
        for key in ('view_time', 'freshness_seconds'):
            self.assertIn(key, data['telemetry'])
        presence = {item['employee']: item for item in data['employee_presence']}
        self.assertEqual('active-host-reported', presence['emp-8002']['state'])
        self.assertEqual(2, len(presence['emp-8002']['hosts']))
        self.assertEqual('active-stale-unverified', presence['emp-8003']['state'])
        self.assertEqual('active-host-unreported', presence['emp-8004']['state'])
        self.assertEqual('no-active-claim', presence['emp-0001']['state'])
        for item in data['employee_presence']:
            for key in ('state', 'host_family', 'host_label', 'signal_age_seconds', 'as_of', 'hosts', 'active_sessions'):
                self.assertIn(key, item)
        for item in data['session_telemetry']:
            for key in ('session', 'employee', 'project', 'task', 'source', 'host_family', 'tokens_label', 'actual_tokens',
                        'input_tokens', 'output_tokens', 'predicted_tokens', 'predicted_seconds', 'actual_seconds', 'prediction_late'):
                self.assertIn(key, item)
            if item['tokens_label'] == 'unavailable':
                self.assertIsNone(item['actual_tokens'])
        usage = {item['employee']: item for item in data['employee_usage']}
        self.assertEqual((9, 5, 1, 3, 174100, True), tuple(usage['emp-8002'][k] for k in (
            'sessions', 'observed_sessions', 'partial_sessions', 'unavailable_sessions', 'total_tokens', 'total_is_lower_bound')))
        series = {item['employee']: item['series'] for item in data['employee_metrics']}['emp-8002']
        self.assertEqual(['h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'h7'], [p['session'] for p in series])
        self.assertEqual(['complete', 'complete', 'incomplete', 'incomplete', 'complete', 'complete', 'incomplete'],
                         [p['gauge'] for p in series])
        self.assertEqual([['prediction-late'], ['actual-tokens'], ['actual-tokens-partial']],
                         [p['missing'] for p in series if p['gauge'] == 'incomplete'])
        self.assertTrue(all(p['composite'] is None for p in series if p['gauge'] == 'incomplete'))


if __name__ == '__main__':
    unittest.main()
