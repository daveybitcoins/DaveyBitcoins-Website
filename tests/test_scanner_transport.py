"""The direct scanner client preserves field order and fails on bad responses."""
import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from scripts import fetch_ema


class ScannerTransport(unittest.TestCase):
    def response(self, value):
        return io.BytesIO(json.dumps(value).encode())

    def test_query_and_field_mapping(self):
        payload = {"totalCount": 1, "data": [{"s": "NASDAQ:TEST", "d": ["TEST", 42]}]}
        filters = [{"left": "type", "operation": "equal", "right": "stock"}]
        with patch.object(fetch_ema.urllib.request, "urlopen", return_value=self.response(payload)) as send:
            count, frame = fetch_ema.scan_tradingview(["name", "close"], filters, 1000, "market_cap_basic")
        self.assertEqual(count, 1)
        self.assertEqual(frame.iloc[0].to_dict(), {"ticker": "NASDAQ:TEST", "name": "TEST", "close": 42})
        request = json.loads(send.call_args.args[0].data)
        self.assertEqual(request['filter'], filters)
        self.assertEqual(request['range'], [0, 1000])
        self.assertEqual(request['sort']['sortOrder'], 'desc')
        self.assertEqual(send.call_args.kwargs['timeout'], 30)

    def test_transient_failure_retries(self):
        with patch.object(fetch_ema.urllib.request, "urlopen", side_effect=[URLError('temporary'), self.response({'totalCount': 0, 'data': []})]) as send, patch.object(fetch_ema.time, 'sleep'):
            count, frame = fetch_ema.scan_tradingview(['close'], [], 10)
        self.assertEqual(send.call_count, 2)
        self.assertEqual(count, 0)
        self.assertTrue(frame.empty)

    def test_exhausted_retries_fail(self):
        with patch.object(fetch_ema.urllib.request, "urlopen", side_effect=URLError('offline')) as send, patch.object(fetch_ema.time, 'sleep'):
            with self.assertRaises(URLError):
                fetch_ema.scan_tradingview(['close'], [], 10)
        self.assertEqual(send.call_count, 3)

    def test_bad_request_does_not_retry(self):
        with patch.object(fetch_ema.urllib.request, "urlopen", side_effect=HTTPError('url',400,'bad field',{},None)) as send:
            with self.assertRaises(HTTPError):
                fetch_ema.scan_tradingview(['close'], [], 10)
        self.assertEqual(send.call_count, 1)

    def test_malformed_response_rejected(self):
        for value in [{}, {'totalCount': 1, 'data': [{'s': 'TEST', 'd': []}]}]:
            with self.subTest(value=value), patch.object(fetch_ema.urllib.request, 'urlopen', return_value=self.response(value)):
                with self.assertRaises(ValueError):
                    fetch_ema.scan_tradingview(['close'], [], 10)
