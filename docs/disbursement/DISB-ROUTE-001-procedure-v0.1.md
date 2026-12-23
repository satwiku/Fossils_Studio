> Source: the Business SME's procedure document (DISB-ROUTE-001, v0.1 draft), converted to Markdown so tools can read it. Personal names are replaced by role labels in this copy and in the .docx kept in this repo (D69). The .docx sits next to this file. If the two ever differ, the .docx wins and this file is regenerated.

# Disbursement review routing procedure

Dec 16, 2026

## Purpose and scope

Every outgoing client disbursement gets exactly one review route before it is released: Straight through, Callback, Supervisor approval or Hold. This procedure is the business policy for that decision. It is the reference to the legacy code, the Rules Hub model and the golden tests are all checked against.

- **In scope:** cash disbursements out of a client brokerage or advisory account by wire, ACH or check.

- **Out of scope:** internal journals between accounts of the same client household, securities transfers, and fee debits.

- **Synthetic, for the Rules Hub demo only.** The thresholds, names and codes below are invented. This is not firm policy and uses no client data.

## Inputs

The route depends on seven facts about the request, all known when it is entered.

| Input                     | Values                   | Meaning                                                                                                   |
|---------------------------|--------------------------|-----------------------------------------------------------------------------------------------------------|
| Amount                    | US dollars, 2 decimals   | Gross amount of the disbursement                                                                          |
| Payee type                | First party, Third party | First party = an account in the client’s own name at another firm. Anything else is third party.          |
| Payee age                 | Calendar days            | Days since this payee was added to the client’s standing instructions. 0 = added today or one-time payee. |
| Days since contact change | Calendar days, or none   | Days since the client’s address, phone or email last changed                                              |
| Account restriction       | Yes, No                  | A legal hold, deceased flag, or freeze is on the account                                                  |
| Exploitation concern      | Yes, No                  | Staff have recorded a concern of financial exploitation of a senior or vulnerable client                  |
| Method                    | Wire, ACH, Check         | How the money leaves                                                                                      |

Days are counted on calendar days, from the event date to the request’s business date. A change made today is 0 days.

## Routing decision table

Check the rows from top to bottom. The first row whose conditions are all true sets the route and its reason code; later rows are not checked. A blank cell means any value.

| Row | Account restriction | Exploitation concern | Amount (USD)       | Payee type  | Payee age (days) | Days since contact change | Method | Route               | Reason code  |
|-----|---------------------|----------------------|--------------------|-------------|------------------|---------------------------|--------|---------------------|--------------|
| 1   | Yes                 |                      |                    |             |                  |                           |        | Hold                | HLD-RESTRICT |
| 2   |                     | Yes                  |                    |             |                  |                           |        | Hold                | HLD-EXPLOIT  |
| 3   |                     |                      | 250,000.00 or more |             |                  |                           |        | Supervisor approval | SUP-LARGE    |
| 4   |                     |                      | 50,000.00 or more  | Third party | Under 30         |                           |        | Supervisor approval | SUP-NEWPAYEE |
| 5   |                     |                      |                    |             |                  | 15 or fewer               |        | Callback            | CBK-CONTACT  |
| 6   |                     |                      | 10,000.00 or more  | Third party |                  |                           | Wire   | Callback            | CBK-3P-WIRE  |
| 7   |                     |                      |                    |             |                  |                           |        | Straight through    | STP          |

The order matters. For example, a \$300,000 request on an account whose phone changed last week stops at row 3, so it goes to a supervisor, not to a callback.

## What each route means

| Route               | Who acts                                                      | What they do                                                                                                     | Release when                       |
|---------------------|---------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------|------------------------------------|
| Straight through    | System                                                        | Releases the payment with no manual review                                                                       | Immediately                        |
| Callback            | Operations associate                                          | Calls the client on the phone number on file before the latest contact change, and confirms the payee and amount | The client confirms on the call    |
| Supervisor approval | Operations supervisor, not the person who entered the request | Reviews the request and its supporting documents                                                                 | The supervisor approves            |
| Hold                | Compliance or legal                                           | Investigates the restriction or concern. The payment is not released by operations.                              | Compliance or legal lifts the hold |

A failed or unanswered callback turns the request into a Hold. A person may always raise a route to a stricter one, but never lower it.

## General rules

- **Missing or unreadable input:** route to Hold with reason code HLD-DATA. Never guess a missing value.

- **Boundaries are inclusive** where the table says “or more” or “or fewer”, and exclusive where it says “under”. For example, exactly \$50,000.00 meets row 4, and a payee added exactly 30 days ago does not.

- **No contact change on record** means row 5 does not apply.

- **Split requests:** two or more requests to the same payee on the same business date are routed on their combined amount.

- **Record keeping:** store the route, reason code, procedure version, the input values used and the person who released the payment, for 7 years.

## 

| Item             | Value                         |
|------------------|-------------------------------|
| Procedure ID     | DISB-ROUTE-001                |
| Version          | 0.1 (draft)                   |
| Business owner   | Client Operations (synthetic) |
| Procedure author | Business SME                  |

# 

# Added Dec 21

# **Disbursement routing golden tests**

## **The 11 test cases**

| **Test** | **Account restriction** | **Exploitation concern** | **Amount (USD)** | **Payee type** | **Payee age (days)** | **Days since contact change** | **Method** | **Expected route**  | **Reason code** |
|----------|-------------------------|--------------------------|------------------|----------------|----------------------|-------------------------------|------------|---------------------|-----------------|
| GT-01    | Yes                     | No                       | 300,000.00       | First party    | 365                  | None                          | Wire       | Hold                | HLD-RESTRICT    |
| GT-02    | No                      | Yes                      | 5,000.00         | First party    | 365                  | None                          | ACH        | Hold                | HLD-EXPLOIT     |
| GT-03    | No                      | No                       | 250,000.00       | First party    | 365                  | 3                             | ACH        | Supervisor approval | SUP-LARGE       |
| GT-04    | No                      | No                       | 249,999.99       | First party    | 365                  | None                          | Wire       | Straight through    | STP             |
| GT-05    | No                      | No                       | 50,000.00        | Third party    | 29                   | None                          | ACH        | Supervisor approval | SUP-NEWPAYEE    |
| GT-06    | No                      | No                       | 80,000.00        | Third party    | 30                   | None                          | Wire       | Callback            | CBK-3P-WIRE     |
| GT-07    | No                      | No                       | 500.00           | First party    | 365                  | 15                            | ACH        | Callback            | CBK-CONTACT     |
| GT-08    | No                      | No                       | 500.00           | First party    | 365                  | 16                            | ACH        | Straight through    | STP             |
| GT-09    | No                      | No                       | 10,000.00        | Third party    | 365                  | None                          | Wire       | Callback            | CBK-3P-WIRE     |
| GT-10    | No                      | No                       | 9,999.99         | Third party    | 365                  | None                          | Wire       | Straight through    | STP             |
| GT-11    | No                      | No                       | Missing          | Third party    | 10                   | None                          | Wire       | Hold                | HLD-DATA        |

## **What each test proves**

| **Test** | **Procedure row** | **What it proves**                                                                    |
|----------|-------------------|---------------------------------------------------------------------------------------|
| GT-01    | Row 1             | A restriction holds the payment even when row 3 would also match                      |
| GT-02    | Row 2             | An exploitation concern holds even a small first-party payment                        |
| GT-03    | Row 3             | Exactly \$250,000.00 meets “or more”, and row 3 beats a recent contact change (row 5) |
| GT-04    | Row 7             | One cent under \$250,000 goes straight through                                        |
| GT-05    | Row 4             | Exactly \$50,000.00 to a 29-day-old third-party payee needs a supervisor              |
| GT-06    | Row 6             | A payee exactly 30 days old is not new, so the request falls to the wire callback     |
| GT-07    | Row 5             | A contact change exactly 15 days ago triggers a callback                              |
| GT-08    | Row 7             | A change 16 days ago does not                                                         |
| GT-09    | Row 6             | Exactly \$10,000.00 by wire to a third party needs a callback                         |
| GT-10    | Row 7             | One cent under \$10,000 goes straight through                                         |
| GT-11    | General rules     | A missing amount is held, never guessed                                               |

## **How to run the tests**

One command runs all 11 cases against the legacy code and the GoRules model and prints a verdict for each. It uses two files: disbursement-golden.json (the cases) and run_golden.py (the runner). It runs from the root of the Fossils Studio repo.

### **Before the first run**

1.  **Legacy code** is in a git folder, with its commit recorded.

2.  **A repo entry** for it in config/repos.yaml, key DR, copied from the Gilded Rose entry: URL, commit, scope_paths, and adapter: adapters/disbursement.py.

3.  **The adapter** adapters/disbursement.py uses exactly these input names: account_restricted, exploitation_concern, amount, payee_type, payee_age_days, days_since_contact_change, method. Its one output is reason_code.

    - payee_type is first_party or third_party; method is wire, ach or check.

    - A missing value is null in the test file and None in Python.

4.  **The GoRules model** from the card converter, saved as a JDM JSON file, for example models/disbursement.json. Its decision table must read the same seven field names and write reason_code.

### **Set up once**

1.  In the repo root, activate the environment: source .venv/bin/activate.

2.  Install GoRules for Python: pip install zen-engine.

3.  Copy disbursement-golden.json to answer-keys/. That folder is read only by evaluation and tests, so the extractor never sees the expected answers.

4.  Copy run_golden.py to scripts/.

5.  Take the snapshot of the Legacy engineer’s code: python -m scripts.snapshot_repo --repo DR.

6.  Check the adapter loads: python -m scripts.harness --repo DR --meta should list the seven inputs and reason_code.

### **Run**

****python -m scripts.run_golden --tests answer-keys/disbursement-golden.json --repo DR --jdm models/disbursement.json

Before the GoRules model exists, add --skip-gorules to test the legacy code alone. Add --skip-legacy instead to test only a model.

### **Read the result**

The runner prints one line per test (expected, legacy, GoRules, verdict), then a count of each verdict. It exits with 1 if any test is MISMATCH or ERROR.

| **Verdict** | **Meaning**                                                      | **What to do**                                                                        |
|-------------|------------------------------------------------------------------|---------------------------------------------------------------------------------------|
| PASS        | Legacy, GoRules and the procedure agree                          | Nothing                                                                               |
| DIVERGENCE  | Legacy and GoRules agree with each other, not with the procedure | Expected only on tests that hit a planted divergence. The Extraction engineer’s report should name it. |
| MISMATCH    | Legacy and GoRules disagree                                      | The generated model is wrong. Fix the converter or the card, then rerun.              |
| ERROR       | A side crashed or returned no reason_code                        | Check the adapter names, or the model’s field names                                   |

The target for the Jan 15 checkpoint is zero MISMATCH and zero ERROR, with DIVERGENCE only on the planted cases.
