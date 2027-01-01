"""Invented sentences that hold, or only seem to hold, something about a person. 24 frames, 60 details: each detail in three frames."""
DETAILS = [
    "john smith", "John Smith", "Dr. Garcia", "JOHN SMITH", "Smith, John", "Smith, John A.", "J. Hernandez", "R.K. Narayanan", "hernandez, j.", "maria", "Maria", "Lakshmi's claims", "the Abernathy family", "Garcia-Lopez", "O'Brien", "Seán O'Brien",
    "Zubeida Okonkwo", "Okafor Mbeki", "May Rose", "may", "Grace", "Chase Bank", "Blue Shield", "Blue Shield Okafor", "San Francisco", "Operating Margin", "Parkinson's disease", "jane.doe@corp.example", "10.20.30.40", "1.2.3",
    "4111 1111 1111 1111", "3782 822463 10005", "123-45-6789", "123 45 6789", "GB29 NWBK 6016 1331 9268 19", "DOB 1980-02-03", "born on 3 March 1980", "birthday 03/04/1980", "MRN 12345678", "member id A12-345-99", "claim 2024 totals", "claim #778899", "invoice 2024-0099", "order 12345", "case no. 4411",
    "+44 20 7946 0958", "020 7946 0958", "(555) 123-4567", "555-1234", "12 Baker Street", "12 rue de la Paix", "P.O. Box 77, Springfield, IL 62704", "SW1A 2AA", "4991 1866 5246", "123456789", "$1,234,567,890", "12.5%", "1234567.89", "2026-11-01", "Q3 2026",
]
FRAMES = ["What was net revenue for {}?", "show claims of {} last year", "{}", "patient {} readmissions", "provider {} by county", "Customer named {} called about a bill.", "Is {} in the north region?", "Revenue was 4.2M, says {}.",
          "compare {} and Jane Okafor", "Total for account {} in March 2026", "called {} twice; no answer", "Members seen by {}, by month", "Dr. {} wrote it", "balance, {}, 2026", "({})", "the {} store",
          "Why did {} drop?", "nurse {}", "{} vs budget", "Give me {}'s figures", "employee {} turnover", "who is {}", "Mr. {} and Mrs. Jones", "North {} South"]
TEXTS = [FRAMES[(7 * n + k * 11) % len(FRAMES)].format(d) for n, d in enumerate(DETAILS) for k in range(3)]
WINDOWS = ["today", "yesterday", "tomorrow", *(f"{a}{f}_{u}" for a in ("last", "this", "next", "current", "previous", "prior") for f in ("", "_fiscal") for u in ("week", "month", "quarter", "half", "year")),
           "wtd", "mtd", "qtd", "ytd", "fytd", "fqtd", "month_to_date", "fiscal_year_to_date", "2026", "2026-02", "2026-02-28", "2026-Q3", "Q3 2026", "2026-H1", "FY2026", "fy_2026", "2026-13", "last_30_days", "all_time", "", "soon"]
