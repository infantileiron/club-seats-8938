"""Canonical comparison keys for catalog type/genre labels.

Catalog material and member viewing histories may spell the same type with
full-width or half-width characters and with different letter case
(``Sci-Fi`` / ``SCI-FI`` / ``sci-fi`` / ``ＳＣＩ－ＦＩ``). The archivist
confirmed those writings denote one type, so ranking must compare labels
through :func:`canonical_label`.

The canonical key is only used for matching and ordering. Every stored record
keeps its original strings verbatim (see ``app.inventory`` and
``app.releases``), so an original entry can always be read back as entered.
"""

import unicodedata
from functools import lru_cache


@lru_cache(maxsize=8192)
def canonical_label(value):
    """Return the equivalence key for one label string.

    NFKC folds compatibility forms (full-width Latin letters, digits and
    punctuation such as ``－``/``＿``/``　``) to their half-width forms;
    ``casefold`` unifies case variants. Whitespace runs are collapsed so
    incidental spacing differences do not split one type. Non-string values
    map to the empty key.
    """
    if not isinstance(value, str):
        return ""
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(normalized.split())


def canonical_labels(values):
    """Return the set of canonical keys for a genre list.

    Duplicate or empty labels collapse away; non-list inputs yield an empty
    set rather than raising, so malformed history data cannot break a query.
    """
    if not isinstance(values, (list, tuple, set, frozenset)):
        return frozenset()
    keys = set()
    for value in values:
        key = canonical_label(value)
        if key:
            keys.add(key)
    return frozenset(keys)
