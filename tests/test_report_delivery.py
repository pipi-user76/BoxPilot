"""文件职责：验证报告中的真实统计、可读明细与不可信图表边界。"""

from __future__ import annotations

import json
import unittest

from backend.chart_safety import validate_chart
from backend.reporting import csv_report, inspection_details, parse_test_output
from backend.csv_analyzer import analyze_csv
from pathlib import Path
import tempfile


class ReportDeliveryTests(unittest.TestCase):
    def test_chart_rejects_active_options(self):
        validate_chart(b'{"series":[{"type":"bar","data":[1,2]}]}')
        for option in ({'series': [{'type': 'custom'}]}, {'series': [{'type': 'bar'}], 'tooltip': {'formatter': '<img>'}}, {'series': [{'type': 'line', 'symbol': 'image://https://evil.test'}]}):
            with self.assertRaises(ValueError):
                validate_chart(json.dumps(option).encode())

    def test_inspection_uses_readable_table_without_dumping_data(self):
        text = inspection_details({'id': 'network', 'data': {'failed': [{'url': 'https://example.com/api', 'status': 500}], 'raw_secret': {'noise': True}}})
        self.assertIn('500', text)
        self.assertIn('|', text)
        self.assertNotIn('raw_secret', text)

    def test_multi_csv_is_honest_about_comparison_scope(self):
        text = csv_report([{'name': 'a.csv', 'rows': 4, 'columns': 2}, {'name': 'b.csv', 'rows': 8, 'columns': 2}])
        self.assertIn('12 行', text)
        self.assertIn('未进行连接', text)
        self.assertIn('建议与进一步分析', text)

    def test_even_sample_median_and_log_counts(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'input.csv'
            path.write_text('value\n1\n2\n3\n4\n', encoding='utf-8')
            self.assertEqual(analyze_csv(path)['column_summary'][0]['median'], 2.5)
        counts = parse_test_output('Ran 8 tests in 1.2s\n\nFAILED (failures=2, errors=1, skipped=1)')['counts']
        self.assertEqual(counts['passed'], 4)
        self.assertFalse(parse_test_output('the install command failed')['recognized'])


if __name__ == '__main__':
    unittest.main()
