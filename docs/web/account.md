# Accounts and personal settings

Open **Settings** to manage your profile, sign-in methods, language, API keys
and connected applications.

## Accounts

Register from the sign-in page if registration is open, or follow a group
invitation link. Otherwise, ask the instance administrator to create an account.
If the page offers **Request an account**, verify your mailbox and wait for
administrator approval before choosing a password and signing in. See the
[registration steps](../web-interface.md). An invitation does not bypass approval.

Sign in with a password, a passkey, or an institutional provider when offered.
An instance may require institutional sign-in and hide local sign-in options.

If you already have an altero account, [connect your institutional account](#connect-an-institutional-account)
before using it to sign in.

**Forgot your password?** Use the reset link on the sign-in page if it is
available. Self-service reset needs a confirmed email address. Otherwise, ask
the administrator for a reset.

After repeated incorrect passwords or codes, sign-in pauses for up to five
minutes. Wait before retrying; reloading or requesting another code does not
clear the pause.

### Connect an institutional account

1. Sign in to your existing altero account using your usual method.
2. Open **Settings → Sign-in and security**. Under **Connected accounts**,
   confirm it is you, for example with your password, then choose **Connect**
   followed by your provider's name.
3. Complete the provider's sign-in in the same browser. When you return to
   altero, check that the provider appears under **Connected accounts**.
   If your email address is confirmed, altero also sends you a notice.

You can then choose the provider on the altero sign-in page. The connection
must be made even if both accounts use the same email address. If you cannot
find your provider in **Connected accounts**, ask the administrator whether
it is enabled.

## Account settings

Use **Profile** to change your display name, email address and publication
visibility. Confirm a new email address using the link altero sends you.
A confirmed address is told when a change is requested and when it takes
effect. Changing your password cancels a change that is still unconfirmed.

Under **Sign-in and security**, you can change your password, manage sign-in
methods and sign out individual browser sessions. Sensitive changes may ask
you to confirm your identity again; that confirmation lasts five minutes.
On an instance that requires institutional sign-in, use your provider to confirm.

Changing or resetting your password signs out every other browser and ends any
reset link not used yet. Moving the account to another address ends such a link
too. When you change your password in **Settings**, API keys, passkeys, connected accounts and connected
applications keep working, so linked Zotero clients go on syncing. If someone
else may know the password, also tick **Also remove all API keys, passkeys,
connected accounts and connected applications**, then link Zotero again.

When you reset a forgotten password from an emailed link, that box is ticked
by default, because whoever had the password may have added a way in of their
own. Untick it to keep your linked Zotero clients connected.

If your email address is confirmed, altero emails you when your password or
second factor changes, and when something gains lasting access to the
account: a passkey, a connected account, an API key, a linked Zotero client or
an application approved for more than it had.

### Passkeys

A passkey lets you sign in using your device's fingerprint, face recognition
or PIN, without typing a username or password. It also satisfies identity
confirmation for sensitive actions.

Add or remove passkeys under **Sign-in and security**. Keep another way to
sign in if a passkey lives on just one device. The interface will not let you
remove your last sign-in method.

If passkeys are unavailable, ask the administrator whether they are enabled
for this server address.

### Second factors

You can add an authenticator app or email codes to password sign-in:

- **Authenticator app:** enter your current password, scan the setup code, then enter a six-digit code from the app to finish setup. If you restart an unfinished setup, scan the new QR code and use the six-digit code it generates.
- **Email codes:** first confirm your email address, then enable this option. Codes expire after ten minutes and work only in the browser that requested them.

If both are enabled, altero asks for the authenticator code first. Choose
**Use a code by email instead** if you cannot access the app. If you have lost
every factor, the instance's operator can remove them with
`altero user reset-factors <username>`; a password reset leaves them in place. Passkey sign-in
does not require an additional code. On an institutional-only instance, manage
second factors with your identity provider.

## API keys

Open **Settings → API keys** to create, review or revoke keys used by Zotero
Desktop and other tools. Each entry shows its permissions and recent use.

<img src="../assets/screenshots/api-keys-light.png#gh-light-mode-only" width="1025" alt="API key settings listing a key and the form for creating one">
<img src="../assets/screenshots/api-keys-dark.png#gh-dark-mode-only" width="1025" alt="API key settings listing a key and the form for creating one">

Copy a new key immediately: it is shown in full only once. Treat it like a
password. Revoke a key you no longer recognize or need; any client using it
will lose access immediately.

Browser sign-in and API keys are separate. To connect Zotero Desktop, use
[Link Account](../clients.md#link-the-account).

## Connected applications

**Settings → Connected applications** lists applications you have approved,
their permissions and recent use. Choose **Disconnect** to stop an application's
access immediately.

When an application asks to connect, sign in to altero, review its requested
permissions, and choose which libraries or collections it may reach. Approve
only access you intend to give. Operators can find registration instructions in
[Connecting other applications](../oauth.md).

## Language and time zone

Choose your language and time zone in **Settings**. Both preferences follow
your account across browsers; by default they follow the browser.

The interface supports regional English, Portuguese and Chinese variants, as
well as right-to-left languages. Dates follow your regional format and chosen
time zone. Library content keeps its own text direction.

Some item types and field labels may remain in English where Zotero does not
provide a translation. To report or improve wording, see the
[translation guide](https://github.com/eseifert/altero/blob/master/CONTRIBUTING.md#translating-the-interface).
