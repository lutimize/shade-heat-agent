"""Privacy guard: worker identities never leave the device.

The planner (rule-based or LLM) only ever sees crew codes and headcounts. Names, phone
numbers and ID numbers stay in the local roster. Every payload that leaves the process
(LLM request, notice, export) passes `assert_clean`, which blocks it if any roster value or
anything shaped like a phone / UAE ID number appears in it.
"""
import json
import re

PATTERNS = {
    "uae_id": re.compile(r"\b784-?\d{4}-?\d{7}-?\d\b"),
    "phone": re.compile(r"\+\d{1,3}[\s-]?\d{1,3}[\s-]?\d{3}[\s-]?\d{4}\b|(?<!\d)05\d[\s-]?\d{3}[\s-]?\d{4}(?!\d)"),
    "email": re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"),
}


class PrivacyViolation(Exception):
    pass


class PrivacyGuard:
    def __init__(self, roster):
        self.secrets = set()
        for w in roster:
            for k in ("name", "phone", "id_number", "email"):
                v = w.get(k)
                if v:
                    self.secrets.add(str(v))
                    if k == "name":
                        self.secrets.update(p for p in str(v).split() if len(p) > 2)
        self.checks = 0
        self.blocked = 0

    def findings(self, text):
        hits = [f"roster value '{s[:2]}***'" for s in self.secrets
                if s and re.search(r"(?<!\w)" + re.escape(s) + r"(?!\w)", text)]
        for name, rx in PATTERNS.items():
            if rx.search(text):
                hits.append(name)
        return hits

    def assert_clean(self, obj, where):
        text = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)
        self.checks += 1
        hits = self.findings(text)
        if hits:
            self.blocked += 1
            raise PrivacyViolation(f"blocked outbound payload at {where}: {', '.join(sorted(set(hits)))}")
        return obj


def public_crews(site):
    """Crew view safe for the planner: code, trade, headcount. No identities."""
    counts = {}
    for w in site["roster"]:
        counts[w["crew"]] = counts.get(w["crew"], 0) + 1
    return [{"crew": c["code"], "trade": c["trade"], "headcount": counts.get(c["code"], 0)} for c in site["crews"]]
