"""Stand-ins for the backend and a compact way to write down the pieces of a line."""

from trellis_transcript_readings.engine import ReadingEngine
from trellis_transcript_readings.model import Kana, Line, Mandarin, Piece, ReadingsResult


def shown(piece: Piece) -> str:
    """食(た) for a reading, with ? when it is marked uncertain."""
    match piece.reading:
        case Kana(kana):
            text = f"{piece.text}({kana})"
        case Mandarin(pinyin, _):
            text = f"{piece.text}({pinyin})"
        case _:
            return piece.text
    return f"{text}?" if piece.uncertain else text


def read(engine: ReadingEngine, text: str) -> list[str]:
    (line,) = engine.read([text])
    return [shown(piece) for piece in line.pieces]


def joined(line: Line) -> str:
    return "".join(piece.text for piece in line.pieces)


class FakeTranscripts:
    def __init__(self, lines: tuple[str, ...] | None) -> None:
        self.answer = lines
        self.reads = 0

    def lines(self, transcript_id: str) -> tuple[str, ...] | None:
        self.reads += 1
        return self.answer


class FakeSink:
    """Raises the queued errors first, then keeps what it is sent."""

    def __init__(self, *errors: Exception) -> None:
        self.errors = list(errors)
        self.sent: list[ReadingsResult] = []

    def send(self, transcript_id: str, result: ReadingsResult) -> None:
        if self.errors:
            raise self.errors.pop(0)
        self.sent.append(result)
