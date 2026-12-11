"""
clean_text
==========

Lightweight text-cleaning helper applied to each chunk immediately
before it is stored, as used by `app.chunking.Parse_Documents`.
"""

def clean_records(text_to_clean: str) -> str:
    """
    Clean a chunk of text before it is stored in the final chunk object.

    Strips out asterisk characters (markdown bold markers) and keeps the original casing, so the
    LLM sees "MFA" and "SharePoint" as written. Text stored before 2026-12-11 was lowercased.

    Args:
        text (str): Raw chunk text.

    Returns:
        str: The text with `*` characters removed.
    """
    return text_to_clean.replace("*", "")
