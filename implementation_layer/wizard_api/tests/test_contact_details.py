"""A user's comment loses the e-mail addresses in it, and nothing else."""

import pytest
from wizard_api.services.contact_details import EMAIL_REMOVED, remove_contact_details

E = EMAIL_REMOVED


@pytest.mark.parametrize(
    "address",
    [
        "matti.virtanen@example.fi",
        "matti@example.fi",
        "Matti.Virtanen+tilaukset@posti.example.co.uk",
        "m_v-1@sub-domain.example.org",
        "päivi.mäkelä@esimerkki.fi",
        "MATTI@EXAMPLE.FI",
    ],
)
def test_an_email_address_is_removed(address):
    assert remove_contact_details(address) == E
    assert remove_contact_details(f"Vastaa osoitteeseen {address}, kiitos.") == (
        f"Vastaa osoitteeseen {E}, kiitos."
    )


def test_every_address_in_a_text_is_removed():
    text = "Kopio: a@example.fi; b@example.fi\n(c@example.fi)"
    assert remove_contact_details(text) == f"Kopio: {E}; {E}\n({E})"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Tulos oli oikein.",
        "Hinta 12,50 € @ kpl",
        "Kysy käyttäjältä @matti",
        "matti@localhost",  # no domain with a dot: not an address a mail server takes
        "matti at example dot fi",  # written around the filter: stays, as the module says
    ],
)
def test_text_without_an_address_is_unchanged(text):
    assert remove_contact_details(text) == text


def test_removing_twice_changes_nothing_more():
    once = remove_contact_details("Soita tai kirjoita matti@example.fi.")
    assert remove_contact_details(once) == once


def test_a_very_long_run_of_letters_does_not_slow_it_down():
    # The local part is bounded: without that, this text costs its length squared.
    text = "a" * 200_000 + "@"
    assert remove_contact_details(text) == text
    assert remove_contact_details("a" * 200_000 + "@example.fi") == "a" * 199_936 + E
