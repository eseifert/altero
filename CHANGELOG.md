# Changelog

All notable changes to altero, newest first. Versions follow
[semantic versioning](https://semver.org/); everything below 1.0.0 is
development history, tagged retroactively at the points where the server
gained a capability worth naming.

## [Unreleased]

- Mark the row under a drag that is held still while the list or tree scrolls below it.
- Drag the dividers between the panes smoothly in a large library.
- Open every page up to a second sooner in Chromium on Linux, by not looking for 248 Japanese fonts there.
- Give a tag no color but a plain one: a group member could have others' browsers fetch an address.
- List the collection picked last on a shared page, whichever answer comes first.
- Say so when an item was changed elsewhere while its rights were edited, instead of writing over it.
- Keep what is typed in a note after the notice that it was changed elsewhere.
- Keep a group's name and description as typed when another of its settings is changed.
- Show the next account in a tab nothing that was still loading when the last one signed out.
- Do not open an item or collection in another library when the library is switched while it is made.
- Keep the last words typed in a note when its page is reloaded or closed at once.
- Leave the list and a field being typed as they are when a file upload finishes.
- Keep an open child note open when something else in the library changes.
- Save a field, creator or tag still being typed when the browser's Back button closes the item.
- Keep a late answer about one item off the next one, which could be given the other's title, creators or type.
- Keep a group open when a late answer about another one arrives, which could have the wrong group deleted.
- Drop a question about deleting when another library is opened, where it would have emptied the wrong trash.
- Answer 404 for a private group to people outside it, also when they try to change or export it.
- Keep at most 5,000 unanswered sign-ins per application, which anybody can start.
- Refuse a sign-in with the old password if it is changed while it is being checked.
- Mail at most ten sign-in codes to one account in 15 minutes.
- Remember no address without an account when a password reset is asked for; many filled the memory.
- Do not show on My Publications and shared pages when the owner last read a file.
- Keep feeds and exports readable when an item holds a character XML cannot, such as U+FFFF.
- Refuse an uploaded file whose name is a path, which made every member's Zotero refuse the item.
- Read PDFs for a merge two at a time, without holding a connection, and only if the merge can go ahead.
- Accept many tags on an item, and relate, merge or compare thousands of items, without stopping the server.
- Move a collection even if others are each other's parent, which ran without end and blocked every write.
- Refuse a write if its sender lost the right to make it while the request was still arriving.
- Keep answering while uploads to a group arrive slowly: 16 at once made every other request fail after 30 seconds.
- Export a library without holding it in memory: 200 MB of indexed text took 750 MB, and stopped the server for seconds.
- Answer other requests while items are exported in the browser: long dates in 200 items held them up for 18 seconds.
- Read a date of nothing but numbers without asking 205 languages about it, which took up to 0.1 s each.
- Read, rename and link to tags whose names contain `/`, a space or `+`, as zotero.org addresses them.
- Leave a tag on notes that the key deleting it cannot see, instead of changing them unseen.
- Make a note changed to a book a top-level item, and delete items that are each other's parent.
- Refuse a write whose body names another object than its address, and accept a version written as text.
- Leave empty fields out for Zotero 7.0.20 and older, which refuse an item with a field they do not know.
- Serve the `/items/new` template of each annotation type with its own fields, as zotero.org does.
- Search collections by name with `collections?q=`, which was ignored.
- Answer other requests while a large library is written to an archive, which held them up for seconds.
- Open a new SQLite connection at once while something else is writing, instead of after five seconds.
- Give a Zotero client one key when its sign-in is approved several times at once.
- Stop reading a date after 100 characters: a long one took seconds to export or cite.
- Cite or export the first date such as “forthcoming” or “Spring 2019” after a start without a wait of seconds.
- Export the full date and the access date to RIS, and `urldate` to BibTeX and BibLaTeX, as Zotero does.
- Return an application's OAuth `state` and `nonce` whole up to 4,096 characters; they were cut at 255.
- Clear the upload panel at sign-out and stop what it was sending, so the next account does not see it.
- Keep whole groups in the duplicates view when the library changes elsewhere; some lost a row.
- Empty the search field when another library is opened, which lists it unfiltered.
- Show a citation only under the item it was made for, also when another is opened meanwhile.
- Show an item's tags even if the library's synced tag colors hold a broken entry.
- Say so when a page could not be loaded, after signing in too, and offer to load it again.
- Have Dependabot propose dependency updates weekly, once a release is three days old.
- Test again that an archive exported during a write holds one state of the library.
- Require SQLAlchemy 2.1, and update uvicorn, signxml and pypdf.
- Pin the compatibility checks to Zotero 11.0, which needs no change to the server to sync.
- Cite a magazine article dated “Spring 2019” in APA, which failed, and print “forthcoming” once instead of twice.
- Cite date ranges, approximate dates, years BCE and dates in quotation marks as Zotero 11 does.
- Render citations with citeprocx instead of citeproc-py: many times faster and much closer to Zotero's output.
- Render a style written for one language in it, as zotero.org does: French ones had English months and terms.
- Take CSL styles from citeprocx-styles: adds newer ones such as Vancouver and saves 80 MB on disk. About 100 styles print differently.
- Set the numbers of IEEE and other numbered bibliographies in a column beside the entries, as zotero.org does.
- Link whole URLs and also bare DOIs with `linkwrap`, as zotero.org does; a URL lost its closing bracket.
- Render the citations of a page of items about three times faster, with citeprocx 0.5.
- Cite `PLOS ONE` in capitals, `&amp;` as `&` and pages such as `36:1-36:15` with a dash, with citeprocx 0.6.
- Refuse to cite items with more than 64 MB of text with 413 instead of 500.
- Cite variables written in Extra, such as `original-date: 1890`, and print the title once in APA without an author.
- Fold the tree into a drawer on tablets and phones, and show an open item in the list's place on phones.
- Close an open item or the drawer with the browser's Back button on a small screen.
- Fold the tools that do not fit on a phone into one menu, and list each item there on two lines.
- Put groups, settings, administration, the color theme and Sign out in one account menu.
- Leave an item's empty fields out of its details until they are asked for.
- Show the actions of collections and tags when they are pointed at, focused or selected, instead of on every row.
- Use the same buttons, menus and confirmations, and the same words, for the same action on every screen.
- Lay a group's page out in two columns, with a member's actions in a menu.
- Keep a selected item's row marked while the pointer is on it, and mark its leading edge in right-to-left languages.
- Document that signing out ends the altero session but not the one at an OpenID Connect provider.

## [1.0.0-rc.7] — 2026-12-22

This release candidate fixes what a third review before 1.0.0 found. A note
edited in the browser could be saved over another note, or over a colleague's
change to the same one; both are fixed, and text that could not be saved is now
kept. A few small requests, some of them possible without signing in, could
hold up the server for minutes; they are now bounded. Password-reset links and
invitations end when the account or administrator behind them changes, and a
private group can no longer become public when its settings are changed twice at
once. Everybody running altero for more than themselves should upgrade.

Use Zotero 10.0.11 or later, which fixes security issues of its own.

There is no new database migration. Back up the database and attachment storage
together before following the [upgrade instructions][upgrade] all the same.

One answer differs for API clients that are not Zotero: an edit that sends the
item's stored `dateModified` back is now dated to the time of the edit, as on
zotero.org.

- Save a note left right after typing to itself, instead of over the next note opened or not at all.
- Show a conflict when somebody else changes a note while you type in it, instead of overwriting their change.
- Export long titles to BibTeX and BibLaTeX in one pass, instead of holding up the server for minutes; write small capitals.
- Refuse JSON bodies of too many values, and more than 64 KiB before sign-in: a few kilobytes could freeze the server.
- Close a streaming connection that sends a message longer than 256 KiB, which anybody could use to hold up the server.
- End unused password-reset links when the password or address of the account changes.
- Keep a group private when its settings are changed twice at once; it could end up readable by anybody.
- Withdraw a group administrator's unanswered invitations when they are removed, demoted or suspended.
- Stop invitations by user id from revealing which username an id belongs to.
- Read a note's text in one pass; one of nothing but `<` could hold up the server for minutes.
- Leave an API key given in the address out of `Link` headers and Atom feeds, as zotero.org does.
- Read the `Accept` header in one pass; a long run of spaces in it could hold up the server.
- Keep the search of a shared collection out of the text of files the link withholds.
- Ignore private tags and dates in the listing of a published item's children, as in My Publications itself.
- Limit the confirmation mail open registration sends, and keep names in it on one line of 255 characters.
- Resume an SQLite upgrade that was interrupted, instead of failing on every start from then on.
- Stop within five seconds when asked to, even while a library is open in a browser.
- Delete an account that has an unused reset link, email codes or a share link, which failed with a 500.
- Never give the id of a deleted account or group to the next one.
- Register several people at the same moment without failing one of them with a 500.
- Add `altero user reset-factors` for somebody who has lost their authenticator app and email.
- Refuse a restored archive listing more than 64 MiB of files, and read the list without holding up others.
- Write library archives as UTF-8, so one with much Chinese or Greek text is not refused when restored.
- Hold no database connection while a request body arrives or an archive is written; a few could block the server.
- Copy items to a group even if one of their attachments has been read, which failed with a 400.
- Date an edit by pyzotero and other API clients that send the old `dateModified` back, as zotero.org does.
- Open a second emailed link pasted into the same browser tab, which was ignored.
- Ignore answers in the web library that arrive after another library or item has been opened.
- Update the Python packages to releases at least three days old, with uv 0.13.17 in the container image.
- Update the web packages to releases at least three days old.
- Run the GitHub workflows on actions that use Node 24, as GitHub retires Node 20.
- Compatibility checks pin dataserver 2d4ed78; its new releases need no change here.
- Tell Zotero 11 to reread its list of blocked plugins every six hours, as it stops checking while connected.
- Answer a `tagType` too large for the database instead of failing with a 500.
- Refuse an address another account just confirmed, and a malformed passkey, properly instead of with a 500.
- Log no traceback when a client leaves in the middle of an upload.
- Keep note text that could not be saved in the browser tab, and save it when the note is next opened.
- List known limits such as SQLite's text sorting and tags containing `/` in the status page.
- Test altero on PostgreSQL 19 as well; Compose stays on 18, as a new major version needs its data moved first.
- Recommend Zotero 10.0.11 or later for its security fixes, and pin the compatibility checks to it.
- Keep the Undo button of a message readable in the dark theme while the pointer is on it.

## [1.0.0-rc.6] — 2026-12-15

This release candidate fixes what a second review before 1.0.0 found, answers
many requests as zotero.org does, and reads and writes JSON with esjson. Group
members now join only by accepting an invitation, also when added through the
API. A note can no longer make its reader's browser send requests to altero.
The owner is told of a changed email address and of every new key, passkey,
connected account and application. Several requests that could exhaust memory
or hold a library locked for minutes are now bounded.

Three sync defects are fixed. A tag deleted by a client other than the desktop
stayed on every desktop, a linked file added to a group stopped every member's
sync, and a child item filed into a collection from the browser stopped
desktop sync too.

This upgrade adds six database migrations, none of which makes clients download
anything again. One stores collection share links only as digests of their
addresses and cannot be undone: to go back, restore the backup instead of
downgrading. Back up the database and attachment storage together before
following the [upgrade instructions][upgrade]; source installations must run
`alembic upgrade head` first.

Some requests now answer differently. `POST /groups/<id>/users` invites an email
address, username or user id instead of adding the account. As on zotero.org, a
batch entry naming a key but no version, sent without
`If-Unmodified-Since-Version`, gets `428`, a `since` that is not a number gets
`400`, and full-text uploads need `Content-Type: application/json`. Password
reset, confirmation and invitation links carry their token after `#`; links
already sent keep working. Collections and saved searches list most recently
modified first. BibTeX, BibLaTeX and RIS exports follow Zotero's translators
more closely, so their text changes.

- Show the browser interface in light and dark screenshots in the guides, retaken by `npm run screenshots` before each release.
- Show altero's logo in the documentation's header and its mark as the tab icon, in place of the theme's generic book.
- Fix pyzotero attachment uploads by sending the `key` form field that it requires. Reported by [@Dukko] in [Issue#81].
- Upgrade bibtexparser to 2.1, which pyzotero also needs; BibTeX and BibLaTeX exports are unchanged.
- Keep name particles such as "van den" whole and expand shortened page ranges in bibliographies, with citeproc-py 0.13.2.
- Allow deleting several items, collections or saved searches without `If-Unmodified-Since-Version`, as zotero.org does.
- Check pyzotero against a live server in the compatibility suite; its lock raises httpx2 to 2.18.
- Tell a confirmed address when a change of address is requested and when it takes effect; a new password cancels a pending one.
- Limit confirmation emails to ten an hour per account and five a day per address, so resending cannot flood a mailbox.
- Keep password, confirmation and invitation link tokens out of access logs by carrying them after `#` and sending them in a body.
- Refuse a username that differs from another only in letter case; existing pairs keep signing in by their exact spelling.
- Stop sign-in backoff from revealing which email address belongs to which username.
- Refuse `NaN` and `Infinity` in request bodies, as zotero.org does, instead of storing values every later listing fails on.
- Remove control characters but tab and line feed from request bodies, as zotero.org does, so Atom output stays valid XML.
- Refuse more than 270 settings in one write with 413, as zotero.org does, instead of holding the library locked for minutes.
- Refuse a creator type sent as a list or an object as invalid, instead of failing the whole batch with 500.
- Store an attachment `mtime` too long for an integer as PHP casts it, instead of failing the batch with 500.
- Shorten an export's file name to what a file system can hold, so a name of emoji no longer fails the export with 500.
- Refuse a login session whose `userID` is not a user id with 400, instead of failing with 500.
- Answer an id in a path past what the database can hold with 404, instead of 500, in the browser and group rosters.
- Invite group members through `POST /groups/<id>/users` by email, username or user id; nobody joins without accepting.
- Answer an upload with `{"exists": 1}` only for bytes the caller can already read in one of its libraries; otherwise ask for them.
- Stop filtering My Publications by tags or ordering it by dates its items are served without; order by version instead.
- Store only a digest of each collection share link's token, as for invitations; existing links keep working.
- Stop collection share links made by a suspended account from working until the account is re-enabled.
- Refuse cancelling a desktop login that has already completed, with 409 as zotero.org, instead of announcing a cancellation.
- Keep an OAuth grant's collection or library confinement when the application is approved again for a request that reaches no library.
- Start connecting a sign-in service account only from a CSRF-checked request, and email a notice when one is connected.
- Warn on the desktop link page against links sent by others, and show when, from where and by what the request was made.
- Email a notice when a passkey, API key, linked Zotero client or newly approved application gains access to an account.
- Offer to remove API keys, passkeys and connections on a password change, ticked on a reset, and say in the notice what still works.
- Stop a write with a `Zotero-Write-Token` from waiting for writes to unrelated libraries on PostgreSQL.
- Create an item's new tags together: 5,000 new tags on one item take about 2 s rather than 40 s.
- Answer pages of items with many creators about four times faster, rendering them without holding up other requests.
- Limit streaming connections to 1,000 at once, and per address if configured, and share credential rechecks between connections.
- Answer `404` rather than `500` when a snapshot registered with `zipMD5` is no archive or its page cannot be read out.
- Refuse to view a snapshot whose archive lists more than 1 MiB of contents, which every view had to read in full.
- Keep a stored file that an upload is reusing from being removed as unreferenced while that upload is still finishing.
- Hold all compressed request bodies inflated at once to 512 MiB, answering `503` with `Retry-After` past it.
- Let other writes proceed while a library archive is exported, which reads one consistent snapshot instead of locking.
- Remove the attachment files a failed library restore had already stored, unless an upload has reused them since.
- Hold browser restores to 256 MiB per data file and 384 MiB for all, both configurable, and to 100 times their compressed size.
- Escape LaTeX's special characters and balance braces in BibTeX and BibLaTeX exports, as Zotero's translators do.
- Keep only inline images in a displayed note or bibliography, so showing one makes the reader's browser fetch nothing.
- Drop data attributes from a displayed note other than those Zotero's note editor writes, so a note cannot act as a drop target.
- Refuse browser-interface routes loaded as an image, stylesheet, script or media, except attachment files.
- Stop an attachment opened as a page, such as a web snapshot, from loading images or stylesheets from other sites.
- Show a shared link's files at an hour-long address of their own, so an opened page cannot pass the link on to another site.
- Have browsers check for a new interface page on every visit, so an update to the browser interface reaches them at once.
- Write a name stored as one field, such as an institution's, in braces in BibTeX and BibLaTeX, so it stays one name.
- Write BibTeX's month as a macro such as `mar` and BibLaTeX's date as one ISO `date` field, as Zotero's translators do.
- End RIS lines with CR LF and follow every record with a blank line, as Zotero's RIS translator does.
- Speed up BibTeX and BibLaTeX exports of many items whose citation keys collide, keeping the same keys.
- Add what `include` asks for to an item's JSON in name order, as upstream does, rather than in an order that varied.
- Write a group invitation's creation and expiry times alike, in whole seconds, as item timestamps are written.
- Hand a desktop login's token to its approval page after `#` and on in request bodies, so the page's requests log no token.
- Play audio and video attachments opened from the library, at an hour-long address of their own that ends with signing out.
- Use an item's own citation key, from Extra's `Citation Key:` line or its `citationKey` field, in BibTeX and BibLaTeX.
- Speed up TEI exports of many items whose ids collide, keeping the same ids.
- Write identifiers from Extra, such as `PMID:` lines, as BibTeX and BibLaTeX fields of their own, as Zotero's translators do.
- Refuse linked-file attachments in group libraries, which stop desktop sync there, as zotero.org does; browser copies skip them.
- Give every item that carried a deleted tag a new version, so other desktops learn the tag is gone, as zotero.org does.
- Refuse filing child notes and attachments into collections from the browser, which stopped desktop sync, and stop offering the drop.
- Stop advancing the library version for deletes that name only items, collections, searches, tags or settings that do not exist.
- Keep an item's `dateModified` and last editor when only its collections, relations or `inPublications` change, as zotero.org does.
- Keep who created a deleted group item when it is created again under its key, as zotero.org does.
- Delete an attachment's `lastPageIndex` page position with it, for every member of a group, as zotero.org does.
- Answer 428 for a batch entry that names a key without a version when the request sends no `If-Unmodified-Since-Version`, as zotero.org does.
- Create a collection by `PUT` or `PATCH` to a new key at version 0, as items and saved searches already were.
- Read the deprecated `order` and `newer` parameters as `sort` and `since`, as zotero.org still does.
- Accept `sort=itemKeyList`, `collectionKeyList` and `searchKeyList`, returning objects in the order they were named.
- Answer in Atom when a request gives `content` without `format`, or accepts `application/atom+xml`, as zotero.org does.
- Sort Atom feeds of items by date added unless asked otherwise, as zotero.org does.
- Sort items with an empty value last, or first when descending, and break ties by version, as zotero.org does.
- Mark trashed collections and saved searches `deleted: true` rather than `1`, as zotero.org does.
- Read dates such as `Sept 18, 2012` and `5/2/2014` into `meta.parsedDate`, as zotero.org does.
- Clear an attachment's `lastRead` when a write sets it to `null`, as zotero.org does.
- Store a `dateAdded` or `dateModified` given with a UTC offset in UTC instead of dropping the offset.
- Refuse an embedded image without a parent or an image type, or moved to another parent, as zotero.org does.
- Serve the `/items/new` template for `linkMode=embedded_image` instead of refusing it.
- Refuse an attachment `filename` that holds a directory path, as zotero.org does.
- Mark annotations that clients on schema 28 or older cannot show with `invalidProp`, so they ask to upgrade.
- Replace an attachment's full-text counts on each upload instead of keeping ones the upload left out.
- Refuse a full-text upload not sent as `Content-Type: application/json`, as zotero.org does.
- Describe and revoke an API key named in `/keys/<key>` without another credential, and answer 404 for an unknown one.
- Report a single item's, collection's, search's or setting's own version in `Last-Modified-Version`, as zotero.org does.
- Name the collection, saved search or setting in a refused version, which was always called an item.
- Refuse a version given for a setting never stored, and answer 404 before 412 when deleting a missing one.
- Report the object's version in `Last-Modified-Version` when refusing a stale write to one object with 412.
- Refuse a write to one object whose `If-Unmodified-Since-Version` and body `version` disagree, as zotero.org does.
- Accept a whole response envelope sent back in a write and write its `data`, as zotero.org does.
- Refuse a batch write that is not an array, and fail an entry that is not an object alone, as zotero.org does.
- Answer `HEAD` on the API with the headers a `GET` would carry, as zotero.org does.
- Leave annotations out of items matched by a negated `tag` or `itemType`, as zotero.org does.
- Match the `tag` parameter of item listings whatever its case, as zotero.org does.
- Choose the items of `items/tags` and similar listings by `itemQ`, `itemQMode` and `itemTag`, as zotero.org does.
- Restrict a tag listing to the names given in `tag=a || b`, as zotero.org does.
- Answer `tags/<name>` with a list of every tag of that name, manual and automatic, as zotero.org does.
- Tell the requester in `meta.isAdmin` whether they administer a group, as zotero.org does.
- Link published items to their My Publications address rather than into the library, as zotero.org does.
- Serve one published item in the `format` and with the `include` asked for, as a library item is served.
- List a published item's published children at `publications/items/<key>/children`, as zotero.org does.
- Refuse a `since` or `newer` that is not a number with 400 on every listing, as zotero.org does, instead of ignoring it.
- List collections and saved searches last modified first by default, as zotero.org does, rather than by name.
- Narrow tag listings to manual or automatic tags with `tagType`, as zotero.org does, instead of ignoring it.
- Refuse a `PUT` or `PATCH` to a missing object with 412 when it states a version, and a `PATCH` stating none with 404.
- Sort items by the date read from their date field, so `May 2, 2014` follows `2013-12-01`, as zotero.org does.
- Compatibility checks pin dataserver c767845; its storage hash fix and read-aloud header need no change here.
- Read and write JSON with esjson, a faster drop-in for Python's json module; responses and stored data are byte for byte unchanged.
- Refresh Python dependencies, among them FastAPI 0.168, uvicorn 0.57, SQLAlchemy 2.0.59, cryptography 51 and pypdf 7.4.
- Refresh the browser interface's dependencies, among them Vue 3.5.47, Vite 8.4, Tiptap 3.35.2 and DOMPurify 3.5.1.

## [1.0.0-rc.5] — 2026-12-05

This release candidate fixes what a review before 1.0.0 found. Three sync
defects could lose data without an error: a recreated item could be erased
from other clients, a competing file upload could replace another unseen, and
re-sending an unchanged object made every client sync. It also closes several
security issues, among them private data in My Publications exports, archive
and request bodies that could exhaust memory, and grants made from a borrowed
browser, and it follows zotero.org in refusing API keys in file URLs.

Use Zotero 10.0.10 or later, especially for group libraries: earlier versions
can run code or open local files from a note or item another member synced.

This upgrade adds two database migrations. One removes deletion records of
objects that exist again and gives those objects a new library version, so
clients download them once more. Back up the database and attachment storage
together before following the [upgrade instructions][upgrade]; source
installations must run `alembic upgrade head` first.

Some requests now answer differently. A file URL carrying `?key=`, or a `key`
parameter that differs from the header, gets `400`; send the
`Zotero-API-Key` header instead. A compressed file upload gets `415`.
Approving an application's access to a library, and setting up an
authenticator app, ask for the password. New OAuth applications need
`altero oauth add --device` for the device grant; existing ones keep it.

- Disambiguate citations and bibliographies as zotero.org does, such as 2020a and 2020b, with citeproc-py 0.13.
- Hide images embedded in a note from keys without note access, which zotero.org lists and lets them download.
- Compatibility checks pin Zotero 10.0.10, the release with the desktop fixes group libraries need.
- Read and hash the PDFs a merge compares before locking the library, so other syncs no longer wait for them.
- Check a SAML response's signature before using up the sign-in it names, so a forged one cannot cancel it.
- Check OAuth client secrets by SHA-256, not Argon2, so token requests cannot hold up sign-ins; older secrets are upgraded when used.
- Answer a password reset request before looking the address up or mailing, so its timing no longer shows who has an account.
- Stop streaming a library's changes to subscriptions that may no longer read it, such as a removed member or a group made private.
- Limit invitation emails to 30 an hour per inviter and five a day per address, so a group cannot be used to flood a mailbox.
- Ask for the password before setting up an authenticator app, so a borrowed browser cannot lock its owner out.
- View a zipped snapshot as the page inside it, as zotero.org does, and download it as the archive, rather than mislabelled bytes.
- Refuse renaming a tag on notes with a key that cannot read notes, rather than rewriting notes it cannot see.
- Start the consent screen from an application's current restriction, so approving it again does not widen the grant.
- Clear the open library and its links on signing out, so the next account to sign in on that tab never sees them.
- Encode the attachment key a note names its images by, so a note cannot point a reader's browser at another address.
- Log an unexpected failure of a migration from zotero.org for the operator, not only report it to the browser.
- Run PostgreSQL sessions in UTC, so digests and the upload sweep keep time on servers set to another time zone.
- Store a relation given twice once, as zotero.org does, instead of failing the whole batch with 500.
- Send group activity digests by email only to confirmed addresses, as security notices already are.
- Show a collection-confined OAuth token no parent collection outside its grant, as `/collections/top` already did.
- Leave collections nested inside a trashed subcollection out of a shared collection's tree.
- Report in an ID token's `auth_time` when the person last signed in or confirmed their identity, not when they approved.
- Let a passkey answer the second factor after a password, which always failed because no challenge was issued for it.
- Revoke a group member's collection links when they leave the group or may no longer create links.
- Allow the OAuth device grant only for applications registered with `--device`, and warn against codes sent by others.
- Ask a person to confirm their identity before approving an application's access to a library, as for an API key.
- Ask for Zotero 10.0.10 or later, which fixed desktop flaws a group member could exploit through synced notes and items.
- Stop a group member limited to their own items from deleting other members' notes and attachments with their own parent item.
- Leave private tags and dates out of My Publications in export formats such as RIS, BibTeX and CSV, as its JSON already did.
- Refuse browser-restored archives whose entries inflate far past their size, damaged entries and malformed records with 4xx, not 500.
- Hold a compressed request body, once inflated, to its route's size limit, and refuse compressed file uploads with 415.
- Release the database connection while a file upload arrives, so slow uploads cannot stall every other request.
- Accept new attachments from the web interface up to the upload limit, rather than refusing files over 8 MB.
- Refuse an API key in a file URL, and a `key` parameter differing from the header, with 400 as zotero.org now does; send the header.
- Keep the library version when a single item, collection or search is sent unchanged, as zotero.org does.
- Check `If-Match` and `If-None-Match` when registering an upload, as zotero.org does, so a competing file edit is not lost.
- Drop a recreated item, collection or search from `/deleted`, as zotero.org does, and resend those earlier releases left there.

## [1.0.0-rc.4] — 2026-11-30

This release candidate fixes security issues found in a review before 1.0.0,
among them stored cross-site scripting through attachments, redirected OAuth
authorization codes and unauthenticated denial of service. It also checks
writes as zotero.org does, so clients sending values zotero.org refuses now
receive the same `400` or `413`.

Upgrades from the previous candidate need no new database migration. Back up
the database and attachment storage together before following the
[upgrade instructions][upgrade]. The server now refuses to start on a database
not migrated to its release, so source installations must run
`alembic upgrade head` first. An `smtp://` relay on another host must offer
STARTTLS; see the [SMTP URL format](docs/email.md#smtp-url-format) to send in
clear text on purpose. Keys without group access no longer list any groups.

- Check the values of settings zotero.org knows, such as tag colours and page positions, while accepting newer settings.
- Refuse unknown collection and saved-search properties and malformed search conditions, as zotero.org does.
- Keep full text to file attachments and refuse file uploads for linked attachments, as zotero.org does.
- Check annotation type, colour, sort index, text and lengths as zotero.org does, and default a missing colour to yellow.
- Accept an attachment's `lastRead` only as an integer and only in a personal library, as zotero.org does.
- Store `accessDate` in UTC as zotero.org does, accept `CURRENT_TIMESTAMP`, and refuse values that are not dates.
- Answer `400` rather than `409` for an item naming a malformed collection or parent key, as zotero.org does.
- Refuse attachment file properties that the link mode has no use for, such as a `filename` on a link, as zotero.org does.
- Check creators as zotero.org does: both name halves or neither, no unknown properties, and `author` on any item type.
- Refuse item field values that are arrays or objects instead of storing their Python spelling.
- Trim item tag names and drop empty ones, and refuse malformed tag objects, as zotero.org does.
- Refuse item field values over 65,535 bytes and notes over 500,000 characters with `413`, as zotero.org does.
- Refuse an SSO identity confirmation when the provider reports an authentication older than five minutes.
- Read plain-text attachments of at most 50 MB into the server when merging duplicates, rather than 500 MB.
- Identify a SAML account by its NameID alone; an attribute named `subject` no longer overrides it.
- Refuse an upload whose `zipMD5` is not hexadecimal, as upstream does, instead of authorizing it.
- Address outgoing mail to exactly the one recipient, rather than whatever the `To` header splits into.
- Raise a library's version from the command line under the library's write lock, so a concurrent write is never lowered back.
- Keep the retention sweep going past a library whose trash cannot be emptied, and stop logging its results as digests.
- Hash and check passwords off the event loop, a few at a time, and refuse over-long sign-in passwords unhashed.
- Run `altero serve` as one process even when `WEB_CONCURRENCY` asks uvicorn for several.
- Link item URLs in the web interface, profiles and shared collections only when they are web or mail addresses.
- Refuse OAuth redirect URIs with schemes a browser handles itself, such as `javascript:` and `data:`.
- Mark browser cookies `Secure` for requests to an https public URL's host, even behind a proxy whose headers are not trusted.
- Refuse SAML assertions that name no audience or no recipient, as the SAML Web Browser SSO profile requires both.
- Require https for an OpenID Connect issuer and its discovered endpoints, except on the loopback interface.
- Hold creating and revoking shared collection links to a group member's permission, as for its collections.
- Leave subcollections in the trash, and their items, out of shared collection links.
- Keep collection-confined OAuth tokens from seeing, adding or removing an item's collections outside the grant.
- End streaming subscriptions whose key was deleted or account suspended, instead of announcing changes to them.
- Add a security policy describing private vulnerability reporting and supported versions.
- Copy attachment files for archive export and restore outside the library lock, so other syncs are not held up on SQLite.
- Compare a single-object delete's `If-Unmodified-Since-Version` with the object's own version, as zotero.org does.
- Refuse full-text counts and upload sizes or times too large for their columns with 400 instead of 500.
- Refuse non-numeric tag types and non-boolean `deleted` on items, and store attachment `mtime` as an integer, as zotero.org does.
- Answer a library ID that is not a number, or is out of range, with 404 instead of 500.
- Answer malformed, too deeply nested or unstorable JSON request bodies with 400 `JSON Error`, as zotero.org does, not 500.
- Refuse to start on a database that is not migrated to this release, instead of failing its requests with 500.
- Hold archives restored from the browser to the upload limit per file, and skip files no item uses.
- Hold mobile multipart uploads to one file and small form fields, and check their declared size before reading.
- Refuse streaming subscription requests of more than 50 entries or topics before looking any key up.
- List only the groups, and group members, that the credential may read, as zotero.org does.
- Let only group admins change a group's attachment-renaming settings, as zotero.org does.
- Stop a disabled OAuth application's access tokens at once, as `altero oauth disable` says, not when they expire.
- Require STARTTLS for `smtp://` relays not on the local host; add `?tls=none` to the URL to send in clear text on purpose.
- Require an invitation's emailed token to register its address on a closed instance, so nobody else can claim it first.
- Limit password guesses when confirming identity for sensitive changes, as at sign-in.
- Expire completed desktop login sessions after 30 minutes, so their token no longer reveals the issued API key.
- Serve published items without their private tags, collections, relations and dates, and count only published children.
- Keep unpublished parents and trashed items out of My Publications, including searches that match a published child.
- Move a collection's descendant to the top level when the collection is moved into it, as zotero.org does, instead of storing a loop.
- Hold an item's own tag listing to the credential's note access and collection grant, as every other item read is.
- Treat notes hidden from a credential as missing when it writes or deletes them, not only when it reads them.
- Withhold attachment `lastRead` from Zotero 7 and 8, which failed to sync it, and serve it as a number, as zotero.org does.
- Read an uploaded library archive only after the signed-in owner is checked, not before.
- Refuse request bodies larger than their route needs as they arrive, before anything is read or authenticated.
- Split `tag` and `itemType` alternatives in linear time, so a long run of spaces cannot block the server.
- Treat a citation `locale` that is not a language tag as unknown, so it cannot stall rendering for every request.
- Read gzip request bodies in linear time and refuse ones of more than 64 members, which could stall the server unauthenticated.
- Save text containing NUL characters on PostgreSQL without them, instead of failing the whole batch with 500.
- Stop bursts of API requests after a quiet minute from exhausting database connections and failing for 30 seconds.
- Require a fresh password or other proof to connect a sign-in provider, and stop counting the connection as proof.
- Refuse loopback redirect URIs carrying user information or a backslash, which sent authorization codes elsewhere.
- Serve attachments only under well-formed content types, so a crafted type cannot run an HTML file as a page.
- Refuse changing an annotation's type other than between highlight and underline, as zotero.org does.
- Refuse changing an existing attachment's link mode, as zotero.org does.
- Require a known link mode on new attachments and store it in lower case, as zotero.org does.
- Refuse API listings starting beyond 50,000 objects, as zotero.org does; sync by version instead.
- Answer 404 instead of 500 when an item or saved search is written to an invalid key.
- Document that posting item keys to a collection is unsupported and which zotero.org rate limits altero omits.
- Verify the SMTP relay's TLS certificate and host name for STARTTLS and `smtps://`; reported by [@arminbahl] ([Issue#78]).

## [1.0.0-rc.3] — 2026-11-26

This release candidate fixes reported Zotero sync failures, protects library
contents during archive restore and hardens sign-in and HTTP caching. It also
refreshes the Python and browser dependencies and container build images.

Upgrades from the previous candidate need no new database migration. Back up
the database and attachment storage together before following the
[upgrade instructions][upgrade]. If you use the bundled database, follow the
[PostgreSQL update steps](docs/deployment.md#update-postgresql-within-a-major-version)
to apply its security updates in the same maintenance window.

- Refresh Python and Node container bases on image builds and use uv 0.13.10 for its archive validation fix.
- Update browser dependencies, including Vue, Tiptap, DOMPurify, Playwright, and IBM Plex Sans 2.
- Update Python dependencies, including FastAPI, SQLAlchemy, HTTPX2, and the documentation and development tools.
- Clarify how to connect existing accounts to a sign-in provider before enabling SSO-only mode, requested by [@fullnamehere] ([Issue#77]).
- Clarify archive recovery, OAuth inputs, cache behavior, desktop setup and SQLite concurrency in the guides.
- Default dynamic responses to no-store so HTTP caches cannot reuse account or library data across callers.
- Reject archive restores with missing, unreadable or incorrectly shaped JSON data files before replacing library contents.
- Stop legacy attachment migration when a digest path holds different bytes, preserving both files for recovery.
- Restrict precompressed interface assets to GET and HEAD, matching the method checks for ordinary assets.
- Handle opaque HTTP header values and refuse non-ASCII browser CSRF tokens without raising server errors.
- Reject malformed PKCE challenges and verifiers with OAuth errors during authorization and token exchange.
- Keep concurrent authenticator setups from replacing a confirmed factor or confirming the wrong secret. Reject non-ASCII codes cleanly.
- Document trusting a private certificate authority for OpenID Connect providers; requested by [@fullnamehere] ([Issue#77]).
- Name single sign-on accounts after an address claim's local part, not the address without its `@`; reported by [@arminbahl] ([Issue#76]).
- Refuse creator names over 255 characters per item, as zotero.org does, instead of failing PostgreSQL syncs; reported by [@calummoses] ([Issue#75]).
- Refuse over-long tags, collection names and saved-search names or conditions per object, as zotero.org does, instead of failing PostgreSQL syncs.
- Refuse relation types over 64 characters and relation values over 255 per object instead of failing PostgreSQL syncs.
- Fix PostgreSQL group-library uploads of items titled over 500 characters, which failed while recording group activity.
- Refuse file uploads declaring over-long filenames, content types or charsets with 400 instead of failing on PostgreSQL.
- Refuse archive restores whose values are too long for PostgreSQL by naming the value, instead of failing with a database error.
- Refuse group URLs over 255 characters with 400 instead of failing on PostgreSQL.
- Fit over-long single sign-on names and addresses, and refuse over-long subjects, instead of failing PostgreSQL sign-ins.
- Answer `since` and `start` values past any version or listing as upstream does, instead of failing with a database error.
- Refuse `settings?since` values that are not numbers with 400, and library versions PostgreSQL cannot store.
- Combine many `tag` and `itemType` terms into one filter, fixing SQLite 500s and minutes of PostgreSQL query planning.
- Answer quick searches of over 50,000 bytes or a thousand words on SQLite instead of failing with a 500.

## [1.0.0-rc.2] — 2026-11-17

The second release candidate fixes reported desktop sync and PostgreSQL import
failures, hardens single sign-on and browser migration, and completes registration
translations. Feature work remains frozen for 1.0.0.

Back up the database and attachment storage together before applying the
[upgrade instructions][upgrade]. This release runs database migrations for the
OIDC email-verification option and long item sort values. Trusting an OIDC
provider's email verification is opt-in; see
[provider settings](docs/administration.md#provider-recipes).
Browser migration accepts only zotero.org as its source.

- Fix PostgreSQL imports and writes of long titles and dates without truncation; reported by [@stratust] ([Issue#73]).
- Preserve theme-menu keyboard navigation when its opening event arrives late; reported by [@eseifert] ([CI#43721863040]).
- Accept higher object versions after unchanged desktop uploads; reported by [@ai-ag2026] ([Issue#72]).
- Let trusted OIDC providers confirm matching email addresses. Reported by [@arminbahl] in [Issue#70].
- Refresh Python, web and compatibility-parser dependencies; retain compatible SQLAlchemy, BibTeX writer and TypeScript release lines.
- Bind OIDC and SAML responses to the initiating browser to prevent sign-in CSRF and cross-browser account linking.
- Add a pinned zizmor CI check to prevent GitHub Actions security regressions.
- Disable dependency-cache restoration in the privileged documentation publishing job.
- Pass workflow outputs through quoted environment variables instead of interpolating them into shell code.
- Stop persisting checkout credentials in test and container-build jobs; retain them only for the documentation publisher.
- Pin GitHub Actions to verified commit hashes so mutable upstream tags cannot change workflow code.
- Update test tooling's minimatch to fix CVE-2026-118764, a glob-pattern amplification denial of service.
- Give CI jobs read-only repository permissions instead of inheriting the repository's token defaults.
- Update test tooling's glob to fix CVE-2026-118773, which bypassed traversal cancellation.
- Restrict browser library migration to zotero.org to prevent requests to arbitrary servers and private networks.
- Stop forwarding migration API keys to other origins when following attachment redirects.
- Correct the SSO setup notice in every catalog: callbacks require the configured public URL.
- Keep the established form of address consistent in both Chinese catalogs, including permission and consent screens.
- Keep other-browser sign-out scope accurate and align item and merge notices with their catalogs’ controls.
- Label registration expiry explicitly so applicants do not mistake it for a submission deadline.
- Complete the library-deletion warning review; clarify permanent deletion and Trash bypass in the remaining 28 catalogs.
- Translate all 36 registration and approval messages in the 57 non-English catalogs.
- Keep regional locale selection and note editing working in browsers without `Object.hasOwn`.
- Let Tab leave theme and new-item menus, dismiss them on outside focus, and open theme choices with arrow keys.
- Animate collapsible sections with native intrinsic sizing where supported; retain measured heights and reduced-motion behavior.
- Use native popovers and viewport-aware CSS anchors for the theme menu when supported, with the existing menu as fallback.
- Require PostgreSQL 18.7+ within major 18 in CI and record the running server version and image digests.
- Link application upgrades to PostgreSQL maintenance, including backups, database recreation and running-version verification.

## [1.0.0-rc.1] — 2026-11-13

The first release candidate adds optional email-verified self-registration with
administrator approval. Feature work is now frozen for 1.0.0; remaining changes
are fixes, documentation and translations. CAPTCHA remains deferred.

Back up the database and attachment storage together before applying the
[upgrade instructions][upgrade]. Registration approval is off by default and
preserves existing accounts. Enabling it requires SMTP and a trusted public URL;
see [registration settings](docs/configuration.md#accounts) and
[review and recovery](docs/administration.md#review-registration-requests).
New registration text currently falls back to English outside the English
catalogs; the wider translation review remains deferred.

- Add verified-email registration with administrator approval; requested by [@arminbahl] ([Issue#66]).
- Keep applicants outside libraries, keys, OAuth and desktop access; invitations still require approval.
- Support exact email-domain allowlists and recheck address changes while preserving existing sign-in access.
- Offer applicant status, cancellation, one-use mailbox recovery and password setup after approval.
- Limit application and mail traffic across workers/restarts, bound pending requests and retain review decisions.
- Add configurable password length and an offline common-password list; preserve existing passwords for sign-in.
- Verify registration with real SMTP refusal, replay, concurrent decisions, restarts and lost replies.
- Fix a registration browser-test race while administrator proof loads; reported by [@eseifert] ([CI#43332386557]).
- Document PostgreSQL security updates, version checks and conditional search-index and backup repairs.
- Clarify library-deletion warnings and keep item, merge and Trash terms consistent in reviewed translations.
- Separate i18n behavior tests from catalog validation; keep missing translations visible as warnings.
- Preserve populated upgrades from every beta on SQLite and PostgreSQL, including files and repeat startup.
- Exclude local browser diagnostics, credentials and build output from source releases.
- Update user and operator guides for rc.1, including registration and backup guidance.

## [1.0.0-beta.8] — 2026-11-08

This security and maintenance release prevents host-header poisoning of
password-reset links and removes related request-host fallbacks from account
links and single sign-on. It adds an optional SSO-only browser policy, fixes
OIDC issuer handling, repairs child
collection memberships, and improves browser editing and translations.

Before upgrading an SMTP-enabled instance, set `ALTERO_PUBLIC_URL` to its
trusted external address; the server now refuses SMTP without it. Upgrading
from beta.7 runs database migrations for sign-in backoff and child membership
repair. Back up the database and attachment storage together first; see the
[upgrade instructions][upgrade].

- Allow 60 seconds for phone browser workflows with full-page diagnostics and accessibility checks; keep retries disabled.
- Split compound tag and note browser checks into focused theme, editing and accessibility cases.
- Prevent SQLite pool failures on browser disconnects; require SQLAlchemy 2.0.57. Reported by [@eseifert] ([CI#42493546369]).
- Add SSO-only browser sign-in and provider proof for keys, restores and migrations; suggested by [@arminbahl] ([Issue#68]).
- Prevent host-header poisoning of account links; require a public URL for SMTP. Reported by [@orshih6] ([GHSA-75xw-v7vm-5v6r]).
- Require the configured public URL for SSO callbacks and SAML identity; keep sign-in redirects independent of request hosts.
- Return to a child item's parent after trashing when it is beyond the first page; reported by [@eseifert] ([CI#42428262993]).
- Align Romanian item confirmations and Turkish merge messages with library terms and retain polite Turkish instructions.
- Keep Slovak and Slovenian merge messages consistent with the library's item terms.
- Verify beta.7 on rootless Podman with browser edits, attachment persistence and changed-port health checks.
- Keep long collection names from breaking consent checkboxes; reported by [@eseifert] ([CI#42020904012]).
- Keep library search tools within narrow screens; reported by [@eseifert] ([CI#42020904012]).
- Keep browser checks independent of unrelated library rows; reported by [@eseifert] ([CI#42020904012]).
- Document [seiferte]'s [equal-date file-conflict report][Zotero#134528] and the verified Zotero 10.0.6 case.
- Add a rootless Podman operator check for persistence, attachment storage and health checks.
- Add bug-report and feature-request forms, with links to setup help and documentation.
- Keep Polish pronoun capitalization consistent in consent and identity-confirmation messages.
- Align Finnish item and merge terms with the library and correct the field-selection instruction.
- Explain directly in both English variants that deleting or replacing a library bypasses Trash.
- Clarify Japanese and Chinese warnings that library deletion bypasses Trash, preserving regional terms.
- Clarify German, Spanish and Galician warnings that library deletion bypasses Trash.
- Clarify Basque, Icelandic, Polish and Russian warnings that library deletion bypasses Trash.
- Separate group activity descriptions from actor names so adjacent words remain readable.
- Clarify deletion warnings in Afrikaans, Danish, Dutch, Norwegian and Swedish.
- Clarify French, Italian and Portuguese deletion warnings and consistently name the Trash.
- Display filename extensions with their leading dot intact in right-to-left confirmation prompts and buttons.
- Let editing-confirmation buttons wrap onto separate rows so translated labels stay readable on narrow screens.
- Correct Spanish and European Portuguese password-reset notices to describe ended sessions rather than closed browsers.
- Keep Afrikaans editing warnings in the same formal address as account and library instructions.
- Use formal usted consistently in Spanish account, library, import and publishing instructions.
- Keep Dutch account and permission text in formal address, use Zotero's note term, and clarify merge instructions.
- Translate Tagalog account, formatting and provider labels; align email and library terms while preserving familiar software loanwords.
- Add local wording to Khmer, Thai and Vietnamese sign-in provider labels while retaining the protocol terms.
- Clarify given and family name labels in fifteen languages, including distinct Brazilian and European Portuguese terms.
- Translate remaining English merge instructions in eight languages and align the pane's item and Trash terms with each catalog.
- Keep Serbian creator controls in Cyrillic, label given and family names correctly, and use the same Trash term throughout.
- Use neutral German instructions and consistent formal address across account, library and publishing pages.
- Keep API-key activity inside its card so phone users can reach Revoke and create another key without page overflow.
- Document zotero.org sync limits: one-time import today, no transparent two-way sync, and one-way refresh deferred beyond 1.0.
- Record compatibility decisions for tag counts including trash, group-rename notifications and browser-only Unfiled Items.
- Clarify Windows/macOS desktop coverage and add a two-client testing checklist for community reports.
- Verify populated beta upgrades in CI on SQLite and PostgreSQL, preserving files, search, permissions and repeat startup.
- Give icon tools and touch buttons a press wash that clears on release, scrolling or cancellation without moving the target.
- Announce successful share-link copies and prevent older clipboard requests from confirming a replacement link or clearing newer feedback.
- Show added and removed item tag chips immediately while saving; roll back refused changes without losing queued edits.
- Stop touch drops from opening the destination and clearing selection. Reported by [@eseifert] in [CI#41795388477].
- Fix HTTPS attachment transfer URLs to honor the public URL. Reported by [@ypomortsev] in [Issue#65].
- Show carried counts and briefly highlight saved drop targets; cancel drags on Escape, window blur or navigation.
- Avoid duplicate update toasts and prompts after reloading; check open tabs for upgrades. Reported by [@eseifert].
- Fade item, note and attachment details in quickly, respecting reduced motion. Reported by [@eseifert].
- Return to parent item details when closing a child note or attachment. Reported by [@eseifert].
- Allow all library trees to be collapsed, with at most one expanded. Reported by [@eseifert].
- Distinguish collection and global tag counts with rounded badges. Reported by [@eseifert].
- Fix browser tests for paged libraries and off-screen drop targets. Reported by [@eseifert] in [CI#41715080977].
- Clear previous-library rows and counts immediately when switching libraries, before the next listing arrives.
- Animate departing item rows and duplicate groups, preserving keyboard focus through the last row and empty view.
- Animate optional item-detail sections and related searches, retiring controls during exit and restoring search focus.
- Fade library dialogs in and out, returning keyboard focus after dismissal and preserving it when switching dialogs.
- Keep sidebar controls reachable on phones when a collection has a long name.
- Animate collection branches while respecting reduced motion and keeping nested branches free to grow.
- Send empty creator lists for regular items so removing the last creator reaches already-synced desktops.
- Allow undoing a browser merge from its stored graph, preserving files and refusing later library changes.
- Order sidebar tags like the item pane: colored tags by position, then emoji tags, then the rest, alphabetized by locale.
- Show item counts inside sidebar tag pills and preserve their size and background during inline editing.
- Unify tag pills and pencil-triggered inline editing; keep sidebar filtering and item-only removal.
- Align personal and group libraries in the sidebar, share the Groups icon, and remove the group heading and vertical guide.
- Allow undoing browser copies by moving the new destination records to Trash, preserving the originals and attached files.
- Wait for saved language preferences before enabling the settings controls, preventing a delayed load from discarding a new choice.
- Add Undo toasts for filing, trash and restore, preserving prior memberships and refusing stale reversals.
- Keep toasts open while either keyboard focus or the pointer remains on them.
- Fix child collection memberships that stopped Zotero sync; repair on upgrade. Reported by [@sherholz] in [Issue#64].
- Make the keyboard browser test wait for real item buttons while the library is loading.
- Fix the account language-choice test to include Swahili, Hausa and Yoruba.
- Add Yoruba translations to the browser interface.
- Add Hausa translations to the browser interface.
- Add Swahili translations to the browser interface.
- Record passing hosted CI for real sign-in providers and independent Authlib OAuth flows.
- Add sign-in provider recipes for Keycloak, Entra ID, Okta, authentik and Shibboleth, with verification status.
- Show the SAML assertion consumer address when configuring a SAML sign-in provider.
- Preserve issuer slashes and reject mismatched OIDC discovery. Reported by [@arminbahl] in [Issue#67].
- Slow repeated password and second-factor guesses with account and address backoff shared across workers and restarts.
- Document the local OpenID conformance assessment: Config OP passes; Basic OP exposes the required-PKCE profile mismatch.
- Exercise altero's OAuth and OpenID provider with an independent Authlib client over live HTTP in CI.
- Fix OAuth token revocation for clients using HTTP Basic authentication and require confidential clients' secrets.
- Upgrade citeproc-py to 0.12.1, fixing stray edition labels in citations using the default style.
- Test OIDC and SAML browser sign-in against a pinned Keycloak server in CI.
- Verify account provisioning and group-loss suspension against real Keycloak OIDC and SAML sign-ins.
- Fix SAML account linking and reauthentication when the identity provider's POST omits the existing browser cookie.
- Test real Keycloak signing-key rollover, callback replay and sign-in clock-skew boundaries.
- Test SAML sign-in and account linking against SimpleSAMLphp on patched PHP 8.4.27.

## [1.0.0-beta.7] — 2026-10-30

This version merges duplicates in the browser and adds Arabic, Persian, Hebrew,
Urdu and Shahmukhi Punjabi, with layouts and text direction for right-to-left
languages. It also closes races in one-use sign-in credentials and OAuth tokens,
and tightens group invitations and browser file access. Upgrading from beta.6
needs no database or storage changes; older installations should follow the
[upgrade instructions][upgrade].

This is the last feature beta before the release candidate. Remaining 1.0 work
focuses on polish, hardening and testing against real identity providers.

- Merge duplicate groups in the browser with compact field choices, touch controls, and PDF attachment deduplication.
- PDF merges keep both files when transferring a note would trigger Zotero's attachment-parent sync bug.
- The browser adds Arabic, Persian, Hebrew, Urdu and Shahmukhi Punjabi, with localized counts and language preferences shared across devices.
- Right-to-left layouts mirror menus, sidebars and icons, with dragging and pane resizing working in either direction.
- Mixed-language text reads in its own direction in items, notes, public pages and inputs, preserving authors' note directions.
- Arabic and Hebrew fonts load locally when needed, including Persian, Urdu and Shahmukhi Punjabi characters.
- The theme menu and confirmation after changing languages use the selected language.
- Note and attachment menus no longer close themselves when opened below the fold on a phone.
- Screen readers recognize nested collections, and the profile settings link has sufficient contrast.
- Fixed vulnerabilities that could let specially crafted translations run scripts in the browser.
- Scheduled trash cleanup preserves items restored or changed while cleanup was waiting.
- Library archives stay consistent during sync, and restores cannot silently mix them with concurrent changes.
- Passkey registration cannot be completed for a different account from the one that confirmed its identity.
- One-use sign-in credentials and OAuth tokens cannot be redeemed twice by concurrent requests; parallel email guesses share one attempt limit.
- Completed device authorizations cannot be overwritten by stale consent screens.
- Group invitations require a verified matching address or the emailed link; revoked or reissued invitations cannot be accepted from an old page.
- Public-library files require ownership or membership in the browser too; copying items cannot bypass file access or upload policy.

## [1.0.0-beta.6] — 2026-10-28

This version writes notes in the browser, in Zotero's own note format, and puts
files into a library: picked or dragged in, replaced and renamed, with web links
beside them. It also closes three ways an account could reach files outside its
libraries — through a path in an attachment's `md5`, by naming another file's
digest, and by uploading or restoring bytes under one. Upgrading runs two
migrations and renames attachment storage once, on the first start: back up the
database and storage together first ([upgrade]).

- A note or attachment under an item can be moved to the trash from its pane in the browser, and restored or deleted from the trash ([items]).
- The note editor's `/` menu test waits for the editor to see the caret move, which a busy CI machine overtook.
- The end-to-end suite keeps the test server's output and how it exited, which CI uploads when a run fails.
- Desktop acceptance covers files added, renamed and replaced in the browser, and a desktop's replacement winning a race.
- Files are stored under their own digest, so no upload or restore can replace another library's; the first start renames them ([upgrade]).
- Downloads serve the file an upload registered, not any digest an attachment's `md5` names; zotero.org draws the same line ([registered]).
- The browser interface renames an attachment's file and edits its title, as Zotero Desktop's attachment pane does ([files]).
- The browser interface adds files — picked or dragged in from the computer — and web links, and replaces a file, with progress shown ([files]).
- `ALTERO_MAX_UPLOAD_MB` sets the largest attachment file accepted from any client; the default stays 1 GiB ([config]).
- An attachment's `md5` is checked to be a digest on write and when a file is served, closing an authenticated path traversal. Reported by [@arminbahl] in [Issue#62].
- Desktop acceptance covers notes: browser notes reach both desktops intact, and Zotero's own note editor output is the browser editor's test corpus.
- Building the image with `compose.build.yaml` fetches current base images and uv; a cached old `uv:latest` failed the uv version check ([build]).
- The browser interface writes notes, standalone or under an item: format by selecting or typing `/`, full screen, saved as you type ([notes]).

## [1.0.0-beta.5] — 2026-10-27

This version edits items in the browser — fields, type, creators, tags, related
items and new items — and shows changes made elsewhere as they happen. It also
fixes a sync stop in every earlier beta: changing an item's type in Zotero
Desktop so that it lost fields stopped that library syncing. Pull the new image:
it runs Python 3.14.10, which distrusts the leaked eMudhra certificate keys.
Upgrading needs no database changes.

- Building from source needs uv 0.13.4, Python 3.14.10 and Node 24.22.1, which distrust the leaked eMudhra keys ([source]).
- altero makes its outbound requests with httpx2 in place of httpx, verifying TLS against the system's trust store instead of certifi's.
- The browser interface can be installed as an app on phones and computers, and opens offline; no library data is kept on the device ([install]).
- Desktop acceptance covers items edited in the browser reaching both desktops, and a desktop edit winning a race: 31 scenarios.
- An open browser page shows changes made elsewhere — a desktop syncing, a group member — without a reload ([editing]).
- The browser's item list offers *Show more* until every item is shown; it stopped after the second page, hiding the rest.
- The browser's item list is worked with the arrow keys, Home, End, Enter and F2, as on the desktop; `?` lists the shortcuts ([items]).
- An edit in the browser over a change made elsewhere is saved when they differ, and asks which version to keep when they clash ([editing]).
- The browser interface makes new items: **+** over the item list, recently used types first, filed into the open collection ([editing]).
- The browser interface edits an item's tags, offering the library's tags as you type, and shows colours set in Zotero Desktop ([editing]).
- The browser interface relates items under **Related**: search the library to add one, remove one, or open it ([editing]).
- The browser interface edits an item's creators: role, one or two name fields, add, remove, and reorder by drag or menu ([editing]).
- Icons in the browser interface are larger: 22px in toolbars and the sidebar instead of 16–18px, in slightly larger buttons.
- The browser interface edits an item's fields and changes its type, saving each field as you leave it ([editing]).
- Changing an item's type in Zotero Desktop no longer stops sync when the item loses fields; fields and creators move as on zotero.org.
- Desktop acceptance covers a lost parent, a child moved out to the library and a type change: 30 scenarios.
- Uploads are held to zotero.org's rules for what may be a child of what; annotations on EPUBs and HTML snapshots are accepted ([parents]).
- A note or attachment moved out to the library in Zotero Desktop is top-level here too; it used to stay under its old parent.
- An upload naming a missing parent or collection fails with 409 and names it, so Zotero Desktop uploads it and retries ([dependencies]).
- An item created from the `/items/new` template no longer keeps its empty creator; other nameless creators are refused, as on zotero.org.
- A v3 item write without `dateModified` that changes nothing keeps its version, as on zotero.org.

## [1.0.0-beta.4] — 2026-10-26

This version closes two ways somebody else's content could run a script in your
browser: a note, and an attached web page. Upgrading needs no database changes.

- Notes and citations can no longer run a script in the browser; `bib` and `citation` escape markup in fields, as zotero.org does. Reported by [@arminbahl] in [Issue#30].
- Attachments opened in a browser tab run no scripts, and the browser interface sends a Content-Security-Policy ([headers]).
- Cases, emails and statutes show their titles throughout the browser interface instead of “(untitled)” ([Issue#22]).
- The browser interface is translated into 17 more languages, 48 in all.
- The container image is built on Debian 13 (trixie), with OpenSSL 3.5 instead of the end-of-life 3.0 ([Issue#29]).
- The container image is about 60 MB smaller: uv, which only the build needs, stays out of it.
- The container image runs on its own for a quick trial, keeping a SQLite database on its `/data` volume.
- The library draws the shape of its rows while they load.
- A profile's item types meet WCAG contrast; found by the new browser tests with axe.
- Item searches ignore case in every alphabet on SQLite too: `über` finds “Über”.
- Tag searches match case, as on zotero.org: `/tags?q=fic` no longer finds “Fiction”.

## [1.0.0-beta.3] — 2026-10-19

This version is mostly about speed: large libraries sync, search, import and
export much faster, and the browser interface starts sooner. Upgrading builds a
search index once, about a minute per 30,000 attachments with text; check the
[database requirements][db-req] first.

- The browser interface is translated into 17 more languages, 31 in all.
- Searching everything, attachments' text included, is up to three times faster, and on PostgreSQL a small library no longer waits on a large one.
- The first sync of a large library starts much sooner: listing what a library of 34,000 items holds takes 0.3 s instead of 17 s.
- Tags and collections list faster in large libraries: the tags of 34,000 items take 0.4 s instead of 26 s.
- Saving and deleting items is faster: deleting 1,000 items takes seconds instead of a minute and a half.
- Restoring a library archive is about 18 times faster; exports, imports from zotero.org and file downloads are quicker too.
- A long bibliography, a large upload or an export no longer holds up everyone else's requests while it runs.
- Many smaller changes make everyday syncing lighter on the server, especially with several accounts.
- The browser interface loads much less before showing the first page, and only the language it displays.
- The browser interface stays responsive while dragging or typing in large libraries; filing or trashing 200 items takes 0.1 s, not 3–4 s.
- The duplicates view opens later pages at once instead of searching the library again for each one.
- Accounts without a password approve Zotero clients by signing in again at their provider. Reported by [@mweber0] in [Discussion#18].
- Confirming who you are through a SAML provider makes it ask again instead of reusing an earlier sign-in.
- Finding duplicates, renaming tags and emptying the trash no longer fail in libraries of more than about 32,000 objects.
- An item carrying the same tag twice is saved with it once instead of failing, as on zotero.org.
- On SQLite, two clients changing a library at the same moment can no longer both succeed; the second syncs again first.
- When SQLite is busy for too long, the Zotero client is told to retry instead of reporting an error.
- Sending settings that did not change no longer makes other devices sync, as on zotero.org.
- Sorting items by the server's modification date works; it used to sort by item key.
- Compressed uploads are capped at 128 MiB, and made-up API keys share their address's rate limit.
- Administrators can size the database connection pool ([configuration][config]).
- Compatibility checks follow Zotero 10.0.6, whose changes since 10.0.5 leave syncing with altero unaffected.

## [1.0.0-beta.2] — 2026-10-03

- Clarify the edit pencil and move interface icons into reusable SVG files.
- Add Korean interface translations using Zotero’s domain terminology.
- Preserve existing note and attachment note text when partial item writes omit the note field.
- Refusing a competing ZIP upload registration preserves another upload's intact, smaller archive.
- Inventory desktop network consumers, record reviewed dispositions and reject unreviewed API changes in CI.
- Replay generated graph, file and credential sequences with two offline clients; shrink only valid reproductions.
- Inject transport failures before and after commits, then restart the server to verify durable recovery.
- Expand desktop acceptance to 27 scenarios covering graph races, credentials, crashes, reader caches and ZIP races.
- Pin checks to [Zotero 10.0.5][desktop-matrix]: 47 SQLite/PostgreSQL combinations pass across 594 desktop phases.
- Recreating a deleted library setting clears its old deletion record so Zotero retains downloaded tag colors.
- Desktop interruption checks kill Zotero's entire process group so child processes cannot continue synchronizing.

## [1.0.0-beta.1] — 2026-10-02

The first beta adds automated checks against the original desktop code and two
real Zotero profiles. All eight desktop scenarios passed with Zotero 10.0.1 and
PostgreSQL 18.4, across 114 phases. Coverage is not exhaustive.
Keep a current backup of important libraries and don’t rely on altero as your
only copy yet.

- Include built web assets in source archives so wheels serve `/app/`; release checks verify public archive contents.
- Document Zotero 10.0.1's file-conflict bug: equal displayed dates can make Remote retain local bytes.
- Two real desktops test conflict dialogs, groups, object graphs, download recovery, concurrent writes and credential relinking.
- Return object-level 404s for versioned writes to deleted items, collections and searches so Zotero reconciles remote deletions.
- Include the attachment version in competing uploads' 412 responses so Zotero can resolve file conflicts.
- Expand checks to every schema type, files, full text, streaming and seeded replay; detect all seven protocol mutations.
- Return absolute attachment download locations, verified with Zotero's original ZFS transfer code.
- Fix group pagination and missing Link headers so Zotero's account preferences can read groups.
- Execute original Zotero functions to check permissions, cached versions and watermarks; report unmapped source consumers.
- Honor desktop group edit permissions via `admins`/`members` and refresh cached groups. Found by [@alpichlabs] in [PR#14].
- Document working Android sync via [zotero-self-hosted-sync], a patch bundle by [@raphaelbahat].
- Document unofficial, supported iOS and Android use through custom builds pointed at altero.
- Fix mobile sign-in by including a query in the login URL before Android appends `&app=1`.
- Serve missing file digests and mtimes as null so Android can upload attachments. Reported by [@raphaelbahat] in [Issue#13].
- Support mobile file uploads with `params=1` authorization and multipart bodies. Reported by [@raphaelbahat] in [Issue#13].
- Write uploads and restores atomically so interrupted transfers leave no partial files. Reported by [@raphaelbahat] in [Issue#11].
- Add Ukrainian interface translations with three plural forms and Zotero's terminology.
- Verify stored bytes when registering uploads, refusing incomplete or lost writes so clients can retry.

## [1.0.0-alpha.3] — 2026-09-14

Still an alpha, and the first release shaped by other people running it: two
defects that stopped a desktop client dead are fixed, and the documentation
answers what the readers who found them had to ask.

- Unlinking a client works again: revoking a key the login handshake handed out answered 500, which is every key a desktop client holds. Reported by [@ScatteredComet] in [Discussion#5].
- Deployment cites a reader's NixOS configuration for Podman.
- The image is published in the Docker format, so Podman reads the health check it carries.
- Deployment documents running altero under Podman.
- The Zotero linking screen is translated throughout.
- The image's health check follows `ALTERO_PORT`.
- Linking a profile that synced elsewhere says what to do.
- Creating an account now says how to give it a password.
- A confidential OAuth client can present its secret as HTTP Basic, which RFC 6749 §2.3.1 requires a server to accept.
- A file whose digest an attachment already claims can be uploaded: the question is asked of the store rather than of the item, so a library migrated from zotero.org with its files on WebDAV can send them at last.
- The migration summary says why files are missing when they synced over WebDAV, in all twelve languages, and how to get them here.
- The documentation says how attachment files sync, and what to do about a library whose files are on WebDAV.
- Every `ALTERO_` setting in `docker/.env` now reaches the container, rather than only the handful `docker/compose.yaml` names.
- The documentation lists every configuration setting with its default, and how to set it from `config.py`, the environment or Docker.

## [1.0.0-alpha.2] — 2026-08-29

Still an alpha: the first one has not been used enough to say the server is
ready, and this one adds to what has to be tried.

- An OAuth grant can be confined to particular libraries or collections.
- A credential that gave up notes or file access is now held to it: without `notes` a note is a 404 and appears in no listing, and without `files` the attachment bytes are refused.
- A device with no browser can be authorized from one somewhere else: RFC 8628, on the same consent screen every other application gets.
- An application can send somebody to `/oauth/logout` to end their browser session, holding an ID token this server issued as proof it may ask.
- An application signing somebody in can be told which groups they belong to: a `groups` claim, behind an identity scope that reaches no library.
- The interface splits English, Portuguese and Chinese by the territory they are read in, as Zotero does.
- Third-party applications get scoped, expiring access to a library instead of an API key: OAuth 2.0 with PKCE and OpenID Connect. By [@sadgen] in [PR#8].
- Attachment downloads survive Zotero's April 2026 client rewrite: the redirect hands out a permission for the file, not the account key. By [@sadgen] in [PR#7].
- The container image is published as `ghcr.io/eseifert/altero` for x86-64 and arm64, so running altero needs neither a checkout nor a build.
- Deployment documents what a small instance costs in memory and disk, and carries reverse-proxy configurations for nginx, Caddy and Traefik.
- citeproc-py upgraded to 0.11.0 which allows to drop a workaround for a doubled full stop after an initialed name.
- The documentation is written in American English throughout and reorganized around six sections.
- The documentation is published as a site at https://altero.run/, built by Zensical and deployed on every push, a version per release.

## [1.0.0-alpha.1] — 2026-08-19

The first release meant to be used by somebody other than its author.

- Single sign-on over OpenID Connect and SAML, plus passkeys, all kept out of the v3 API.
- Finer roles for a single group member, and one collection shared as a read-only page.
- A password reset by email link, and a second factor that can arrive as an emailed code.
- Every export format zotero.org serves, in the browser as well as the API.
- Danish, Dutch, Italian, Polish, Russian and Chinese join the interface languages, each counting plurals its own way.

## [0.9.0] — 2026-08-11

- An instance administrator: what the server runs, what it costs, how long it keeps things, and the account lifecycle.
- Stored bytes nothing references any more can be deleted, and a password set by link.
- The browser writes a library's items out as a file, in any format, over the item list's own query.
- A rig that decides whether two clients and the server hold the same library.
- The interface gathered into drawn glyphs, with targets a finger can hit.

## [0.8.0] — 2026-08-09

- Dragging in the item list, by mouse and by finger, carrying items and collections.
- Several rows picked out at once and moved as one errand.
- Both panes resizable, and the widths remembered.
- Publishing to My Publications the way the desktop client's wizard does, license and all.
- The sidebar arranged as Zotero's web library arranges it.

## [0.7.0] — 2026-08-06

- A personal library read out of zotero.org and restored over this one.
- A tag renamed, and collections made and removed, from the browser.
- A POSTed batch read as a batch of patches, which is what the client sends.
- An item's fields in the order the client can read them, and the redirect it reads file metadata from.

## [0.6.0] — 2026-08-05

- Groups, by API key, from the browser and from the command line, with invitations.
- A library archive out and back in.
- Atom, and the streaming API telling a client the moment a library changes.
- One digest per burst of group activity, to the people who asked and did not cause it.
- Full-text search answering with the item holding the text.

## [0.5.0] — 2026-08-04

- Citations and bibliographies on citeproc-py, plus BibTeX, BibLaTeX and RIS.
- A library the browser can actually be used to read.
- English, German, French, Spanish, Portuguese and Japanese, dates the reader's way, and Zotero's own names for fields.
- IBM Plex Sans served from here, and an interface usable without sight or a mouse.

## [0.4.0] — 2026-08-03

- Accounts a person can sign in to: Argon2id, TOTP, and no account enumeration.
- The web interface begins, under `/app` and nowhere else, built in the image and checked in CI.
- Cookie authentication with its own read endpoints, kept off the v3 API.
- Mail, settings, notifications and invitations; a Zotero client approved from the browser.
- People managing their own API keys, with when and where each was last used.

## [0.3.0] — 2026-08-02

- An instance that can be deployed and asked whether it is ready.
- A library moved between instances, or rebuilt and lifted back over its clients.
- The client no longer hands its altero key to zotero.org.
- A whole sync cycle driven over a real socket.
- A page's related data and counts fetched once rather than once per row.

## [0.2.0] — 2026-07-31

- The Zotero desktop client obtains a key and connects.
- Partial item uploads applied instead of a full object demanded.
- Compressed bodies, zipped snapshot uploads and absolute upload URLs.
- The batch full-text upload and a bare tag deletion.

## [0.1.0] — 2026-07-31

- Version 3 of the Zotero Web API: items, collections, saved searches, tags, the delete log, library settings, full-text content and the file protocol.
- Object keys, search syntax, pagination, authentication and access control.
- The item type schema and the endpoints derived from it.
- Concurrent writes serialized, so one request produces exactly one new version.
- A command line for provisioning, CI, and the documentation to go with it.

[desktop-matrix]: docs/client-compatibility.md#successfully-tested-matrix
[db-req]: docs/deployment.md#database-requirements
[headers]: docs/deployment.md#behind-a-reverse-proxy
[dependencies]: docs/compatibility.md#an-object-that-depends-on-one-the-server-lacks
[parents]: docs/compatibility.md#what-may-be-a-child-of-what
[editing]: docs/web/library.md#editing-an-item
[notes]: docs/web/library.md#writing-a-note
[files]: docs/web/library.md#adding-files-and-links
[registered]: docs/compatibility.md#the-file-protocol
[upgrade]: docs/deployment.md#upgrade-altero
[build]: docs/deployment.md#build-the-image-instead-of-pulling-it
[items]: docs/web/library.md#items
[install]: docs/web-interface.md#installing-it-as-an-app
[source]: docs/deployment.md#from-a-source-checkout
[config]: docs/configuration.md
[@orshih6]: https://github.com/orshih6
[GHSA-75xw-v7vm-5v6r]: https://github.com/eseifert/altero/security/advisories/GHSA-75xw-v7vm-5v6r
[1.0.0-rc.7]: https://github.com/eseifert/altero/releases/tag/v1.0.0-rc.7
[1.0.0-rc.6]: https://github.com/eseifert/altero/releases/tag/v1.0.0-rc.6
[1.0.0-rc.5]: https://github.com/eseifert/altero/releases/tag/v1.0.0-rc.5
[1.0.0-rc.4]: https://github.com/eseifert/altero/releases/tag/v1.0.0-rc.4
[1.0.0-rc.3]: https://github.com/eseifert/altero/releases/tag/v1.0.0-rc.3
[1.0.0-rc.2]: https://github.com/eseifert/altero/releases/tag/v1.0.0-rc.2
[1.0.0-rc.1]: https://github.com/eseifert/altero/releases/tag/v1.0.0-rc.1
[1.0.0-beta.8]: https://github.com/eseifert/altero/releases/tag/v1.0.0-beta.8
[CI#42428262993]: https://github.com/eseifert/altero/actions/runs/42428262993
[1.0.0-beta.7]: https://github.com/eseifert/altero/releases/tag/v1.0.0-beta.7
[1.0.0-beta.6]: https://github.com/eseifert/altero/releases/tag/v1.0.0-beta.6
[1.0.0-beta.5]: https://github.com/eseifert/altero/releases/tag/v1.0.0-beta.5
[1.0.0-beta.4]: https://github.com/eseifert/altero/releases/tag/v1.0.0-beta.4
[1.0.0-beta.3]: https://github.com/eseifert/altero/releases/tag/v1.0.0-beta.3
[1.0.0-beta.2]: https://github.com/eseifert/altero/releases/tag/v1.0.0-beta.2
[1.0.0-beta.1]: https://github.com/eseifert/altero/releases/tag/v1.0.0-beta.1
[1.0.0-alpha.3]: https://github.com/eseifert/altero/releases/tag/v1.0.0-alpha.3
[1.0.0-alpha.2]: https://github.com/eseifert/altero/releases/tag/v1.0.0-alpha.2
[1.0.0-alpha.1]: https://github.com/eseifert/altero/releases/tag/v1.0.0-alpha.1
[0.9.0]: https://github.com/eseifert/altero/releases/tag/v0.9.0
[0.8.0]: https://github.com/eseifert/altero/releases/tag/v0.8.0
[0.7.0]: https://github.com/eseifert/altero/releases/tag/v0.7.0
[0.6.0]: https://github.com/eseifert/altero/releases/tag/v0.6.0
[0.5.0]: https://github.com/eseifert/altero/releases/tag/v0.5.0
[0.4.0]: https://github.com/eseifert/altero/releases/tag/v0.4.0
[0.3.0]: https://github.com/eseifert/altero/releases/tag/v0.3.0
[0.2.0]: https://github.com/eseifert/altero/releases/tag/v0.2.0
[0.1.0]: https://github.com/eseifert/altero/releases/tag/v0.1.0

[@raphaelbahat]: https://github.com/raphaelbahat
[zotero-self-hosted-sync]: https://github.com/raphaelbahat/zotero-self-hosted-sync
[@alpichlabs]: https://github.com/alpichlabs
[@sadgen]: https://github.com/sadgen
[@ScatteredComet]: https://github.com/ScatteredComet
[@mweber0]: https://github.com/mweber0
[@arminbahl]: https://github.com/arminbahl
[@sherholz]: https://github.com/sherholz
[@ypomortsev]: https://github.com/ypomortsev
[@eseifert]: https://github.com/eseifert
[seiferte]: https://forums.zotero.org/profile/2844366/seiferte
[Zotero#134528]: https://forums.zotero.org/discussion/134528/bug-selecting-remote-in-a-file-conflict-can-upload-the-local-file
[CI#41715080977]: https://github.com/eseifert/altero/actions/runs/41715080977
[CI#42493546369]: https://github.com/eseifert/altero/actions/runs/42493546369
[CI#42020904012]: https://github.com/eseifert/altero/actions/runs/42020904012
[CI#41795388477]: https://github.com/eseifert/altero/actions/runs/41795388477
[PR#7]: https://github.com/eseifert/altero/pull/7
[PR#8]: https://github.com/eseifert/altero/pull/8
[PR#14]: https://github.com/eseifert/altero/pull/14
[Discussion#5]: https://github.com/eseifert/altero/discussions/5
[Discussion#18]: https://github.com/eseifert/altero/discussions/18
[Issue#11]: https://github.com/eseifert/altero/issues/11
[Issue#13]: https://github.com/eseifert/altero/issues/13
[Issue#22]: https://github.com/eseifert/altero/issues/22
[Issue#29]: https://github.com/eseifert/altero/issues/29
[Issue#30]: https://github.com/eseifert/altero/issues/30
[Issue#62]: https://github.com/eseifert/altero/issues/62
[Issue#64]: https://github.com/eseifert/altero/issues/64
[Issue#65]: https://github.com/eseifert/altero/issues/65
[Issue#67]: https://github.com/eseifert/altero/issues/67

[@arminbahl]: https://github.com/arminbahl
[Issue#68]: https://github.com/eseifert/altero/issues/68

[Issue#66]: https://github.com/eseifert/altero/issues/66

[CI#43332386557]: https://github.com/eseifert/altero/actions/runs/43332386557

[Issue#70]: https://github.com/eseifert/altero/issues/70

[@ai-ag2026]: https://github.com/ai-ag2026
[Issue#72]: https://github.com/eseifert/altero/issues/72
[@stratust]: https://github.com/stratust
[Issue#73]: https://github.com/eseifert/altero/issues/73
[CI#43721863040]: https://github.com/eseifert/altero/actions/runs/43721863040
[@calummoses]: https://github.com/calummoses
[Issue#75]: https://github.com/eseifert/altero/issues/75
[Issue#76]: https://github.com/eseifert/altero/issues/76
[@fullnamehere]: https://github.com/fullnamehere
[Issue#77]: https://github.com/eseifert/altero/issues/77
[Issue#78]: https://github.com/eseifert/altero/issues/78
[@Dukko]: https://github.com/Dukko
[Issue#81]: https://github.com/eseifert/altero/issues/81
