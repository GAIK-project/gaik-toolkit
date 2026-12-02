"""A user's comment loses the phone numbers and e-mail addresses in it, and nothing else."""

import pytest
from wizard_api.services.contact_details import (
    EMAIL_REMOVED,
    PHONE_REMOVED,
    remove_contact_details,
)

E = EMAIL_REMOVED
P = PHONE_REMOVED

# -- e-mail addresses ---------------------------------------------------------


@pytest.mark.parametrize(
    "address",
    [
        "matti.virtanen@example.fi",
        "matti@example.fi",
        "Matti.Virtanen+tilaukset@posti.example.co.uk",
        "m_v-1@sub-domain.example.org",
        "päivi.mäkelä@esimerkki.fi",
        "MATTI@EXAMPLE.FI",
        "matti@example.museum",
        "matti@mail-1.example.fi",
        "matti.0401234567@example.fi",  # the digits in it are the address's, removed with it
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
    assert remove_contact_details("matti@example.fi-osoite ja matti@example.fi:hin") == (
        f"{E}-osoite ja {E}:hin"
    )


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Tulos oli oikein.",
        "Hinta 12,50 € @ kpl",
        "Kysy käyttäjältä @matti",
        "matti@localhost",  # no domain with a dot: not an address a mail server takes
        "next@15.0.3 ei toimi",  # a package and its version
        "gaik@0.12.0",
        "gaik@0.12.rc1",
    ],
)
def test_text_without_an_address_is_unchanged(text):
    assert remove_contact_details(text) == text


# -- phone numbers ------------------------------------------------------------


@pytest.mark.parametrize(
    "number",
    [
        # Finnish mobile numbers, as people type them
        "0401234567",
        "040 1234567",
        "040 123 4567",
        "040-1234567",
        "040-123 4567",
        "040 123 456",
        "050 123 45 67",
        "040/1234567",
        "040.123.4567",
        "+358401234567",
        "+358 40 123 4567",
        "+358 (0)40 123 4567",
        "+358-40-1234567",
        "00358 40 123 4567",
        # with the spaces a phone or a word processor writes: no-break, thin, narrow no-break
        "040\u00a0123\u00a04567",
        "040\u2009123\u20094567",
        "040\u202f123\u202f4567",
        "+358\u202f40\u202f123\u202f4567",
        "040–1234567",  # an en dash, as a word processor makes of a hyphen
        "040/123/4567",
        "040.1234567",
        # Finnish landlines
        "09 123 4567",
        "(09) 123 4567",
        "(09)1234567",
        "09-1234567",
        "+358 9 123 4567",
        "+358 (0)9 123 4567",
        "(+358) 40 123 4567",
        "09 12345",  # seven digits: the shortest number that counts
        # foreign numbers, as they are written from Finland or with their own 0
        "+44 20 7946 0958",
        "+1 (555) 123-4567",
        "+1 555 123 4567",
        "0044 20 7946 0958",
        "06.12.34.56.78",  # not the 6th of December
        "06 12 34 56 78",
    ],
)
def test_a_phone_number_is_removed(number):
    assert remove_contact_details(number) == P
    assert remove_contact_details(f"Soita numeroon {number}, jos tulos on väärin.") == (
        f"Soita numeroon {P}, jos tulos on väärin."
    )


@pytest.mark.parametrize(
    ("text", "cleaned"),
    [
        ("puh. 040 123 4567.", f"puh. {P}."),
        ("puh:0401234567", f"puh:{P}"),
        ("tel:+358401234567", f"tel:{P}"),
        ("Numeroni (040 123 4567) on sama.", f"Numeroni ({P}) on sama."),
        ("Numeroni (+358 40 123 4567) on sama.", f"Numeroni ({P}) on sama."),
        ("040 123 4567 / 050 765 4321", f"{P} / {P}"),
        ("040 1234567, 050 7654321", f"{P}, {P}"),
        ("Soitin 1.12.2026 numeroon 040 1234567", f"Soitin 1.12.2026 numeroon {P}"),
        ("040 1234567 1.12.2026 klo 14.30", f"{P} 1.12.2026 klo 14.30"),
        ("2026-12-01 0401234567", f"2026-12-01 {P}"),
        ("Matti\n040 123 4567\nmatti@example.fi", f"Matti\n{P}\n{E}"),
        # glued to a word, where an identifier's number stands: a mobile number is still one
        ("puh/0401234567", f"puh/{P}"),
        ("gsm-0401234567", f"gsm-{P}"),
        ("Matti/050 123 4567", f"Matti/{P}"),
        ("040 123  4567", P),  # two spaces
        ("+358  40  123  4567", P),
        # what stands next to the number stays
        ("soitin 040 123 4567 3 kertaa", f"soitin {P} 3 kertaa"),
        ("soitin 040 123 4567 12 kertaa", f"soitin {P} 12 kertaa"),
        ("klo 8-16 040 123 4567", f"klo 8-16 {P}"),
        ("Soita 040 123 4567 (8-16)", f"Soita {P} (8-16)"),
        ("100 kpl, 040 123 4567", f"100 kpl, {P}"),
        ("16 040 123 4567", f"16 {P}"),
        ("+358 40 123 4567 12 kpl", f"{P} 12 kpl"),
        # two numbers with nothing, or only a sign, between them
        ("0401234567+358401234567", f"{P}{P}"),
        ("0401234567 0507654321", f"{P} {P}"),
        ("040 123 4567 050 765 4321", f"{P} {P}"),
    ],
)
def test_a_phone_number_is_removed_where_it_stands(text, cleaned):
    assert remove_contact_details(text) == cleaned


@pytest.mark.parametrize(
    "text",
    [
        # dates, date ranges and times
        "1.12.2026",
        "01.12.2026",
        "1.12.26",
        "12.12.2026-15.12.2026",
        "12.12.2026 - 15.12.2026",
        "1.–5.12.2026",
        "2026-12-01",
        "2026-12-01 14:30:05",
        "2026-12-01T14:30",
        "12/12/2026",
        "01/12/2026",
        "01-12-2026",
        "2026/12/01",
        "2026/01/05",
        "2025-2026",
        "vuosina 2024–2026",
        "klo 14.30-16.00",
        "08:00 - 16:00",
        # amounts and counts
        "1 250 000",
        "1 250 000 €",
        "12 000 - 15 000 €",
        "1.250.000",
        "1250000",
        "1234567.89",
        "0.0000001",
        "1 234,50 €",
        "99,5 %",
        "123 456",
        "Hinta 1500-2000 €",
        "10 000–15 000 €",
        "10 000-15 000 €",
        "1 000 000 000",
        "1.000.000.000",
        "rivit 1001-1010",
        "0.25",
        "0,00012345",
        "12 345.67 €",
        "1 250 000.00 €",
        "1 050 000,50 €",
        "1 050 000.50 €",
        "1.050.000,50 €",
        "1 000 000 12 kpl",
        "budjetti 2 000 000 2026",
        "000 000 000",
        # a number next to another number
        "Tilaus 4500012345 100 kpl, toimitus 12.12.2026.",
        "Rivi 10 1250000 €",
        "4500012345/10",
        "tilaus 4500012345 (10 riviä) puuttuu",
        "1) 4500012345 puuttuu 2) summa väärin",
        # other long numbers in groups
        "4111 1111 1111 1111",
        "192.168.1.100",
        "FI21 1234 5600 0007 85",
        "viite 1234 5678 9012 3456 78",
        # order numbers and other identifiers
        "Y-tunnus 1234567-8",
        "Y-tunnus 0123456-7",
        "4500012345",
        "tilaus 4500012345 puuttuu",
        "tilaus (4500012345) puuttuu",
        "PO-0045001234",
        "INV2026001234",
        "ID_00123456789",
        "#0045001234",
        "https://example.fi/orders/0045001234",
        "wizard-v2-0.9.2",
        "20261201",
        "00100 Helsinki",
        "klo 08.00-16.00",
        "klo 08.30",
        # short numbers
        "112",
        "040 123",
        "040 12 3",
        "09 1234",  # six digits: one too few
        "+358 12",
        "sivu 12, rivi 4",
        "3 x 5 = 15",
    ],
)
def test_a_number_that_is_not_a_phone_number_is_kept(text):
    assert remove_contact_details(text) == text


@pytest.mark.parametrize(
    "text",
    [
        # without + or 0, as some countries write theirs: reads as any other number
        "358401234567",
        "5551234567",
        "555 123 4567",
        "555-123-4567",
        "(555) 123-4567",
        "612 345 678",
        "0401234567e",  # runs on into a word: reads as a code
        "puh/091234567",  # a landline number where an identifier's number stands
        "matti at example dot fi",
    ],
)
def test_what_the_filter_is_known_to_miss_stays(text):
    # Stated in the module's docstring. A change that removes one of these is welcome,
    # and should move it to the tests above.
    assert remove_contact_details(text) == text


@pytest.mark.parametrize(
    ("text", "cleaned"),
    [
        ("0045001234", P),  # an order number with leading zeros
        ("viite 00123 45678", f"viite {P}"),
        ("09 12345 12 kpl", f"{P} kpl"),  # a short number takes the number after it along
        ("1 050 000 12 kpl", f"1 {P} kpl"),  # an amount's group that starts like a number
    ],
)
def test_what_the_filter_is_known_to_take_for_a_phone_number(text, cleaned):
    # Also stated in the docstring.
    assert remove_contact_details(text) == cleaned


# -- the text as a whole ------------------------------------------------------


def test_a_comment_keeps_everything_but_the_contact_details():
    comment = (
        "Tilauksen 4500012345 summa 1 250 000 € oli väärin (toimitus 12.12.2026). "
        "Soittakaa 040 123 4567 tai kirjoittakaa matti.virtanen@example.fi, "
        "vaihtoehtoisesti +358 9 123 4567 klo 8.00-16.00."
    )
    assert remove_contact_details(comment) == (
        "Tilauksen 4500012345 summa 1 250 000 € oli väärin (toimitus 12.12.2026). "
        f"Soittakaa {P} tai kirjoittakaa {E}, "
        f"vaihtoehtoisesti {P} klo 8.00-16.00."
    )


def test_removing_twice_changes_nothing_more():
    once = remove_contact_details("Soita 040 123 4567 tai kirjoita matti@example.fi 1.12.2026.")
    assert once == f"Soita {P} tai kirjoita {E} 1.12.2026."
    assert remove_contact_details(once) == once


def test_long_runs_of_letters_or_digits_do_not_slow_it_down():
    # Bounded patterns: without the bounds these texts cost their length squared.
    letters = "a" * 200_000
    assert remove_contact_details(letters + "@") == letters + "@"
    assert remove_contact_details(letters + "@example.fi") == "a" * 199_936 + E
    assert remove_contact_details("a@" + letters + ".1") == "a@" + letters + ".1"
    assert remove_contact_details("a@b" + ".b" * 100_000 + ".1") == "a@b" + ".b" * 100_000 + ".1"
    digits = "1" * 200_000
    assert remove_contact_details(digits + "x") == digits + "x"
    assert remove_contact_details("0" + digits) == P
    assert remove_contact_details("1 2 " * 50_000 + "x") == "1 2 " * 50_000 + "x"
    assert remove_contact_details("0 " * 100_000) == "0 " * 100_000
    assert remove_contact_details("+" * 200_000) == "+" * 200_000
    assert remove_contact_details("10" * 100_000) == "10" * 100_000
    assert remove_contact_details("x-0" + "1" * 200_000) == "x-0" + "1" * 200_000
    amount = "1" + " 000" * 50_000
    assert remove_contact_details(amount) == amount
    assert remove_contact_details(amount + " 5") == amount + " 5"
