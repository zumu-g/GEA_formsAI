import dataclasses

import pytest

from forms_fill import core
from forms_fill.confirm_gate import missing_confirmations
from forms_fill.errors import MissingIdentifiersError, UnconfirmedItemsError
from forms_fill.forms.residential_rental_agreement.confirm import CONFIRM_ITEMS
from forms_fill.models import FillRequest
from forms_fill.registry import get_form_spec


def test_missing_in_declared_order():
    assert missing_confirmations(("a", "b", "c"), ["c", "a"]) == ["b"]
    assert missing_confirmations(("a", "b", "c"), ["x"]) == ["a", "b", "c"]


def test_none_confirmed_means_all_missing():
    assert missing_confirmations(("a", "b"), None) == ["a", "b"]


def test_lease_spec_declares_its_confirm_items():
    assert get_form_spec("residential_rental_agreement").confirm_items == CONFIRM_ITEMS


def test_lease_gate_raises_with_missing_items_in_order():
    req = FillRequest(form="residential_rental_agreement", identifiers={}, fields={})
    with pytest.raises(UnconfirmedItemsError) as exc:
        core.fill_form(req, confirmed=[CONFIRM_ITEMS[1]])
    assert exc.value.items == [i for i in CONFIRM_ITEMS if i != CONFIRM_ITEMS[1]]


def test_spec_with_empty_confirm_items_has_no_gate(monkeypatch):
    spec = dataclasses.replace(
        get_form_spec("residential_rental_agreement"), confirm_items=()
    )
    monkeypatch.setattr(core, "get_form_spec", lambda _key: spec)
    req = FillRequest(form="residential_rental_agreement", identifiers={}, fields={})
    # passes the gate, then stops at the next step (no identifiers)
    with pytest.raises(MissingIdentifiersError):
        core.fill_form(req, confirmed=["nonsense"])
