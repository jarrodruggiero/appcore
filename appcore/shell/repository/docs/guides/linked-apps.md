# Linked apps

[[ app ]] can read what [[ siblings | map(attribute="name") | join(" and ") ]] already know, so you don't type
it twice.

[% for one in siblings %]
**[[ one.name ]].** [[ one.blurb ]]

[% endfor %]
## Connecting one

1. **Set its address**, once for the whole install, in **Admin → Settings** or
   `config.yaml`. It is where *this server* reaches the other app, which is not
   always the address in your browser: with both in one Compose file it is the
   service's name, such as `http://[[ siblings[0].key ]]:8000`.

    ```yaml
    links:
[% for one in siblings %]
      [[ one.key ]]: http://[[ one.key ]]:8000
[% endfor %]
    ```

2. **Make a key in the other app:** from the menu under your name, **Settings →
   API keys → Create key**, read only.
3. **Paste it** in [[ app ]], under **Admin → Linked apps**. If the key reaches more
   than one [[ siblings | map(attribute="noun") | join(" or ") ]], you are asked which to read.

## What it does then

It fetches when you connect, every six hours after that (`links.refresh_hours`),
and when somebody presses **Fetch now**. Each answer is saved with its date, so a
page never waits on another app, and never goes blank because one is down: you
see the last figures and how old they are.

It only reads. A key does no more than the person who made it can do, and it can
be revoked in the other app at any time without touching anything here.

**Disconnecting** keeps what was sent and stops updating it.

Only an administrator can set the address, because this server makes a request to
it.
