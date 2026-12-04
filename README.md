# A shortage called a standard: the dated record, quotation checks and counter-case search

[![Open in Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/davidtswanson903/a-shortage-called-a-standard/blob/v0.1.0/rationed.ipynb)

**What it is.** The reproducibility package for the paper "A shortage called a standard: scholarly publishing's answer to AI-assisted submissions": the dated record of the policies, every quotation and number the paper takes from a source with a check against an archived copy (or, for a quotation verified from a closed copy, a mark saying so), the counter-case search from its list of venues to the summary the paper reports, and a notebook that opens in Colab and reruns each check. It builds alone and depends on no other repository.

**What it holds.** The dated record, one row per policy, with what each rule reads, the reason the venue gave and the rows of the test it answers. Every quotation, number and attribution the paper takes from a source, with the source's sentence around it, its locator, a link to an archived copy and a hash of that copy, or, for a quotation verified from a closed copy, a mark saying so. Every sentence of the paper that cites a source, with the use it makes of it. The bibliography, each web source with its archived copy. Table 1, the test's seven rows with what integrity and capacity each predict and what is on record. The counter-case search: its list of venues with the criterion for each, its queries to OpenAlex and Crossref, the raw records returned with each abstract replaced by its hash, each result's screening with its reason, and each kept response coded on each row of the test.

**Notebook.** It runs top to bottom on a free Colab runtime; only the cells that read OpenAlex need a key, the reader's own, kept in Colab's secrets, and without one they say how to get it while the rest runs with no account. It loads the record and draws Figure 1, draws Table 1 with its numbers filled in from the quotations, and runs the match check on every quotation, number and attribution. It lists every sentence that cites each source beside its archived copy. It replays the search, sets out its screen rule by rule with the records each rule excluded, and computes the summary the paper reports. It shows every response's codes beside the words they rest on, with their check, and draws responses for a reader to code and compare with the paper's codes. It regenerates every output against the release's hashes, and traces any number or phrase in the paper, or every sentence that cites a source, to its row, source, locator, archived copy and check.

**What it is not.** It holds no manuscript source and no copy of anyone's page: each web source is a link to an archived copy with its hash, and each quotation is short, with the sentence around it.

**Check.** Open `rationed.ipynb` in Colab from the badge in the README, or run it locally after installing `requirements.txt`. The notebook prints the commit and the package versions, and its rebuild step compares each output with `out/hashes.txt`.

**Relation.** It supplements the paper, whose Data availability statement cites this archive, and each record carries the other's DOI in its related works.

## A shortage called a standard: scholarly publishing's answer to AI-assisted submissions

**Question.** Why did scholarly publishing answer the surge of AI-assisted submissions with the rules it chose, and who bears their cost? Between October 2025 and October 2026, arXiv required prior peer review for computer-science surveys and position papers, tightened endorsement in every section, required full English versions and capped each submitter at two submissions a calendar month. SocArXiv paused submissions on AI topics, and journals leaned on desk rejection, disclosure rules and AI detectors. The rules are presented as defences of research integrity.

**Test.** Two premises could account for the rules. Under integrity, they exist to keep unsound or dishonest work out of the record; under capacity, a venue can afford less reading than its submissions ask for. Both would run cheap checks for defects, so the test drops each premise in turn and asks which one the rules need beyond those checks. Each policy is read against what either premise predicts on seven rows: what a rule reads, where it applies, who passes, how it is enforced, whom it falls on, what a rejection says and what it costs the venue.

**Results.** (1) Beyond their cheap checks, the policies in the record match the capacity column on what a rule reads and what it costs the venue, and the exceptions are partial: they read signals cheaper than claims, such as standing, volume, language and disclosure, and none reads what a paper claims: the nearest, arXiv's ban on submissions plainly unchecked, is a rule on a defect in the content, found by its cheapest tells. (2) Their cost falls on the authors those signals misread: newcomers without endorsers, independent scholars, writers in a second language and authors who disclose. A quasi-experimental study estimates that arXiv's January 2026 endorsement change cut the arrival of new authors by about 13 per cent. (3) Most of the undisclosed use on record is insiders': at least 13.5 per cent of 2024 PubMed abstracts were processed with a large language model, and at ICLR 2026 an estimated 21 per cent of reviews were fully generated, against several hundred of 19,490 submissions. (4) Disclosure rules are common and rarely met, with 76 of some 75,000 papers disclosing AI use, and detectors flag about 61 per cent of essays by non-native writers as generated; both ration attention by provenance rather than check soundness. (5) Statistical discrimination explains why the screens' errors land on these groups rather than at random, the Matthew effect why standing bends how work is judged once it decides what is read, and boundary-work why the word integrity is kept for a line drawn by capacity, and decoupling how a venue that rations stays legitimate by calling the result a standard. (6) Integrity, taken at its word, would ask of a journal's decision what journals ask of authors: whether the paper was read, on what signal it left the queue, and whether capacity decided. A desk letter that cites novelty after minutes of reading makes the kind of unsupported claim integrity rules charge to authors. (7) The remedy that does not ration by standing is cheaper verification: claims that arrive with checks whose coverage is stated, and accountability that rests on verified identity rather than affiliation. As a check on the argument, a reproducible search for counter-cases, over the large preprint servers, the largest publishers and the main machine-learning conferences, codes each response on each row of the test.

**What it is not.** It concerns the shape of the policies and the account academia gives of them, both on record, not the motives of those who wrote them, and those who adopt the rules may sincerely believe they protect integrity. It does not deny that cheap checks catch real defects or that the integrity problem is real. It asks academia to keep caring about integrity and to stop calling a shortage a standard.

**Table of contents.**

- Introduction: arXiv's submission cap and endorsement rules; why the policies take their shape, who bears the cost, and what integrity would ask of journals.
- Analytical perspectives: boundary-work; statistical discrimination; the Matthew effect; the verification bottleneck; decoupling; nearest works.
- Sources and approach.
- The test: integrity and capacity on seven rows (Table 1).
- The record: names; arXiv; SocArXiv; journals; desk letters; disclosure and detection; use by insiders; standing (Figure 1).
- Readings the record contradicts: six readings, each met by the concept that answers it.
- What would count against the claim: the counter-case search and three partial cases.
- What integrity would entail: decisions that state their basis.
- Cheaper verification: checks with stated coverage; claims as units; identity rather than standing.
- A hypothesis about cause, with two tests; conclusion.
- End matter: use of AI, competing interests, data availability, contributions, funding.

**Terms.** Screen: what decides what gets read. Capacity: the reading a venue can afford. Rationing: allotting that reading by a signal cheaper than reading. Integrity premise: the rules exist to keep unsound or dishonest work out of the record. Capacity premise: a venue can afford less reading than its submissions ask for. Cheap checks: checks for defects that either premise would run, such as detectors. Boundary-work, statistical discrimination, the Matthew effect, the verification bottleneck and decoupling: the five concepts the analysis uses, after Gieryn, Phelps and Arrow, Merton, Achim, and Meyer and Rowan.

## Abstract

Faced with a surge of submissions assisted by artificial intelligence, scholarly publishing has adopted rules that have the shape of a response to a verification bottleneck, whatever they are called. A test sets aside the cheap checks for defects that integrity and a shortage of readers would both run, and asks what each premise predicts beyond those checks. Integrity would read claims wherever breaches lie, while a shortage would ration reading by standing, volume and language, and the policies announced from October 2025 to October 2026, from arXiv's endorsement gate and monthly cap to SocArXiv's pause and the journals' desk rejections, have the second shape. Their cost falls on the authors those signals misread, newcomers, independent scholars and second-language writers among them, while the undisclosed use on record sits in admitted papers and reviews, beyond the screens' reach. Called a standard, the shortage stops being something to fix, and a desk letter that cites novelty after minutes of reading makes the kind of unsupported claim integrity rules charge to authors. Integrity, taken at its word, would ask journals to state the basis of their decisions, and ask for checking cheap enough for a venue to read claims rather than senders.

## DOI

This archive: https://doi.org/10.5281/zenodo.24825537. The paper: https://doi.org/10.5281/zenodo.24828356.

## Figure 1

![Figure 1. The dated record, October 2025 to October 2026, one lane per venue: each policy with what it reads, as I code it, and its reason, paraphrasing the venue. Partial counter-cases stand apart below, earlier and undated items at the edges; the January 2025 item is journals' disclosure policies as @he-bu.journal-ai-policies collected them.](out/figure-1.svg)

## The files

Every file of the deposit, what it holds and the sections of the notebook that read it. The tables are plain CSV, one row per item, each column named for its contents; everything under `out/` is written by `rationed.py` and never edited by hand.

| File | What it holds | Sections that read it |
| --- | --- | --- |
| `README.md` | This guide, the deposit's and the paper's descriptions, the abstract and Figure 1. | — |
| `rationed.ipynb` | The notebook: every check and output of the deposit rerun from the tables, in nine sections, kept with the outputs of its last run, so it reads as a report before it is rerun. | — |
| `rationed.py` | The one module: every function the notebook calls, to load the tables, check the quotations against their archived copies, draw Table 1 and Figure 1, replay the search and its screen, show the coding, rebuild the outputs and trace a phrase of the paper. | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| `requirements.txt` | The one package the module needs beside Python's standard library, pinned (pypdf, to read a copy that is a PDF). | 1 |
| `LICENSE` | The code's licence, the MIT License. | — |
| `LICENSE-data` | The data's licence, Creative Commons Attribution 4.0 International. | — |
| `.zenodo.json` | The archive's description on Zenodo, read by Zenodo when the release is archived. | — |
| `record/policies.csv` | The dated record, one row per policy, with what each rule reads, the reason the venue gave and the rows of the test it answers. | 2, 3, 5, 8 |
| `record/predictions.csv` | Table 1, the rows of the test with what each premise predicts and what is on record, its numbers written as quotation keys. | 3, 6, 7, 8 |
| `record/quotations.csv` | Every quotation, number and attribution the paper takes from a source, and every quotation a code rests on, each with the source's sentence around it, its locator, its archived copy and the copy's hash. | 2, 3, 4, 5, 7, 8, 9 |
| `record/templates.csv` | A sample of current desk-letter templates, each coded for what it names, with the quotation each code rests on. | 5, 7, 8 |
| `record/uses.csv` | Every sentence of the paper that cites a source, with the use it makes of it and the row of the test it bears on. | 5, 9 |
| `record/sources.bib` | The bibliography, each web source with its archived copy and the copy's hash, each entry marked open or closed. | 2, 4, 5, 7, 9 |
| `search/venues.csv` | The venues searched, each with the criterion that put it on the list. | 6 |
| `search/queries.csv` | Each query, its service, its string and its filters. | 6 |
| `search/results.jsonl` | The records each query returned, one a line as the service returned it, its abstract replaced by the abstract's hash. | 6, 8 |
| `search/screen.csv` | Each record, and each venue page or report read by hand, kept or excluded, with its reason. | 6 |
| `search/codes.csv` | Each kept response's code on each row of the test, with the quotation it rests on. | 5, 6, 7, 8 |
| `search/reasons.csv` | Each kept response's stated reasons, coded for the kind of reason they name, with the quotation each rests on. | 5, 7, 8 |
| `out/figure-1.svg` | Figure 1, the dated record as a timeline, as SVG. | 8 |
| `out/figure-1.pdf` | Figure 1 as a one-page PDF. | 8 |
| `out/table-1.csv` | Table 1 with its numbers filled in. | 8 |
| `out/summary.csv` | The search's summary, the share of responses given each code on each row of the test. | 8 |
| `out/numbers.json` | Every number the module computes for the paper, by key. | 8 |
| `out/hashes.txt` | Each output's SHA-256, as sha256sum writes it, so `sha256sum -c hashes.txt` in `out/` checks them too. | 8 |

The notebook's sections: 1. Open; 2. The record; 3. The test; 4. Quotations, numbers and attributions; 5. Citations; 6. The search; 7. Coding by hand; 8. Rebuild; 9. Trace.

**An OpenAlex key.** Only the optional live rerun in section 6 reads OpenAlex, which needs an API key, free with an account: make an account at openalex.org and copy the API key from your account's settings page. In Colab, open Secrets (the key icon in the left bar), add a secret named `OPENALEX_API_KEY` with the key as its value and give the notebook access to it; elsewhere, set the environment variable `OPENALEX_API_KEY`. The key goes in a request's header, never in its address, and the notebook never prints it. The Wayback Machine and Crossref need no account, and the rest of the notebook runs without one.

**Outside Colab.** To run it outside Colab, install the pinned package (`pip install -r requirements.txt`) and open `rationed.ipynb` in Jupyter, or run the checks from the command line: `python rationed.py check` runs the five checks, reading every archived copy; `python rationed.py check --offline`, the two that need no network; and `python rationed.py rebuild` writes `out/` again.

**Licences.** The code, `rationed.py` and the notebook, is under the MIT License (`LICENSE`); the data, the files under `record/`, `search/` and `out/`, are under Creative Commons Attribution 4.0 International (`LICENSE-data`). The quotations, with the sources' sentences around them, stay their authors'.
