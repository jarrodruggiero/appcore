# House style

For appcore and for every application built on its shell. Ordinary Python,
`ruff`-clean, 100 columns at the most. What is unusual is what it expects from
comments, and from words on a page.

## Comments carry the why

Don't restate the code. Explain the decision it can't show:

```python
# BAD: says nothing the line doesn't
# increment the counter
count += 1

# GOOD: the reason is not in the code
# Commit per item. SQLite allows one writer, and this loop spends most of its
# time on network calls: holding the lock across them all blocks every page.
session.commit()
```

**If somebody could reasonably change this line and be wrong, say why.** If the
code is obvious, say nothing. Two or three lines: one that runs to a paragraph is
a decision, and belongs in `decisions.md` with a number to point at.

A module's docstring says what it is for and what was rejected. A test's says
**what would be broken if it did not exist**: "Tests the balance guard" is noise.

## Naming

- Functions say what they answer: `balance_after`, `session_expired`.
- Booleans read as claims: `is_enabled`, `can_write`.
- A slightly long name over an abbreviation.

## Words on a page

Written the way you would say it, and an error says what to do next:

> That change would leave ALPHA at −50 units from 2024-03-10. Edit or delete that
> sell first.

### How much to say

> **One line at the control. Detail behind a `(?)` or a linked guide. Nothing at
> all for things people already understand.**

The reader chose to run this themselves. They know what two-factor
authentication is. Four habits to cut:

| Habit | Before | After |
| --- | --- | --- |
| Explaining a common idea | "Two-factor authentication adds a second step when you sign in, using a code from an app on your phone…" | "This can be enabled later in account settings." |
| Describing a refusal in advance | "The whole timeline is checked when you save, so a change that would leave…" | *(nothing: the refusal says it, when it happens)* |
| Restating the obvious | "Delete this. Removes it." | *(nothing: the button says Delete)* |
| Narrating a form | "The name fills in from the ticker." | *(nothing: it visibly does)* |

Say it once. A notice above a list doesn't need repeating beside every row.

Where something does need explaining, `_tip.html` is the `(?)`. Its text can hold
a link, and can be selected, which a `title` attribute's cannot:

```jinja
{% set tip %}
<p class="tipline">One line, and a <a href="{{ docs_url }}/guides/x/">link</a>.</p>
{% endset %}
{% with body = tip, label = "What this means" %}{% include "_tip.html" %}{% endwith %}
```

**Before a pull request that touches a page,** list every string it adds or
changes, check each against the table, and put the list in the pull request, so
that the wording can be reviewed without opening every page.

## Controls

- **Primary is the one committing action of a form.** `.secondary` is everything
  else: cancel, back, opening another tool. `.danger` destroys data.
- **A link that acts is drawn as a button**: `<a class="button secondary small"
  href="…">Edit</a>`. Never a `<button>` inside an `<a>`, which is two tab stops
  and invalid.
- **A page's actions go top right**, in a `.pagehead` with `.headactions`, the
  primary one last.
- **A dialog is for something you do without leaving the page.** It includes the
  same template its own page renders, so the two can't drift, and that page is
  what works without scripting and where a refused form lands.
- **A destructive action asks, and the question says what survives**: "Delete this
  plan? Transactions you have recorded are kept."
- **Somebody who may only look is offered nothing they would be refused.** Not
  even greyed out.

## Colour

- Never carry meaning in hue alone: a gain carries ▲ as well, a status a word.
- A QR code always gets a white background. It is read by a camera.
- Check any colour that tells two things apart against red-green colour
  blindness, with a tool rather than by eye.

## Figures

- **Never invent one.** A blank is a question; a made-up number is a wrong answer
  that a spreadsheet will add up. Leave it out and name what is missing.
- **Compute, don't store.** A total that is kept is a total that can disagree.
- Rounded parts sum to the whole.
- Refuse with a reason, where the reason is known. Let one bad item fail without
  ending the batch, and say which one it was.
