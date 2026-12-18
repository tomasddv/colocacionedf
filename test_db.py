import hashlib
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import db


class FakeConnection:
    def __init__(self, rows=None):
        self.rows = list(rows or [])
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, query, params=()):
        self.calls.append((query, params))
        return self

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None

    def fetchall(self):
        return list(self.rows)


class DatabaseTests(unittest.TestCase):
    def test_contracomodato_uses_assigned_client_not_manual_input(self):
        asset = {'available': True, 'conflict': False, 'asset_id': 'A1', 'sku': 'S1',
                 'serial': '123456', 'description': 'HELADERA', 'state': 'INSTALADO',
                 'client_code': '857'}
        conn = FakeConnection([{'code': '857', 'fantasy': 'COMERCIO', 'conflict': False}])
        snapshot = db.snapshot(conn, asset, 'Contracomodato', '999', '', 'OTRO CLIENTE')
        self.assertEqual(snapshot['entered_label'], '857 — COMERCIO')
        self.assertEqual(snapshot['current_label'], '857 — COMERCIO')
        self.assertNotIn('manual_fantasy', snapshot)
        self.assertEqual(db.snapshot(FakeConnection(), {**asset, 'client_code': '10'}, 'Contracomodato', '', '')['entered_label'],
                         '10 — Sin nombre validado')
        with self.assertRaisesRegex(ValueError, 'no tiene cliente asignado'):
            db.snapshot(FakeConnection(), {**asset, 'client_code': ''}, 'Contracomodato', '', '')

    def test_comodato_keeps_selected_client(self):
        asset = {'available': True, 'conflict': False, 'asset_id': 'A1', 'sku': 'S1',
                 'serial': '123456', 'description': 'HELADERA', 'state': 'EN STOCK',
                 'client_code': ''}
        conn = FakeConnection([{'code': '999', 'fantasy': 'NUEVO COMERCIO', 'conflict': False}])
        snapshot = db.snapshot(conn, asset, 'Comodato', '999', '')
        self.assertEqual(snapshot['entered_label'], '999 — NUEVO COMERCIO')

    def test_partial_serial_search_uses_literal_substring(self):
        conn = FakeConnection([{'asset_id': 'A1'}, {'asset_id': 'A2'}])
        self.assertEqual(len(db.search_assets(conn, '3404')), 2)
        query, params = conn.calls[0]
        self.assertIn('strpos(upper(serial),%s)>0', query)
        self.assertEqual(params, ('3404',) * 5)
        self.assertEqual(db.search_assets(conn, '34'), [])

    def test_persistent_token_is_hashed_and_version_checked(self):
        user = {'id': 7, 'username': 'supervisor', 'role': 'supervisor', 'version': 3}
        created = FakeConnection([dict(user, active=True)])
        with patch.object(db, 'connect', return_value=created):
            token = db.issue_session('dsn', user)
        insert_params = created.calls[-1][1]
        self.assertNotEqual(token, insert_params[0])
        self.assertEqual(insert_params[0], hashlib.sha256(token.encode()).hexdigest())

        valid = FakeConnection([dict(user, active=True, user_version=3,
                                    expires_at=datetime.now(timezone.utc) + timedelta(days=1))])
        with patch.object(db, 'connect', return_value=valid):
            self.assertEqual(db.restore_session('dsn', token), user)

        revoked = FakeConnection([dict(user, active=True, user_version=2,
                                      expires_at=datetime.now(timezone.utc) + timedelta(days=1))])
        with patch.object(db, 'connect', return_value=revoked):
            self.assertIsNone(db.restore_session('dsn', token))


if __name__ == '__main__':
    unittest.main()
