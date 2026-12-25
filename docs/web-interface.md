# The web interface

Open `/app/` on your altero server to work with your library in a browser.
You can create and edit references, write notes, manage files and collections,
and share work. Changes synchronize with Zotero Desktop.

Signing into the browser does not sign Zotero Desktop in. Connect the desktop
application using [its own setup guide](clients.md).

## Choose a task

| Task | Guide |
| --- | --- |
| Sign in, change settings or manage credentials | [Accounts and personal settings](web/account.md) |
| Search, edit, organize or merge references | [Browsing and organizing a library](web/library.md) |
| Publish work or share a collection | [Publishing and sharing](web/sharing.md) |
| Move a library, make a backup or export references | [Moving, importing and exporting data](web/data-transfer.md) |
| Join or manage a group | [Groups, invitations and activity](web/groups.md) |
| Manage the server and its accounts | [Administration](administration.md) |

The bell in the header opens your notifications. The account button beside it
leads to your groups, settings and administration (administrators only), sets
the color theme and signs you out.

<img src="assets/screenshots/header-buttons-light.png#gh-light-mode-only" width="284" alt="Header buttons for notifications, groups, administration, settings and color theme">
<img src="assets/screenshots/header-buttons-dark.png#gh-dark-mode-only" width="284" alt="Header buttons for notifications, groups, administration, settings and color theme">

Registration may be closed. Ask the administrator for an account or use a group
invitation. If your organization requires institutional sign-in, use the provider
button on the sign-in page. If you already use altero and your organization is
adding a provider, [connect it to your existing account](web/account.md#connect-an-institutional-account)
first.

When **Request an account** appears, enter your username and email address.
Check your mailbox for the next step. This form collects no password and does
not sign you in; email verification and administrator approval come first.
If nothing arrives, wait a minute before submitting the same details again.

Open the emailed link and choose **Confirm your email address**. Keep that page
open to follow the request, cancel it or send a replacement link. After approval,
choose a password there, then sign in normally. This does not replace an account
already signed in in the same browser; use **Sign out and sign in** when ready.
Expired, cancelled or rejected requests cannot set a password. Contact the
administrator if the page cannot be resumed.
Opening another emailed link on that same page asks for confirmation again;
simply displaying a link never consumes it.

## Installing it as an app

You can give altero its own app window:

- **iPhone or iPad:** open it in Safari, then choose **Share → Add to Home Screen**. This has not been verified on a real device.
- **Android, Chrome or Edge:** choose **Install** in the browser menu or address bar.

The app needs a network connection to show your library. It does not keep an
offline library. When an interface update is available, choose **Reload** to
load it.

## When to use Zotero Desktop

Use Zotero Desktop for offline library access, PDF annotation and other reader
workflows. The browser note editor preserves existing citations, annotations
and embedded images but cannot add them; math appears as TeX source.
See [browser limitations](web/implementation.md#not-built-yet) for details.
