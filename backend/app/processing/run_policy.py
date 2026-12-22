"""Small pure helpers for idempotent processing-run decisions."""


def should_skip_existing(status: str, retry_review: bool = False) -> bool:
    """Never rerun complete work; retry review_required only when explicitly asked."""
    if status == "complete":
        return True
    if status == "review_required":
        return not retry_review
    return False
