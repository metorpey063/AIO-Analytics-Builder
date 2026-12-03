# /customer-qa — Answer a customer's questions on one branded page

Turn a customer's questions (objections, migration worries, evaluation questions, an RFP section) into one
branded, clickable page: each question is a card that opens to the answer, a side-by-side comparison and
optional mini charts. Output: a standalone HTML file anyone can open (no login, works offline) and,
optionally, the same page as a Tableau Cloud data app to present in Tableau.

Claude does the research and the writing; `customer_qa.py` does the brand extraction, the checks and every
output. **Never hand-write the HTML, the dataset or the data app.**

SEs who use only the Web UI run the same thing on the **Customer Q&A** page (homepage card, `/customer-qa`),
where `python3 customer_qa.py draft` does Steps 3–4 with AIO's own Claude call (research restricted to
help.tableau.com / help.salesforce.com). In Claude Code, follow the steps below; `draft` is also there if the SE
wants AIO to write the first version (`--feedback "…"` revises it).

---

## Step 1 — Company and brand

Ask for the company name and website (or find the website). Then:

```bash
python3 customer_qa.py brand --slug <slug> --company "<Company>" --url <https://...>
```

`<slug>` is lowercase with underscores (e.g. `roadsafe_cloud_qa`). It prints the primary color (from the logo
when it has one), a palette, fonts and the logo file it saved. **Show the logo** (Read
`demos/<slug>/data_app_logo.*`) and the color, and confirm with buttons (AskUserQuestion): use it / pick
another color from the palette / the SE gives one. The SE can also drop their own logo in the folder as
`data_app_logo.png`. Web fonts don't load inside Tableau, so the font stack ends with system fonts.

## Step 2 — The questions

Ask the SE to paste the questions, describe them, or give a file (call transcript, email, doc, PDF). Read the
file yourself. From a transcript, pull out the questions the customer actually raised, in their own terms.
List them back (numbered, one line each) and confirm before researching. 3–8 questions present best.

Also ask (buttons):
- **Comparison** shown in each card: e.g. Tableau Server vs Tableau Cloud, Competitor vs Tableau, Today vs
  With Tableau, or none.
- **Names to keep off the page:** the people in the transcript (the page usually goes back to them).
  These go in `exclude_names`, and the check fails on any of them.
- **Destination:** HTML file only, or also a Tableau Cloud data app (which connection and project).

## Step 3 — Research the answers

Answer from official, current sources (help.tableau.com / docs.salesforce.com, Salesforce Help, Trust,
product pages) with WebFetch, and note each source per question. Check claims made on the call, by the
customer or by Salesforce people, against the docs instead of repeating them. Put the date checked in
`checked`. If something can't be confirmed, leave it out or say so in the card's `note`, and tell the SE.

## Step 4 — Write the spec

Write `demos/<slug>/<slug>_qa.json`:

```json
{
  "company": "Roadsafe",
  "title": "Roadsafe: Moving to Tableau Cloud",
  "subtitle": "Five questions from the Roadsafe team, answered from Tableau Cloud's published documentation (checked Dec 3, 2026). Click a question to open it.",
  "headline": "Five questions, and what Tableau Cloud takes off Roadsafe's plate",
  "intro": "Each card shows how it works on Tableau Server today, what changes on Tableau Cloud, and what it means for Roadsafe.",
  "checked": "2026-12-03",
  "theme": "dark",
  "exclude_names": ["<people from the transcript>"],
  "block_labels": ["On Tableau Server today", "What changes on Tableau Cloud", "What it means for Roadsafe"],
  "compare": {"left": "Tableau Server", "right": "Tableau Cloud"},
  "questions": [
    {
      "id": "Q1",
      "question": "Can we still build our own admin reporting without the Postgres repository?",
      "context": "Repository access exists so Roadsafe can answer its own admin questions: who uses what, and how often.",
      "badge": "Built in",
      "tone": "good",
      "blocks": ["<how it works today>", "<what changes>", "<what it means for the customer>"],
      "checklist": [
        {"item": "Build your own admin workbooks in Desktop", "left": "Yes: on the repository",
         "right": "Yes: on 9 Admin Insights data sources", "source": "help.tableau.com: Admin Insights"}
      ],
      "charts": [
        {"title": "Site storage (TB)", "label": "Enterprise", "value": 5, "display": "5 TB", "source": "..."}
      ],
      "note": "<edition or licensing caveat>",
      "sources": ["https://help.tableau.com/..."]
    }
  ]
}
```

- `block_labels`: 1–3 panels per card; every question has the same number of `blocks`. The last panel is
  highlighted.
- `checklist` cells start with **Yes:** / **No:** / **Partly:** (✓ / ✕ / ◐ marks). `charts` are optional:
  one mini bar chart per `title`, `display` is the text shown instead of the number.
- `tone`: `good` (green), `warn` (amber), `bad` (red), `flat`. `theme`: `dark` (presentation look) or `light`.
- `brand` is optional: leave it out to use Step 1's result, or set `{"primary", "font_stack"}`.

**Writing rules** (from SE feedback; `check` enforces the first three):
1. **No people's names** on the page. Write questions as "we" questions from the customer's team, and the
   `context` line as why it matters to the business, not a quote from someone.
2. **Badges are outcomes, never grades.** "Built in", "Covered", "Handled for you", "Managed for you",
   "Yours to keep". Never "Partly true", "Valid", "Myth".
3. **No offers of work** (no "we'll build…", workshops, calls, side-by-side rebuilds) unless the SE asks for
   them (`allow_offers: true`). The page answers the question and moves on: it should speed a decision up,
   not add a step.
4. **Show why the worry goes away.** Name what the control or habit protected ("rollbacks fixed version
   mismatches"), then show what changes so it's no longer needed. Lead with what the customer gains.
5. **Stay honest where it matters.** Keep real limits in the checklist or the `note` (e.g. "Raw SQL on the
   backend tables: No"). The customer will check, and a page that admits the trade-off is believed.
6. Short: a question under 120 characters, a panel under ~90 words. Plain words, real numbers with a source.

## Step 5 — Check and build

```bash
python3 customer_qa.py check --slug <slug>        # errors stop a build; fix or justify every warning
python3 customer_qa.py build --slug <slug>        # HTML + picture
python3 customer_qa.py build --slug <slug> --profile <tableau connection> --project <project LUID>   # + Tableau Cloud
```

Projects: `python3 -m dataapps cloud sources --profile <key>`. Show the SE the picture (Read
`demos/<slug>/<slug>_qa.png`, and `<slug>_data_app.png` for Cloud) and the HTML path. The Cloud build refuses
to overwrite a datasource or workbook of the same name it didn't create, and needs the site's Settings →
Packages → Allow Packages.

## Step 6 — Revise or remove

Edit the spec and run `check` and `build` again (the Cloud app is republished in place).
`python3 customer_qa.py remove --slug <slug>` deletes only the workbook and datasource this build published.
