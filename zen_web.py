import json
from datetime import date
from pathlib import Path
from statistics import mean, median

import streamlit as st
import zen

RULES = Path(__file__).with_name("retail_rules.json")
# Longest repayment period counted in the debt burden, in months
TERM_CAP = {"Microloan": 36, "Consumer loan": 60, "Car loan": 60, "Mortgage": 180}


def monthly_payment(amount, annual_rate, months):
    rate = annual_rate / 100 / 12
    if rate == 0:
        return amount / months
    return amount * rate / (1 - (1 + rate) ** -months)


def max_principal(payment, annual_rate, months):
    rate = annual_rate / 100 / 12
    if rate == 0:
        return payment * months
    return payment * (1 - (1 + rate) ** -months) / rate


def evaluate(app):
    """Calculate the ratios, then let the ZEN rules score and decide."""
    incomes = app["incomes"]
    # The lower of mean and median, so one large month does not inflate income
    avg_income = min(mean(incomes), median(incomes))
    months = min(app["term"], TERM_CAP[app["loan_type"]])
    new_payment = monthly_payment(app["amount"], app["rate"], months)
    total_payments = new_payment + app["existing_payments"]
    dti_applies = app["loan_type"] in ("Microloan", "Consumer loan")
    total_debt = app["amount"] + app["existing_debt"]

    facts = {
        **{k: app[k] for k in ("age", "employment", "job_months", "income_verified", "dpd30", "dpd60",
                               "dpd90", "current_overdue", "self_restriction")},
        "avg_income": avg_income,
        "stability": min(incomes) / mean(incomes) if mean(incomes) else 0,
        "dsti": total_payments / avg_income * 100 if avg_income else 999,
        "dti": total_debt / avg_income if avg_income else 999,
        "dti_applies": dti_applies,
        "residual_per_member": (avg_income + app["other_income"] - total_payments) / app["family"],
    }
    # Gender and marital status are deliberately not sent to the rules
    engine = zen.ZenEngine()
    out = engine.create_decision(RULES.read_text(encoding="utf-8")).evaluate(facts)["result"]

    limits = out["limits"]
    room = max(avg_income * limits["dsti_max"] / 100 - app["existing_payments"], 0)
    max_amount = max_principal(room, app["rate"], months)
    if dti_applies:
        cap = limits["dti_verified"] if app["income_verified"] else limits["dti_unverified"]
        max_amount = min(max_amount, max(avg_income * cap - app["existing_debt"], 0))

    return {
        **facts,
        "new_payment": new_payment,
        "max_amount": max_amount,
        "score": out["score"],
        "points": out["points"],
        "decision": out["decision"],
        "stops": [r["reason"] for r in out.get("stops") or []],
        "reviews": [r["reason"] for r in out.get("reviews") or []],
    }


def money(label, value, key=None):
    return st.number_input(label, min_value=0, value=value, step=500_000, key=key)


def main():
    st.set_page_config(page_title="Retail credit scoring", layout="wide")
    st.title("Retail credit scoring (demo)")
    st.caption("Demo scorecard with illustrative points and thresholds. Not for real lending decisions. "
               "All amounts are in UZS.")

    with st.form("application"):
        st.subheader("1. Client")
        a, b, c = st.columns(3)
        client_id = a.text_input("Application number", "APP-001")
        age = b.number_input("Age", 16, 100, 35)
        gender = c.selectbox("Gender (recorded, not scored)", ["Female", "Male"])
        marital = a.selectbox("Marital status (recorded, not scored)", ["Married", "Single", "Divorced", "Widowed"])
        family = b.number_input("Family members, including the client", 1, 20, 4)
        with c:
            other_income = money("Other family members' monthly income", 0)

        st.subheader("2. Employment")
        a, b, c = st.columns(3)
        employment = a.selectbox("Employment", ["Government", "Private company", "Self-employed",
                                                "Pensioner", "Unemployed"])
        job_months = b.number_input("Months at current job", 0, 600, 24)
        income_verified = c.checkbox("Income is verified", value=True)

        st.subheader("3. Net monthly income, last 6 months")
        incomes = []
        for n, col in enumerate(st.columns(6)):
            with col:
                ago = 6 - n
                incomes.append(money(f"{ago} month{'s' if ago > 1 else ''} ago", 8_000_000, key=f"inc{n}"))

        st.subheader("4. Credit history, last 12 months")
        a, b, c = st.columns(3)
        dpd30 = a.number_input("Times overdue 30+ days", 0, 50, 0)
        dpd60 = b.number_input("Times overdue 60+ days", 0, 50, 0)
        dpd90 = c.number_input("Times overdue 90+ days", 0, 50, 0)
        current_overdue = a.checkbox("Has overdue debt now")
        self_restriction = b.checkbox("In the credit self-restriction registry")

        st.subheader("5. Existing debts (all lenders)")
        a, b = st.columns(2)
        with a:
            existing_payments = money("Monthly payments, incl. overdue, co-borrower, late guarantees, 8% of card limits", 0)
        with b:
            existing_debt = money("Principal and limits on consumer loans and microloans", 0)

        st.subheader("6. Requested loan")
        a, b, c, d = st.columns(4)
        loan_type = a.selectbox("Loan type", list(TERM_CAP))
        with b:
            amount = money("Amount", 30_000_000)
        term = c.number_input("Term, months", 1, 240, 24)
        rate = d.number_input("Annual interest rate, %", 0.0, 100.0, 28.0)

        submitted = st.form_submit_button("Check application", type="primary")

    if not submitted:
        return
    if not (dpd90 <= dpd60 <= dpd30):
        st.error("Check the overdue counts: 90+ cannot exceed 60+, and 60+ cannot exceed 30+.")
        return
    if amount <= 0:
        st.error("Enter the loan amount.")
        return

    app = dict(age=age, family=family, other_income=other_income, employment=employment,
               job_months=job_months, income_verified=income_verified, incomes=incomes, dpd30=dpd30,
               dpd60=dpd60, dpd90=dpd90, current_overdue=current_overdue,
               self_restriction=self_restriction, existing_payments=existing_payments,
               existing_debt=existing_debt, loan_type=loan_type, amount=amount, term=term, rate=rate)
    r = evaluate(app)

    st.divider()
    show = {"APPROVE": st.success, "MANUAL REVIEW": st.warning, "REJECT": st.error}[r["decision"]]
    show(f"Decision: {r['decision']}")

    a, b, c, d = st.columns(4)
    a.metric("Score (out of 100)", r["score"])
    has_income = r["avg_income"] > 0
    b.metric("Debt burden", f"{r['dsti']:.1f}%" if has_income else "No income")
    if not r["dti_applies"]:
        c.metric("Debt-to-income", "Not applied")
    else:
        c.metric("Debt-to-income", f"{r['dti']:.1f}x" if has_income else "No income")
    d.metric("Income used", f"{r['avg_income']:,.0f}")
    a, b, c = st.columns(3)
    a.metric("New monthly payment", f"{r['new_payment']:,.0f}")
    b.metric("Left per family member", f"{r['residual_per_member']:,.0f}")
    # A smaller amount only helps if every stop factor depends on the amount
    amount_stops = ("Debt burden", "Debt-to-income", "Income left")
    eligible = all(reason.startswith(amount_stops) for reason in r["stops"])
    c.metric("Maximum amount by debt limits", f"{r['max_amount']:,.0f}" if eligible else "Not eligible")

    for reason in r["stops"]:
        st.write(f"⛔ {reason}")
    for reason in r["reviews"]:
        st.write(f"⚠️ {reason}")

    st.subheader("Score breakdown")
    st.table([{"Factor": k.replace("_", " ").capitalize(), "Points": v} for k, v in r["points"].items()])

    report = {"application": client_id, "date": date.today().isoformat(), "gender": gender,
              "marital_status": marital, "input": app, "result": r}
    st.download_button("Download result", json.dumps(report, indent=2, ensure_ascii=False),
                       file_name=f"{client_id}.json", mime="application/json")


main()
