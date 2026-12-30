from __future__ import annotations

from pathlib import Path

import pytest

from cutflow.errors import CutflowError
from cutflow.files import whole_file


def test_a_finished_file_survives_if_the_old_one_cannot_be_replaced() -> None:
    target = Path("talk.mov")
    target.mkdir()  # as impossible to replace on every system as a file in use on Windows
    with (
        pytest.raises(CutflowError, match="may be open in another program") as problem,
        whole_file(target) as partial,
    ):
        partial.write_text("an hour of rendering", encoding="utf-8")
    assert str(partial) in str(problem.value)
    assert partial.read_text(encoding="utf-8") == "an hour of rendering"
