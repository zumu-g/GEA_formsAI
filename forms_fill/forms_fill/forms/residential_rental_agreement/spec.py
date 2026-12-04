"""Form 1 - Residential rental agreement (RTA 1997 (Vic) s 26; RT Regs 2021 v009 Sch 1).

Rendered by the html engine (U3): ``document.build_html`` lays out GEA's lease
document (cover + Form 1 Parts A-E, verbatim v009 wording) from the context
built here. Fields this tool has no source for (payment-method and
electronic-service ticks, owners corporation, condition report, Part E terms,
signatures) print as empty labelled fields for the PM or renters to complete.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

from ...formspec import FormSpec
from ...models import TenancyBundle
from .confirm import CONFIRM_ITEMS
from .document import RENT_PERIODS, TERM_TYPES, build_html
from .._rental_agreement_shared import (
    LEASE_FIELDS_COMMON,
    apply_agent_autofill,
    apply_lease_autofill,
    lease_fields_for_mode,
)

# Term type + periodic start are Form 1-only lease fields (Form 2 is
# fixed-term-only — see residential_rental_agreement_5yr's module docstring).
LEASE_FIELDS = LEASE_FIELDS_COMMON + ("term_type", "periodic_start_date")

# Caller-supplied, rendered verbatim — not part of the TenancyBundle contract.
# "handling_agent" and "is_renewal" are selectors only (U5/U6) — see
# _rental_agreement_shared; both are excluded from text_ops/printed output.
CALLER_FIELDS = (
    "agreement_date",
    "provider_company_name",
    "provider_acn",
    "handling_agent",
    "is_renewal",
    "agent_name",
    "agent_address",
    "agent_postcode",
    "agent_phone",
    "agent_acn",
    "agent_email",
    "renter1_current_address",
    "renter1_current_postcode",
    "renter2_current_address",
    "renter2_current_postcode",
    "renter3_current_address",
    "renter3_current_postcode",
    "renter4_current_address",
    "renter4_current_postcode",
    "term_type",
    "fixed_start_date",
    "fixed_end_date",
    "periodic_start_date",
    "rent_amount",
    "rent_period",
    "rent_payment_day",
    "first_rent_due_date",
    "bond_amount",
    "bond_due_date",
    "emergency_contact_name",
    "emergency_phone",
    "emergency_email",
    "payment_methods",
    "provider_e_service_email",
    "owners_corp",
    "condition_report",
    "special_conditions",
)

# Fetched-from-provider text fields.
FETCHED_FIELDS = (
    "premises_address",
    "premises_postcode",
    "provider_name",
    "provider_address",
    "provider_postcode",
    "provider_phone",
    "provider_email",
    "renter1_name",
    "renter1_phone",
    "renter1_email",
    "renter2_name",
    "renter2_phone",
    "renter2_email",
    "renter3_name",
    "renter3_phone",
    "renter3_email",
    "renter4_name",
    "renter4_phone",
    "renter4_email",
)

DECLARED_FIELDS = FETCHED_FIELDS + CALLER_FIELDS

def _s(value: object) -> str:
    return "" if value is None else str(value)


_PERIOD_WORDS = {"weekly": "week", "fortnightly": "fortnight",
                 "monthly": "calendar month", "month": "calendar month"}


def normalise_period(value: str) -> str:
    v = str(value or "").strip().lower()
    return _PERIOD_WORDS.get(v, v)


# Connector-facing names for the new term (gea-mcp, 19/11/2026) → spec fields.
TERM_ALIASES = {"start_date": "fixed_start_date", "end_date": "fixed_end_date", "rent": "rent_amount"}
_ISO = "%Y-%m-%d"


def _parse_date(value: str) -> date | None:
    for fmt in (_ISO, "%d/%m/%Y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            pass
    return None


def apply_term_aliases(fields: dict) -> dict:
    """Map start_date/end_date/rent onto the spec fields and check the term.

    Raises ValueError (→ 400 invalid_request) for a non-ISO alias date, an
    alias that disagrees with its spec-field twin, or end on/before start.
    """

    out = dict(fields)
    for alias, canon in TERM_ALIASES.items():
        value = _s(fields.get(alias)).strip()
        if not value:
            continue
        if alias != "rent":
            try:
                datetime.strptime(value, _ISO)
            except ValueError:
                raise ValueError(f"{alias} must be YYYY-MM-DD, got {value!r}") from None
        twin = _s(fields.get(canon)).strip()
        if twin and twin != value:
            raise ValueError(f"{alias} {value!r} and {canon} {twin!r} disagree — send one")
        out[canon] = value
    start = _parse_date(_s(out.get("fixed_start_date")).strip())
    end = _parse_date(_s(out.get("fixed_end_date")).strip())
    if start and end and end <= start:
        raise ValueError(f"end_date ({end.isoformat()}) must be after start_date ({start.isoformat()})")
    return out


def _default_end(start: date) -> date:
    """Same day next year, less one day (a 29 Feb start ends 28 Feb)."""

    try:
        anniversary = start.replace(year=start.year + 1)
    except ValueError:  # 29 Feb: the anniversary is 1 Mar
        anniversary = date(start.year + 1, 3, 1)
    return anniversary - timedelta(days=1)


def apply_new_lease_defaults(ctx: dict[str, str]) -> None:
    """Seed blank agreement date, end date and due dates on a new lease.

    Caller values (already in ctx) always win; only blanks are filled.
    """

    term = ctx.get("term_type") or ("fixed" if ctx.get("fixed_start_date") else "")
    if not ctx.get("agreement_date"):
        ctx["agreement_date"] = date.today().isoformat()
    start_value = ctx.get("periodic_start_date" if term == "periodic" else "fixed_start_date", "")
    start = _parse_date(start_value.strip())
    if term == "fixed" and start and not ctx.get("fixed_end_date"):
        ctx["fixed_end_date"] = _default_end(start).isoformat()
    for name in ("first_rent_due_date", "bond_due_date"):
        if start_value and not ctx.get(name):
            ctx[name] = start_value
    if not ctx.get("bond_amount"):
        ctx["bond_amount"] = _one_months_rent(ctx.get("rent_amount", ""), ctx.get("rent_period", ""))


# CAV conversion: weekly rent / 7 x 365 / 12 gives the monthly rent.
_DAYS_PER_PERIOD = {"week": 7, "fortnight": 14}


def _one_months_rent(rent: str, period: str) -> str:
    """GEA policy: bond is one month's rent. Blank when rent or period is unknown."""

    try:
        amount = Decimal(rent.replace("$", "").replace(",", "").strip())
    except InvalidOperation:
        return ""
    period = period.strip().lower()
    if "month" in period:
        monthly = amount
    elif period in _DAYS_PER_PERIOD:
        monthly = amount / _DAYS_PER_PERIOD[period] * 365 / 12
    else:
        return ""
    return str(monthly.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def build_context(bundle: TenancyBundle, fields: dict) -> dict[str, str]:
    """Merge fetched bundle data with verbatim caller fields into a flat context."""

    fields = apply_term_aliases(fields)
    renters = list(bundle.renters)

    def renter(i: int):
        return renters[i] if i < len(renters) else None

    ctx: dict[str, str] = {
        "premises_address": _s(bundle.premises.address_line),
        "premises_postcode": _s(bundle.premises.postcode),
        "provider_name": _s(bundle.rental_provider.full_name),
        "provider_address": _s(bundle.rental_provider.service_address),
        "provider_postcode": _s(bundle.rental_provider.service_postcode),
        "provider_phone": _s(bundle.rental_provider.phone_business_hours),
        "provider_email": _s(bundle.rental_provider.email),
    }

    # Renters: on a renewal the fetched tenancy's renters ARE the signatories,
    # so the bundle seeds them. On a new lease the fetched renters are the
    # OUTGOING tenants — never seed those; the caller supplies the new
    # tenants (typed, or client-side from a GEA CRM fetch). A caller-supplied
    # value always wins either way (R7).
    renewal = str(fields.get("is_renewal", "")).strip().lower() in ("true", "1", "yes", "on")
    for i in range(4):
        r = renter(i) if renewal else None
        prefix = f"renter{i + 1}"
        ctx[f"{prefix}_name"] = _s(fields.get(f"{prefix}_name")) or (_s(r.full_name) if r else "")
        ctx[f"{prefix}_phone"] = _s(fields.get(f"{prefix}_phone")) or (_s(r.phone_business_hours) if r else "")
        ctx[f"{prefix}_email"] = _s(fields.get(f"{prefix}_email")) or (_s(r.email) if r else "")

    if renewal and len(renters) > 4:
        extra = ", ".join(_s(r.full_name) for r in renters[4:])
        ctx["renter4_name"] = (
            f"{ctx['renter4_name']} (plus additional renters on extra page: {extra})"
        )

    for name in CALLER_FIELDS:
        ctx[name] = _s(fields.get(name))
    # A list, not text: the caller may override the agency default (comma string or list).
    methods = fields.get("payment_methods")
    ctx["payment_methods"] = [m.strip() for m in methods.split(",") if m.strip()] if isinstance(methods, str) else list(methods or [])

    apply_agent_autofill(ctx, fields)
    apply_lease_autofill(
        ctx, fields, bundle, lease_fields=lease_fields_for_mode(LEASE_FIELDS, fields)
    )

    if not renewal:  # a renewal leaves the new term and agreement date to the PM
        apply_new_lease_defaults(ctx)

    ctx["rent_period"] = normalise_period(ctx.get("rent_period", ""))

    # GEA policy: the owner's own address and contact details never appear on
    # a lease, whatever the provider or caller sends — always care of the office.
    ctx.update(
        provider_address="c/- 3a Gloucester Ave Berwick",
        provider_postcode="3806",
        provider_phone="",
        provider_email="",
    )

    return ctx


SPEC = FormSpec(
    key="residential_rental_agreement",
    template=Path(),
    declared_fields=DECLARED_FIELDS,
    text_ops=(),
    checkbox_ops=(),
    engine="html",
    build_html=build_html,
    build_context=build_context,
    confirm_items=CONFIRM_ITEMS,
    selector_fields=("term_type", "rent_period", "is_renewal"),
    caller_field_options={"term_type": TERM_TYPES, "rent_period": RENT_PERIODS},
    title="Residential rental agreement (Form 1)",
    group="residential_rental_agreement",
    caller_field_labels={
        # is_renewal first (U6/U7) — the PM's first decision, shown before
        # any other section, since it changes what several later fields mean.
        "is_renewal": "This is a lease renewal (carry across the current lease's rent, bond and term type)",
        "agreement_date": "Date of agreement",
        "provider_company_name": "Rental provider company name (if applicable)",
        "provider_acn": "Rental provider ACN (if applicable)",
        "handling_agent": "Handling agent (choose from GEA Berwick)",
        "agent_name": "Agent full name",
        "agent_address": "Agent address",
        "agent_postcode": "Agent postcode",
        "agent_phone": "Agent phone number",
        "agent_acn": "Agent ACN (if applicable)",
        "agent_email": "Agent email",
        # New-lease tenants (U9): typed or seeded client-side from a GEA CRM
        # fetch. On a renewal these stay blank and the fetched tenancy's
        # renters fill the form instead (build_context's renewal gate).
        "renter1_name": "Renter 1 full name",
        "renter1_phone": "Renter 1 phone",
        "renter1_email": "Renter 1 email",
        "renter2_name": "Renter 2 full name",
        "renter2_phone": "Renter 2 phone",
        "renter2_email": "Renter 2 email",
        "renter3_name": "Renter 3 full name",
        "renter3_phone": "Renter 3 phone",
        "renter3_email": "Renter 3 email",
        "renter4_name": "Renter 4 full name",
        "renter4_phone": "Renter 4 phone",
        "renter4_email": "Renter 4 email",
        "renter1_current_address": "Renter 1 current address (before this tenancy)",
        "renter1_current_postcode": "Renter 1 current postcode",
        "renter2_current_address": "Renter 2 current address",
        "renter2_current_postcode": "Renter 2 current postcode",
        "renter3_current_address": "Renter 3 current address",
        "renter3_current_postcode": "Renter 3 current postcode",
        "renter4_current_address": "Renter 4 current address",
        "renter4_current_postcode": "Renter 4 current postcode",
        "term_type": "Term type (fixed/periodic)",
        "fixed_start_date": "Fixed-term start date",
        "fixed_end_date": "Fixed-term end date",
        "periodic_start_date": "Periodic agreement start date",
        "rent_amount": "Rent amount ($)",
        "rent_period": "Rent period (week/fortnight/calendar month)",
        "rent_payment_day": "Day rent is paid",
        "first_rent_due_date": "Date first rent payment due",
        "bond_amount": "Bond amount ($)",
        "bond_due_date": "Date bond payment due",
        "emergency_contact_name": "Urgent-repairs emergency contact name",
        "emergency_phone": "Urgent-repairs emergency phone",
        "emergency_email": "Urgent-repairs emergency email",
        "payment_methods": "Preferred payment methods (bank_transfer, deft_bpay, centrepay)",
        "provider_e_service_email": "Rental provider email for electronic service of notices",
        "owners_corp": "Do owners corporation rules apply? (yes/no)",
        "condition_report": "Condition report already provided? (yes = provided, no = to be provided)",
        "special_conditions": "Special conditions (type None if there are none)",
    },
    # U7: field kind/section metadata — matches the printed form's own
    # numbering (module docstring), so the review UI groups fields the way a
    # PM already reads the paper form.
    caller_field_kinds={
        # U4 (lease-flow speed-up): the section-2 radio is the one visible
        # lease-type control; this field stays in the API contract but renders
        # as a hidden carrier.
        "is_renewal": "hidden",
        "handling_agent": "select",  # options come live from /agency, not here
        "agreement_date": "date",
        "fixed_start_date": "date",
        "fixed_end_date": "date",
        "periodic_start_date": "date",
        "first_rent_due_date": "date",
        "bond_due_date": "date",
    },
    guided=True,
    # U4 (R7): one-line help with a real Victorian-context example for the
    # always-manual fields — published via the catalogue, never hardcoded in
    # the client (KTD7).
    caller_field_help={
        "agreement_date": "The day the agreement is signed — usually today, e.g. 27/08/2026.",
        "renter1_current_address": "Where the renter lives now, before this tenancy — e.g. 12 High St, Berwick.",
        "renter1_current_postcode": "4-digit Victorian postcode, e.g. 3806.",
        "renter2_current_address": "Where renter 2 lives now — leave blank if there is no second renter.",
        "renter2_current_postcode": "4-digit postcode, e.g. 3806.",
        "renter3_current_address": "Where renter 3 lives now — leave blank if not needed.",
        "renter3_current_postcode": "4-digit postcode, e.g. 3806.",
        "renter4_current_address": "Where renter 4 lives now — leave blank if not needed.",
        "renter4_current_postcode": "4-digit postcode, e.g. 3806.",
        "term_type": "Fixed term (set start and end dates) or periodic (month to month).",
        "fixed_start_date": "First day of the fixed term, e.g. 08/09/2026.",
        "fixed_end_date": "Last day of the fixed term — must be after the start date, e.g. 07/09/2027.",
        "periodic_start_date": "Only for a periodic agreement — leave blank for a fixed term.",
        "rent_amount": "Dollar amount per rent period, numbers only, e.g. 520.",
        "rent_period": "How often rent is payable: week, fortnight or calendar month.",
        "rent_payment_day": "Day rent is due each period, e.g. Monday, or 1st of the month.",
        "first_rent_due_date": "When the first payment is due — usually the start date, e.g. 08/09/2026.",
        "bond_amount": "Usually one calendar month's rent, e.g. 2260 — lodged with the RTBA.",
        "bond_due_date": "When the bond must be paid — on or before the start date, e.g. 08/09/2026.",
        "emergency_contact_name": "Nominee for urgent repairs (RTA s 72) — e.g. the managing agent or after-hours tradesperson.",
        "emergency_phone": "After-hours number for urgent repairs, e.g. 03 9707 5300.",
        "emergency_email": "Email for the urgent-repairs contact — leave blank if phone-only.",
        "owners_corp": "yes if the premises are in an owners corporation (attach the rules), otherwise no.",
        "condition_report": "yes if the condition report has been given to the renter, no if it will be given by the start date.",
        "special_conditions": "Additional terms for Part E, or None.",
        "provider_acn": "9-digit ACN, e.g. 123 456 789 — leave blank for an individual provider.",
        "agent_acn": "The agency's 9-digit ACN, e.g. 123 456 789 — leave blank if none.",
        "provider_company_name": "Only if the rental provider is a company — otherwise leave blank.",
    },
    # U4 (R10): review-screen blank classification. blocking = the printed
    # agreement is incomplete without it (date, term, rent, bond, first
    # renter); informational = commonly blank on real agreements. Unlisted
    # fields default to informational in the UI.
    caller_field_required={
        "agreement_date": "blocking",
        "term_type": "blocking",
        "fixed_start_date": "blocking",
        "fixed_end_date": "blocking",
        "rent_amount": "blocking",
        "rent_period": "blocking",
        "rent_payment_day": "blocking",
        "first_rent_due_date": "blocking",
        "bond_amount": "blocking",
        "bond_due_date": "blocking",
        "renter1_current_address": "blocking",
        "renter1_current_postcode": "blocking",
        "agent_name": "blocking",
        "agent_address": "blocking",
        "agent_postcode": "blocking",
        "agent_phone": "blocking",
        "agent_email": "blocking",
        "periodic_start_date": "informational",
        "provider_company_name": "informational",
        "provider_acn": "informational",
        "agent_acn": "informational",
        "renter2_current_address": "informational",
        "renter2_current_postcode": "informational",
        "renter3_current_address": "informational",
        "renter3_current_postcode": "informational",
        "renter4_current_address": "informational",
        "renter4_current_postcode": "informational",
        "emergency_contact_name": "informational",
        "emergency_phone": "informational",
        "emergency_email": "informational",
        "payment_methods": "informational",
        "provider_e_service_email": "informational",
        "owners_corp": "blocking",
        "condition_report": "blocking",
        "special_conditions": "blocking",
    },
    caller_field_sections={
        "is_renewal": "Renewal",
        "agreement_date": "1. Date of agreement",
        "provider_company_name": "3. Rental provider & agent",
        "provider_acn": "3. Rental provider & agent",
        "handling_agent": "3. Rental provider & agent",
        "agent_name": "3. Rental provider & agent",
        "agent_address": "3. Rental provider & agent",
        "agent_postcode": "3. Rental provider & agent",
        "agent_phone": "3. Rental provider & agent",
        "agent_acn": "3. Rental provider & agent",
        "agent_email": "3. Rental provider & agent",
        "renter1_name": "4. Renters — details (new lease)",
        "renter1_phone": "4. Renters — details (new lease)",
        "renter1_email": "4. Renters — details (new lease)",
        "renter2_name": "4. Renters — details (new lease)",
        "renter2_phone": "4. Renters — details (new lease)",
        "renter2_email": "4. Renters — details (new lease)",
        "renter3_name": "4. Renters — details (new lease)",
        "renter3_phone": "4. Renters — details (new lease)",
        "renter3_email": "4. Renters — details (new lease)",
        "renter4_name": "4. Renters — details (new lease)",
        "renter4_phone": "4. Renters — details (new lease)",
        "renter4_email": "4. Renters — details (new lease)",
        "renter1_current_address": "4. Renters — current address",
        "renter1_current_postcode": "4. Renters — current address",
        "renter2_current_address": "4. Renters — current address",
        "renter2_current_postcode": "4. Renters — current address",
        "renter3_current_address": "4. Renters — current address",
        "renter3_current_postcode": "4. Renters — current address",
        "renter4_current_address": "4. Renters — current address",
        "renter4_current_postcode": "4. Renters — current address",
        "term_type": "5. Length of agreement",
        "fixed_start_date": "5. Length of agreement",
        "fixed_end_date": "5. Length of agreement",
        "periodic_start_date": "5. Length of agreement",
        "rent_amount": "6. Rent",
        "rent_period": "6. Rent",
        "rent_payment_day": "6. Rent",
        "first_rent_due_date": "6. Rent",
        "bond_amount": "7. Bond",
        "bond_due_date": "7. Bond",
        "emergency_contact_name": "10. Urgent repairs contact",
        "emergency_phone": "10. Urgent repairs contact",
        "emergency_email": "10. Urgent repairs contact",
        "payment_methods": "8. Payment methods",
        "provider_e_service_email": "9. Electronic service",
        "owners_corp": "12-13. Owners corporation & condition report",
        "condition_report": "12-13. Owners corporation & condition report",
        "special_conditions": "31. Additional terms",
    },
)
