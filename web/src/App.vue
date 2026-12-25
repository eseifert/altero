<script setup lang="ts">
import { computed, onMounted, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'

import AppButton from '@/components/AppButton.vue'
import AppIcon from '@/components/AppIcon.vue'
import SvgIcon from '@/components/SvgIcon.vue'
import ThemeMenu from '@/components/ThemeMenu.vue'
import ToastHost from '@/components/ToastHost.vue'
import { sidebarIcon } from '@/items/sidebaricons'
import { reopenedLinks } from '@/linktoken'
import { writeEdits } from '@/notes/unsaved'
import { useAuthStore } from '@/stores/auth'
import { useGroupStore } from '@/stores/groups'
import { useLibraryStore } from '@/stores/library'
import { useNotificationStore } from '@/stores/notifications'
import { useShareStore } from '@/stores/shares'
import { useLocaleStore } from '@/stores/locale'
import { useThemeStore } from '@/stores/theme'
import { useUploadStore } from '@/stores/uploads'
import { useTouchPress } from '@/touchpress'

const { t } = useI18n()

const auth = useAuthStore()
const theme = useThemeStore()
const locale = useLocaleStore()
const notifications = useNotificationStore()
const groups = useGroupStore()
const library = useLibraryStore()
const shares = useShareStore()
const uploads = useUploadStore()
const router = useRouter()
const route = useRoute()
useTouchPress()

/* The sign-in screens are centred on an empty page; the library gets the
   full shell with a header. Needing an account is what usually tells them
   apart, but not always: a profile page is read by strangers and is still a
   page of content, so a route can ask for the frame with `shell`. */
const bare = computed(() => route.meta.requiresAuth !== true && route.meta.shell !== true)

/* Reading text wants a narrow measure; browsing a library wants room. The
   library is three panes side by side, and at the reading width the middle one
   is left with a few characters of title. */
const wide = computed(() => route.name === 'library')

/* Verification gates notifications and nothing else, so this is a reminder
   rather than a wall. */
const unconfirmed = computed(
  () => auth.isAuthenticated && auth.user?.email !== null && !auth.user?.emailVerified,
)

onMounted(() => {
  theme.initialise()
  // Before anything is drawn: the browser's language and zone are what every
  // screen falls back to until the account says otherwise.
  locale.initialise()
  auth.loadConfig()
})

/* Loaded once signed in, and again whenever that changes: a badge left over
   from the previous account would be both wrong and a small disclosure. */
watch(
  () => auth.isAuthenticated,
  (signedIn) => {
    if (signedIn) {
      notifications.load()
    } else {
      notifications.reset()
      groups.reset()
      // The open library too -- its items, notes and selection -- or whoever
      // signs in next in this tab sees the last account's until they switch.
      library.reset()
      shares.reset()
      // The names of the files that failed, and any still being sent.
      uploads.reset()
    }
  },
  { immediate: true },
)

async function signOut(): Promise<void> {
  await writeEdits()
  await auth.logout()
  notifications.reset()
  // A list of somebody else's groups left on screen is both wrong and a small
  // disclosure, exactly as a stale notification badge would be.
  groups.reset()
  await router.push({ name: 'sign-in' })
}
</script>

<template>
  <div class="shell" :class="{ 'shell--bare': bare, 'shell--wide': wide }">
    <a class="skip-link" href="#content">{{ t('Skip to content') }}</a>

    <header class="shell__bar">
      <!--
        Two files, one for each scheme, because the mark is drawn in the teal
        of the palette it sits in. Which one shows is decided in CSS rather
        than here: the theme store only stamps the root once Vue has mounted,
        and a logo chosen in script would be the light one for a frame on a
        dark screen. The link is named once, on itself, so it reads as one
        thing however many images CSS is showing.
      -->
      <RouterLink class="shell__brand" :to="{ name: 'library' }" aria-label="altero">
        <img class="shell__logo shell__logo--light" src="@/assets/logo-light.svg" alt="" />
        <img class="shell__logo shell__logo--dark" src="@/assets/logo-dark.svg" alt="" />
      </RouterLink>

      <div class="shell__actions">
        <!-- One container for the glyphs, so that a row of icons says it can
             be pressed before a pointer arrives to prove it. A plain element
             rather than a landmark: each link names itself, and the bar it
             sits in is a banner already. -->
        <div class="toolbar shell__toolbar">
        <RouterLink
          v-if="auth.isAuthenticated"
          class="shell__icon"
          :to="{ name: 'notifications' }"
          :aria-label="
            notifications.unread
              ? t('Notifications, {count} unread', { count: notifications.unread })
              : t('Notifications')
          "
        >
          <AppIcon name="notifications" :size="24" />
          <span v-if="notifications.hasUnread" class="shell__badge">
            {{ notifications.unread > 9 ? '9+' : notifications.unread }}
          </span>
        </RouterLink>
        <RouterLink
          v-if="auth.isAuthenticated"
          class="shell__icon"
          :to="{ name: 'groups' }"
          :aria-label="t('Groups')"
        >
          <AppIcon name="groups" :size="24" />
        </RouterLink>
        <!-- Only for the account that administers the instance, which is
             usually nobody on a personal server. The server refuses these
             screens to everybody else regardless; this keeps a door nobody
             may open out of everybody's way. -->
        <RouterLink
          v-if="auth.user?.administrator"
          class="shell__icon"
          :to="{ name: 'admin' }"
          :aria-label="t('Administration')"
        >
          <!-- Two racked units with a light apiece, matching the sidebar's
               own `server` glyph. -->
          <SvgIcon :icon="sidebarIcon('server')" :size="24" />
        </RouterLink>
        <RouterLink
          v-if="auth.isAuthenticated"
          class="shell__icon"
          :to="{ name: 'settings' }"
          :aria-label="t('Settings')"
        >
          <AppIcon name="settings" :size="24" />
        </RouterLink>
          <ThemeMenu />
        </div>
        <AppButton v-if="auth.isAuthenticated" variant="text" @click="signOut">{{ t('Sign out') }}</AppButton>
        <!-- A page with this frame that nobody is signed in for is a profile
             somebody arrived at from outside. The bar is the only chrome they
             have; without this it offers them no way in at all. -->
        <RouterLink
          v-else-if="!bare"
          class="shell__signin"
          :to="{ name: 'sign-in', query: { next: route.fullPath } }"
        >
          {{ t('Sign in') }}
        </RouterLink>
      </div>
    </header>

    <p v-if="unconfirmed" class="shell__notice" role="status">
      <span>
        <i18n-t keypath="Confirm {address} to receive security notifications and invitations. Your library works either way.">
          <template #address><strong dir="auto">{{ auth.user?.email }}</strong></template>
        </i18n-t>
      </span>
      <AppButton variant="text" @click="auth.resendVerification()">{{ t('Resend') }}</AppButton>
    </p>

    <!-- `tabindex="-1"` so the skip link can put focus here; without it the
         browser scrolls to the landmark and leaves focus in the header. -->
    <main id="content" class="shell__main" tabindex="-1">
      <RouterView :key="reopenedLinks" />
    </main>

    <ToastHost />
  </div>
</template>

<style scoped>
@import '@/styles/surfaces.css';

.shell {
  /* The room at the sides of the bar and of the page under it. A phone has
     none to give away. */
  --page-inline: var(--md-spacing-5);
  /* How tall the bar is, for whatever has to stop underneath it. */
  --shell-bar: calc(3.5rem + env(safe-area-inset-top));

  display: flex;
  flex-direction: column;
  min-height: 100%;
  /* Clear of a phone's notch and home indicator, which the page runs under
     (`viewport-fit=cover`). The larger of the two sides on both, since a
     notch sits on whichever side the phone was turned to and this is about
     the screen, not the direction of the text. Zero everywhere else. */
  padding-inline: max(env(safe-area-inset-left), env(safe-area-inset-right));
  padding-block-end: env(safe-area-inset-bottom);
}

/*
 * A bar set slightly back from the page, the way GitHub's is: a tinted surface
 * and a hairline underneath, rather than the page colour running edge to edge
 * with only a rule to say where the chrome stops. It stays put when the library
 * scrolls, since that is where sign-out and settings live.
 */
.shell__bar {
  position: sticky;
  top: 0;
  z-index: 20;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--md-spacing-4);
  box-sizing: border-box;
  height: var(--shell-bar);
  padding-inline: var(--page-inline);
  padding-block-start: env(safe-area-inset-top);
  border-bottom: 1px solid var(--md-sys-color-outline-variant);
  background: var(--md-sys-color-surface-container);
}

/* The sign-in screens are one card on an empty page; a bar of chrome above it
   would be furniture around nothing. */
.shell--bare .shell__bar {
  position: static;
  border-bottom: none;
  background: none;
}

.shell__main:focus {
  outline: none;
}

/*
 * The mark rides above the line the rest of the bar is centred on.
 *
 * Only the lower half of the artwork is the name; the upper half is the A's
 * ascender, which reads as air rather than as ink. Centring the file would put
 * the word "altero" a quarter of its height below every control beside it, so
 * the whole link is lifted by that quarter -- 0.5rem at the 2rem the mark is
 * drawn -- which lands the word's own centre on the bar's. The lift is on the
 * link rather than on the image so that what is clickable is what is visible.
 */
.shell__brand {
  display: inline-flex;
  align-items: center;
  text-decoration: none;
  transform: translateY(-0.5rem);
}

/*
 * The logo, in whichever scheme is on screen.
 *
 * The same order the tokens use: the system's preference decides it, and
 * `data-theme` from the theme store overrides that in either direction. Both
 * halves are written out for each theme, so an explicit light choice on a dark
 * desktop hides the dark mark rather than merely showing the light one over
 * it.
 */
/* Sized so that the name inside it is a little above the icons across the bar,
   which are drawn at 20px: the mark is the one thing in the header that is not
   a control, and it carries the name. Half of the 2rem is the ascender, which
   leaves the word itself at 1rem. */
.shell__logo {
  display: block;
  width: auto;
  height: 2rem;
}

.shell__logo--dark {
  display: none;
}

@media (prefers-color-scheme: dark) {
  .shell__logo--light {
    display: none;
  }

  .shell__logo--dark {
    display: block;
  }
}

:root[data-theme='light'] .shell__logo--light,
:root[data-theme='dark'] .shell__logo--dark {
  display: block;
}

:root[data-theme='light'] .shell__logo--dark,
:root[data-theme='dark'] .shell__logo--light {
  display: none;
}

/* An icon button in the bar's toolbar: `icon-button`'s shape, with room for
   the badge the notifications one carries. */
.shell__icon {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 2rem;
  height: 2rem;
  border-radius: var(--md-sys-shape-corner-full);
  color: var(--md-sys-color-on-surface-variant);
}

.shell__icon:hover {
  background: var(--md-sys-state-hover-surface);
}

.shell__badge {
  position: absolute;
  top: 4px;
  inset-inline-end: 2px;
  min-width: 16px;
  padding: 0 4px;
  border-radius: var(--md-sys-shape-corner-full);
  background: var(--md-sys-color-primary);
  color: var(--md-sys-color-on-primary);
  font-size: 11px;
  line-height: 16px;
  text-align: center;
}

.shell__signin {
  padding: 0 var(--md-spacing-3);
  color: var(--md-sys-color-primary);
  font-size: var(--md-sys-typescale-label-large-size);
  text-decoration: none;
}

.shell__actions {
  display: flex;
  align-items: center;
  gap: var(--md-spacing-1);
}

.shell__notice {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--md-spacing-3);
  margin: 0;
  padding: var(--md-spacing-1) var(--page-inline);
  background: var(--md-sys-color-secondary-container);
  color: var(--md-sys-color-on-secondary-container);
  font-size: var(--md-sys-typescale-body-medium-size);
}

.shell__main {
  flex: 1;
  width: 100%;
  max-width: 64rem;
  margin: 0 auto;
  padding: var(--md-spacing-4) var(--page-inline) var(--md-spacing-5);
}

/* Still bounded: a table stretched across an ultrawide display is no easier to
   read than a cramped one. */
.shell--wide .shell__main {
  max-width: 110rem;
}

/*
 * Centred across, never down the page. This rule lost its `.shell--bare`
 * prefix at some point and so applied everywhere, which made the main area a
 * flex container that shrank to its contents and re-centred them: selecting a
 * library or opening the detail pane moved every row and button under the
 * pointer. Vertical centring did the same on any page whose height changed.
 */
.shell--bare .shell__main {
  display: flex;
  align-items: flex-start;
  justify-content: center;
  padding-top: var(--md-spacing-7);
}

@media (max-width: 40rem) {
  .shell {
    --page-inline: var(--md-spacing-4);
  }

  .shell__main {
    padding-block-start: var(--md-spacing-3);
  }

  .shell--bare .shell__main {
    padding-block-start: var(--md-spacing-5);
  }
}
</style>
