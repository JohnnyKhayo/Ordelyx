def normalize_email(email: str | None) -> str:
    """
    Trims whitespace and lowercases email addresses.
    Returns an empty string if None or blank.
    """
    if not email:
        return ""
    return email.strip().lower()