"""Advisory ASR diagnostics and a comparison of two saved readings."""

from difflib import SequenceMatcher


def review_flags(row):
    """Report decoder signals using fixed, uncalibrated review thresholds."""
    flags = []
    if any(word.get("probability", 1) < .5 for word in row.get("words", ())):
        flags.append("low_word_probability")
    if row.get("avg_logprob", 0) < -1:
        flags.append("low_segment_logprob")
    if row.get("no_speech_probability", 0) >= .6:
        flags.append("high_no_speech_probability")
    return flags


def reviewed(rows):
    return [{**row, "asr_review_flags": review_flags(row)} for row in rows]


def compare(baseline, alternative, start, end):
    """Compare the lexical readings within the same half-open SOURCE range."""
    def tokens(rows):
        return " ".join(
            " ".join(word["text"] for word in segment["words"]
                     if 2 * start <= word["start_ms"] + word["end_ms"] < 2 * end)
            if segment.get("words") else segment["text"]
            if 2 * start <= segment["start_ms"] + segment["end_ms"] < 2 * end else ""
            for segment in rows).casefold().split()

    first, second = tokens(baseline), tokens(alternative)
    return {
        "baseline_tokens": len(first),
        "alternative_tokens": len(second),
        "token_similarity": round(SequenceMatcher(None, first, second, autojunk=False).ratio(), 4)
        if first and second else 0.0 if first or second else None,
        "baseline_flagged_segments": sum(bool(row["asr_review_flags"]) for row in baseline),
        "alternative_flagged_segments": sum(bool(row["asr_review_flags"]) for row in alternative),
    }
