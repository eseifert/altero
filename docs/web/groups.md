# Groups, invitations and activity

Open **Groups** in the account menu to see your memberships, create a group or
manage a group you administer. Open a group library from the library sidebar
to work with its references.

## Groups

Any signed-in user can create a group. Its settings control visibility,
reading, item editing and file uploads. Group administrators manage these
settings and membership; see [Group policy](../administration.md#group-policy).

A member can also have a restriction: read only, edit only their own items, or
add and edit without removing. These restrictions cannot grant more access
than the group's policy. Some desktop operations may produce sync errors
when a member's restriction forbids them.

<img src="../assets/screenshots/group-members-light.png#gh-light-mode-only" width="502" alt="Group members with their roles, per-member restrictions and management buttons">
<img src="../assets/screenshots/group-members-dark.png#gh-dark-mode-only" width="502" alt="Group members with their roles, per-member restrictions and management buttons">

Public metadata does not make a group's attachment files public. Files remain
available to members, subject to their permissions.

Members can leave a group. Only the owner can transfer ownership or delete it.
Deleting a group permanently removes its library; there is no group Trash.

## Notifications and invitations

A group administrator can invite someone by email and choose their role and
permissions. Existing users with that confirmed address see the invitation in
notifications. An emailed invitation link also lets someone register before
accepting, even when general registration is closed; registering has to start
from that link, since knowing the address alone is not enough. If approval-based
registration is enabled, mailbox verification and administrator approval come
before password setup and accepting the invitation.

Open the invitation and sign in or register with the address it names. Accept
or decline it on that screen. Without the invitation link, confirm your email
address before accepting. Registration alone does not join the group.

An invitation lasts as long as the authority of whoever sent it: when an
administrator is removed from the group or made an ordinary member, the
invitations they sent are withdrawn.

If a link no longer works, ask the group administrator for a new invitation.
Each account can send 30 invitations an hour, and one address receives at most
five a day from everybody together; beyond that, altero asks to try later.

### What has happened in a group

Every member can read recent activity in the group's panel: who changed items,
collections or membership, and when. Entries show titles as they were at the
time, including for objects later renamed or deleted.

Activity is a summary, rather than a field-by-field edit history. An item's
details also show who added it and who last changed it.

### Hearing about a group

In each group's panel, choose whether to receive notifications about:

- items added or changed;
- items deleted;
- people joining or leaving;
- collections added or changed.

All categories are off by default. Your choices affect only your own
notifications for that group.

Notifications appear in the interface. When mail is configured, altero can
also send a digest after changes settle, to a confirmed email address only. It
does not email you a digest about your own changes. See [Group notifications](../email.md#group-notifications)
for delivery timing.
