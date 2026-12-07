from dataclasses import asdict, dataclass

from background.inputs import read_background_input
from mix.gain import decide_background_gain
from mix.output import BackgroundReceipt, bind_advance_request, commit_background_beat, get_background_beat
from mix.question import advance_question_beat
from mix.receipts import submitted_deliveries
from program.sessions import get_open_session
from relay import identifier, write_transaction


@dataclass(frozen=True)
class AdvanceResult:
    show_id: int
    beat: int
    receipt: BackgroundReceipt | None

    def public(self):
        if self.receipt is None:
            return {'status': 'pending', 'show_id': self.show_id, 'beat': self.beat}
        return {'status': 'played', **asdict(self.receipt)}


def advance_normal_beat(connection, session, beat, request_id, speech):
    show_id = session.show_id
    with write_transaction(connection):
        bind_advance_request(connection, show_id, beat, request_id)
        previous = get_background_beat(connection, show_id, beat)
        if previous is not None:
            return AdvanceResult(show_id, beat, previous)
        background = read_background_input(connection, session, beat)
        outcomes = []
        for desk in session.revision.desks:
            submitted = submitted_deliveries(connection, show_id, desk, beat)
            fact = speech.read_normal_beat(show_id, desk, beat, submitted)
            outcomes.append(fact.outcome)
        decision = decide_background_gain(background.preset, background.limit, outcomes)
        if decision.gain is None:
            return AdvanceResult(show_id, beat, None)
        receipt = BackgroundReceipt(show_id, beat, request_id, background.source_id, background.preset,
                                    background.limit, decision.gain, background.preset_request_id)
        return AdvanceResult(show_id, beat, commit_background_beat(connection, receipt))


def advance(connection, show_id, beat, request_id, speech):
    with write_transaction(connection):
        session = get_open_session(connection, show_id)
        session.revision.beats.require(beat)
        request_id = identifier(f'beat:{beat}' if request_id is None else request_id, 'request_id')
        is_question = session.question_beat == beat
    if is_question:
        return advance_question_beat(connection, session, beat, request_id, speech)
    return advance_normal_beat(connection, session, beat, request_id, speech)
