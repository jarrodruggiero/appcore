## What this changes

<!-- One or two sentences. What is different after this is merged? -->

## Why

<!-- The reason, especially if it is not obvious from the diff. If it fixes
     something that went wrong, say what went wrong. -->

## Always

- [ ] **The test was written first**, and I watched it fail on its assertion
      before writing the code
- [ ] I then **broke the change on purpose** and watched the same test go red.
      Which mutation? _(one line — "removed the X check and test_Y failed")_
- [ ] Tests pass on SQLite and on **Postgres** — see `docs/contributing/index.md`
- [ ] `ruff check app tests` is clean
- [ ] Non-obvious decisions carry a comment saying *why*, not what
- [ ] **No personal data.** Invented names and figures only, in tests,
      screenshots and examples too

## If this touches…

<!-- Delete the lines that do not apply. -->

- [ ] **A route or a form field** — `pytest tests -m hostile` passes
- [ ] **A template or a stylesheet** — `pytest tests -m visual` passes, and I
      looked at the page
- [ ] **A migration** — run against a *populated* database
- [ ] **A figure** — one that cannot be worked out comes out **blank**, and the
      page says what is missing
- [ ] **A config key** — documented in `config.yaml` with its default commented
      out
- [ ] **User-facing text** — says what to do next, not just what went wrong

## Discussed first?

Please open an issue before a large change to the **data model**, **tenancy**,
**sign-in**, or **how a figure is worked out**: those are the parts where a
well-meaning change can be quietly wrong.

## Anything else

<!-- Trade-offs you made, things you were unsure about, things you would like a
     second opinion on. -->
