from argparse import ArgumentParser
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from mix.service import serve_mix
from relay import running, send_json
from speech.service import serve_speech


@contextmanager
def preview(state_dir, port):
    state_dir.mkdir(parents=True, exist_ok=True)
    with running(serve_speech(state_dir / "speech.sqlite3")) as speech_port:
        with serve_mix(state_dir / "broadcast.sqlite3", speech_port, port) as server:
            class PreviewHandler(server.RequestHandlerClass):
                def do_GET(self):
                    if self.path != "/ready":
                        self.send_error(404)
                        return
                    send_json(self, 200, {"status": "ready"})

            server.RequestHandlerClass = PreviewHandler
            yield server


def main():
    parser = ArgumentParser(description="Run both lecture relay services")
    parser.add_argument("--host", choices=["127.0.0.1"], default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--state-dir", type=Path)
    args = parser.parse_args()
    with ExitStack() as stack:
        state_dir = args.state_dir
        if state_dir is None:
            state_dir = Path(stack.enter_context(TemporaryDirectory(prefix="lecture-preview-")))
        server = stack.enter_context(preview(state_dir, args.port))
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
