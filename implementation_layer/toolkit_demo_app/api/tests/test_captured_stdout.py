"""A printed schema holds what its own thread printed, whatever other threads print."""

from __future__ import annotations

import sys
import threading

from api.utils.captured_stdout import captured_stdout
from api.utils.schema import schema_to_python_source
from pydantic import BaseModel


class Invoice(BaseModel):
    number: str


def _print_in_another_thread(text: str) -> None:
    thread = threading.Thread(target=print, args=(text,))
    thread.start()
    thread.join()


def test_a_schema_is_not_mixed_with_another_threads_prints(monkeypatch, capsys) -> None:
    def printer(model, title) -> None:
        print(f"class {model.__name__}(BaseModel):")
        _print_in_another_thread("class Intruder(BaseModel):")
        print("    number: str")

    monkeypatch.setattr("gaik.software_components.extractor.schema.print_pydantic_schema", printer)

    source = schema_to_python_source(Invoice)

    assert "class Invoice(BaseModel):" in source and "number: str" in source
    assert "Intruder" not in source
    # What the other thread printed went to the stream it was meant for.
    assert "class Intruder" in capsys.readouterr().out


def test_captures_in_two_threads_keep_their_own_text_and_restore_the_stream() -> None:
    before = sys.stdout
    wrong: list[str] = []

    def capture(n: int) -> None:
        for _ in range(200):
            with captured_stdout() as buffer:
                print(f"line {n}")
            if buffer.getvalue() != f"line {n}\n":
                wrong.append(buffer.getvalue())

    threads = [threading.Thread(target=capture, args=(n,)) for n in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert wrong == []
    assert sys.stdout is before
