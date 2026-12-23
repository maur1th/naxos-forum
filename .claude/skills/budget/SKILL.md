---
name: budget
description: Update the geekattitude.org budget page (/user/budget/) with missing expenses. Fetches the AWS invoices, compares them with the lines already in the production database and adds the missing ones after confirmation; also adds lines given by the user, such as the yearly OVH domain renewal or donations. Use when the user asks to update the budget, record expenses or donations, or fetch the AWS invoices.
argument-hint: "[extra lines to add, e.g. an OVH invoice or a donation]"
---

# Update the forum budget

`budget.sh` (next to this file) runs `budget.py` inside the production `forum`
container, which reads the invoices with the host's IAM role
(`AWSBillingReadOnlyAccess`). Without `--apply` it writes nothing.

## 1. Dry run

```bash
.claude/skills/budget/budget.sh
```

- It checks the last 6 billing months. Use `--months N` if the budget is
  further behind.
- Add each line the user gave with
  `--add 'YYYY-MM-DD|AMOUNT|LABEL'`. Expenses are **negative**, donations
  positive. Use amounts in euros including VAT, and the invoice date; say so
  if you had to guess the date.
- The OVH domain (`domaine ovh`) renews each December and can't be fetched.
  If the last OVH line is over a year old, ask the user for the invoice.
- AWS issues each invoice around the 1st or 2nd of the following month, so the
  current month is normally absent.
- `TO CHECK BY HAND` lines (credit notes, other currencies) are never added:
  show them to the user.

If there are no lines to add, say so and stop.

## 2. Confirm

Show the lines (date, amount, label), the total, and the balance before and
after. Ask the user to confirm adding them to the production database. Go on
only on a yes.

## 3. Apply

Run the same command again with `--apply=TOTAL`, using the approved total:

```bash
.claude/skills/budget/budget.sh --apply=-5.65
```

If the total has changed since the dry run, nothing is written: go back to
step 2. Then run the dry run once more, without `--add`: it should find no
missing invoice and show the new balance.

## Report

Give the number of lines added and the new balance. If it covers less than two
average AWS invoices, mention it. The page lists lines in the order they were
added, not by date.

Donors' names are personal data: keep them out of commits, issues and PRs.
