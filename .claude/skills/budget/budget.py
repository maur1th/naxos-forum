"""Add missing AWS invoices, and lines given by hand, to the forum budget.

Runs inside the production forum container (see budget.sh). Only prints what
it would do, unless --apply is given with the total that was approved.
"""
import argparse
import datetime as dt
from decimal import Decimal
from zoneinfo import ZoneInfo

import boto3
import django

django.setup()

from django.db import transaction  # noqa: E402
from django.db.models import Sum  # noqa: E402
from forum.models import BudgetRecord  # noqa: E402

PARIS = ZoneInfo("Europe/Paris")
# Lines typed by hand can be dated weeks after the invoice.
MATCH_WINDOW = dt.timedelta(days=62)


def day(value):
    return value.astimezone(PARIS).date()


def cents(value):
    return Decimal(str(value)).quantize(Decimal("0.01"))


def aws_invoices(months):
    """Invoices for the current billing month and the `months` before it."""
    account = boto3.client("sts").get_caller_identity()["Account"]
    client = boto3.client("invoicing", region_name="us-east-1")
    today = dt.datetime.now(PARIS)
    index = today.year * 12 + today.month - 1
    found = []
    for i in range(index - months, index + 1):
        query = {
            "Selector": {"ResourceType": "ACCOUNT_ID", "Value": account},
            "Filter": {"BillingPeriod": {"Year": i // 12, "Month": i % 12 + 1}},
        }
        while True:
            page = client.list_invoice_summaries(**query)
            found += page["InvoiceSummaries"]
            if not page.get("NextToken"):
                break
            query["NextToken"] = page["NextToken"]
    return sorted(found, key=lambda invoice: invoice["IssuedDate"])


def missing_lines(invoices, records):
    """Invoices with no budget line. Each line can match one invoice only."""
    unused = [r for r in records if r.amount < 0 and "aws" in r.label.lower()]
    missing = []
    for invoice in invoices:
        paid = invoice["PaymentCurrencyAmount"]
        if invoice["InvoiceType"] != "INVOICE" or paid["CurrencyCode"] != "EUR":
            print("TO CHECK BY HAND, not added: {} {} {} {}".format(
                day(invoice["IssuedDate"]), invoice["InvoiceType"],
                paid["TotalAmount"], paid["CurrencyCode"]))
            continue
        amount, issued = cents(paid["TotalAmount"]), day(invoice["IssuedDate"])
        if not amount:
            continue
        matches = [
            r for r in unused if cents(-r.amount) == amount
            and issued - dt.timedelta(days=1) <= day(r.date) <= issued + MATCH_WINDOW
        ]
        if matches:
            unused.remove(min(matches, key=lambda r: r.date))
        else:
            missing.append((issued, -amount, "aws"))
    return missing


def manual_line(text):
    date, amount, label = text.split("|", 2)
    amount = cents(amount)
    if not amount or not label.strip():
        raise ValueError(text)
    return dt.date.fromisoformat(date), amount, label.strip()


def main():
    parser = argparse.ArgumentParser(prog="budget.sh")
    parser.add_argument("--months", type=int, default=6)
    parser.add_argument("--add", type=manual_line, action="append", default=[],
                        metavar="YYYY-MM-DD|AMOUNT|LABEL",
                        help="extra line; the amount is negative for an expense")
    parser.add_argument("--apply", type=cents, metavar="TOTAL",
                        help="write the lines if they add up to TOTAL")
    args = parser.parse_args()

    invoices = aws_invoices(args.months)
    with transaction.atomic():
        records = list(BudgetRecord.objects.all())
        existing = {(day(r.date), cents(r.amount), r.label) for r in records}
        lines = missing_lines(invoices, records)
        for line in args.add:
            if line in existing:
                print("Already recorded, skipped: {} {} {}".format(*line))
            else:
                lines.append(line)
        lines.sort(key=lambda line: line[0])
        total = sum((line[1] for line in lines), Decimal("0.00"))
        balance = cents(BudgetRecord.objects.aggregate(s=Sum("amount"))["s"] or 0)

        print(f"AWS invoices checked: {len(invoices)}")
        for line in lines:
            print("{} {:>8} {}".format(*line))
        print(f"Lines: {len(lines)}, total: {total}")
        print(f"Balance: {balance} -> {balance + total}")
        ovh = [r for r in records if "ovh" in r.label.lower()]
        if ovh:
            last = max(ovh, key=lambda r: r.date)
            print(f"Last OVH line: {day(last.date)} {cents(last.amount)}")

        if args.apply is None:
            print("DRY RUN, nothing written")
        elif args.apply != total:
            raise SystemExit(f"Total is {total}, not {args.apply}: nothing written")
        else:
            for date, amount, label in lines:
                noon = dt.datetime.combine(date, dt.time(12), tzinfo=PARIS)
                BudgetRecord.objects.create(
                    date=noon, amount=float(amount), label=label)
    if args.apply is not None:
        print(f"WRITTEN: {len(lines)} line(s)")


main()
