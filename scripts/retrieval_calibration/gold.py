"""Hand labels: for each question, the chunks that help answer it (directly or as needed context).
Keys are doc abbreviations + chunk_index. Questions not listed (kinds U, O, AR-O) have no relevant chunk.
Labeled from the section headings plus the full text of FAQ/overview chunks that mix topics."""

DOCS = {
    "b5118ae6": "LPW", "d390c4ae": "LSW",
    "fc2556df": "PW", "cc04e358": "HB", "d97f3a31": "LV", "7fc638cd": "REC", "de4da087": "ASU",
    "c5c75269": "NLP",  # tokenization results report, uploaded after 2026-12-05; no question targets it
}


def r(prefix, *idx):
    return {f"{prefix}{i}" for i in idx}


PW_RESET = lambda p: r(p, 6, 7, 17)  # noqa: E731
SW_IT_SUPPORT = r("LSW", 9, 15, 20, 25, 30, 35, 40)

GOLD = {
    # ---- leadger, real
    ("leadger", "could you please provide the File Sharing Rules? "): r("LSW", 17, 18, 43),
    ("leadger", "how can i reset my password? "): PW_RESET("LPW"),
    ("leadger", "is there a way to reset the password ? "): PW_RESET("LPW"),
    ("leadger", "provide the common tasks for excel and purpose please."): r("LSW", 26, 27),
    ("leadger", "provide the meeting procedures in this company"): r("LSW", 5, 12, 41),
    ("leadger", "purpose and scope "): r("LPW", 1, 2) | r("LSW", 1),
    ("leadger", "purpose and scope in my company "): r("LPW", 1, 2) | r("LSW", 1),
    ("leadger", "what is the difference between OneDrive and Sharepoint? "): r("LSW", 16, 21, 42),
    # ---- supplycmd, real
    ("supplycmd", "could you please provide the emergency leave poilcy in this company? "): r("LV", 6) | r("HB", 24),
    ("supplycmd", "emergency leave poilcy  "): r("LV", 6) | r("HB", 24),
    ("supplycmd", "how can i reset the password?"): PW_RESET("PW"),
    ("supplycmd", "incorrect password incidents that could happend"): r("PW", 13, 14, 16),
    ("supplycmd", "is there a way to reset the password?"): PW_RESET("PW"),
    ("supplycmd", "plese provide the leave policy "): r("LV", 2, 3, 4, 5, 6, 7, 10, 11, 12, 13, 14, 15) | r("HB", 23, 24, 25),
    ("supplycmd", "provide purpose and scope in this company please"): r("LV", 2) | r("REC", 2) | r("PW", 1, 2),
    ("supplycmd", "provide the medical insurance for this company"): r("HB", 33),
    ("supplycmd", "provide the NO MFA access policy"): r("PW", 8, 9),
    ("supplycmd", "provide the password restoration cases"): r("PW", 3, 6, 7, 8, 9, 13, 14, 17),
    ("supplycmd", "provide the way to retrive passwords in this company"): PW_RESET("PW"),
    ("supplycmd", "purpose and scope"): r("LV", 2) | r("REC", 2) | r("PW", 1, 2),
    ("supplycmd", "what is the supported systems in this company please"): r("PW", 4),
    # ---- leadger, synthetic
    ("leadger", "How do I schedule a Teams meeting?"): r("LSW", 12),
    ("leadger", "what are the password requirements"): r("LPW", 5),
    ("leadger", "I lost my phone and can't do MFA, what now?"): r("LPW", 8, 9, 17),
    ("leadger", "how long is a temporary password valid"): r("LPW", 11),
    ("leadger", "when do passwords expire"): r("LPW", 12, 17),
    ("leadger", "how do I share a file from OneDrive with someone outside the company"): r("LSW", 17, 18, 43),
    ("leadger", "what can I do in the HR portal"): r("LSW", 36, 37, 38),
    ("leadger", "should I use Teams or Outlook for quick messages"): r("LSW", 10, 41),
    ("leadger", "how to set an out of office reply in outlook"): r("LSW", 5),
    ("leadger", "when should I contact the IT help desk"): r("LPW", 15) | SW_IT_SUPPORT,
    ("leadger", "can I share my password with my manager?"): r("LPW", 16, 18),
    ("leadger", "how do I recover my MFA"): r("LPW", 8, 9),
    ("leadger", "track changes in word"): r("LSW", 32, 33, 35),
    ("leadger", "sharepoint site permissions"): r("LSW", 23, 24),
    # ---- supplycmd, synthetic
    ("supplycmd", "how many days of sick leave do I get"): r("LV", 7, 8, 9) | r("HB", 24, 26),
    ("supplycmd", "what is the dress code"): r("HB", 18),
    ("supplycmd", "how long is maternity leave"): r("LV", 12) | r("HB", 24, 27),
    ("supplycmd", "can I work from home"): r("HB", 29, 30, 38),
    ("supplycmd", "how long is the probation period"): r("REC", 14, 15),
    ("supplycmd", "how do I resign and what is the notice period"): r("HB", 36),
    ("supplycmd", "what are the working hours"): r("HB", 14, 15, 16),
    ("supplycmd", "how many days of bereavement leave"): r("LV", 10) | r("HB", 24),
    ("supplycmd", "do I get leave when I get married"): r("LV", 11) | r("HB", 24),
    ("supplycmd", "what are the interview stages"): r("REC", 7, 8),
    ("supplycmd", "who approves my leave request"): r("LV", 15, 16, 17, 18) | r("HB", 24),
    ("supplycmd", "how are performance reviews done"): r("HB", 31),
    ("supplycmd", "what is the company's mission"): r("HB", 5),
    ("supplycmd", "how do I raise a grievance"): r("HB", 35, 21),
    ("supplycmd", "what are the deliverables for the ASU project"): r("ASU", 8, 9, 10),
    ("supplycmd", "can unused annual leave be carried over"): r("LV", 4) | r("HB", 25),
    ("supplycmd", "what happens in a background check"): r("REC", 10, 16),
    ("supplycmd", "how many annual leave days do I get"): r("LV", 3) | r("HB", 24),
    # ---- Arabic, answerable
    ("supplycmd", "كم عدد أيام الإجازة السنوية؟"): r("LV", 3) | r("HB", 24),
    ("supplycmd", "ما هي سياسة الإجازة المرضية؟"): r("LV", 7, 8, 9) | r("HB", 24, 26),
    ("supplycmd", "كيف أعيد تعيين كلمة المرور؟"): PW_RESET("PW"),
    ("supplycmd", "ما هو قواعد اللباس في الشركة؟"): r("HB", 18),
    ("leadger", "كيف أعيد تعيين كلمة المرور؟"): PW_RESET("LPW"),
    ("leadger", "كيف أشارك ملفاً من OneDrive؟"): r("LSW", 17, 18, 43),
}
