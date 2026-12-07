from speech.delivery import BeatSpeech, actual_delivery, quiet_at
from speech.endings import find_effective_end
from speech.receipts import find_speech_request
from relay import ApiError


def observe_beat(connection, desk, beat, submitted_ids):
    """Read-only view of a desk/beat. Never records silence or any other fact."""
    identity = (desk.show_id, desk.desk, beat)
    delivery = actual_delivery(connection, desk, beat)
    if delivery is not None:
        return BeatSpeech(*identity, 'sent', 'delivery', delivery['request_id'])
    quiet = quiet_at(connection, desk, beat)
    if quiet is not None:
        return BeatSpeech(*identity, 'silent', quiet['source'], quiet['request_id'])
    ending = find_effective_end(connection, desk, beat)
    if ending is not None:
        return BeatSpeech(*identity, 'silent', 'end', ending.request_id)
    for request_id in submitted_ids:
        receipt = find_speech_request(connection, desk.show_id, request_id)
        if receipt is None:
            return BeatSpeech(*identity, 'pending', None, None)
        if (receipt.desk, receipt.beat, receipt.action) != (desk.desk, beat, 'deliver'):
            raise ApiError(409, 'speech_observation_conflict')
    return BeatSpeech(*identity, 'pending', None, None)
