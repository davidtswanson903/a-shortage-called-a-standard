"""The deposit's one module: every function the notebook calls.

It loads the tables, checks every quotation, number and attribution against its archived copy, resolves the
citations, draws Table 1 and Figure 1 from their files, replays the counter-case search and computes its summary,
rebuilds every output against the hashes in out/hashes.txt, and traces any phrase of the paper to the text behind it.
The five checks return their findings rather than raising, so the notebook can show them; on empty tables every
function returns an empty result and says so. Beside the standard library it needs one package, pypdf, pinned in
requirements.txt and imported only where a copy is a PDF, whose text it reads.

    python rationed.py check              run the five checks on this deposit, rebuilding out/ in a temporary folder
    python rationed.py check --offline    checks 2 and 3 alone, which need no network
    python rationed.py rebuild            write out/ and out/hashes.txt from the tables
"""
from __future__ import annotations

import csv
import dataclasses
import gzip
import hashlib
import html
import io
import json
import os
import pathlib
import re
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent

# Each table, its file and its columns, as the deposit's tables carry them.
TABLES = {
    "policies": ("record/policies.csv",
                 ("key", "venue", "date", "rule", "reads", "reason", "rows", "partial", "source", "quotations")),
    "quotations": ("record/quotations.csv",
                   ("key", "kind", "verbatim", "printed", "context", "source", "credits", "locator", "archive",
                    "hash", "used")),
    "uses": ("record/uses.csv", ("source", "section", "paragraph", "sentence", "row", "use")),
    "predictions": ("record/predictions.csv", ("row", "integrity", "capacity", "record")),
    "venues": ("search/venues.csv", ("venue", "kind", "criterion")),
    "queries": ("search/queries.csv", ("key", "service", "query", "filters")),
    "screen": ("search/screen.csv", ("result", "venue", "selected", "kept", "reason")),
    "codes": ("search/codes.csv", ("response", "venue", "row", "code", "quotation")),
    "reasons": ("search/reasons.csv", ("response", "venue", "reason", "quotation")),
    "templates": ("record/templates.csv", ("template", "publisher", "feature", "code", "quotation")),
}
SOURCES = "record/sources.bib"
RESULTS = "search/results.jsonl"
OUT = "out"
HASHES = "hashes.txt"
CODES = ("integrity", "capacity", "both", "neither", "silent")
# What a response says it is for: the five kinds of reason, a reason of no kind, and no reason stated.
REASONS = ("capacity", "quality", "integrity", "fairness", "commons", "other", "none")
# What a desk-letter template names as its decision's basis, and whether it holds a place for anything particular to
# the paper and says how far the paper was read.
TEMPLATE_CODES = {"names": ("scope", "novelty", "quality", "presentation", "capacity", "integrity"),
                  "particular": ("yes", "no"), "reading": ("yes", "no")}
PASSES = "passes"
# The `archive` cell of a short quotation of a closed work, verified word for word against a lawful copy at its page,
# which a reader cannot fetch: checks 1 and 5 report it as such, neither matched nor failed.
CLOSED_COPY = "verified from a closed copy"
# Check 5's report on a number or quotation of a closed work read from its abstract, which the work's own page shows
# to anyone: its locator is the abstract, and check 1 finds it on that page.
OPEN_ABSTRACT = "read from the closed work's open abstract"
# Check 4's report on a silent code: the response says nothing on the row, so no quotation is named.
SILENT = "silent: the response says nothing on this row, so the code rests on no quotation"
# The trace of a sentence that paraphrases its source: the locator it gives, since a paraphrase names no passage,
# and its check, of the source's archived copy, the paraphrase itself the reader's to judge against it.
PARAPHRASED = "the whole source: a paraphrase names no passage"
PARAPHRASE_CHECK = "the archived copy is the one recorded: the paraphrase is the reader's to judge against it"
REPORTED = (CLOSED_COPY, OPEN_ABSTRACT, SILENT, PARAPHRASE_CHECK)
PASSAGE = 160  # characters of the archived copy shown on each side of a quotation found in it
# An email address a source prints near a quotation, shown in its passage as this, so no output carries one
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
NO_EMAIL = "[an email address]"
AGENT = "deposit-check/1.0 (python-urllib)"  # a generic user agent: a request carries nothing about who sends it
TRIES = 4  # a request tried this many times where the network or a busy server fails it for a moment
BUSY = (429, 500, 502, 503, 504)  # the answers that say a server is busy, not that the page is missing
PAUSE = 10.0  # seconds waited before the second try, doubled before each further one (an archive that refuses
# connections for a while to a reader asking quickly)
READERS = 4  # archived copies read at most this many at a time, each once
SPACING = 3.5  # seconds at least between the starts of two reads of the copies: the Wayback Machine refuses
# connections to a reader asking faster, and each refusal costs a pause, so reads paced to it finish sooner
KEY_NAME = "OPENALEX_API_KEY"
KEY_HELP = ("OpenAlex needs an API key, free with an account. Make an account at openalex.org and copy the API key "
            "from your account's settings page. In Colab, open Secrets (the key icon in the left bar), add a secret "
            f"named {KEY_NAME} with the key as its value, give this notebook access to it, and run this cell again; "
            f"elsewhere, set the environment variable {KEY_NAME}. The other cells need no account.")


# --- results the notebook shows -----------------------------------------------------------------------------------
@dataclasses.dataclass
class Result:
    """What a function returns: a sentence saying what it found, its rows (each a dict whose keys are its columns),
    and any parts, each a Result of its own. Shown, it prints the sentence and the rows as a table."""
    says: str
    rows: list = dataclasses.field(default_factory=list)
    parts: dict = dataclasses.field(default_factory=dict)

    def __len__(self) -> int:
        return len(self.rows)

    def __iter__(self):
        return iter(self.rows)

    @property
    def failures(self) -> list:
        """The rows whose result is a finding rather than a pass, or an entry reported as verified from a closed copy,
        as read from a closed work's open abstract, or as a silent code resting on no quotation."""
        return [r for r in self.rows if r.get("result", PASSES) not in (PASSES, *REPORTED)]

    def __repr__(self) -> str:
        text = [self.says] + ([table_text(self.rows)] if self.rows else [])
        text += [f"{name}: {repr(part)}" for name, part in self.parts.items()]
        return "\n\n".join(text)

    def _repr_markdown_(self) -> str:
        text = [self.says] + ([table_markdown(self.rows)] if self.rows else [])
        text += [f"**{name}.** {part._repr_markdown_()}" for name, part in self.parts.items()]
        return "\n\n".join(text)


def _columns(rows: list) -> list:
    return list(dict.fromkeys(k for r in rows for k in r))


def table_text(rows: list) -> str:
    """Rows as a plain-text table, one line each."""
    columns = _columns(rows)
    return "\n".join([" | ".join(columns)] + [" | ".join(str(r.get(c, "")) for c in columns) for r in rows])


def table_markdown(rows: list) -> str:
    """Rows as a Markdown table."""
    columns = _columns(rows)

    def cell(value) -> str:
        """A value as one cell: its pipes escaped, its lines joined."""
        return str(value).replace("|", "\\|").replace("\n", " ")
    lines = ["| " + " | ".join(columns) + " |", "|" + " --- |" * len(columns)]
    return "\n".join(lines + ["| " + " | ".join(cell(r.get(c, "")) for c in columns) + " |" for r in rows])


# --- load ---------------------------------------------------------------------------------------------------------
@dataclasses.dataclass
class Deposit:
    """The deposit's tables as read from its folder: each table's rows, the bibliography's entries by key, and the
    search's raw records."""
    folder: pathlib.Path
    tables: dict
    sources: dict
    results: list

    def table(self, name: str) -> list:
        """One table's rows, by the table's name."""
        return self.tables[name]

    def __repr__(self) -> str:
        counts = [f"{TABLES[name][0]}: {len(rows)} rows" for name, rows in self.tables.items()]
        counts += [f"{SOURCES}: {len(self.sources)} entries", f"{RESULTS}: {len(self.results)} records"]
        return "\n".join(counts)


def read_table(folder: pathlib.Path, name: str) -> list:
    """One table's rows, each a dict by column; its header must be the table's columns."""
    path, columns = TABLES[name]
    with open(folder / path, encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames or ()) != columns:
            raise ValueError(f"{path}: its header is {reader.fieldnames}, not {list(columns)}")
        return [dict(row) for row in reader]


def bibtex(text: str) -> dict:
    """The entries of a BibTeX file by key, each with its type and its fields, names in lower case; @comment,
    @preamble and @string are skipped."""
    entries, at = {}, 0
    while (start := text.find("@", at)) >= 0:
        head = re.match(r"@(\w+)\s*\{", text[start:])
        if not head:
            at = start + 1
            continue
        depth, end = 0, start + head.end() - 1
        for end in range(start + head.end() - 1, len(text)):
            depth += {"{": 1, "}": -1}.get(text[end], 0)
            if depth == 0:
                break
        kind, body, at = head.group(1).lower(), text[start + head.end():end], end + 1
        if kind in ("comment", "preamble", "string"):
            continue
        key, _, rest = body.partition(",")
        fields = {"type": kind}
        for name, value in _fields(rest):
            fields[name.lower()] = re.sub(r"\s+", " ", value).strip()
        entries[key.strip()] = fields
    return entries


FIELD = re.compile(r"\s*([\w-]+)\s*=\s*")


def _fields(body: str):
    """Each `name = {value}`, `name = "value"` or `name = bare` of an entry's body, braces kept inside a value."""
    at = 0
    while found := FIELD.match(body, at):
        at, opener = found.end(), body[found.end():found.end() + 1]
        if opener in "{\"":
            close, depth, end = "}" if opener == "{" else "\"", 0, at
            for end in range(at, len(body)):
                char = body[end]
                if opener == "{":
                    depth += {"{": 1, "}": -1}.get(char, 0)
                    if depth == 0:
                        break
                elif char == close and end > at:
                    break
            yield found.group(1), body[at + 1:end]
            at = end + 1
        else:
            bare = re.match(r"[^,}]*", body[at:]).group(0)
            yield found.group(1), bare.strip()
            at += len(bare)
        at = body.find(",", at) + 1 if body.find(",", at) >= 0 else len(body)


def load(folder: pathlib.Path | str = HERE) -> Deposit:
    """The deposit's tables, bibliography and search snapshot, read from its folder."""
    folder = pathlib.Path(folder)
    tables = {name: read_table(folder, name) for name in TABLES}
    sources = bibtex((folder / SOURCES).read_text(encoding="utf-8"))
    lines = (folder / RESULTS).read_text(encoding="utf-8").splitlines()
    return Deposit(folder, tables, sources, [json.loads(line) for line in lines if line.strip()])


def keys(cell: str) -> list:
    """The keys a cell lists, separated by semicolons, commas or spaces."""
    return [k for k in re.split(r"[;,\s]+", cell or "") if k]


# --- fetching and reading a copy ----------------------------------------------------------------------------------
def fetch(address: str, bearer: str | None = None) -> bytes:
    """The bytes at an address, read with a generic user agent and nothing else about who asks; the checks take
    this function as their fetcher, which a test can replace with one of its own. `bearer`, given only by
    openalex(), is the reader's OpenAlex key, sent in the Authorization header, so no address carries it. A request
    the network or a busy server fails for a moment is tried again after a pause, up to TRIES times; an answer that
    the page is not there is final."""
    headers = {"User-Agent": AGENT}
    if bearer:
        headers["Authorization"] = f"Bearer {bearer}"
    request = urllib.request.Request(address, headers=headers)
    for attempt in range(TRIES):
        try:
            with urllib.request.urlopen(request, timeout=60) as answer:  # noqa: S310  the deposit's own addresses
                return answer.read()
        except urllib.error.HTTPError as error:
            if error.code not in BUSY or attempt + 1 == TRIES:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt + 1 == TRIES:
                raise
        time.sleep(PAUSE * 2 ** attempt)


def fetch_all(addresses, fetch=fetch, readers: int = READERS, spacing: float | None = None) -> dict:
    """Each address's bytes, or the error that stopped its fetch, by address: every address read once, at most
    `readers` at a time (the standard library's thread pool), each read starting at least `spacing` seconds (SPACING
    by default) after the one before, each through `fetch` with its own retries; one reader reads them in turn. A
    failed fetch is kept as its error, never raised, so a check reports it."""
    unique = list(dict.fromkeys(a for a in addresses if a))
    gap = SPACING if spacing is None else spacing
    turn, starts = threading.Lock(), [0.0]

    def one(address: str):
        """One copy's bytes, or the error that stopped its fetch, its start paced after the one before."""
        with turn:
            wait = starts[0] - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            starts[0] = time.monotonic() + gap
        try:
            return fetch(address)
        except Exception as error:  # a failed fetch is a finding, never a crash
            return error
    if readers <= 1 or len(unique) <= 1:
        return {a: one(a) for a in unique}
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=readers) as pool:
        return dict(zip(unique, pool.map(one, unique)))


QUOTES = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'", "\u2032": "'",
                        "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"', "\u2033": '"',
                        "\u00ab": '"', "\u00bb": '"'})


def even(text: str) -> str:
    """Text with its quotation marks evened out to straight ones and its spacing to single spaces."""
    return re.sub(r"\s+", " ", text.translate(QUOTES)).strip()


def page_text(body: bytes) -> str | None:
    """The text of a copy: a gzipped copy unpacked first, since an archive keeps a page's bytes as its server sent
    them; a PDF's text read page by page (pdf_text); a service's record of a work (OpenAlex's, or Crossref's inside
    its message), read as its title and its abstract as abstract_text() defines it, where a work's abstract can be
    read only through its record; an HTML page with its scripts, styles and tags removed and its entities read; or
    plain text. None for a PDF whose text cannot be read."""
    if body[:2] == b"\x1f\x8b":
        body = gzip.decompress(body)
    if body.lstrip()[:5] == b"%PDF-":
        return pdf_text(body)
    text = body.decode("utf-8", errors="replace")
    if text.lstrip()[:1] == "{":
        try:
            record = json.loads(text)
        except ValueError:  # not a record after all: read as plain text
            record = None
        if isinstance(record, dict) and isinstance(record.get("message"), dict):
            record = record["message"]
        if isinstance(record, dict) and ("abstract_inverted_index" in record or "abstract" in record):
            return f"{title_of(record)}\n{abstract_text(record)}"
    if re.search(r"<(?:html|body|p|div)\b", text, re.I):
        text = re.sub(r"(?is)<(script|style)\b.*?</\1\s*>", " ", text)
        text = html.unescape(re.sub(r"(?s)<[^>]+>", " ", text))
    return text


def pdf_text(body: bytes) -> str | None:
    """A PDF's text, its pages' text extracted by pypdf (the one package the module needs, pinned in
    requirements.txt) and joined; None where pypdf is missing or the file cannot be read."""
    try:
        import pypdf  # imported here, so a deposit with no PDF to read needs only the standard library
        return "\n".join(page.extract_text() or "" for page in pypdf.PdfReader(io.BytesIO(body)).pages)
    except Exception:  # a PDF that cannot be read is a finding of the check, never a crash
        return None


def sha256(body: bytes) -> str:
    """The SHA-256 of a copy or an output, in hexadecimal."""
    return hashlib.sha256(body).hexdigest()


# --- the five checks ----------------------------------------------------------------------------------------------
def closed_copy(q: dict, deposit: Deposit) -> bool:
    """Whether an entry is a short quotation of a closed work verified against a lawful copy at its page: a
    quotation, its source closed, its `archive` cell saying so."""
    return (q["archive"].strip() == CLOSED_COPY and q["kind"] == "quotation"
            and access(deposit.sources.get(q["source"], {})) == "closed")


def check_quotations(deposit: Deposit | None = None, key: str | None = None, fetch=fetch,
                     live: bool = False, readers: int = READERS) -> Result:
    """Check 1, quotations match: for every quotation, number and attribution (or the one `key` names), fetch its
    archived copy, compare its hash with the one recorded, then find its verbatim text after evening out quotation
    marks and spacing, and show the passage around it, any email address in it shown as NO_EMAIL. With `live`, the
    source's own address in the bibliography is read instead of the archived copy, and no hash is compared. A short
    quotation of a closed work verified word
    for word against a lawful copy at its page, which a reader cannot fetch, is reported as verified from a closed
    copy, with the source's sentence in place of a passage, and neither matched nor failed; the mark on any other
    entry is a finding. Every copy is read once, at most `readers` at a time and each read paced after the one
    before (fetch_all), and the report keeps the table's order whatever order the copies arrive in."""
    deposit = deposit or load()
    rows = [q for q in deposit.table("quotations") if key in (None, q["key"])]
    if not rows:
        return Result(f"no quotation keyed {key} in record/quotations.csv" if key else
                      "record/quotations.csv is empty: no quotation, number or attribution to check")

    def where(q: dict) -> str:
        """The address an entry's check reads: its source's own page with `live`, else its archived copy."""
        return (deposit.sources.get(q["source"]) or {}).get("url", "") if live else q["archive"]
    copies = fetch_all([where(q) for q in rows if q["archive"].strip() != CLOSED_COPY], fetch, readers)
    out = []
    for q in rows:
        address = where(q)
        passage, result = "", PASSES
        if closed_copy(q, deposit):
            address, passage, result = "", q["context"], CLOSED_COPY
        elif q["archive"].strip() == CLOSED_COPY:
            address, result = "", f"marked {CLOSED_COPY}, which only a quotation of a closed work may be"
        elif not address:
            result = "no address for its source" if live else "no archived copy recorded"
        else:
            body = copies[address]
            text = page_text(body) if isinstance(body, bytes) else None
            if not isinstance(body, bytes):
                result = f"the copy could not be fetched: {body}"
            elif not live and not q["hash"]:
                result = "no hash recorded for the archived copy"
            elif not live and q["hash"] != sha256(body):
                result = "the archived copy's hash is not the one recorded"
            elif text is None:
                result = "the copy is a PDF whose text could not be read"
            elif (at := even(text).find(even(q["verbatim"]))) < 0 or not q["verbatim"].strip():
                result = "its verbatim text is not in the copy"
            else:
                evened = even(text)
                passage = EMAIL.sub(NO_EMAIL, evened[max(0, at - PASSAGE):at + len(even(q["verbatim"])) + PASSAGE])
        out.append({"key": q["key"], "kind": q["kind"], "verbatim": q["verbatim"], "copy": address,
                    "result": result, "passage": passage})
    reported = sum(1 for r in out if r["result"] == CLOSED_COPY)
    failed = sum(1 for r in out if r["result"] not in (PASSES, *REPORTED))
    return Result(f"{len(out) - failed - reported} of {len(out)} quotations, numbers and attributions match their "
                  f"{'live pages' if live else 'archived copies'}"
                  + (f"; {reported} {CLOSED_COPY}, reported" if reported else "")
                  + (f"; {failed} do not" if failed else ""), out)


def check_outputs(deposit: Deposit | None = None) -> Result:
    """Check 2, outputs regenerate: rebuild every output into a temporary folder inside the deposit and compare each
    file's hash with out/hashes.txt, and the hash of the file the deposit holds in out/ with it too."""
    deposit = deposit or load()
    listed = deposit.folder / OUT / HASHES
    if not listed.is_file():
        return Result("out/hashes.txt is missing: there are no recorded hashes to compare with",
                      [{"file": HASHES, "result": "missing"}])
    recorded = read_hashes(listed.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix=".rebuild-", dir=deposit.folder) as scratch:
        rebuilt = {r["file"]: r["sha256"] for r in rebuild(deposit, pathlib.Path(scratch))}
    held = {name: sha256((deposit.folder / OUT / name).read_bytes())
            for name in recorded if (deposit.folder / OUT / name).is_file()}
    out = []
    for name in sorted(set(recorded) | set(rebuilt)):
        result = ("rebuilt, but not in out/hashes.txt" if name not in recorded else
                  "in out/hashes.txt, but not rebuilt" if name not in rebuilt else
                  "rebuilt with another hash" if recorded[name] != rebuilt[name] else
                  "in out/hashes.txt, but missing from out/" if name not in held else
                  "the deposit's file has another hash" if held[name] != recorded[name] else PASSES)
        out.append({"file": name, "recorded": recorded.get(name, ""), "rebuilt": rebuilt.get(name, ""),
                    "deposit": held.get(name, ""), "result": result})
    failed = sum(1 for r in out if r["result"] != PASSES)
    return Result(f"{len(out) - failed} of {len(out)} outputs regenerate to their recorded hashes"
                  + (f"; {failed} do not" if failed else ""), out)


def check_citations(deposit: Deposit | None = None) -> Result:
    """Check 3, citations resolve: every source a table cites is an entry of the bibliography, and every entry is
    cited by the paper or by an attribution. The paper cites an entry in a sentence (record/uses.csv), in Figure 1,
    whose points are the policies and their sources, or in the search's summary, whose codes rest on quotations of
    the responses' own pages. While record/uses.csv lists no sentence yet, the second half
    waits on it, and the result says so."""
    deposit = deposit or load()
    out = []
    for table, column in (("uses", "source"), ("quotations", "source"), ("quotations", "credits"),
                          ("policies", "source")):
        for row in deposit.table(table):
            out += [{"key": k, "result": f"cited in {TABLES[table][0]} ({column}), not an entry of {SOURCES}"}
                    for k in keys(row[column]) if k not in deposit.sources]
    waiting = not deposit.table("uses")
    if not waiting:
        cited = {k for u in deposit.table("uses") for k in keys(u["source"])}
        cited |= {k for p in deposit.table("policies") for k in keys(p["source"])}
        coded = {c["quotation"] for c in deposit.table("codes")}  # the search's codes, which the summary reports
        coded |= {c["quotation"] for name in ("reasons", "templates") for c in deposit.table(name)}  # theirs too
        cited |= {k for q in deposit.table("quotations") if q["key"] in coded for k in keys(q["source"])}
        cited |= {k for q in deposit.table("quotations") if q["kind"] == "attribution" for k in keys(q["source"])}
        out += [{"key": k, "result": "an entry cited neither by the paper nor by an attribution"}
                for k in deposit.sources if k not in cited]
    if not deposit.sources and not out:
        return Result(f"{SOURCES} holds no entry and no table cites one: nothing to resolve")
    said = (f"{len(out)} findings" if out else "every citation resolves" + (
        "; whether every entry is cited waits on record/uses.csv, which lists no sentence of the paper yet"
        if waiting else " and every entry is cited"))
    return Result(f"{len(deposit.sources)} entries; {said}", out)


def check_codes(deposit: Deposit | None = None, quotations: Result | None = None, fetch=fetch) -> Result:
    """Check 4, codes rest on text: every code in search/codes.csv is one of the five, on a row of the test, and every
    code but silent names a quotation that passes check 1; silent, where the response says nothing on the row, names
    none and is reported as resting on none. Every response is coded once on every row of the test."""
    deposit = deposit or load()
    codes = deposit.table("codes")
    if not codes:
        return Result("search/codes.csv is empty: no code to check")
    quotations = quotations or check_quotations(deposit, fetch=fetch)
    passing = {r["key"] for r in quotations.rows if r["result"] == PASSES}
    known = {q["key"] for q in deposit.table("quotations")}
    rows = test_rows(deposit)
    out = []
    for c in codes:
        result = (f"its code {c['code']!r} is not one of {', '.join(CODES)}" if c["code"] not in CODES else
                  f"its row {c['row']!r} is not a row of the test" if rows and c["row"] not in rows else
                  "silent, yet it names a quotation" if c["code"] == "silent" and c["quotation"] else
                  SILENT if c["code"] == "silent" else
                  "it names no quotation" if not c["quotation"] else
                  f"its quotation {c['quotation']} is not in record/quotations.csv" if c["quotation"] not in known else
                  f"its quotation {c['quotation']} fails check 1" if c["quotation"] not in passing else PASSES)
        out.append({"response": c["response"], "row": c["row"], "code": c["code"], "quotation": c["quotation"],
                    "result": result})
    for response in dict.fromkeys(c["response"] for c in codes):
        given = [c["row"] for c in codes if c["response"] == response]
        missing = [r for r in rows if r not in given]
        twice = sorted({r for r in given if given.count(r) > 1}, key=lambda r: (len(r), r))
        if missing or twice:
            out.append({"response": response, "row": "; ".join(missing + twice), "code": "", "quotation": "",
                        "result": ("not coded on " + ", ".join(f"row {r}" for r in missing) if missing else "")
                        + ("; " if missing and twice else "")
                        + ("coded twice on " + ", ".join(f"row {r}" for r in twice) if twice else "")})
    silent = sum(1 for r in out[:len(codes)] if r["result"] == SILENT)
    failed = sum(1 for r in out[:len(codes)] if r["result"] not in (PASSES, SILENT))
    unfinished = len(out) - len(codes)
    others = other_codes(deposit, passing, known)
    other_failed = sum(1 for r in others if r["result"] not in (PASSES, SILENT))
    return Result(f"of {len(codes)} codes, {len(codes) - failed - silent} rest on a quotation that passes check 1 "
                  f"and {silent} are silent, resting on none"
                  + (f"; {failed} are findings" if failed else "")
                  + (f"; {unfinished} responses not coded once on every row" if unfinished else "")
                  + (f"; of {len(others)} codes of stated reasons and templates, "
                     f"{sum(1 for r in others if r['result'] == PASSES)} rest on a quotation that passes check 1 and "
                     f"{sum(1 for r in others if r['result'] == SILENT)} say there is nothing to rest on"
                     + (f", {other_failed} findings" if other_failed else "") if others else ""), out + others)


def other_codes(deposit: Deposit, passing: set, known: set) -> list:
    """Check 4 over search/reasons.csv and record/templates.csv: each code one its table allows, and each resting on
    a quotation that passes check 1, but `none` (no reason stated) and a template's `no`, which say there is nothing
    to rest on and name no quotation."""
    out = []
    for c in deposit.table("reasons"):
        empty = c["reason"] == "none"
        out.append({"response": c["response"], "row": "reason", "code": c["reason"], "quotation": c["quotation"],
                    "result": f"its reason {c['reason']!r} is not one of {', '.join(REASONS)}"
                    if c["reason"] not in REASONS else _rests(c["quotation"], empty, passing, known)})
    for c in deposit.table("templates"):
        allowed = TEMPLATE_CODES.get(c["feature"], ())
        empty = c["code"] == "no"
        out.append({"response": c["template"], "row": c["feature"], "code": c["code"], "quotation": c["quotation"],
                    "result": f"its code {c['code']!r} is not one of {', '.join(allowed)} for {c['feature']!r}"
                    if c["code"] not in allowed else _rests(c["quotation"], empty, passing, known)})
    return out


def _rests(quotation: str, empty: bool, passing: set, known: set) -> str:
    """Whether a code rests as it should: on no quotation where it says there is nothing to rest on, else on one that
    passes check 1."""
    if empty:
        return "it says there is nothing to rest on, yet it names a quotation" if quotation else SILENT
    return ("it names no quotation" if not quotation else
            f"its quotation {quotation} is not in record/quotations.csv" if quotation not in known else
            f"its quotation {quotation} fails check 1" if quotation not in passing else PASSES)


def access(entry: dict) -> str:
    """Whether a bibliography entry is open or closed, from its `access` field."""
    return entry.get("access", "").strip().lower()


def from_abstract(q: dict) -> bool:
    """Whether an entry is read from its source's abstract: its locator names the abstract."""
    return q["locator"].strip().lower().endswith("the abstract")


def check_credits(deposit: Deposit | None = None, quotations: Result | None = None, fetch=fetch) -> Result:
    """Check 5, credits rest on open text: every entry says whether it is open or closed; no quotation or number is
    taken from a closed work, save a short quotation verified against a lawful copy at its page, and one read from
    the work's abstract, which its own page shows to anyone and check 1 finds there, each reported as such; and every
    closed work the bibliography holds, each one the paper cites (check 3), is backed by an attribution or a
    quotation, from an open source, or by its own open abstract, that passes check 1."""
    deposit = deposit or load()
    out = [{"key": k, "result": "the bibliography does not say whether it is open or closed"}
           for k, e in deposit.sources.items() if access(e) not in ("open", "closed")]
    closed = {k for k, e in deposit.sources.items() if access(e) == "closed"}
    rows = deposit.table("quotations")
    taken = [q for q in rows if q["kind"] in ("quotation", "number") and q["source"] in closed]
    passing = set()
    if closed:
        quotations = quotations or check_quotations(deposit, fetch=fetch)
        passing = {r["key"] for r in quotations.rows if r["result"] == PASSES}
    for q in taken:
        out.append({"key": q["key"], "result":
                    CLOSED_COPY if closed_copy(q, deposit) else
                    OPEN_ABSTRACT if from_abstract(q) and q["key"] in passing else
                    f"a {q['kind']} from the closed work's abstract, which check 1 does not find on its page"
                    if from_abstract(q) else f"a {q['kind']} taken from the closed work {q['source']}"})
    cited = closed
    if cited:
        for work in sorted(cited):
            backing = [q for q in rows if work in keys(q["credits"]) and q["kind"] in ("attribution", "quotation")
                       and access(deposit.sources.get(q["source"], {})) == "open"]
            backing += [q for q in taken if q["source"] == work and from_abstract(q)]  # its own open abstract
            if not backing:
                out.append({"key": work, "result": "a closed work the paper cites, with no open passage backing it"})
            elif not any(q["key"] in passing for q in backing):
                out.append({"key": work, "result": "a closed work whose open backing fails check 1"})
    if not deposit.sources and not rows:
        return Result("no entry and no quotation: no credit to check")
    reported = sum(1 for r in out if r["result"] == CLOSED_COPY)
    abstracts = sum(1 for r in out if r["result"] == OPEN_ABSTRACT)
    failed = len(out) - reported - abstracts
    short = f"{reported} short quotation{'' if reported == 1 else 's'} {CLOSED_COPY}, reported"
    said = (f"{failed} findings" if failed else "every closed work is backed by open text and none is quoted"
            + (f" but in {short}" if reported else ""))
    if failed and reported:
        said += f"; {short}"
    if abstracts:
        said += f"; {abstracts} {OPEN_ABSTRACT}, reported"
    return Result(f"{len(closed)} closed works; {said}", out)


def check(deposit: Deposit | None = None, fetch=fetch, live: bool = False, offline: bool = False) -> Result:
    """The five checks together, check 1's results shared with checks 4 and 5; `offline`, checks 2 and 3 alone,
    which need no network."""
    deposit = deposit or load()
    if offline:
        parts = {"2. outputs regenerate": check_outputs(deposit), "3. citations resolve": check_citations(deposit)}
        failed = [name for name, part in parts.items() if part.failures]
        return Result("checks 2 and 3 pass" if not failed else f"failing: {'; '.join(failed)}", parts=parts)
    first = check_quotations(deposit, fetch=fetch, live=live)
    parts = {"1. quotations match": first, "2. outputs regenerate": check_outputs(deposit),
             "3. citations resolve": check_citations(deposit),
             "4. codes rest on text": check_codes(deposit, first, fetch),
             "5. credits rest on open text": check_credits(deposit, first, fetch)}
    failed = [name for name, part in parts.items() if part.failures]
    return Result("all five checks pass" if not failed else f"failing: {'; '.join(failed)}", parts=parts)


# --- Table 1, Figure 1, the search and its summary ------------------------------------------------------------------
def filled(cell: str, quotations: dict) -> str:
    """A cell with each quotation key in braces replaced by the quotation as the paper prints it."""
    return re.sub(r"\{([^{}]+)\}", lambda m: quotations[m.group(1)]["printed"] if m.group(1) in quotations
                  else m.group(0), cell)


def test_rows(deposit: Deposit | None = None) -> dict:
    """The rows of the test by number, each its name in record/predictions.csv: the number is the row's place in
    Table 1, counted from 1, and it is how record/policies.csv and search/codes.csv name a row."""
    deposit = deposit or load()
    return {str(n): r["row"] for n, r in enumerate(deposit.table("predictions"), start=1)}


def table(deposit: Deposit | None = None) -> Result:
    """Table 1 from record/predictions.csv, its record cells filled from the quotations, with the policies and
    quotations behind each row: a policy is behind a row when its `rows` cell lists the row's number."""
    deposit = deposit or load()
    rows = deposit.table("predictions")
    if not rows:
        return Result("record/predictions.csv is empty: Table 1 has no rows yet")
    quoted = {q["key"]: q for q in deposit.table("quotations")}
    out = []
    for number, r in enumerate(rows, start=1):
        behind = [p for p in deposit.table("policies") if str(number) in keys(p["rows"])]
        out.append({"row": r["row"], "integrity": r["integrity"], "capacity": r["capacity"],
                    "record": filled(r["record"], quoted), "policies": "; ".join(p["key"] for p in behind),
                    "quotations": "; ".join(dict.fromkeys(re.findall(r"\{([^{}]+)\}", r["record"]) +
                                                          [k for p in behind for k in keys(p["quotations"])]))})
    return Result(f"Table 1: {len(out)} rows", out)


def draw(deposit: Deposit | None = None, venue: str | None = None, row: str | None = None) -> Result:
    """Figure 1's points, the policies by date, filtered by venue or by row of the test, each with its source and
    quotations."""
    deposit = deposit or load()
    rows = [p for p in deposit.table("policies") if venue in (None, p["venue"]) and (row is None or row in keys(p["rows"]))]
    if not rows:
        return Result("no policy in record/policies.csv" + (" for this filter" if venue or row else "")
                      + ": nothing to draw")
    rows = sorted(rows, key=lambda p: (p["date"], p["venue"]))
    return Result(f"Figure 1: {len(rows)} policies by date", [
        {k: p[k] for k in ("date", "venue", "key", "rule", "rows", "partial", "source", "quotations")} for p in rows])


# --- Figure 1 as a drawing: written as SVG and as a plain vector PDF by the standard library alone -------------------
# The record's window, the months in which the responses it reads were announced: the figure's time axis.
RESPONSES = ("2025-10-01", "2026-10-31")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")
# Helvetica's and Helvetica-Bold's advance widths for the printable ASCII characters, in thousandths of the type
# size, as Adobe's font metrics give them (the AFM files of the standard PDF fonts); the figure's text is ASCII alone.
_WIDTHS = {False: [int(w) for w in (
    "278 278 355 556 556 889 667 222 333 333 389 584 278 333 278 278 556 556 556 556 556 556 556 556 556 556 278 278 "
    "584 584 584 556 1015 667 667 722 722 667 611 778 722 278 500 667 556 833 722 778 667 778 722 667 611 722 667 944 "
    "667 667 611 278 278 278 469 556 222 556 556 500 556 556 278 556 556 222 222 500 222 833 556 556 556 556 333 500 "
    "278 556 500 722 500 500 500 334 260 334 584").split()], True: [int(w) for w in (
    "278 333 474 556 556 889 722 278 333 333 389 584 278 333 278 278 556 556 556 556 556 556 556 556 556 556 333 333 "
    "584 584 584 611 975 722 722 722 722 667 611 778 722 278 556 722 611 833 722 778 667 778 722 667 611 722 667 944 "
    "667 667 611 333 278 333 584 556 278 556 611 556 611 556 333 611 611 278 278 556 278 889 611 611 611 611 389 556 "
    "333 611 556 778 556 556 500 389 280 389 584").split()]}
FIGURE_WIDTH = 468.0  # points: a text column of 6.5 inches
_COLUMNS = {"label": (4.0, 92.0), "earlier": (96.0, 146.0), "time": (152.0, 424.0), "undated": (428.0, 464.0)}
_TEXT, _LABEL, _SMALL, _LINE = 6.8, 7.0, 6.0, 8.2  # type sizes and the line's height, in points


def text_width(text: str, size: float, bold: bool = False) -> float:
    """The width of a line of ASCII text set in Helvetica (or its bold) at a size, in points."""
    widths = _WIDTHS[bold]
    return sum(widths[ord(c) - 32] if 32 <= ord(c) <= 126 else 556 for c in text) * size / 1000


def _wrap(text: str, width: float, size: float, bold: bool = False) -> list:
    """A text broken into lines no wider than a width, word by word."""
    lines = []
    for word in text.split():
        if lines and text_width(f"{lines[-1]} {word}", size, bold) <= width:
            lines[-1] += f" {word}"
        else:
            lines.append(word)
    return lines or [""]


def _months(start: str, end: str) -> list:
    """The months from one ISO date's month to another's, as (year, month)."""
    (y, m), last = (int(start[:4]), int(start[5:7])), (int(end[:4]), int(end[5:7]))
    out = []
    while (y, m) <= last:
        out.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _days(year: int, month: int) -> int:
    """The number of days in a month."""
    return 29 if month == 2 and year % 4 == 0 else 28 if month == 2 else 30 if month in (4, 6, 9, 11) else 31


def _when(date: str) -> str:
    """A policy's date as the figure prints it beside a mark outside the time axis: day, month and year, or month and
    year where the record gives the month alone."""
    if len(date) >= 10:
        return f"{int(date[8:10])} {MONTHS[int(date[5:7]) - 1][:3]} {date[:4]}"
    return f"{MONTHS[int(date[5:7]) - 1][:3]} {date[:4]}"


@dataclasses.dataclass
class Figure:
    """Figure 1 drawn: its shapes and texts, in points from the top left, written as SVG and as PDF. Shown in a
    notebook, it is the SVG."""
    width: float
    height: float
    shapes: list
    says: str = ""

    def svg(self) -> bytes:
        """The drawing as an SVG file: black and greys on white, Helvetica, nothing else."""
        return _svg(self)

    def pdf(self) -> bytes:
        """The drawing as a one-page PDF of vector shapes and the standard Helvetica fonts, with no date and no
        compression, so it is the same bytes on every machine."""
        return _pdf(self)

    def _repr_svg_(self) -> str:
        return self.svg().decode("utf-8")

    def __repr__(self) -> str:
        return self.says


def figure(deposit: Deposit | None = None) -> Figure:
    """Figure 1: the dated record as a timeline over the record's window (RESPONSES), one lane per venue, each policy
    marked at its date with what it reads and the reason it gave; a policy dated before the window, or not dated, at
    the left or the right edge with its date; the partial counter-cases set apart in a panel of their own. A policy
    dated to a day is a dot, one dated to a month a bar across the month; a partial counter-case is drawn hollow, a
    diamond or a bar. It reads without colour: black and greys on white."""
    deposit = deposit or load()
    policies = deposit.table("policies")
    if not policies:
        return Figure(FIGURE_WIDTH, 0.0, [], "no policy in record/policies.csv: nothing to draw")
    months = _months(RESPONSES[0], max([RESPONSES[1]] + [p["date"] for p in policies if p["date"]]))
    t0, t1 = _COLUMNS["time"]
    step = (t1 - t0) / len(months)
    shapes, y = [], 28.0

    def x_of(date: str) -> float:
        """Where a date inside the window stands on the time axis: its day's middle, or its month's."""
        place = months.index((int(date[:4]), int(date[5:7])))
        days = _days(int(date[:4]), int(date[5:7]))
        return t0 + step * (place + ((int(date[8:10]) - 0.5) / days if len(date) >= 10 else 0.5))

    # the header: years over their months, each month's initial letters, the edges' columns, and the month lines
    for year in dict.fromkeys(yy for yy, _ in months):
        inside = [i for i, (yy, _) in enumerate(months) if yy == year]
        shapes.append(("text", t0 + step * (inside[0] + inside[-1] + 1) / 2, 9.0, str(year), _SMALL, True, "middle",
                       0.0))
    for i, (yy, mm) in enumerate(months):
        shapes.append(("text", t0 + step * (i + 0.5), 19.0, MONTHS[mm - 1][:3], _SMALL - 0.6, False, "middle", 0.25))
    for name in ("earlier", "undated"):
        a, b = _COLUMNS[name]
        shapes.append(("text", (a + b) / 2, 19.0, name, _SMALL - 0.6, False, "middle", 0.25))
    top = y

    def row_lines(p: dict, width: float) -> list:
        """A policy's two fields, what it reads and its reason, broken into lines that fit a width."""
        lines = []
        for field, said in (("reads", p["reads"]), ("reason", p["reason"])):
            body = _wrap(said or "(none recorded)", width - text_width("reason: ", _TEXT), _TEXT)
            lines += [(field + ":" if n == 0 else "", line, not said) for n, line in enumerate(body)]
        return lines

    def lane(p: dict) -> tuple:
        """A policy's lane, its venue's name, and the detail after it (an arXiv section)."""
        name, _, detail = p["venue"].partition(", ")
        return name, detail

    panels = [("", [p for p in policies if p["partial"].strip().lower() != "yes"]),
              ("Partial counter-cases", [p for p in policies if p["partial"].strip().lower() == "yes"])]
    for title, members in panels:
        if not members:
            continue
        if title:
            y += 4.0
            shapes.append(("line", _COLUMNS["label"][0], y, _COLUMNS["undated"][1], y, 0.6, 0.0, False))
            y += 10.0
            shapes.append(("text", _COLUMNS["label"][0], y, title, _LABEL, True, "start", 0.0))
            y += 4.0
        lanes = list(dict.fromkeys(lane(p)[0] for p in members))
        for n, name in enumerate(lanes):
            rows = sorted((p for p in members if lane(p)[0] == name), key=lambda p: (p["date"] == "", p["date"]))
            if n:
                shapes.append(("line", _COLUMNS["label"][0], y, _COLUMNS["undated"][1], y, 0.3, 0.75, False))
            for first, p in zip([True] + [False] * len(rows), rows):
                date, hollow = p["date"], p["partial"].strip().lower() == "yes"
                label = (_wrap(name, _COLUMNS["label"][1] - _COLUMNS["label"][0], _LABEL, True) if first else [])
                detail = _wrap(lane(p)[1], _COLUMNS["label"][1] - _COLUMNS["label"][0], _TEXT) if lane(p)[1] else []
                mid = y + 3.0 + _LINE * 0.62
                if not date:
                    mark, where = ("dot", (_COLUMNS["undated"][0] + _COLUMNS["undated"][1]) / 2, mid), "undated"
                elif date < RESPONSES[0]:
                    mark, where = ("bar" if len(date) < 10 else "dot", _COLUMNS["earlier"][1] - 6.0, mid), "earlier"
                else:
                    mark, where = ("bar" if len(date) < 10 else "dot", x_of(date), mid), "time"
                right = (_COLUMNS["undated"][1] - (mark[1] + 8.0)) if where != "undated" else 0.0
                left = (mark[1] - 8.0 - _COLUMNS["earlier"][0]) if where != "earlier" else 0.0
                room = min(max(right, left), 270.0)
                lines = row_lines(p, room)
                block = max(text_width(f, _TEXT) for f in ("reads: ", "reason: ")) + max(
                    text_width(line, _TEXT) for _, line, _ in lines)
                start = mark[1] + 8.0 if right >= left else mark[1] - 8.0 - block
                for i, line in enumerate(label):
                    shapes.append(("text", _COLUMNS["label"][0], y + 3.0 + _LINE * (i + 0.8), line, _LABEL, True,
                                   "start", 0.0))
                for i, line in enumerate(detail):
                    shapes.append(("text", _COLUMNS["label"][0], y + 3.0 + _LINE * (len(label) + i + 0.8), line,
                                   _TEXT, False, "start", 0.25))
                indent = text_width("reason: ", _TEXT)
                shapes.append(("blank", start - 2.0, y + 2.5, block + 4.0, len(lines) * _LINE + 1.5))
                for i, (field, line, missing) in enumerate(lines):
                    base = y + 3.0 + _LINE * (i + 0.8)
                    if field:
                        shapes.append(("text", start, base, field, _TEXT, False, "start", 0.45))
                    shapes.append(("text", start + indent, base, line, _TEXT, False, "start", 0.45 if missing else 0.0))
                if where == "time" and mark[0] == "bar":
                    a = t0 + step * months.index((int(date[:4]), int(date[5:7])))
                    shapes.append(("rect", a + 0.8, mid - 2.0, step - 1.6, 4.0, not hollow))
                elif mark[0] == "bar":
                    shapes.append(("rect", mark[1] - 4.0, mid - 2.0, 8.0, 4.0, not hollow))
                elif hollow:
                    shapes.append(("diamond", mark[1], mid, 3.4, False))
                else:
                    shapes.append(("dot", mark[1], mid, 2.6, True))
                if where == "earlier":
                    shapes.append(("text", mark[1] - 7.0, mid + 2.0, _when(date), _SMALL, False, "end", 0.0))
                y += max(len(lines), len(label) + len(detail)) * _LINE + 6.0
    bottom = y
    # the month lines, the year's turn darker, and the edges' columns set off, drawn under everything else
    under = [("line", t0 + step * i, top - 4.0, t0 + step * i, bottom, 0.5 if mm == 1 else 0.25,
              0.45 if mm == 1 else 0.8, False) for i, (_, mm) in enumerate(months) if i]
    under += [("line", x, top - 4.0, x, bottom, 0.4, 0.6, True) for x in (_COLUMNS["earlier"][1] + 3.0,
                                                                           _COLUMNS["undated"][0] - 2.0)]
    # the key
    y = bottom + 12.0
    shapes.append(("line", _COLUMNS["label"][0], bottom + 3.0, _COLUMNS["undated"][1], bottom + 3.0, 0.6, 0.0, False))
    x = _COLUMNS["label"][0]
    for shape, said in (("dot", "a policy dated to a day"), ("bar", "to a month"),
                        ("diamond", "a partial counter-case, to a day"), ("hollow", "to a month")):
        if shape == "dot":
            shapes.append(("dot", x + 3.0, y - 2.2, 2.6, True))
        elif shape == "diamond":
            shapes.append(("diamond", x + 3.0, y - 2.2, 3.4, False))
        else:
            shapes.append(("rect", x - 1.0, y - 4.2, 8.0, 4.0, shape == "bar"))
        shapes.append(("text", x + 10.0, y, said, _TEXT, False, "start", 0.0))
        x += 10.0 + text_width(said, _TEXT) + 14.0
    height = y + 6.0
    dated = sum(1 for p in policies if p["date"])
    return Figure(FIGURE_WIDTH, round(height, 2), under + shapes,
                  f"Figure 1: {len(policies)} policies, {dated} dated, in {len({lane(p)[0] for p in policies})} "
                  f"lanes, {len(panels[1][1])} partial counter-cases set apart")


def _n(value: float) -> str:
    """A coordinate written with two decimals at most, the same on every machine."""
    return f"{value:.2f}".rstrip("0").rstrip(".") or "0"


def _grey(level: float) -> str:
    """A grey from black (0) to white (1), as an SVG colour."""
    return "#" + f"{round(level * 255):02x}" * 3


def _svg(fig: Figure) -> bytes:
    """A Figure written as SVG: a white page, its lines, marks and texts in black and greys."""
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{_n(fig.width)}pt" height="{_n(fig.height)}pt" '
           f'viewBox="0 0 {_n(fig.width)} {_n(fig.height)}" font-family="Helvetica, Arial, sans-serif">',
           f'<rect width="{_n(fig.width)}" height="{_n(fig.height)}" fill="#ffffff"/>']
    for s in fig.shapes:
        if s[0] == "line":
            _, x1, y1, x2, y2, width, level, dashed = s
            out.append(f'<line x1="{_n(x1)}" y1="{_n(y1)}" x2="{_n(x2)}" y2="{_n(y2)}" stroke="{_grey(level)}" '
                       f'stroke-width="{_n(width)}"' + (' stroke-dasharray="1.5 1.5"' if dashed else "") + "/>")
        elif s[0] == "rect":
            _, x, y, w, h, filled = s
            out.append(f'<rect x="{_n(x)}" y="{_n(y)}" width="{_n(w)}" height="{_n(h)}" '
                       + ('fill="#000000"/>' if filled else 'fill="#ffffff" stroke="#000000" stroke-width="0.8"/>'))
        elif s[0] == "blank":
            _, x, y, w, h = s
            out.append(f'<rect x="{_n(x)}" y="{_n(y)}" width="{_n(w)}" height="{_n(h)}" fill="#ffffff"/>')
        elif s[0] == "dot":
            _, x, y, r, filled = s
            out.append(f'<circle cx="{_n(x)}" cy="{_n(y)}" r="{_n(r)}" fill="#000000"/>')
        elif s[0] == "diamond":
            _, x, y, r, filled = s
            points = " ".join(f"{_n(a)},{_n(b)}" for a, b in ((x, y - r), (x + r, y), (x, y + r), (x - r, y)))
            out.append(f'<polygon points="{points}" fill="#ffffff" stroke="#000000" stroke-width="0.8"/>')
        elif s[0] == "text":
            _, x, y, said, size, bold, anchor, level = s
            out.append(f'<text x="{_n(x)}" y="{_n(y)}" font-size="{_n(size)}"'
                       + (' font-weight="bold"' if bold else "") + (f' text-anchor="{anchor}"' if anchor != "start" else "")
                       + (f' fill="{_grey(level)}"' if level else "") + f">{html.escape(said, quote=False)}</text>")
    out.append("</svg>")
    return ("\n".join(out) + "\n").encode("utf-8")


def _pdf(fig: Figure) -> bytes:
    """A Figure written as a one-page PDF 1.4: an uncompressed content stream of vector shapes and text in the
    standard Helvetica fonts, no information dictionary, no metadata and no date, so the bytes are the same on every
    machine."""
    h, ops = fig.height, []

    def path_circle(x: float, y: float, r: float) -> str:
        """A circle as four Bezier curves, in the PDF's coordinates."""
        k = 0.5523 * r
        y = h - y
        return (f"{_n(x + r)} {_n(y)} m {_n(x + r)} {_n(y + k)} {_n(x + k)} {_n(y + r)} {_n(x)} {_n(y + r)} c "
                f"{_n(x - k)} {_n(y + r)} {_n(x - r)} {_n(y + k)} {_n(x - r)} {_n(y)} c "
                f"{_n(x - r)} {_n(y - k)} {_n(x - k)} {_n(y - r)} {_n(x)} {_n(y - r)} c "
                f"{_n(x + k)} {_n(y - r)} {_n(x + r)} {_n(y - k)} {_n(x + r)} {_n(y)} c h")
    for s in fig.shapes:
        if s[0] == "line":
            _, x1, y1, x2, y2, width, level, dashed = s
            ops.append(f"{_n(level)} G {_n(width)} w " + ("[1.5 1.5] 0 d " if dashed else "[] 0 d ")
                       + f"{_n(x1)} {_n(h - y1)} m {_n(x2)} {_n(h - y2)} l S")
        elif s[0] == "rect":
            _, x, y, w, rh, filled = s
            box = f"{_n(x)} {_n(h - y - rh)} {_n(w)} {_n(rh)} re"
            ops.append(f"0 g {box} f" if filled else f"1 g 0 G 0.8 w [] 0 d {box} B")
        elif s[0] == "blank":
            _, x, y, w, rh = s
            ops.append(f"1 g {_n(x)} {_n(h - y - rh)} {_n(w)} {_n(rh)} re f")
        elif s[0] == "dot":
            _, x, y, r, _ = s
            ops.append(f"0 g {path_circle(x, y, r)} f")
        elif s[0] == "diamond":
            _, x, y, r, _ = s
            ops.append(f"1 g 0 G 0.8 w [] 0 d {_n(x)} {_n(h - y + r)} m {_n(x + r)} {_n(h - y)} l "
                       f"{_n(x)} {_n(h - y - r)} l {_n(x - r)} {_n(h - y)} l h B")
        elif s[0] == "text":
            _, x, y, said, size, bold, anchor, level = s
            width = text_width(said, size, bold)
            x = x - width if anchor == "end" else x - width / 2 if anchor == "middle" else x
            escaped = said.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            ops.append(f"BT /{'F2' if bold else 'F1'} {_n(size)} Tf {_n(level)} g {_n(x)} {_n(h - y)} Td "
                       f"({escaped}) Tj ET")
    stream = ("\n".join(ops) + "\n").encode("ascii")
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
               b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_n(fig.width)} {_n(h)}] "
                "/Resources << /Font << /F1 4 0 R /F2 5 0 R >> >> /Contents 6 0 R >>").encode("ascii"),
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>",
               f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"endstream"]
    body, offsets = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n", []
    for number, obj in enumerate(objects, start=1):
        offsets.append(len(body))
        body += f"{number} 0 obj\n".encode("ascii") + obj + b"\nendobj\n"
    xref = len(body)
    body += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii")
    body += b"".join(f"{o:010d} 00000 n \n".encode("ascii") for o in offsets)
    body += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("ascii")
    return body


def citations(deposit: Deposit | None = None, source: str | None = None) -> Result:
    """Every sentence of the paper that cites each source (or the one `source` names), beside the source's address
    and archived copy; a sentence that credits a closed work, beside the open passages that attribute or quote it."""
    deposit = deposit or load()
    uses = [u for u in deposit.table("uses") if source is None or source in keys(u["source"])]
    if not uses:
        return Result(f"no sentence of the paper cites {source}" if source else "record/uses.csv is empty: no citation yet")
    quoted = deposit.table("quotations")
    out = []
    for u in uses:
        for k in keys(u["source"]):
            entry = deposit.sources.get(k, {})
            backing = [f"{q['key']}: {q['verbatim']}" for q in quoted if k in keys(q["credits"])] \
                if u["use"] == "credit" else []
            out.append({"source": k, "sentence": u["sentence"], "where": f"{u['section']} ¶{u['paragraph']}",
                        "use": u["use"], "address": entry.get("url", ""), "archive": entry.get("archive", ""),
                        "open passages": "; ".join(backing)})
    return Result(f"{len(out)} citations of {len({r['source'] for r in out})} sources", out)


def policy(key: str, deposit: Deposit | None = None) -> Result:
    """One policy opened onto its source, its quotations and their archived copies."""
    deposit = deposit or load()
    if not deposit.table("policies"):
        return Result("record/policies.csv is empty: no policy to open")
    found = [p for p in deposit.table("policies") if p["key"] == key]
    if not found:
        return Result(f"no policy keyed {key} in record/policies.csv")
    p = found[0]
    quoted = [{k: q[k] for k in ("key", "kind", "verbatim", "locator", "archive")}
              for q in deposit.table("quotations") if q["key"] in keys(p["quotations"])]
    source = deposit.sources.get(p["source"], {})
    return Result(f"{p['key']}: {p['venue']}, {p['date']}: {p['rule']}",
                  [{"source": p["source"], **{k: source.get(k, "") for k in ("title", "url", "archive")}}],
                  parts={"its quotations": Result(f"{len(quoted)} quotations", quoted)})


def summary(deposit: Deposit | None = None) -> Result:
    """The search's summary, computed from the codes: for each row of the test, the share of the kept responses
    given each code, and every response coded to integrity, named."""
    deposit = deposit or load()
    codes = deposit.table("codes")
    if not codes:
        return Result("search/codes.csv is empty: no summary yet")
    names, out = test_rows(deposit), []
    for row in sorted({c["row"] for c in codes}, key=lambda r: (len(r), r)):
        given = [c for c in codes if c["row"] == row]
        for code in CODES:
            count = sum(1 for c in given if c["code"] == code)
            out.append({"row": row, "name": names.get(row, ""), "code": code, "responses": count, "of": len(given),
                        "share": round(count / len(given), 4)})
    named = sorted({f"{c['response']} ({c['venue']}, row {c['row']})" for c in codes if c["code"] == "integrity"},
                   key=lambda n: (n.split(" (")[0], len(n), n))
    return Result(f"{len({c['response'] for c in codes})} responses coded; coded to integrity: "
                  + ("; ".join(named) if named else "none"), out)


# --- the screen: written rules applied by code to every record alike ------------------------------------------------
WINDOW = ("2025-10-01", "2026-11-30")  # the reports' window: responses from October 2025, reports to November 2026
POLICY_WORDS = re.compile(
    r"\b(polic(y|ies)|guidelines?|guidance|rules?|bans?|banned|banning|moderat(e|es|ed|ion|ors?)|disclos(e|es|ed|ure)|"
    r"requir(e|es|ed|ement|ements)|mandat(e|es|ory)|statements?|caps?|capping|limits?|endorse(ment)?|desk[- ]reject\w*|"
    r"prohibit\w*|permit\w*|restrict\w*|crack(s|ing)? down|clamp(s|ing)? down|respon(se|ds?))\b", re.I)
FLOOD_WORDS = re.compile(
    r"(\bAI\b|artificial intelligence|generative|\bLLMs?\b|large language models?|ChatGPT|\bGPT|chatbots?|"
    r"AI-generated|AI-assisted|machine-generated|\bslop\b|paper mills?|\bsubmissions?\b|\bflood\w*|\bsurge\w*|"
    r"\bvolume\b)", re.I)
KEPT = "kept: its title names a policy and generative AI or the flood"
# The screen's rules in the order the code applies them, each with what it reads from the stored record; a record is
# excluded by the first rule it meets, with that rule's name as its reason, and kept where it meets none.
SCREEN_RULES = (
    ("outside the window", "the record's own date (OpenAlex's publication date, or Crossref's issued date, a year or "
                           f"a month alone naming the whole year or month), against the window, {WINDOW[0]} to "
                           f"{WINDOW[1]}"),
    ("not in English", "the record's language, where the service gives one"),
    ("not about the venue", "a Crossref record's title, for any of the names the venue's OpenAlex query searches for, "
                            "as whole words in any case; an OpenAlex record passes, since its query asked for one of "
                            "those names in its title or abstract"),
    ("a duplicate", "the record's identity (its OpenAlex ID, else its DOI) and its title, lower-cased with its "
                    "spacing evened, against every earlier row the rules above did not exclude"),
    ("not a report of a policy", "the record's title, for a word of POLICY_WORDS"),
    ("not about generative AI or the flood", "the record's title, for a word of FLOOD_WORDS"),
)
# The reasons a person gave the rows read by hand after the records': a venue's own pages, each read by one route.
PAGE_REASONS = ("the venue's own text of a response", "no response in the window", "not a response",
                "does not serve")


def _span(record: dict) -> tuple | None:
    """The period a record's own date names, its first and last day: OpenAlex's publication date, or Crossref's
    issued date, a year or month alone naming the whole year or month."""
    if record.get("publication_date"):
        return record["publication_date"], record["publication_date"]
    parts = ((record.get("issued") or {}).get("date-parts") or [[None]])[0]
    if not parts or parts[0] is None:
        return None
    year, month, day = (list(parts) + [None, None])[:3]
    last = day or (31 if not month or month in (1, 3, 5, 7, 8, 10, 12) else 30 if month != 2 else 28)
    return f"{year:04d}-{month or 1:02d}-{day or 1:02d}", f"{year:04d}-{month or 12:02d}-{last:02d}"


def title_of(record: dict) -> str:
    """A record's title as the service gives it: OpenAlex's display name, or Crossref's title joined."""
    found = record.get("display_name") or record.get("title") or ""
    return " ".join(found) if isinstance(found, list) else str(found)


def names(query: str) -> list:
    """The names a venue's OpenAlex query searches for: the terms of its string's first group."""
    first = query[query.index("(") + 1:query.index(")")] if "(" in query else query
    return [t.strip().strip('"') for t in first.split(" OR ") if t.strip()]


def screened(record: dict, service: str, names: list, seen: dict) -> list:
    """One record's path through the screen: each rule of SCREEN_RULES in order, with what it read of the stored
    record and its result, `passes` or the reason that excludes the record, up to the first that excludes it; where
    none does, a last step keeps it (KEPT). `names` are the names the venue's OpenAlex query searches for; `seen` holds
    the identities and titles of the earlier rows the first three rules did not exclude, and gains this record's
    where it is no duplicate. screen() takes each record's reason from the last step."""
    ident, title = record_id(record), title_of(record)
    span, norm = _span(record), re.sub(r"\s+", " ", title.lower()).strip()
    steps = []

    def rule(name: str, read: str, excluded: str | None) -> bool:
        """One step: the rule, what it read, and its result; whether it excluded the record."""
        steps.append({"rule": name, "read": read, "result": excluded or PASSES})
        return excluded is not None
    dated = "none" if span is None else span[0] if span[0] == span[1] else f"{span[0]} to {span[1]}"
    if rule("outside the window", f"its date: {dated}",
            "outside the window" if span is None or span[1] < WINDOW[0] or span[0] > WINDOW[1] else None):
        return steps
    if rule("not in English", f"its language: {record.get('language') or 'not given'}",
            "not in English" if record.get("language") not in (None, "", "en") else None):
        return steps
    named = [n for n in names if re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", title, re.I)]
    if service == "crossref":
        read = f"its title names {named[0]!r}" if named else f"its title names none of {'; '.join(names) or 'no names'}"
    else:
        read = "an OpenAlex record, its query having asked for the venue's names in its title or abstract"
    if rule("not about the venue", read, "not about the venue" if service == "crossref" and not named else None):
        return steps
    earlier = seen.get(("id", ident)) or (seen.get(("title", norm)) if norm else None)
    if rule("a duplicate", f"an earlier row with its identity or title: {earlier or 'none'}",
            f"a duplicate of result {earlier}" if earlier else None):
        return steps
    seen[("id", ident)] = ident
    if norm:
        seen.setdefault(("title", norm), ident)
    policy, flood = POLICY_WORDS.search(title), FLOOD_WORDS.search(title)
    if rule("not a report of a policy", f"its title's policy word: {policy.group(0) if policy else 'none'}",
            None if policy else "not a report of a policy"):
        return steps
    if rule("not about generative AI or the flood", f"its title's word for AI or the flood: "
            f"{flood.group(0) if flood else 'none'}", None if flood else "not about generative AI or the flood"):
        return steps
    steps.append({"rule": "kept", "read": "no rule above excluded it", "result": KEPT})
    return steps


def _screening(deposit: Deposit):
    """Each record of the snapshot as the screen meets it, in its order (each query's records in the order the
    service returned them, the queries in search/queries.csv's order): the query, the listed venue, the record and
    its steps through the rules (screened)."""
    venues = [f["venue"] for f in deposit.table("venues")]
    asked = [q for q in deposit.table("queries") if "group_by=" not in q["filters"]]
    stems = list(dict.fromkeys(q["key"].rsplit(".", 1)[0] for q in asked))
    venue_of = dict(zip(stems, venues))
    names_of = {q["key"].rsplit(".", 1)[0]: names(q["query"]) for q in asked if q["service"] == "openalex"}
    seen = {}
    for q in asked:
        stem, service = q["key"].rsplit(".", 1)[0], q["service"].strip().lower()
        for r in (x for x in deposit.results if x.get("query") == q["key"]):
            yield q, venue_of.get(stem, ""), r, screened(r, service, names_of.get(stem, []), seen)


def screen(deposit: Deposit | None = None) -> Result:
    """The screen, computed from the snapshot by the written rules, every record of a venue's query alike, from its
    stored fields alone (no abstract is read): outside the window (its own date); not in English (OpenAlex's
    language, where given); not about the venue (a Crossref record whose title names the venue by none of the names
    its OpenAlex query searches for; an OpenAlex record names the venue in its title or abstract, which its query
    required); a duplicate of an earlier row not excluded by these, by DOI or else by title; not a report of a policy
    (its title names no policy); not about generative AI or the flood (its title names a policy but neither generative
    AI nor the volume of submissions); and kept otherwise (SCREEN_RULES; each record's path, screened()). The list's
    group_by queries return counts, not reports, and are not screened. Each row's venue is the listed venue whose
    place the query's stem holds."""
    deposit = deposit or load()
    rows = []
    for _, venue, r, steps in _screening(deposit):
        reason = steps[-1]["result"]
        rows.append({"result": record_id(r), "venue": venue, "selected": "by the search",
                     "kept": "yes" if reason == KEPT else "no", "reason": reason})
    kept = sum(1 for r in rows if r["kept"] == "yes")
    return Result(f"{len(rows)} records screened by the written rules; {kept} kept", rows)


def screen_rules(deposit: Deposit | None = None) -> Result:
    """The screen's rules in the order the code applies them (SCREEN_RULES), each with what it reads from the stored
    record and how many records it excluded, computed by screen(); then the records kept."""
    deposit = deposit or load()
    rows = screen(deposit).rows
    if not rows:
        return Result("the snapshot holds no record to screen")
    reasons = [r["reason"] for r in rows]
    out = [{"order": n, "rule": name, "reads": reads,
            "excluded": sum(1 for x in reasons if x == name or (name == "a duplicate" and x.startswith(name + " of")))}
           for n, (name, reads) in enumerate(SCREEN_RULES, 1)]
    out.append({"order": len(SCREEN_RULES) + 1, "rule": "kept", "reads": "a record no rule above excluded",
                "excluded": "", "kept": sum(1 for x in reasons if x == KEPT)})
    excluded = sum(r["excluded"] for r in out[:-1])
    return Result(f"{len(rows)} records screened by {len(SCREEN_RULES)} rules in this order: {excluded} excluded, each "
                  f"by the first rule it met, and {out[-1]['kept']} kept", out)


def screen_path(result: str, deposit: Deposit | None = None) -> Result:
    """Any record's path through the screen: for each query that returned the record (its `result` in
    search/screen.csv, an OpenAlex ID or a DOI, matched without regard to case), each rule in order, what it read of
    the stored record and its result, up to the rule that excluded it or to its keeping."""
    deposit = deposit or load()
    wanted = str(result).strip().lower()
    parts = {}
    for q, venue, r, steps in _screening(deposit):
        if record_id(r).lower() == wanted:
            parts[f"{q['key']} ({q['service']}, {venue})"] = Result(f"{title_of(r) or '(no title)'}: "
                                                                    f"{steps[-1]['result']}", steps)
    if not parts:
        return Result(f"no record {result} in the snapshot")
    return Result(f"{result}: returned by {len(parts)} quer{'y' if len(parts) == 1 else 'ies'}", parts=parts)


def pages(deposit: Deposit | None = None) -> Result:
    """The rows of search/screen.csv after the records', read by hand rather than by the screen's code: each venue's
    own pages, every page read by one route the same for every venue and given one of PAGE_REASONS, counted by venue;
    and any report read by hand, listed with its reason."""
    deposit = deposit or load()
    after = deposit.table("screen")[len(screen(deposit).rows):]
    read = [s for s in after if s["reason"].split(" (")[0] in PAGE_REASONS]
    venues = list(dict.fromkeys(s["venue"] for s in read))
    out = [{"venue": v, "pages read": sum(1 for s in read if s["venue"] == v),
            **{reason: sum(1 for s in read if s["venue"] == v and s["reason"].split(" (")[0] == reason)
               for reason in PAGE_REASONS}} for v in venues]
    reports = [s for s in after if s not in read]
    kept = sum(1 for s in read if s["kept"] == "yes")
    return Result(f"{len(read)} pages of {len(venues)} venues read by hand, {kept} of them a venue's own text of a "
                  f"response" + (f"; and {len(reports)} reports read by hand" if reports else ""), out,
                  parts={"reports read by hand": Result(f"{len(reports)} rows", reports)} if reports else {})


def check_screen(deposit: Deposit | None = None) -> Result:
    """The screen replayed: screen() computed afresh from the snapshot against search/screen.csv, whose first rows are
    the records', in the same order; the rows after them, for the venues' own pages read by a person, are not
    computed and not compared."""
    deposit = deposit or load()
    computed, stored = screen(deposit).rows, deposit.table("screen")
    out = []
    for n, c in enumerate(computed):
        s = stored[n] if n < len(stored) else None
        same = s is not None and all(s[k] == c[k] for k in ("result", "venue", "selected", "kept", "reason"))
        out.append({"record": c["result"], "stored": s["reason"] if s else "", "computed": c["reason"],
                    "result": PASSES if same else "not in search/screen.csv" if s is None else
                    "search/screen.csv holds another row here"})
    failed = sum(1 for r in out if r["result"] != PASSES)
    return Result(f"{len(out) - failed} of {len(out)} records' screening replays as search/screen.csv holds it"
                  + (f"; {failed} do not" if failed else ""), [r for r in out if r["result"] != PASSES])


def search(deposit: Deposit | None = None) -> Result:
    """The search replayed from its snapshot: the list of venues and the queries, the records each query returned, each
    exclusion with its reason, each code with the policy text it rests on, and the summary."""
    deposit = deposit or load()
    quoted = {q["key"]: q for q in deposit.table("quotations")}
    returned = [{"query": q["key"], "service": q["service"],
                 "records": sum(1 for r in deposit.results if r.get("query") == q["key"])}
                for q in deposit.table("queries")]
    excluded = [s for s in deposit.table("screen") if s["kept"].strip().lower() not in ("yes", "true", "kept")]
    coded = [{**c, "text": quoted.get(c["quotation"], {}).get("verbatim", "")} for c in deposit.table("codes")]
    parts = {"the venues": Result(f"{len(deposit.table('venues'))} venues", deposit.table("venues")),
             "the queries": Result(f"{len(returned)} queries, {len(deposit.results)} records in the snapshot", returned),
             "exclusions": Result(f"{len(excluded)} results excluded"
                                  + (f", {sum(1 for s in excluded if not s['reason'].strip())} with no reason"
                                     if any(not s["reason"].strip() for s in excluded) else ""), excluded),
             "codes": Result(f"{len(coded)} codes", coded),
             "summary": summary(deposit)}
    if not any(deposit.table(t) for t in ("venues", "queries", "screen", "codes")) and not deposit.results:
        return Result("the search's tables and snapshot are empty: nothing to replay", parts=parts)
    return Result(f"the search, replayed from its snapshot of {SNAPSHOT}", parts=parts)


def compare(mine: list, deposit: Deposit | None = None) -> Result:
    """A reader's own codes, each a dict with `response`, `row` and `code` (as form() makes them), against the paper's
    in search/codes.csv, cell by cell: each response and row with the reader's code, the paper's and whether they
    agree. A code not yet given shows the paper's as hidden, so a reader codes before seeing it; a response or row the
    paper did not code shows as not coded."""
    deposit = deposit or load()
    paper = {(c["response"], c["row"]): c["code"] for c in deposit.table("codes")}
    if not mine:
        return Result("no codes given to compare: pass a list of {'response', 'row', 'code'}, as form() makes it")
    out = []
    for m in mine:
        theirs, given = paper.get((m["response"], str(m["row"])), "not coded"), str(m.get("code") or "").strip()
        out.append({"response": m["response"], "row": str(m["row"]), "yours": given or "(not yet given)",
                    "the paper's": theirs if given else "(shown once yours is given)",
                    "agree": "" if not given else "yes" if given == theirs else "no"})
    given = [r for r in out if r["agree"]]
    left = len(out) - len(given)
    return Result(f"{sum(1 for r in given if r['agree'] == 'yes')} of {len(given)} of your codes agree with the "
                  f"paper's" + (f"; {left} not yet given" if left else ""), out)


def coding_rows(deposit: Deposit | None = None) -> Result:
    """The rows of the test a response is coded on, each with its number, its name and what integrity and capacity
    predict on it (record/predictions.csv), and the five codes a response is given on each."""
    deposit = deposit or load()
    rows = deposit.table("predictions")
    if not rows:
        return Result("record/predictions.csv is empty: no row to code on")
    out = [{"row": str(n), "name": r["row"], "integrity": r["integrity"], "capacity": r["capacity"]}
           for n, r in enumerate(rows, start=1)]
    return Result(f"{len(out)} rows of the test, each response given one of {len(CODES)} codes on each: "
                  f"{', '.join(CODES)}", out)


def coding(deposit: Deposit | None = None, response: str | None = None) -> Result:
    """Every response's codes (or the one `response` names), each given by hand: one row per response, its venue and
    its code on each row of the test; then, as a part, each code beside the quotation of the response's own words it
    rests on, with its locator and archived copy, a silent code resting on none."""
    deposit = deposit or load()
    codes = [c for c in deposit.table("codes") if response in (None, c["response"])]
    if not codes:
        return Result(f"no response keyed {response} in search/codes.csv" if response else
                      "search/codes.csv is empty: no code yet")
    numbers_of = test_rows(deposit)
    quoted = {q["key"]: q for q in deposit.table("quotations")}
    wide = []
    for key in dict.fromkeys(c["response"] for c in codes):
        given = {c["row"]: c["code"] for c in codes if c["response"] == key}
        wide.append({"response": key, "venue": next(c["venue"] for c in codes if c["response"] == key),
                     **{f"row {n}": given.get(n, "") for n in numbers_of}})
    beside = [{"response": c["response"], "row": c["row"], "code": c["code"], "quotation": c["quotation"],
               "the response's words": quoted.get(c["quotation"], {}).get("verbatim", ""),
               "locator": quoted.get(c["quotation"], {}).get("locator", ""),
               "archive": quoted.get(c["quotation"], {}).get("archive", "")} for c in codes]
    silent = sum(1 for c in codes if c["code"] == "silent")
    return Result(f"{len(wide)} responses coded by hand on {len(numbers_of)} rows of the test: {len(codes)} codes, "
                  f"{len(codes) - silent} resting on a quotation of the response's own words and {silent} silent",
                  wide, parts={"each code beside its quotation": Result(f"{len(beside)} codes", beside)})


def reasons(deposit: Deposit | None = None) -> Result:
    """Each response's stated reasons (search/reasons.csv), coded for the kind of reason they name: capacity, quality,
    integrity, fairness, the commons, a reason of no such kind (other), or none stated; each code beside the words it
    rests on, their locator and archived copy. Its summary counts the responses naming each kind, over every response
    and over those of the venues searched (search/venues.csv), as numbers.json gives them."""
    deposit = deposit or load()
    rows = deposit.table("reasons")
    if not rows:
        return Result("search/reasons.csv is empty: no stated reason coded yet")
    quoted = {q["key"]: q for q in deposit.table("quotations")}
    searched = {v["venue"] for v in deposit.table("venues")}
    beside = [{"response": r["response"], "venue": r["venue"], "reason": r["reason"], "quotation": r["quotation"],
               "the response's words": quoted.get(r["quotation"], {}).get("verbatim", ""),
               "archive": quoted.get(r["quotation"], {}).get("archive", "")} for r in rows]
    counts = [{"reason": kind,
               "responses": len({r["response"] for r in rows if r["reason"] == kind}),
               "of the venues searched": len({r["response"] for r in rows
                                              if r["reason"] == kind and r["venue"] in searched})}
              for kind in REASONS]
    every = len({r["response"] for r in rows})
    listed = len({r["response"] for r in rows if r["venue"] in searched})
    return Result(f"{every} responses' stated reasons ({listed} from the venues searched): "
                  + ", ".join(f"{c['reason']} {c['responses']}" for c in counts),
                  beside, parts={"responses naming each kind": Result(f"{len(REASONS)} kinds", counts)})


def templates(deposit: Deposit | None = None) -> Result:
    """The desk-letter templates (record/templates.csv): each template's codes, what it names as its decision's
    basis, whether it holds a place for anything particular to the paper and whether it says how far the paper was
    read, each beside the words it rests on; its summary the number of templates giving each code."""
    deposit = deposit or load()
    rows = deposit.table("templates")
    if not rows:
        return Result("record/templates.csv is empty: no template coded yet")
    quoted = {q["key"]: q for q in deposit.table("quotations")}
    beside = [{"template": r["template"], "publisher": r["publisher"], "feature": r["feature"], "code": r["code"],
               "the template's words": quoted.get(r["quotation"], {}).get("verbatim", ""),
               "source": quoted.get(r["quotation"], {}).get("source", ""),
               "archive": quoted.get(r["quotation"], {}).get("archive", "")} for r in rows]
    counts = [{"feature": f, "code": c, "templates": len({r["template"] for r in rows
                                                          if r["feature"] == f and r["code"] == c})}
              for f, codes in TEMPLATE_CODES.items() for c in codes]
    n = len({r["template"] for r in rows})
    return Result(f"{n} templates from {len({r['publisher'] for r in rows})} publisher(s); "
                  + "; ".join(f"{c['feature']} {c['code']} {c['templates']}" for c in counts if c["templates"]),
                  beside, parts={"templates giving each code": Result(f"{len(counts)} codes", counts)})


def responses_to_code(deposit: Deposit | None = None, n: int = 3, seed: int = 1) -> Result:
    """A seeded draw of `n` responses for a reader to code: each with its venue and the source its codes quote, the
    source's title, address and archived copy, and none of the paper's codes, so the reader codes from the
    response's own text. The same seed draws the same responses."""
    import random
    deposit = deposit or load()
    codes = deposit.table("codes")
    keys_of = list(dict.fromkeys(c["response"] for c in codes))
    if not keys_of:
        return Result("search/codes.csv is empty: no response to draw")
    quoted = {q["key"]: q for q in deposit.table("quotations")}
    out = []
    for key in random.Random(seed).sample(keys_of, min(n, len(keys_of))):
        mine = [c for c in codes if c["response"] == key]
        sources = list(dict.fromkeys(quoted[c["quotation"]]["source"] for c in mine if c["quotation"] in quoted))
        for source in sources or [""]:
            entry = deposit.sources.get(source, {})
            out.append({"response": key, "venue": mine[0]["venue"], "source": source, "title": entry.get("title", ""),
                        "address": entry.get("url", ""), "archive": entry.get("archive", "")})
    return Result(f"{len(dict.fromkeys(r['response'] for r in out))} responses drawn with seed {seed}, to code from "
                  f"their own text", out)


def form(drawn: Result | list, deposit: Deposit | None = None) -> list:
    """A form for a reader's own codes: one entry for each response drawn and each row of the test, its `code` empty,
    to fill with one of CODES and pass to compare()."""
    deposit = deposit or load()
    keys_of = list(dict.fromkeys(r["response"] for r in drawn))
    return [{"response": key, "row": n, "code": ""} for key in keys_of for n in test_rows(deposit)]


# --- the services: OpenAlex and Crossref ---------------------------------------------------------------------------
SERVICES = {"openalex": "https://api.openalex.org/works", "crossref": "https://api.crossref.org/works"}
SEARCH = {"openalex": "search.title_and_abstract", "crossref": "query"}  # the parameter each query's string goes in
PER_PAGE = {"openalex": "per_page", "crossref": "rows"}
MAX_RECORDS = 200  # records read from each query, in the service's own order; its result says how many it holds
ABSTRACT = "abstract_sha256"  # the field that stands in a snapshot's record for its abstract
SNAPSHOT = "3 December 2026"  # the day (UTC) the queries ran and search/results.jsonl was written


def address(query: dict, page: int = 1) -> str:
    """The address a query asks for, one page of it: the service's works, the query's string as its search
    parameter (none for a query that only filters or groups) and its filters as written; never a key."""
    service = query["service"].strip().lower()
    parts = [f"{SEARCH[service]}={urllib.parse.quote(query['query'])}"] if query["query"].strip() else []
    parts += [query["filters"].strip()] if query["filters"].strip() else []
    if page > 1:
        parts.append(f"page={page}" if service == "openalex" else f"offset={(page - 1) * _per_page(query)}")
    return SERVICES[service] + ("?" + "&".join(parts) if parts else "")


def _per_page(query: dict) -> int:
    found = re.search(PER_PAGE[query["service"].strip().lower()] + r"=(\d+)", query["filters"])
    return int(found.group(1)) if found else 25


def abstract_text(record: dict) -> str:
    """A record's abstract as text, defined so that anyone rebuilds the same: OpenAlex's inverted index read back,
    each word at each of its positions, the words in position order joined by single spaces; Crossref's abstract
    with every tag replaced by a space, its entities read, and its spacing evened to single spaces, trimmed. An
    empty string where the record has no abstract."""
    if record.get("abstract_inverted_index"):
        at = {p: w for w, places in record["abstract_inverted_index"].items() for p in places}
        return " ".join(at[p] for p in sorted(at))
    if record.get("abstract"):
        return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", record["abstract"]))).strip()
    return ""


def abstract_hash(record: dict) -> str:
    """The SHA-256 of a record's abstract as abstract_text() gives it, in hexadecimal; empty where it has none."""
    words = abstract_text(record)
    return sha256(words.encode("utf-8")) if words else ""


def snapshot_record(record: dict, key: str) -> dict:
    """A record as the snapshot keeps it: as the service returned it, with its query's key, and its abstract (an
    inverted index or a text) replaced by the abstract's hash."""
    kept = {"query": key}
    kept.update({k: v for k, v in record.items() if k not in ("abstract_inverted_index", "abstract")})
    if "abstract_inverted_index" in record or "abstract" in record:
        kept[ABSTRACT] = abstract_hash(record)
    return kept


def record_id(record: dict) -> str:
    """A record's identity across runs: its OpenAlex ID, else its DOI lower-cased, else a group's key."""
    return str(record.get("id") or (record.get("DOI") or record.get("doi") or "").lower() or record.get("key", ""))


def _read(service: str, query: dict, fetch, bearer: str | None = None, pause: float = 0.0) -> Result:
    """Every page of a query up to MAX_RECORDS, or a group_by query's groups, from one service."""
    rows, page, total = [], 1, None
    try:
        while True:
            body = json.loads(fetch(address(query, page), bearer) if bearer else fetch(address(query, page)))
            if "group_by=" in query["filters"]:  # a group_by query's groups; every response carries the key
                rows, total = body["group_by"], len(body["group_by"])
                break
            found = body["results"] if service == "openalex" else body["message"]["items"]
            total = body["meta"]["count"] if service == "openalex" else body["message"]["total-results"]
            rows += found[:MAX_RECORDS - len(rows)]
            if len(found) < _per_page(query) or len(rows) >= MAX_RECORDS or len(rows) >= total:
                break
            page += 1
            time.sleep(pause)
    except Exception as error:  # a service that cannot be read is a finding, never a crash; the error names no key
        return Result(f"{query['key']}: {service} could not be read: {type(error).__name__}")
    return Result(f"{query['key']}: {len(rows)} records of {total} that {service} counts", rows)


def openalex(query: dict | None = None, fetch=fetch, pause: float = 1.0) -> Result:
    """The one function that reads OpenAlex, with the reader's key from Colab's secrets or the environment, sent in
    the Authorization header: a query of search/queries.csv run live, every page up to MAX_RECORDS, or a group_by
    query's groups. Without a key it says how to get one; without a query, whether a key is set. The key's value is
    never printed, logged or stored."""
    key = None
    try:
        from google.colab import userdata  # only in Colab
        key = userdata.get(KEY_NAME)
    except Exception:  # not in Colab, no such secret, or no access granted to this notebook
        key = None
    key = key or os.environ.get(KEY_NAME)
    if not key:
        return Result(KEY_HELP)
    if query is None:
        return Result("an OpenAlex key is set")
    return _read("openalex", query, fetch, key, pause)


def crossref(query: dict, fetch=fetch, pause: float = 1.0) -> Result:
    """A Crossref query of search/queries.csv run live, every page up to MAX_RECORDS; Crossref needs no account."""
    return _read("crossref", query, fetch, None, pause)


def run(query: dict, fetch=fetch, pause: float = 1.0) -> Result:
    """One query of search/queries.csv run live on its service."""
    service = query["service"].strip().lower()
    return openalex(query, fetch, pause) if service == "openalex" else crossref(query, fetch, pause)


def replay(deposit: Deposit | None = None, sample: int | None = None, seed: int = 0, fetch=fetch) -> Result:
    """The snapshot's abstracts checked against a fresh fetch: each record with an abstract hash (or a seeded
    sample of them) fetched again by its DOI, or by its OpenAlex ID where it has none, from the service that
    returned it, its abstract rebuilt as abstract_text() defines it and hashed, and the hash compared. OpenAlex's
    records need the reader's key."""
    deposit = deposit or load()
    services = {q["key"]: q["service"].strip().lower() for q in deposit.table("queries")}
    held = [r for r in deposit.results if r.get(ABSTRACT)]
    if sample is not None:
        import random
        held = random.Random(seed).sample(held, min(sample, len(held)))
    out = []
    for r in held:
        service = services.get(r["query"], "")
        doi = (r.get("DOI") or r.get("doi") or "").removeprefix("https://doi.org/")
        if service == "crossref":
            asked = {"key": r["query"], "service": "crossref", "query": "", "filters": ""}
            try:
                body = json.loads(fetch(f"{SERVICES['crossref']}/{urllib.parse.quote(doi)}"))
                fresh = [body["message"]]
            except Exception as error:  # a record that cannot be fetched again is a finding
                fresh, asked = [], {**asked, "error": type(error).__name__}
        else:
            ident = f"doi:{doi}" if doi else r.get("id", "").rsplit("/", 1)[-1]
            asked = {"key": r["query"], "service": "openalex", "query": "",
                     "filters": f"filter={'doi:' + doi if doi else 'openalex:' + ident}"}
            got = openalex(asked, fetch, 0.0)
            if got.says == KEY_HELP:
                return got
            fresh = got.rows
        again = abstract_hash(fresh[0]) if fresh else ""
        out.append({"record": record_id(r), "query": r["query"], "held": r[ABSTRACT], "fetched": again,
                    "result": PASSES if again == r[ABSTRACT] else
                    "could not be fetched again" if not fresh else "its abstract's hash differs"})
    failed = sum(1 for r in out if r["result"] != PASSES)
    return Result(f"{len(out) - failed} of {len(out)} abstracts fetched again hash as the snapshot holds them"
                  + (f"; {failed} do not" if failed else ""), out)


def rerun(deposit: Deposit | None = None, fetch=fetch, pause: float = 1.0) -> Result:
    """The optional live rerun, with the reader's OpenAlex key: every query of search/queries.csv sent again, on
    OpenAlex and on Crossref, to list what each service returns today that the snapshot does not; without a key,
    how to get one."""
    deposit = deposit or load()
    keyed = openalex()
    if keyed.says == KEY_HELP:
        return keyed
    asked = deposit.table("queries")
    if not asked:
        return Result("no query in search/queries.csv: nothing to rerun")
    parts = {}
    for q in asked:
        held = {record_id(r) for r in deposit.results if r.get("query") == q["key"]}
        today = run(q, fetch, pause)
        new = [{"record": record_id(r), "title": r.get("display_name") or r.get("key_display_name")
                or " ".join(r.get("title") or [])} for r in today.rows if record_id(r) not in held]
        parts[q["key"]] = Result(f"{today.says}; {len(new)} not in the snapshot", new)
    return Result(f"{len(asked)} queries run again", parts=parts)


# --- rebuild and trace --------------------------------------------------------------------------------------------
def numbers(deposit: Deposit | None = None) -> dict:
    """Every number the module computes for the paper, by key: the counts; the summary's responses, and on each row
    of the test the responses coded and, for each code, its share and its count; and, once there is a record, its
    window's months (the responses' first and last, the reports' last), as `YYYY-MM`."""
    deposit = deposit or load()
    out = {}
    if deposit.table("policies"):
        out["record.policies"] = len(deposit.table("policies"))
    if deposit.results:
        out["search.records"] = len(deposit.results)
    if deposit.table("codes"):
        out["summary.responses"] = len({c["response"] for c in deposit.table("codes")})
    for r in summary(deposit).rows:
        out[f"summary.row{r['row']}.{r['code']}"] = r["share"]
        out[f"summary.row{r['row']}.{r['code']}.responses"] = r["responses"]
        out[f"summary.row{r['row']}.of"] = r["of"]
    reasons = deposit.table("reasons")
    if reasons:
        searched = {f["venue"] for f in deposit.table("venues")}
        out["names.responses"] = len({r["response"] for r in reasons})
        out["names.searched"] = len({r["response"] for r in reasons if r["venue"] in searched})
        for kind in REASONS:
            named = {r["response"] for r in reasons if r["reason"] == kind}
            out[f"names.{kind}.responses"] = len(named)
            out[f"names.{kind}.searched"] = len({r["response"] for r in reasons
                                              if r["reason"] == kind and r["venue"] in searched})
    templates = deposit.table("templates")
    if templates:
        out["templates.count"] = len({t["template"] for t in templates})
        out["templates.publishers"] = len({t["publisher"] for t in templates})
        for feature, codes in TEMPLATE_CODES.items():
            for code in codes:
                out[f"templates.{feature}.{code}"] = len({t["template"] for t in templates
                                                          if t["feature"] == feature and t["code"] == code})
    if deposit.table("policies") or deposit.table("codes"):
        out.update({"window.responses.from": RESPONSES[0][:7], "window.responses.to": RESPONSES[1][:7],
                    "window.reports.to": WINDOW[1][:7]})
    return out


def read_hashes(text: str) -> dict:
    """The files and SHA-256 hashes a hashes.txt lists, one per line as sha256sum writes them."""
    return {line.split(None, 1)[1].strip().lstrip("*"): line.split(None, 1)[0]
            for line in text.splitlines() if line.strip()}


def _csv(rows: list, columns: tuple) -> bytes:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, lineterminator="\n", extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8")


def rebuild(deposit: Deposit | None = None, folder: pathlib.Path | str | None = None) -> Result:
    """Write every output into a folder, out/ by default, with hashes.txt beside them: Table 1, the search's summary,
    numbers.json and, once there are policies to draw, Figure 1. Nothing carries a timestamp, so each file's hash
    is the same on every run."""
    deposit = deposit or load()
    folder = pathlib.Path(folder) if folder is not None else deposit.folder / OUT
    outputs = {"table-1.csv": _csv(table(deposit).rows, ("row", "integrity", "capacity", "record")),
               "summary.csv": _csv(summary(deposit).rows, ("row", "code", "responses", "of", "share")),
               "numbers.json": (json.dumps(numbers(deposit), indent=1, sort_keys=True, ensure_ascii=False)
                                + "\n").encode("utf-8")}
    if deposit.table("policies"):
        drawn = figure(deposit)
        outputs.update({"figure-1.svg": drawn.svg(), "figure-1.pdf": drawn.pdf()})
    folder.mkdir(parents=True, exist_ok=True)
    rows = []
    for name, body in sorted(outputs.items()):
        (folder / name).write_bytes(body)
        rows.append({"file": name, "sha256": sha256(body)})
    (folder / HASHES).write_bytes("".join(f"{r['sha256']}  {r['file']}\n" for r in rows).encode("utf-8"))
    return Result(f"{len(rows)} outputs written with their hashes", rows)


def behind(u: dict, deposit: Deposit) -> list:
    """The entries of record/quotations.csv behind one sentence of record/uses.csv: for a quotation or a number, each
    entry from its source, or crediting it, that the sentence's place uses (its `used`) and whose printed text the
    sentence prints; for a credit of a closed work, each attribution or quotation from an open source that credits
    it; for a paraphrase none, its source's own archived copy standing behind it."""
    if u["use"] == "paraphrase":
        return []
    rows = deposit.table("quotations")
    if u["use"] == "credit":
        return [q for q in rows if u["source"] in keys(q["credits"]) and q["kind"] in ("attribution", "quotation")
                and access(deposit.sources.get(q["source"], {})) == "open"]
    place, sentence = f"{u['section']} ¶{u['paragraph']}", even(u["sentence"]).lower()
    return [q for q in rows if u["source"] in (q["source"], *keys(q["credits"]))
            and place in [p.strip() for p in q["used"].split(";")]
            and q["printed"].strip() and even(q["printed"]).lower() in sentence]


def _sentence_rows(u: dict, deposit: Deposit) -> list:
    """One sentence of the paper traced: a row for each entry behind it, with the entry's locator (its source's
    before it where that is not the sentence's) and archived copy; where none is, one row for the source's own
    archived copy, a paraphrase's locator saying it names no passage."""
    head = {"found in": f"the paper, {u['section']} ¶{u['paragraph']}", "text": u["sentence"], "source": u["source"],
            "row": u["row"], "use": u["use"]}
    entries = behind(u, deposit)
    if entries:
        return [{**head, "quotation": q["key"], "archive": q["archive"],
                 "locator": q["locator"] if q["source"] == u["source"] else
                 ", ".join(x for x in (q["source"], q["locator"]) if x)} for q in entries]
    return [{**head, "quotation": "", "locator": PARAPHRASED if u["use"] == "paraphrase" else "",
             "archive": deposit.sources.get(u["source"], {}).get("archive", "")}]


def _checked(rows: list, deposit: Deposit, fetch, checked: Result | None, readers: int) -> None:
    """Each traced row's check, written into it: an entry's, check 1's result, read from `checked` (check 1 already
    run, as the notebook's section 4 keeps it) where it is given, else run for that entry; a source's own archived
    copy's, its hash compared with the bibliography's, the copy read at most `readers` at a time and paced
    (fetch_all), and not read again where check 1 has already read it and found the bibliography's hash."""
    quoted = {q["key"]: q for q in deposit.table("quotations")}
    known = {r["key"]: r["result"] for r in checked.rows} if checked is not None else {}
    hashed = {}  # each copy check 1 read and compared, with the hash it found there
    for r in (checked.rows if checked is not None else []):
        if r["copy"] and r["result"] in (PASSES, "its verbatim text is not in the copy",
                                         "the copy is a PDF whose text could not be read"):
            hashed[r["copy"]] = quoted.get(r["key"], {}).get("hash", "")
    for row in rows:
        if row.get("quotation") in quoted:
            if row["quotation"] not in known:
                known[row["quotation"]] = check_quotations(deposit, key=row["quotation"], fetch=fetch).rows[0]["result"]
            row["check"] = known[row["quotation"]]
    own = [row for row in rows if "check" not in row and row["found in"].startswith("the paper")]
    copies = fetch_all([row["archive"] for row in own if row["archive"] and hashed.get(row["archive"]) !=
                        deposit.sources.get(row["source"], {}).get("hash")], fetch, readers)
    for row in own:
        entry = deposit.sources.get(row["source"], {})
        body = b"" if hashed.get(row["archive"]) == entry.get("hash") else copies.get(row["archive"])
        found = ("a closed work: no copy a reader can fetch" if not row["archive"] and access(entry) == "closed" else
                 "no archived copy recorded" if not row["archive"] else
                 "no hash recorded for the archived copy" if not entry.get("hash") else
                 f"the copy could not be fetched: {body}" if not isinstance(body, bytes) else
                 "the archived copy's hash is not the one recorded" if body and sha256(body) != entry["hash"] else "")
        row["check"] = found or (PARAPHRASE_CHECK if row["use"] == "paraphrase" else PASSES)


def trace(phrase: str, deposit: Deposit | None = None, fetch=fetch, run_check: bool = True,
          checked: Result | None = None, readers: int = READERS) -> Result:
    """Any number or phrase of the paper traced to the text behind it: each sentence that prints it, traced to its
    source, and to each entry behind it (behind) with the entry's locator and archived copy, or, for a paraphrase, to
    its source's archived copy; each quotation that matches it, with its source, locator and archived copy; each
    computed number it names; and, with `run_check`, each one's check (an entry's, check 1's, read from `checked`
    where it is given; a source's copy's, its hash)."""
    deposit = deposit or load()
    wanted = even(phrase).lower()
    quoted = {q["key"]: q for q in deposit.table("quotations")}
    out = []
    for u in deposit.table("uses"):
        if wanted and wanted in even(u["sentence"]).lower():
            out += _sentence_rows(u, deposit)
    for q in quoted.values():
        if wanted and any(wanted in even(q[c]).lower() for c in ("printed", "verbatim")):
            out.append({"found in": "record/quotations.csv", "text": q["printed"] or q["verbatim"],
                        "source": q["source"], "locator": q["locator"], "archive": q["archive"], "quotation": q["key"]})
    for key, value in numbers(deposit).items():
        if wanted and wanted in (key.lower(), str(value).lower()):
            out.append({"found in": "out/numbers.json", "text": f"{key} = {value}", "source": "computed by rationed.py"})
    if not out:
        return Result(f"nothing in the deposit matches {phrase!r}")
    if run_check:
        _checked(out, deposit, fetch, checked, readers)
    return Result(f"{len(out)} matches for {phrase!r}", out)


def trace_sentences(deposit: Deposit | None = None, checked: Result | None = None, fetch=fetch,
                    readers: int = READERS) -> Result:
    """Every sentence of the paper that cites a source (record/uses.csv), each traced as trace() traces it, to its
    source, its locator, its archived copy and its check; check 1 run once for them all where `checked` is not
    given."""
    deposit = deposit or load()
    uses = deposit.table("uses")
    if not uses:
        return Result("record/uses.csv is empty: no sentence to trace")
    rows = [r for u in uses for r in _sentence_rows(u, deposit)]
    _checked(rows, deposit, fetch, checked or check_quotations(deposit, fetch=fetch, readers=readers), readers)
    passing = sum(1 for r in rows if r["check"] in (PASSES, PARAPHRASE_CHECK))
    reported = sum(1 for r in rows if r["check"] in (CLOSED_COPY, OPEN_ABSTRACT))
    failed = len(rows) - passing - reported
    return Result(f"{len({u['sentence'] for u in uses})} sentences citing {len({u['source'] for u in uses})} sources "
                  f"traced, each to its source, locator, archived copy and check: {len(rows)} rows, {passing} passing"
                  + (f", {reported} reported" if reported else "") + (f", {failed} findings" if failed else
                                                                       ", none a finding"), rows)


def main(argv: list) -> int:
    """The command line: `check` or `rebuild`, as the module's docstring gives them."""
    if argv == ["rebuild"]:
        print(rebuild())
        return 0
    if argv in (["check"], ["check", "--offline"]):
        result = check(offline=argv[1:] == ["--offline"])
        print(result)
        print(result.says)
        return 1 if any(part.failures for part in result.parts.values()) else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
