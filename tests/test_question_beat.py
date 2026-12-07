import unittest

from tests.support import HttpCase


def publish_question(site, *, first_beat=1, last_beat=1, default_preset=60, limit=20,
                     question_beat=None, open_id='open-q'):
    revision = site.publish(first_beat=first_beat, last_beat=last_beat,
                            default_preset=default_preset, limit=limit)['revision_id']
    body = {'revision_id': revision, 'request_id': open_id}
    if question_beat is not None:
        body['question_beat'] = question_beat
    return site.call('/open', body)


class QuestionOpeningTests(HttpCase):
    def test_question_beat_validation_and_binding(self):
        opened = publish_question(self.site, question_beat=1)
        self.assertEqual(opened['question_beat'], 1)
        replay = self.site.call('/open', {'revision_id': opened['revision_id'],
                                          'request_id': 'open-q', 'question_beat': 1})
        self.assertEqual(replay, opened)
        # A different open request is independently bound; question vs normal is its own choice.
        normal = self.site.call('/open', {'revision_id': opened['revision_id'],
                                          'request_id': 'open-normal'})
        self.assertNotIn('question_beat', normal)
        self.assertNotEqual(normal['show_id'], opened['show_id'])
        self.site.call('/open', {'revision_id': opened['revision_id'],
                                 'request_id': 'open-q3', 'question_beat': None}, 400)
        self.site.call('/open', {'revision_id': opened['revision_id'],
                                 'request_id': 'open-q4', 'question_beat': True}, 400)
        self.site.call('/open', {'revision_id': opened['revision_id'],
                                 'request_id': 'open-q5', 'question_beat': 0}, 400)
        wide = publish_question(self.site, first_beat=1, last_beat=3, question_beat=2,
                                open_id='open-wide')
        self.assertEqual(wide['question_beat'], 2)
        self.site.call('/open', {'revision_id': wide['revision_id'],
                                 'request_id': 'open-wide', 'question_beat': 1}, 409)
        self.site.call('/open', {'revision_id': wide['revision_id'],
                                 'request_id': 'open-wide', 'question_beat': 3}, 409)
        self.site.call('/open', {'revision_id': wide['revision_id'],
                                 'request_id': 'open-out', 'question_beat': 4}, 400)

    def test_same_open_id_cannot_switch_between_normal_and_question(self):
        revision = self.site.publish(first_beat=1, last_beat=2)['revision_id']
        body = {'revision_id': revision, 'request_id': 'bound-open', 'question_beat': 1}
        opened = self.site.call('/open', body)
        self.assertEqual(opened['question_beat'], 1)
        # Re-binding the same open request id to a normal show (omit question_beat) conflicts.
        self.site.call('/open', {'revision_id': revision, 'request_id': 'bound-open'}, 409)
        # And a normal show cannot be re-bound as a question show under the same id.
        normal_rev = self.site.publish(first_beat=1, last_beat=2)['revision_id']
        self.site.call('/open', {'revision_id': normal_rev, 'request_id': 'normal-open'})
        self.site.call('/open', {'revision_id': normal_rev, 'request_id': 'normal-open',
                                 'question_beat': 1}, 409)

    def test_omitted_question_beat_opens_normal_show(self):
        opened = publish_question(self.site)
        self.assertNotIn('question_beat', opened)
        played = self.site.advance(opened['show_id'], 1)
        self.assertEqual(played['gain'], 60)
        self.assertNotIn('speech', played)


class QuestionMaterialTests(HttpCase):
    def test_material_pending_waits_for_both_desks(self):
        show = publish_question(self.site, question_beat=1)['show_id']
        held = self.site.gate.hold('/internal/action', 'request', request_id='B1')
        self.site.act(show, 'B', 1, 'B1', status=202)
        first = self.site.advance(show, 1, 'bg1', 202)
        self.assertEqual(first, {'status': 'pending', 'show_id': show, 'beat': 1, 'phase': 'material'})
        self.assertEqual(self.site.receipt(show, 'background', 'bg1', 202),
                         {'status': 'pending', 'show_id': show, 'beat': 1, 'request_id': 'bg1'})
        self.site.act(show, 'A', 1, 'A1')
        second = self.site.advance(show, 1, 'bg1', 202)
        self.assertEqual(second['phase'], 'material')
        self.assertEqual(held.release()[0][1]['outcome'], 'sent')
        played = self.site.advance(show, 1, 'bg1')
        self.assertEqual(played['status'], 'played')
        self.assertEqual(played['gain'], 20)
        self.assertEqual(played['receipt_id'], 'bg1')
        self.assertEqual(played['speech'], [
            {'desk': 'A', 'outcome': 'sent', 'source': 'delivery', 'request_id': 'A1'},
            {'desk': 'B', 'outcome': 'sent', 'source': 'delivery', 'request_id': 'B1'},
        ])
        self.assertEqual(self.site.advance(show, 1, 'bg1'), played)
        alias = self.site.advance(show, 1, 'bg-late')
        self.assertEqual(alias, played)

    def test_question_beat_never_sets_silence_while_pending(self):
        show = publish_question(self.site, question_beat=1)['show_id']
        self.site.advance(show, 1, 'bg1', 202)
        late = self.site.act(show, 'A', 1, 'A1')
        self.assertEqual(late['outcome'], 'sent')
        self.site.act(show, 'B', 1, 'B1')
        played = self.site.advance(show, 1, 'bg1')
        self.assertEqual([fact['request_id'] for fact in played['speech']], ['A1', 'B1'])

    def test_lower_preset_drill_still_waits_for_material(self):
        show = publish_question(self.site, default_preset=15, question_beat=1)['show_id']
        held = self.site.gate.hold('/internal/action', 'request', request_id='B1')
        self.site.act(show, 'B', 1, 'B1', status=202)
        pending = self.site.advance(show, 1, 'bg1', 202)
        self.assertEqual(pending['phase'], 'material')
        held.release()
        self.site.act(show, 'A', 1, 'A1')
        played = self.site.advance(show, 1, 'bg1')
        self.assertEqual((played['preset'], played['gain']), (15, 15))

    def test_confirmed_silence_also_satisfies_the_gate(self):
        show = publish_question(self.site, question_beat=1)['show_id']
        self.site.act(show, 'A', 1, 'A-end', 'end')
        self.site.act(show, 'B', 1, 'B1')
        played = self.site.advance(show, 1, 'bg1')
        self.assertEqual(played['speech'], [
            {'desk': 'A', 'outcome': 'silent', 'source': 'end', 'request_id': 'A-end'},
            {'desk': 'B', 'outcome': 'sent', 'source': 'delivery', 'request_id': 'B1'},
        ])
        self.assertEqual(played['gain'], 20)

    def test_first_play_freezes_evidence(self):
        show = publish_question(self.site, question_beat=1)['show_id']
        self.site.act(show, 'A', 1, 'A1')
        self.site.act(show, 'B', 1, 'B1')
        played = self.site.advance(show, 1, 'bg1')
        late = self.site.act(show, 'A', 1, 'A2')
        self.assertEqual((late['outcome'], late['reason']), ('not_sent', 'slot_taken'))
        self.site.gain(show, 1, 15, 'late-fader', 409)
        self.assertEqual(self.site.advance(show, 1, 'bg1'), played)


class QuestionCommitTests(HttpCase):
    def test_commit_phase_when_first_play_uncertain(self):
        opened = publish_question(self.site, first_beat=1, last_beat=2, question_beat=1)
        show = opened['show_id']
        concealed = self.site.gate.hold('/internal/observe', 'response', desk='A', beat=1)
        pending = self.site.advance(show, 1, 'bg1', 202)
        self.assertEqual(pending, {'status': 'pending', 'show_id': show, 'beat': 1, 'phase': 'commit'})
        held_gain = self.site.gain(show, 1, 45, 'fader1', 202)
        self.assertEqual(held_gain['status'], 'pending')
        self.site.act(show, 'A', 2, 'A2')
        second = self.site.gain(show, 2, 30, 'fader2')
        self.assertEqual(second, {'show_id': show, 'request_id': 'fader2', 'beat': 2, 'preset': 30})
        concealed_responses = concealed.release()
        self.assertTrue(concealed_responses)
        material = self.site.advance(show, 1, 'bg1', 202)
        self.assertEqual(material['phase'], 'material')
        replayed_gain = self.site.gain(show, 1, 45, 'fader1')
        self.assertEqual(replayed_gain['status'], 'confirmed')
        self.site.gain(show, 1, 46, 'fader1', 409)
        self.site.act(show, 'A', 1, 'A1')
        self.site.act(show, 'B', 1, 'B1')
        played = self.site.advance(show, 1, 'bg1')
        self.assertEqual((played['preset'], played['preset_request_id'], played['gain']),
                         (45, 'fader1', 20))
        self.assertEqual([fact['request_id'] for fact in played['speech']], ['A1', 'B1'])
        self.assertEqual(self.site.advance(show, 1, 'bg1'), played)
        beat_two = self.site.advance(show, 2, 'bg2')
        self.assertEqual((beat_two['preset'], beat_two['preset_request_id']), (30, 'fader2'))

    def test_held_gain_replay_conflict_after_play(self):
        show = publish_question(self.site, question_beat=1)['show_id']
        concealed = self.site.gate.hold('/internal/observe', 'response', desk='A', beat=1)
        self.site.advance(show, 1, 'bg1', 202)
        self.site.gain(show, 1, 45, 'fader1', 202)
        concealed.release()
        self.site.act(show, 'A', 1, 'A1')
        self.site.act(show, 'B', 1, 'B1')
        self.site.advance(show, 1, 'bg1')
        self.site.gain(show, 1, 45, 'fader1', 409)

    def test_commit_resolves_to_single_first_play_after_restart(self):
        show = publish_question(self.site, question_beat=1)['show_id']
        concealed = self.site.gate.hold('/internal/observe', 'response', desk='A', beat=1)
        self.site.advance(show, 1, 'bg1', 202)
        self.site.gain(show, 1, 45, 'fader1', 202)
        concealed.release()
        self.site.restart()
        pending = self.site.advance(show, 1, 'bg1', 202)
        self.assertEqual(pending['phase'], 'material')
        # Once speech is answerable again, the held gain can take effect on replay.
        replayed_gain = self.site.gain(show, 1, 45, 'fader1')
        self.assertEqual(replayed_gain['preset'], 45)
        self.site.act(show, 'A', 1, 'A1')
        self.site.act(show, 'B', 1, 'B1')
        played = self.site.advance(show, 1, 'bg1')
        self.assertEqual(played['preset'], 45)
        self.assertEqual(self.site.advance(show, 1, 'bg1'), played)


class QuestionSealTests(HttpCase):
    def test_seal_waits_for_question_original_then_uses_first_play_basis(self):
        show = publish_question(self.site, question_beat=1)['show_id']
        held_action = self.site.gate.hold('/internal/action', 'response', request_id='B1')
        self.site.act(show, 'B', 1, 'B1', status=202)
        held_beat = self.site.gate.hold('/internal/observe', 'response', desk='B', beat=1)
        self.site.advance(show, 1, 'bg1', 202)
        held_original = self.site.gate.hold('/internal/receipt', 'response', request_id='B1')
        held_beat.release()
        held_action.release()
        self.site.act(show, 'A', 1, 'A1')
        played = self.site.advance(show, 1, 'bg1')
        self.assertEqual(played['gain'], 20)
        pending_seal = self.site.seal(show, status=202)
        self.assertEqual(pending_seal['missing'], ['1:original:B'])
        held_original.release()
        sealed = self.site.seal(show)
        self.site.restart()
        book = self.site.book(sealed['book_id'])
        row = book['beats'][0]
        self.assertEqual((row['background_receipt_id'], row['gain'], row['preset_request_id']),
                         ('bg1', 20, None))
        self.assertEqual([fact['request_id'] for fact in row['speech']], ['A1', 'B1'])
        self.assertEqual(self.site.receipt(show, 'background', 'bg1')['receipt_id'], 'bg1')

    def test_seal_pending_when_question_beat_never_played(self):
        show = publish_question(self.site, question_beat=1)['show_id']
        self.assertEqual(self.site.seal(show, status=202)['missing'], ['1:background'])


if __name__ == '__main__':
    unittest.main()
