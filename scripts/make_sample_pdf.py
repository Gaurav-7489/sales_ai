"""Creates sample/VandLabs_Services_Sample.pdf, the brochure Demo mode reads.
Replace it with your real brochure for real use.  Run: python scripts/make_sample_pdf.py"""
from pathlib import Path

from fpdf import FPDF

OUT = Path(__file__).resolve().parents[1] / "sample" / "VandLabs_Services_Sample.pdf"

PAGES = [
    [
        ("h1", "VandLabs"),
        ("p", "VandLabs builds simple software that helps Indian businesses save time and win more customers."),
        ("p", "We are a small team of engineers who design, build and support every project ourselves."),
        ("h", "SERVICES"),
        ("b", "Website development: Fast, mobile-friendly websites that turn visitors into enquiries."),
        ("b", "Business automation: Automates billing, reminders and reports so your team stops repetitive work."),
        ("b", "AI integrations: WhatsApp chatbots and AI assistants that answer customers day and night."),
        ("b", "Business intelligence: Live dashboards that show sales, stock and profit in one place."),
        ("b", "Automotive Intelligence: One system for dealerships to manage vehicle inventory, customer enquiries and follow-ups, with WhatsApp built in."),
        ("h", "IDEAL CUSTOMERS"),
        ("b", "Car and bike dealerships"),
        ("b", "Clinics and diagnostic centres"),
        ("b", "Retail shops and distributors"),
        ("b", "Small and medium businesses that still run on Excel, paper or WhatsApp"),
    ],
    [
        ("h", "PRICING"),
        ("b", "Website development starts from Rs 25,000."),
        ("b", "Business automation starts from Rs 40,000."),
        ("b", "AI integrations start from Rs 30,000."),
        ("b", "Business intelligence starts from Rs 35,000."),
        ("b", "Automotive Intelligence starts from Rs 60,000 plus Rs 3,000 per month for support."),
        ("b", "Custom projects are quoted only after a discovery meeting."),
        ("h", "OBJECTION ANSWERS"),
        ("b", "Too expensive: Most clients recover the cost in a few months through saved staff time and fewer missed leads."),
        ("b", "We already use Excel: We can import your existing sheets, so nothing is lost and the team learns quickly."),
        ("b", "Send details on WhatsApp: Happy to, and a 20 minute demo shows far more than a brochure."),
        ("b", "No time right now: The meeting takes only 20 minutes and can be on video call."),
        ("h", "FAQ"),
        ("p", "Q: How long does a project take?"),
        ("p", "A: Most projects go live in 3 to 6 weeks."),
        ("p", "Q: Do you provide support after launch?"),
        ("p", "A: Yes, every project includes 3 months of free support."),
        ("p", "Q: Will it work on mobile phones?"),
        ("p", "A: Yes, everything we build works on mobile, tablet and computer."),
        ("p", "Q: Do you work outside Pune?"),
        ("p", "A: Yes, we work with clients across India over video calls."),
        ("h", "RULES FOR THE SALES AGENT"),
        ("b", "Always say you are an AI assistant at the start of the call."),
        ("b", "Never offer discounts or promise delivery dates on the phone."),
        ("b", "If the person is not interested, thank them and end the call."),
        ("b", "The goal of every call is a 20 minute meeting with the team."),
    ],
]


def main() -> None:
    pdf = FPDF(format="A4")
    pdf.set_margins(15, 15, 15)
    for page in PAGES:
        pdf.add_page()
        for kind, text in page:
            if kind == "h1":
                pdf.set_font("Helvetica", "B", 24)
                pdf.multi_cell(0, 12, text, new_x="LMARGIN", new_y="NEXT")
            elif kind == "h":
                pdf.ln(3)
                pdf.set_font("Helvetica", "B", 13)
                pdf.multi_cell(0, 8, text, new_x="LMARGIN", new_y="NEXT")
            elif kind == "b":
                pdf.set_font("Helvetica", "", 10)
                pdf.multi_cell(0, 6, "- " + text, new_x="LMARGIN", new_y="NEXT")
            else:
                pdf.set_font("Helvetica", "", 10)
                pdf.multi_cell(0, 6, text, new_x="LMARGIN", new_y="NEXT")
    OUT.parent.mkdir(exist_ok=True)
    pdf.output(str(OUT))
    print("wrote", OUT)


if __name__ == "__main__":
    main()
