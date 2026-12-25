<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import AppButton from '@/components/AppButton.vue'
import AppIcon from '@/components/AppIcon.vue'
import AppMenu, { type MenuEntry } from '@/components/AppMenu.vue'
import AppTextField from '@/components/AppTextField.vue'
import ConfirmBox from '@/components/ConfirmBox.vue'
import { useAuthStore } from '@/stores/auth'
import {
  useGroupStore,
  type ActivityEntry,
  type Group,
  type GroupMember,
  type MemberPermission,
  type NotificationKind,
  type Role,
} from '@/stores/groups'
import { formatDate } from '@/formats'

const { t } = useI18n()

const auth = useAuthStore()
const store = useGroupStore()

/** The group whose panel is open, refetched so it carries members. */
const open = ref<Group | null>(null)
const creating = ref(false)

const newName = ref('')
const newDescription = ref('')

const inviteEmail = ref('')
const inviteRole = ref<Role>('member')
const invitePermission = ref<MemberPermission>('inherit')

/** Held until confirmed: deleting a group takes a library with it. */
const confirming = ref<'delete' | 'leave' | null>(null)

onMounted(() => store.load())

const canAdminister = computed(() => open.value?.role === 'admin')

/**
 * The four kinds, in the order the digest itself lists them, so the panel and
 * the message a person receives read the same way round.
 *
 * The labels are functions rather than strings so they are translated when the
 * list is rendered, not once when this module is first evaluated -- which
 * would freeze them in whatever language happened to be active then.
 */
const NOTIFICATION_KINDS: { name: NotificationKind; label: () => string }[] = [
  { name: 'itemsChanged', label: () => t('Items added or changed') },
  { name: 'itemsDeleted', label: () => t('Items deleted') },
  { name: 'membersChanged', label: () => t('People joining or leaving') },
  { name: 'collectionsChanged', label: () => t('Collections added or changed') },
]

async function setNotification(kind: NotificationKind, wanted: boolean): Promise<void> {
  if (!open.value) {
    return
  }
  const id = open.value.id
  await store.setNotification(id, kind, wanted, t('Saved.'))
  // The store holds the server's answer for the whole set; mirror it onto the
  // open panel, which is a copy fetched separately and would otherwise show
  // the old value until the group is reopened.
  const held = store.groups.find((group) => group.id === id)?.notifications
  if (held && open.value?.id === id) {
    open.value.notifications = held
  }
}

/** What has happened in the open group, newest first. */
const log = ref<ActivityEntry[]>([])

/**
 * How many of a change's objects to name before summarising the rest.
 *
 * A write request may carry fifty objects, and fifty titles under one line
 * would bury the log rather than fill it in. The count on the line already
 * says how many; the names are here so a change can be recognised, which the
 * first few do.
 */
const NAMES_SHOWN = 3

/**
 * One line per entry, pluralised on the count.
 *
 * The wording matches the digest a member receives by mail, so the same change
 * reads the same way whichever way somebody hears about it.
 */
function describe(entry: ActivityEntry): string {
  const count = entry.count
  switch (entry.kind) {
    case 'items_deleted':
      return t('{count} item deleted | {count} items deleted', { count }, count)
    case 'members_changed':
      return t('{count} membership changed | {count} memberships changed', { count }, count)
    case 'collections_changed':
      return t(
        '{count} collection added or changed | {count} collections added or changed',
        { count },
        count,
      )
    default:
      return t('{count} item added or changed | {count} items added or changed', { count }, count)
  }
}

/** The group pressed last, which is the one to open whichever answers first. */
let pressed: number | null = null

async function show(group: Group): Promise<void> {
  pressed = group.id
  // Both at once: the activity is the same group's, asked for by the same id.
  const [read, activity] = await Promise.all([store.read(group.id), store.readActivity(group.id)])
  if (pressed !== group.id) return
  open.value = read ?? null
  confirming.value = null
  log.value = open.value ? (activity?.activity ?? []) : []
}

function close(): void {
  open.value = null
  confirming.value = null
}

async function refresh(): Promise<void> {
  const id = open.value?.id
  if (id !== undefined) {
    const read = await store.read(id)
    // Whoever has gone on to another group meanwhile stays there. The question
    // before deleting one is about the open group, so putting this one in its
    // place would change what is being agreed to.
    if (open.value?.id === id) open.value = read ?? null
  }
  await store.load()
}

async function create(): Promise<void> {
  if (!newName.value.trim()) {
    return
  }
  const group = await store.create(
    { name: newName.value.trim(), description: newDescription.value.trim() },
    t('Group created.'),
  )
  if (group) {
    newName.value = ''
    newDescription.value = ''
    creating.value = false
    await show(group)
  }
}

async function setPolicy(field: keyof Group, value: string): Promise<void> {
  if (!open.value) return
  await store.update(open.value.id, { [field]: value }, t('Group saved.'))
  await refresh()
}

async function rename(name: string, description: string): Promise<void> {
  if (!open.value) return
  await store.update(open.value.id, { name, description }, t('Group saved.'))
  await refresh()
}

async function setRole(memberId: number, role: Role): Promise<void> {
  if (!open.value) return
  await store.setRole(open.value.id, memberId, role)
  await refresh()
}

/**
 * The four permissions, in the order they widen.
 *
 * Labels as functions rather than strings so they are translated when the list
 * is drawn rather than once when this module is first evaluated, for the reason
 * the notification kinds give.
 */
const PERMISSIONS: { name: MemberPermission; label: () => string }[] = [
  { name: 'inherit', label: () => t('Whatever the group allows') },
  { name: 'read', label: () => t('Read only') },
  { name: 'own', label: () => t('Only their own items') },
  { name: 'add', label: () => t('Add but not remove') },
]

async function setPermission(memberId: number, permission: MemberPermission): Promise<void> {
  if (!open.value) return
  await store.setPermission(open.value.id, memberId, permission)
  await refresh()
}

async function removeMember(memberId: number): Promise<void> {
  if (!open.value) return
  await store.removeMember(open.value.id, memberId)
  if (memberId === auth.user?.id) {
    close()
  } else {
    await refresh()
  }
}

/** What can be done about one member, for whoever runs the group. */
function memberEntries(member: GroupMember): MenuEntry[] {
  return [
    {
      id: 'role',
      label: member.role === 'admin' ? t('Make a member') : t('Make an administrator'),
      kind: 'action',
    },
    ...(open.value?.owner
      ? [{ id: 'transfer', label: t('Hand over the group'), kind: 'action' as const }]
      : []),
    { id: 'remove', label: t('Remove'), kind: 'action', danger: true, separated: true },
  ]
}

function chooseMember(id: string, member: GroupMember): void {
  if (id === 'role') void setRole(member.id, member.role === 'admin' ? 'member' : 'admin')
  else if (id === 'transfer') void transfer(member.id)
  else void removeMember(member.id)
}

async function transfer(memberId: number): Promise<void> {
  if (!open.value) return
  await store.transfer(open.value.id, memberId, t('The group has a new owner.'))
  await refresh()
}

async function invite(): Promise<void> {
  if (!open.value || !inviteEmail.value.trim()) return
  await store.invite(
    open.value.id,
    inviteEmail.value.trim(),
    inviteRole.value,
    invitePermission.value,
    t('Invitation sent.'),
  )
  inviteEmail.value = ''
  await refresh()
}

async function revoke(invitationId: number): Promise<void> {
  await store.revokeInvitation(invitationId)
  await refresh()
}

async function destroy(): Promise<void> {
  if (!open.value) return
  const id = open.value.id
  close()
  await store.remove(id, t('Group deleted.'))
}

/* The metadata form is bound to its own refs so a half-typed name is not sent
   on every keystroke, and so leaving the panel discards it. The group is read
   again after every other change to it, which must not discard it: only what
   nobody has touched follows the group. */
const editedName = ref('')
const editedDescription = ref('')
watch(open, (now, before) => {
  const another = now?.id !== before?.id
  if (another || editedName.value === before?.name) editedName.value = now?.name ?? ''
  if (another || editedDescription.value === before?.description) {
    editedDescription.value = now?.description ?? ''
  }
})
</script>

<template>
  <section class="page groups">
    <header class="page__header">
      <button
        v-if="open"
        class="icon-button groups__back"
        type="button"
        :aria-label="t('Back')"
        :title="t('Back')"
        @click="close"
      >
        <AppIcon name="back" :size="24" />
      </button>
      <h1 v-if="open" class="page__title" dir="auto">{{ open.name }}</h1>
      <h1 v-else class="page__title">{{ t('Groups') }}</h1>
      <AppButton v-if="!creating && !open" @click="creating = true">
        {{ t('New group') }}
      </AppButton>
    </header>

    <p v-if="store.error" class="message message--error" role="alert">{{ store.error }}</p>
    <p v-else-if="store.notice" class="message" role="status">{{ store.notice }}</p>

    <!-- Creating -->
    <form v-if="creating && !open" class="card groups__new" @submit.prevent="create">
      <h2 class="card__title">{{ t('New group') }}</h2>
      <p class="card__note">
        {{ t('A group is a library of its own, shared with the people you add to it.') }}
      </p>
      <AppTextField v-model="newName" :label="t('Name')" required autofocus />
      <AppTextField v-model="newDescription" :label="t('Description')" :hint="t('Optional')" />
      <div class="card__actions">
        <AppButton type="submit" :loading="store.busy">{{ t('Create') }}</AppButton>
        <AppButton variant="text" @click="creating = false">{{ t('Cancel') }}</AppButton>
      </div>
    </form>

    <!-- The list -->
    <template v-if="!open && !creating">
      <p v-if="!store.hasGroups && !store.busy" class="page__note">
        {{ t('You are not in any groups yet.') }}
      </p>
      <ul v-else class="groups__list">
        <li v-for="group in store.groups" :key="group.id">
          <button class="card card--interactive groups__group" type="button" @click="show(group)">
            <span class="card__title" dir="auto">{{ group.name }}</span>
            <span class="page__note">
              {{ t('{count} member | {count} members', { count: group.numMembers }, group.numMembers) }}
              ·
              {{ t('{count} item | {count} items', { count: group.numItems }, group.numItems) }}
              ·
              {{ group.role === 'admin' ? t('Administrator') : t('Member') }}
            </span>
            <span v-if="group.description" class="page__note" dir="auto">{{ group.description }}</span>
          </button>
        </li>
      </ul>
    </template>

    <!-- One group: who is in it and what they did, beside how it is run. -->
    <div v-if="open" class="group">
      <div class="group__column">
        <section class="card">
          <h2 class="card__title">{{ t('Members') }}</h2>
          <ul class="card__rows members">
            <li v-for="member in open.members" :key="member.id" class="member">
              <div class="member__who">
                <p class="member__name" dir="auto">{{ member.displayName || member.username }}</p>
                <p class="card__note">
                  {{ member.owner ? t('Owner') : member.role === 'admin' ? t('Administrator') : t('Member') }}
                </p>
              </div>
              <template v-if="canAdminister && !member.owner">
                <!-- How far this member may go, which is a different question
                     from whether they help run the group. Not offered for an
                     administrator: they can edit any membership including their
                     own, so a restriction on one would be a thing the screen
                     showed and nothing enforced, and the server refuses it. -->
                <select
                  v-if="member.role !== 'admin'"
                  class="control control--small member__permission"
                  :value="member.permission"
                  :aria-label="t('Can')"
                  :title="t('Can')"
                  @change="
                    setPermission(
                      member.id,
                      ($event.target as HTMLSelectElement).value as MemberPermission,
                    )
                  "
                >
                  <option v-for="entry in PERMISSIONS" :key="entry.name" :value="entry.name">
                    {{ entry.label() }}
                  </option>
                </select>
                <AppMenu
                  :label="member.displayName || member.username"
                  :button-label="`${t('More')}: ${member.displayName || member.username}`"
                  icon="more"
                  plain
                  :entries="memberEntries(member)"
                  @choose="chooseMember($event, member)"
                />
              </template>
              <AppButton
                v-else-if="member.id === auth.user?.id && !member.owner"
                variant="text"
                size="small"
                danger
                @click="confirming = 'leave'"
              >
                {{ t('Leave') }}
              </AppButton>
            </li>
          </ul>
          <ConfirmBox
            v-if="confirming === 'leave'"
            role="alert"
            danger
            :action="t('Leave')"
            @confirm="removeMember(auth.user!.id)"
            @cancel="confirming = null"
          >
            {{ t('Leave this group? You will lose access to its library.') }}
          </ConfirmBox>
        </section>

        <section v-if="canAdminister" class="card">
          <h2 class="card__title">{{ t('Invitations') }}</h2>
          <p class="card__note">
            {{ t('An invitation reaches an address rather than an account, so somebody without one here can still be asked.') }}
          </p>
          <ul v-if="open.invitations?.length" class="card__rows members">
            <li v-for="invitation in open.invitations" :key="invitation.id" class="member">
              <div class="member__who">
                <p class="member__name" dir="auto">{{ invitation.email }}</p>
                <p class="card__note">
                  {{ invitation.role === 'admin' ? t('Administrator') : t('Member') }}
                  <template v-if="invitation.permission !== 'inherit'">
                    ·
                    {{ PERMISSIONS.find((entry) => entry.name === invitation.permission)?.label() }}
                  </template>
                  ·
                  {{ t('Expires {when}.', { when: formatDate(invitation.expires) }) }}
                </p>
              </div>
              <AppButton variant="text" size="small" danger @click="revoke(invitation.id)">
                {{ t('Revoke') }}
              </AppButton>
            </li>
          </ul>
          <form class="invite" @submit.prevent="invite">
            <AppTextField v-model="inviteEmail" :label="t('Email address')" type="email" />
            <label class="choice">
              <span>{{ t('Role') }}</span>
              <select v-model="inviteRole" class="control">
                <option value="member">{{ t('Member') }}</option>
                <option value="admin">{{ t('Administrator') }}</option>
              </select>
            </label>
            <!-- Said on the offer rather than set afterwards: "come and read
                 this" and "come and help with this" are different invitations,
                 and the person accepting is told which one they were sent. -->
            <label v-if="inviteRole === 'member'" class="choice">
              <span>{{ t('Can') }}</span>
              <select v-model="invitePermission" class="control">
                <option v-for="entry in PERMISSIONS" :key="entry.name" :value="entry.name">
                  {{ entry.label() }}
                </option>
              </select>
            </label>
            <AppButton type="submit" :loading="store.busy">{{ t('Invite') }}</AppButton>
          </form>
        </section>

        <section class="card">
          <h2 class="card__title">{{ t('Recent activity') }}</h2>
          <p v-if="!log.length" class="card__note">
            {{ t('Nothing has happened here yet.') }}
          </p>
          <ul v-else class="card__rows activity">
            <li v-for="entry in log" :key="entry.id" class="activity__entry">
              <span class="activity__what">{{ describe(entry) + ' ' }}</span>
              <span class="card__note activity__who">
                <span dir="auto">{{ entry.actor ? entry.actor.name || entry.actor.username : t('Somebody') }}</span>
                ·
                {{ formatDate(entry.when) }}
              </span>
              <ul v-if="entry.objects.length" class="activity__objects">
                <li
                  v-for="touched in entry.objects.slice(0, NAMES_SHOWN)"
                  :key="touched.key"
                  class="activity__object"
                  dir="auto"
                >
                  {{ touched.name || t('(untitled)') }}
                </li>
                <li v-if="entry.objects.length > NAMES_SHOWN" class="activity__more">
                  {{
                    t(
                      '{count} more | {count} more',
                      { count: entry.objects.length - NAMES_SHOWN },
                      entry.objects.length - NAMES_SHOWN,
                    )
                  }}
                </li>
              </ul>
            </li>
          </ul>
        </section>
      </div>

      <div class="group__column">
        <form
          v-if="canAdminister"
          class="card"
          @submit.prevent="rename(editedName, editedDescription)"
        >
          <h2 class="card__title">{{ t('Settings') }}</h2>
          <AppTextField v-model="editedName" :label="t('Name')" />
          <AppTextField
            v-model="editedDescription"
            :label="t('Description')"
            :hint="t('Sync clients see this as group {id}.', { id: open.groupId })"
          />
          <AppButton type="submit" :loading="store.busy">{{ t('Save') }}</AppButton>
        </form>

        <section v-if="canAdminister" class="card">
          <h2 class="card__title">{{ t('Who may do what') }}</h2>
          <label class="choice">
            <span>{{ t('Visibility') }}</span>
            <select
              class="control"
              :value="open.type"
              @change="setPolicy('type', ($event.target as HTMLSelectElement).value)"
            >
              <option value="Private">{{ t('Private') }}</option>
              <option value="PublicClosed">{{ t('Public, invitation only') }}</option>
              <option value="PublicOpen">{{ t('Public') }}</option>
            </select>
          </label>
          <label class="choice">
            <span>{{ t('Who may read the library') }}</span>
            <select
              class="control"
              :value="open.libraryReading"
              @change="setPolicy('libraryReading', ($event.target as HTMLSelectElement).value)"
            >
              <option value="members">{{ t('Members') }}</option>
              <option value="all">{{ t('Anyone') }}</option>
            </select>
          </label>
          <p v-if="open.libraryReading === 'all' && open.type === 'Private'" class="card__note">
            {{ t('A private group stays private whatever this says. Make it public as well to share it.') }}
          </p>
          <label class="choice">
            <span>{{ t('Who may add and change items') }}</span>
            <select
              class="control"
              :value="open.libraryEditing"
              @change="setPolicy('libraryEditing', ($event.target as HTMLSelectElement).value)"
            >
              <option value="members">{{ t('Members') }}</option>
              <option value="admins">{{ t('Administrators') }}</option>
            </select>
          </label>
          <label class="choice">
            <span>{{ t('Who may upload files') }}</span>
            <select
              class="control"
              :value="open.fileEditing"
              @change="setPolicy('fileEditing', ($event.target as HTMLSelectElement).value)"
            >
              <option value="none">{{ t('Nobody') }}</option>
              <option value="members">{{ t('Members') }}</option>
              <option value="admins">{{ t('Administrators') }}</option>
            </select>
          </label>
        </section>

        <section class="card">
          <h2 class="card__title">{{ t('Tell me about') }}</h2>
          <p class="card__note">
            {{
              auth.user?.email
                ? t('Sent to {email}, once a group has been quiet for a while.', {
                    email: auth.user.email,
                  })
                : t('Shown in your notifications. Add an email address to receive them as mail too.')
            }}
          </p>
          <ul class="notify">
            <li v-for="kind in NOTIFICATION_KINDS" :key="kind.name">
              <label class="check">
                <input
                  type="checkbox"
                  :checked="open.notifications?.[kind.name] ?? false"
                  @change="
                    setNotification(kind.name, ($event.target as HTMLInputElement).checked)
                  "
                />
                <span>{{ kind.label() }}</span>
              </label>
            </li>
          </ul>
        </section>

        <section v-if="open.owner" class="card">
          <h2 class="card__title">{{ t('Delete this group') }}</h2>
          <p class="card__note">
            {{ t('Everything in it is deleted: items, collections, tags and attachments. Nothing is moved to the trash.') }}
          </p>
          <ConfirmBox
            v-if="confirming === 'delete'"
            role="alert"
            danger
            :action="t('Delete')"
            :busy="store.busy"
            @confirm="destroy"
            @cancel="confirming = null"
          >
            {{ t('Delete “{name}” and everything in it?', { name: open.name }) }}
          </ConfirmBox>
          <AppButton v-else variant="outlined" danger @click="confirming = 'delete'">
            {{ t('Delete') }}
          </AppButton>
        </section>
      </div>
    </div>
  </section>
</template>

<style scoped>
@import '@/styles/surfaces.css';

.groups__back {
  margin-inline-start: -0.5rem;
}

.groups__new {
  max-width: 40rem;
}

/* As many cards side by side as fit, and one on a phone. */
.groups__list {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 20rem), 1fr));
  gap: var(--md-spacing-3);
  margin: 0;
  padding: 0;
  list-style: none;
}

/* A group in the list is a card you can press: the shared recipe, plus the
   tighter gap a two-line summary wants. */
.groups__group {
  gap: var(--md-spacing-1);
  box-sizing: border-box;
  width: 100%;
  height: 100%;
  padding: var(--md-spacing-4);
}

.group,
.group__column {
  display: flex;
  flex-direction: column;
  gap: var(--md-spacing-4);
  min-width: 0;
}

@media (min-width: 56rem) {
  .group {
    display: grid;
    grid-template-columns: minmax(0, 7fr) minmax(0, 6fr);
    align-items: start;
  }
}

.choice {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--md-spacing-1) var(--md-spacing-4);
  font-size: var(--md-sys-typescale-body-medium-size);
}

.member {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--md-spacing-1) var(--md-spacing-2);
  padding-block: var(--md-spacing-2);
}

.member__who {
  flex: 1 1 8rem;
  min-width: 0;
}

.member__name {
  margin: 0;
  overflow-wrap: anywhere;
}

.member__permission {
  flex: 0 1 14rem;
  min-width: 0;
}

.member > .app-menu {
  margin-inline-start: auto;
}

.activity__entry {
  padding-block: var(--md-spacing-2);
  font-size: var(--md-sys-typescale-body-medium-size);
}

.activity__objects {
  margin: 0;
  padding: 0;
  color: var(--md-sys-color-on-surface-variant);
  list-style: none;
}

.activity__object,
.activity__more {
  overflow-wrap: anywhere;
}

.notify {
  margin: 0;
  padding: 0;
  list-style: none;
}

.invite {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: var(--md-spacing-3);
}

.invite > :first-child {
  flex: 1 1 100%;
}

.invite .choice {
  justify-content: flex-start;
}

</style>
