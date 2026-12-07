from dataclasses import dataclass

from background.schedule import initialize_schedule
from program.revisions import FixedRevision, get_revision
from relay import ApiError, Unavailable, identifier, integer, write_transaction


@dataclass(frozen=True)
class OpenSession:
    show_id: int
    revision: FixedRevision
    question_beat: int | None = None

    def public(self):
        payload = {'status': 'open', 'show_id': self.show_id, **self.revision.public(),
                   'initial_beat': self.revision.beats.first}
        if self.question_beat is not None:
            payload['question_beat'] = self.question_beat
        return payload


def install_session_schema(connection):
    connection.execute('''CREATE TABLE IF NOT EXISTS shows (
        show_id INTEGER PRIMARY KEY,
        revision_id INTEGER NOT NULL REFERENCES fixed_revisions(revision_id),
        request_namespace TEXT NOT NULL,
        request_id TEXT NOT NULL,
        ready INTEGER NOT NULL DEFAULT 0,
        question_beat INTEGER,
        UNIQUE (request_namespace, request_id)
    )''')
    columns = {row['name'] for row in connection.execute('PRAGMA table_info(shows)')}
    if 'question_beat' not in columns:
        connection.execute('ALTER TABLE shows ADD COLUMN question_beat INTEGER')


def validate_question_beat(revision, value):
    if value is None:
        return None
    if type(value) is not int or isinstance(value, bool):
        raise ApiError(400, 'invalid_question_beat')
    if not revision.beats.contains(value):
        raise ApiError(400, 'question_beat_out_of_range')
    return value


def open_show(connection, revision_id, request_id, register, *, namespace='operator',
              question_beat=None, question_beat_provided=False):
    integer(revision_id, 'revision_id')
    identifier(request_id, 'request_id')
    with write_transaction(connection):
        row = connection.execute('''SELECT * FROM shows WHERE request_namespace = ? AND request_id = ?''',
                                 (namespace, request_id)).fetchone()
        if row is not None and row['revision_id'] != revision_id:
            raise ApiError(409, 'open_request_conflict')
        revision = get_revision(connection, revision_id)
        if question_beat_provided and question_beat is None:
            raise ApiError(400, 'invalid_question_beat')
        question_beat = validate_question_beat(revision, question_beat)
        if row is not None and row['question_beat'] != question_beat:
            raise ApiError(409, 'question_beat_conflict')
        if row is None:
            cursor = connection.execute('''INSERT INTO shows (revision_id, request_namespace, request_id, question_beat)
                VALUES (?, ?, ?, ?)''', (revision_id, namespace, request_id, question_beat))
            show_id = cursor.lastrowid
        else:
            show_id = row['show_id']
            if row['ready']:
                return OpenSession(show_id, revision, row['question_beat'])
        initialize_schedule(connection, show_id, revision)
    try:
        register(show_id, revision)
    except Unavailable:
        return None
    with write_transaction(connection):
        connection.execute('UPDATE shows SET ready = 1 WHERE show_id = ?', (show_id,))
    return OpenSession(show_id, revision, question_beat)


def get_open_session(connection, show_id):
    integer(show_id, 'show_id')
    row = connection.execute('SELECT * FROM shows WHERE show_id = ?', (show_id,)).fetchone()
    if row is None:
        raise ApiError(404, 'unknown_show')
    if not row['ready']:
        raise ApiError(409, 'show_preparing')
    return OpenSession(show_id, get_revision(connection, row['revision_id']), row['question_beat'])
