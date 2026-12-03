import polars as pl
import pytest

from xaalis.core.errors import ProblemError
from xaalis.reconciliation.service import (
    LEDGER_SCHEMA,
    compare,
    parse_statement,
    report_to_csv,
)


def test_parse_statement_supports_aliases_default_operator_and_filters_failures() -> None:
    frame = parse_statement(
        "ref,intent_id,amount_xof,status\nop-1,pi_1,100,success\nop-2,pi_2,250,failed\n",
        default_operator="gopay",
    )
    assert frame.to_dicts() == [
        {
            "operator": "gopay",
            "operator_ref": "op-1",
            "reference": "pi_1",
            "statement_amount": 100,
        }
    ]


@pytest.mark.parametrize(
    "statement",
    [
        "operator,reference,amount\ngopay,,100\n",
        "operator,reference,amount\ngopay,pi_1,not-an-amount\n",
        "operator,reference,amount\n,pi_1,100\n",
    ],
)
def test_parse_statement_rejects_missing_or_invalid_fields(statement: str) -> None:
    with pytest.raises(ProblemError) as exc_info:
        parse_statement(statement)
    assert exc_info.value.code == "invalid_statement"


def test_parse_statement_empty_input_has_expected_schema() -> None:
    frame = parse_statement("")
    assert frame.is_empty()
    assert frame.columns == ["operator", "operator_ref", "reference", "statement_amount"]


def test_compare_detects_missing_mismatch_and_duplicate_rows() -> None:
    ledger = pl.DataFrame(
        [
            {
                "operator": "gopay",
                "reference": "pi_1",
                "operator_ref_ledger": "op-1",
                "ledger_amount": 100,
            },
            {
                "operator": "ndiaga",
                "reference": "pi_2",
                "operator_ref_ledger": "op-2",
                "ledger_amount": 200,
            },
            {
                "operator": "gopay",
                "reference": "pi_6",
                "operator_ref_ledger": "op-6",
                "ledger_amount": 600,
            },
        ],
        schema=LEDGER_SCHEMA,
    )
    statement = parse_statement(
        "operator,operator_ref,reference,amount\n"
        "gopay,op-1,pi_1,100\n"
        "ndiaga,op-2,pi_2,199\n"
        "teranga,op-3,pi_3,300\n"
        "teranga,op-4,pi_4,400\n"
        "teranga,op-5,pi_4,400\n"
        "teranga,op-6,pi_5,500\n"
    )

    result = compare(ledger, statement)
    assert set(result["kind"].to_list()) == {
        "missing_in_statement",
        "missing_in_ledger",
        "amount_mismatch",
        "duplicate",
    }
    mismatched = result.filter(pl.col("reference") == "pi_2").row(0, named=True)
    assert mismatched["kind"] == "amount_mismatch"
    assert mismatched["ledger_amount"] == 200
    assert mismatched["statement_amount"] == 199


def test_report_to_csv_writes_headers_and_empty_values() -> None:
    csv_text = report_to_csv(
        {
            "discrepancies": [
                {
                    "kind": "missing_in_ledger",
                    "operator": "gopay",
                    "intent_id": None,
                    "operator_ref": "op-1",
                    "ledger_amount": None,
                    "statement_amount": 100,
                    "detail": None,
                }
            ]
        }
    )
    assert csv_text.splitlines() == [
        "kind,operator,intent_id,operator_ref,ledger_amount,statement_amount,detail",
        "missing_in_ledger,gopay,,op-1,,100,",
    ]
