"""Chat words for a secret that a third review found missing: the value is refused next to each of them."""

import pytest

from memory_engine.pipeline.secrets import scan

VALUE = "Zk4" + "wT9qB" + "2nH7x"


@pytest.mark.parametrize(
    "note",
    [
        f"пасс {VALUE}",
        f"креды от стейджа: deploy {VALUE}",
        f"парольчик на тестовую базу {VALUE}",
        f"пассворд от админки {VALUE}",
        f"{VALUE} — запиши это в менеджер паролей",
        f"mdp {VALUE}",
    ],
)
def test_chat_words_for_a_secret_are_names(note: str) -> None:
    assert scan(note) is not None


def test_the_same_words_without_a_value_pass() -> None:
    assert scan("креды лежат в менеджере паролей, в заметки их не пишем") is None
    assert scan("docker login --password-stdin reads the token from CI") is None
