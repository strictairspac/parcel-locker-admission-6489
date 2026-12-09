from unittest import TestCase

from app.domain.admission import Bag, fit
from app.domain.contracts import BASE_QUERY, POLICY, RECORDS
from app.domain.engine import evaluate
from app.domain.workflow import apply


PUBLISHER = {'actor': 'station-agent', 'role': 'publisher', 'generation': 1, 'revision': 1}
VIEWER = dict(PUBLISHER, actor='demo-viewer', role='viewer')
BLOCK = {'bank': 'BANK-BRIDGE', 'minute': 509, 'bank_revision': 7, 'closed_ok': False}
HOLD = {'claim': 'CLAIM-16', 'slot': 'BR-A02', 'query': BASE_QUERY, 'bank_revision': 7, 'slot_revision': 3}


def update(rows, changes):
    indexed = {row['id']: row for row in rows}
    indexed.update((row['id'], row) for row in changes)
    return list(indexed.values())


def write(rows, command, data, actor=PUBLISHER):
    return update(rows, apply(command, data, rows, POLICY, actor)['changes'])


class LockerTests(TestCase):
    def query(self, rows=RECORDS, **changes):
        return evaluate(dict(BASE_QUERY, **changes), rows, POLICY, VIEWER)

    def test_attributable_failure_trips_primary_and_refers_to_nearer_cross_site_desk(self):
        rows = write(RECORDS, 'observe_bank', BLOCK)
        result = self.query(rows)
        self.assertEqual([item['id'] for item in result['items']], ['DESK-LOOP', 'GR-B02'])
        self.assertEqual(result['items'][1]['path'], ['bridge', 'loop', 'grove'])
        self.assertEqual(result['excluded']['柜组暂停自助'], 2)

    def test_future_and_stale_cabinet_telemetry_do_not_look_healthy(self):
        early = self.query(minute=505, allow_walk=False)
        self.assertEqual(early['excluded']['柜机读数过期'], 2)
        stale = self.query(minute=527, allow_walk=False)
        self.assertEqual(stale['items'], [])

    def test_upright_bag_cannot_gain_height_by_tipping(self):
        bag = Bag.parse(dict(BASE_QUERY, dimensions=[160, 280, 250]))
        self.assertIsNone(fit(RECORDS[2], bag, 5))
        rotatable = Bag.parse(dict(BASE_QUERY, dimensions=[160, 280, 250], upright=False))
        self.assertIsNotNone(fit(RECORDS[2], rotatable, 5))

    def test_probe_before_cooldown_and_expired_probe_are_rejected(self):
        rows = write(RECORDS, 'observe_bank', BLOCK)
        ticket = {'bank': 'BANK-BRIDGE', 'minute': 518, 'bank_revision': 8, 'ticket': 'T-01'}
        with self.assertRaisesRegex(ValueError, '没有到试投时间'):
            write(rows, 'open_probe', ticket)
        rows = write(rows, 'open_probe', dict(ticket, minute=519))
        with self.assertRaisesRegex(ValueError, '凭证已失效'):
            write(rows, 'observe_probe', dict(ticket, minute=525, bank_revision=9, closed_ok=True))

    def test_two_separate_passes_required_and_recovery_enables_slot(self):
        rows = write(RECORDS, 'observe_bank', BLOCK)
        ticket = {'bank': 'BANK-BRIDGE', 'ticket': 'T-01'}
        rows = write(rows, 'open_probe', dict(ticket, minute=519, bank_revision=8))
        rows = write(rows, 'observe_probe', dict(ticket, minute=520, bank_revision=9, closed_ok=True))
        self.assertEqual(self.query(rows, minute=520)['items'][0]['id'], 'DESK-LOOP')
        with self.assertRaisesRegex(ValueError, '凭证已失效'):
            write(rows, 'observe_probe', dict(ticket, minute=521, bank_revision=10, closed_ok=True))
        with self.assertRaisesRegex(ValueError, '编号已经使用'):
            write(rows, 'open_probe', dict(ticket, minute=521, bank_revision=10))
        rows = write(rows, 'open_probe', dict(ticket, ticket='T-02', minute=521, bank_revision=10))
        rows = write(rows, 'observe_probe', dict(ticket, ticket='T-02', minute=522, bank_revision=11, closed_ok=True))
        self.assertEqual(self.query(rows, minute=522)['items'][0]['id'], 'BR-A02')

    def test_short_hold_excludes_competing_query_until_exact_expiry(self):
        rows = write(RECORDS, 'hold_slot', HOLD, VIEWER)
        self.assertEqual(self.query(rows, minute=517)['items'][0]['id'], 'BR-A11')
        self.assertEqual(self.query(rows, minute=518)['items'][0]['id'], 'BR-A02')

    def test_scan_changes_physical_occupancy_and_rejects_duplicate_claim(self):
        rows = write(RECORDS, 'hold_slot', HOLD, VIEWER)
        scan = {'claim': 'CLAIM-16', 'minute': 516, 'scan': 'SC-111'}
        rows = write(rows, 'complete_admission', scan)
        self.assertEqual(self.query(rows, minute=518)['items'][0]['id'], 'BR-A11')
        with self.assertRaisesRegex(ValueError, '已使用'):
            write(rows, 'complete_admission', scan)

    def test_closed_path_recomputes_walk_instead_of_offering_unreachable_desk(self):
        rows = update(RECORDS, [dict(RECORDS[-3], open=False), dict(RECORDS[-1], open=False)])
        rows = write(rows, 'observe_bank', BLOCK)
        self.assertEqual([item['id'] for item in self.query(rows)['items']], ['GR-B02'])

    def test_revision_fences_and_strict_mass_units(self):
        with self.assertRaisesRegex(ValueError, '改版'):
            write(RECORDS, 'hold_slot', dict(HOLD, bank_revision=6), VIEWER)
        with self.assertRaisesRegex(ValueError, '克重'):
            self.query(mass_g='7200g')

    def test_future_hold_is_checked_for_the_full_reservation_interval(self):
        rows = write(RECORDS, 'hold_slot', dict(HOLD, query=dict(BASE_QUERY, minute=512)), VIEWER)
        with self.assertRaisesRegex(ValueError, '相交'):
            write(rows, 'hold_slot', dict(HOLD, claim='CLAIM-17'), VIEWER)
