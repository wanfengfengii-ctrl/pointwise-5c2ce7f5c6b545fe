from dataclasses import asdict, dataclass

from background.fader import apply_gain_change
from background.inputs import read_background_input
from mix.gain import decide_background_gain
from mix.output import (BackgroundReceipt, bind_advance_request, commit_background_beat,
                        get_background_beat)
from mix.receipts import submitted_deliveries
from relay import ApiError, Unavailable, identifier, write_transaction
from speech.delivery import BeatSpeech


@dataclass(frozen=True)
class QuestionAdvanceResult:
    show_id: int
    beat: int
    phase: str | None = None
    receipt: BackgroundReceipt | None = None
    speech: tuple[BeatSpeech, ...] | None = None

    def public(self):
        if self.receipt is None:
            return {'status': 'pending', 'show_id': self.show_id, 'beat': self.beat, 'phase': self.phase}
        payload = {'status': 'played', **asdict(self.receipt)}
        if self.speech:
            payload['speech'] = [{'desk': fact.desk, 'outcome': fact.outcome, 'source': fact.source,
                                  'request_id': fact.request_id} for fact in self.speech]
        return payload


def read_held_gain(connection, show_id, request_id):
    return connection.execute('''SELECT beat, preset FROM held_gain_requests
        WHERE show_id = ? AND request_id = ?''', (show_id, request_id)).fetchone()


def reserve_held_gain(connection, show_id, request_id, beat, preset):
    connection.execute('''INSERT INTO held_gain_requests VALUES (?, ?, ?, ?)
        ON CONFLICT(show_id, request_id) DO NOTHING''', (show_id, request_id, beat, preset))
    return read_held_gain(connection, show_id, request_id)


def drop_held_gain(connection, show_id, request_id):
    connection.execute('DELETE FROM held_gain_requests WHERE show_id = ? AND request_id = ?',
                       (show_id, request_id))


def observe_question_desks(connection, session, beat, speech):
    """Side-effect-free observation of both desks.

    A ``pending`` outcome from a reachable speech service means the desk's material
    is known to be missing. An Unavailable speech service means the outcome cannot
    be observed at all, so callers must not guess whether a first play exists.
    """
    observations = []
    for desk in session.revision.desks:
        submitted = submitted_deliveries(connection, session.show_id, desk, beat)
        fact = speech.observe_beat(session.show_id, desk, beat, submitted)
        observations.append(fact)
    return tuple(observations)


def advance_question_beat(connection, session, beat, request_id, speech):
    show_id = session.show_id
    with write_transaction(connection):
        bind_advance_request(connection, show_id, beat, request_id)
        previous = get_background_beat(connection, show_id, beat)
        if previous is not None:
            # The first play and its two-desk evidence are already fixed; replay must
            # reclaim it even if the speech service is momentarily unanswerable.
            try:
                observations = observe_question_desks(connection, session, beat, speech)
            except Unavailable:
                return QuestionAdvanceResult(show_id, beat, receipt=previous, speech=())
            return QuestionAdvanceResult(show_id, beat, receipt=previous, speech=observations)
        try:
            observations = observe_question_desks(connection, session, beat, speech)
        except Unavailable:
            return QuestionAdvanceResult(show_id, beat, phase='commit')
        background = read_background_input(connection, session, beat)
        outcomes = [fact.outcome for fact in observations]
        decision = decide_background_gain(background.preset, background.limit, outcomes)
        if decision.gain is None or any(fact.outcome == 'pending' for fact in observations):
            return QuestionAdvanceResult(show_id, beat, phase='material')
        receipt = BackgroundReceipt(show_id, beat, request_id, background.source_id, background.preset,
                                    background.limit, decision.gain, background.preset_request_id)
        return QuestionAdvanceResult(show_id, beat, receipt=commit_background_beat(connection, receipt),
                                     speech=observations)


def request_question_gain(connection, session, request_id, beat, preset, speech):
    """Gain change on an unplayed question beat; held rather than guessed while an outcome is unknowable."""
    show_id = session.show_id
    identifier(request_id, 'request_id')
    with write_transaction(connection):
        held = read_held_gain(connection, show_id, request_id)
        if held is not None:
            if tuple(held) != (beat, preset):
                raise ApiError(409, 'gain_request_conflict')
            if get_background_beat(connection, show_id, beat) is not None:
                raise ApiError(409, 'beat_already_played')
            try:
                observe_question_desks(connection, session, beat, speech)
            except Unavailable:
                return {'status': 'pending', 'show_id': show_id, 'request_id': request_id,
                        'beat': beat, 'preset': preset}
            drop_held_gain(connection, show_id, request_id)
            apply_gain_change(connection, show_id, request_id, beat, preset)
            return {'status': 'confirmed', 'show_id': show_id, 'request_id': request_id,
                    'beat': beat, 'preset': preset}
        existing = connection.execute('''SELECT effective_beat, preset FROM preset_changes
            WHERE show_id = ? AND request_id = ?''', (show_id, request_id)).fetchone()
        if existing is not None:
            if tuple(existing) != (beat, preset):
                raise ApiError(409, 'gain_request_conflict')
            return {'status': 'confirmed', 'show_id': show_id, 'request_id': request_id,
                    'beat': beat, 'preset': preset}
        if get_background_beat(connection, show_id, beat) is not None:
            raise ApiError(409, 'beat_already_played')
        try:
            observe_question_desks(connection, session, beat, speech)
        except Unavailable:
            reserve_held_gain(connection, show_id, request_id, beat, preset)
            return {'status': 'pending', 'show_id': show_id, 'request_id': request_id,
                    'beat': beat, 'preset': preset}
        apply_gain_change(connection, show_id, request_id, beat, preset)
        return {'status': 'confirmed', 'show_id': show_id, 'request_id': request_id,
                'beat': beat, 'preset': preset}
