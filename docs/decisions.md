# Decisions

Choices that look wrong until you know why. Referenced from the code by number;
add to the end and never renumber.

**1. `appcore` is a separate repository, pinned by revision.** It was vendored
into each application while it was a config loader and a session factory —
small, and one consumer. It grew an OIDC client, and four copies of an auth
implementation is where drift stops being untidy and starts being dangerous.

Pinned rather than published: a released version buys a release cycle for every
change, and the consumers are all in one hand. Applications move their pin
deliberately, so nothing updates by surprise.

**2. Nothing here names an application's configuration keys.** An error saying
"set `auth.oidc.client_secret`" is correct for exactly one consumer and wrong
for the rest — and it fails silently, because the sentence still reads well.
The protocol layer names the condition; the caller names the setting, being the
only one that knows what it is called. Enforced by a test that reads the source
rather than by discipline.

**3. `Identity` carries five claims and stops.** Subject, issuer, email,
verified-flag and name. Reading groups and mapping them to roles is a
materially bigger promise than authenticating somebody — it makes this library
responsible for an application's authorisation model. A consumer that wants it
can ask the provider itself.

**4. A missing `email_verified` claim means not verified.** Absence is not
consent. Treating it as true is how an address a directory was simply *told*
becomes trusted enough to match an existing account.

**5. PKCE is unconditional.** The specification makes it optional for
confidential clients. It costs one hash, removes a class of code-interception
bug, and is the only proof a public client has.

**6. The test double signs.** `FakeIdp` generates a key and produces real
tokens, verified by the code that verifies a provider's. A double that returned
claims directly would agree an unsigned token was fine, which is the single
thing these tests exist to catch.

**7. The shell is here, as an extra.** Decision 1 kept accounts, tables and
templates in the applications, and with one application that was right. The
second copied them, and by the third the choice was between a fourth copy of a
lockout and one shared one. It is a package of its own that nothing else here
imports, and it declares its tables into the application's metadata rather than
owning any, so an application that wants only the settings loader is not
affected by it. [`what-belongs-here.md`](what-belongs-here.md) has the line.

**8. The shell's tests ship with it.** Fixtures, repository checks and route
walks are in `appcore.shell.testing` rather than copied into each application,
for the reason in 6: copies would disagree, and a check added to one is a check
the others do not have.

**9. An application reads another through its public API, with a key.** Not
through a shared database, and not through single sign-on: the first ties their
migrations together, and the second is about people. A key is made by somebody
who can already see the figures, does no more than they can, and can be revoked
on its own.

**10. The applications' CI is here, as workflows they call.** Four copies of a
six-job pipeline would each be Dependabot's to move and nobody's to compare, and
the reasons in their comments would drift first. An application keeps four files
of about twenty lines, at the revision its `pyproject.toml` pins. The cost is that
a check's name gains a prefix, `ci / lint`, and that a private application can't
be in the matrix that runs consumers here. [`app-ci.md`](app-ci.md).

**11. What is the same in every repository is written into it, and checked.** The
alternative was a page on this repository that each application links to. But
somebody setting up a retirement planner wants its docs to say "plan", its port
and its settings, not to be sent to a library. So the scaffold writes the pages,
and a test in each application fails when they are stale. Nothing is generated
that Dependabot has to edit: the Dockerfile and the lock file stay the
application's.

**12. Asking another application is in the core; being connected to one is the
shell's.** Two of the applications had accounts and pages of their own before there
was a shell, and they read from the others too. So the request, and what is said
when it goes wrong, is `sibling`: the standard library and nothing else, given an
address and a key. Where those are kept, who may set them and what the page looks
like are the shell's, or the application's.

**13. What an application is deployed with is written here, and rendered there.**
A chart, a manifest, a template for each NAS and a file of alert rules, for each
application, is a lot of files that differ by a name and a port. Copies had already
begun to disagree. So they are templates here, written into each repository by the
scaffold like the guides (11), where somebody can read one, paste it, or run it from
a clone. Stocktake keeps its own: it has a price feed to alert on and years of people
installing from the files as they are. The check that matters is each application's
own: it renders the chart with Helm and gives the configuration in it to the
application's own settings, because a chart that passes every linter can still write
a config.yaml the application refuses to start on.

**14. A pay calculator's file is read, and its site is asked for nothing.** People work
out their pay at paycalculator.com.au, and three of the applications want what it says.
Its share link is kept on its own server, so reading one would have a household's
server ask somebody else's about their pay. The spreadsheet it makes is on their own
disk already. What is here knows how that file is laid out and no more; each
application says which boxes it fills in, and nothing is saved until somebody has
checked them. The names in the file are the site's to change, so a line that isn't
known is refused and not left out.
