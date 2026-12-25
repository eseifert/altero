import { nextTick, onBeforeUnmount, onMounted, ref, watch, type Ref, type ShallowRef } from 'vue'

/**
 * How the library's panes share a window that cannot hold them all.
 *
 * Three widths, and the stylesheet draws the same three: everything side by
 * side, the tree folded into a drawer, and one pane at a time. The script only
 * has to know which one is on screen where it changes what a press means.
 */
export const NARROW = '(max-width: 60rem)'
export const COMPACT = '(max-width: 40rem)'

/** Whether ``query`` matches, followed for as long as the component is mounted. */
export function useMedia(query: string): Ref<boolean> {
  const media = window.matchMedia(query)
  const matches = ref(media.matches)
  const follow = () => (matches.value = media.matches)
  onMounted(() => {
    follow()
    media.addEventListener('change', follow)
  })
  onBeforeUnmount(() => media.removeEventListener('change', follow))
  return matches
}

/** Everything a keyboard can stop at. */
const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])'

/**
 * Put everything outside ``element`` out of reach, and return how to undo it.
 *
 * `inert` does it where the browser has it. Before Safari 15.5 and Firefox 112
 * it is an attribute like any other, which is why the drawer also keeps Tab
 * inside itself. A dialog opened from the drawer arrives later and stays live.
 */
export function isolate(element: HTMLElement): () => void {
  const shut: Element[] = []
  for (let node = element; node.parentElement && node !== document.body; node = node.parentElement) {
    for (const sibling of Array.from(node.parentElement.children)) {
      if (sibling === node || sibling.hasAttribute('inert') || sibling.hasAttribute('data-scrim')) continue
      sibling.setAttribute('inert', '')
      shut.push(sibling)
    }
  }
  return () => shut.forEach((sibling) => sibling.removeAttribute('inert'))
}

export interface Drawer {
  open: Ref<boolean>
  /** Whether the page behind it is out of reach. Not while something is being
   *  carried into it: the pointer holding it is already busy. */
  modal: Ref<boolean>
  show: (options?: { modal?: boolean }) => Promise<void>
  hide: () => void
  /** Keys pressed inside it: Escape closes, and Tab goes round. */
  keydown: (event: KeyboardEvent) => void
}

/** A pane that slides over the page and gives the focus back when it leaves. */
export function useDrawer(element: Readonly<ShallowRef<HTMLElement | null>>): Drawer {
  const open = ref(false)
  const modal = ref(false)
  let release: (() => void) | null = null
  let opener: HTMLElement | null = null

  async function show(options: { modal?: boolean } = {}): Promise<void> {
    if (open.value) return
    open.value = true
    modal.value = options.modal !== false
    if (!modal.value) return
    opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
    await nextTick()
    if (!open.value || !element.value) return
    release = isolate(element.value)
    element.value.querySelector<HTMLElement>(FOCUSABLE)?.focus({ preventScroll: true })
  }

  function hide(): void {
    if (!open.value) return
    const inside = element.value?.contains(document.activeElement)
    open.value = false
    modal.value = false
    release?.()
    release = null
    if (inside) opener?.focus({ preventScroll: true })
    opener = null
  }

  function keydown(event: KeyboardEvent): void {
    if (!modal.value || event.defaultPrevented) return
    if (event.key === 'Escape') {
      event.preventDefault()
      hide()
      return
    }
    if (event.key !== 'Tab') return
    const stops = Array.from(element.value?.querySelectorAll<HTMLElement>(FOCUSABLE) ?? [])
    const leaving = event.shiftKey ? stops[0] : stops[stops.length - 1]
    if (document.activeElement !== leaving) return
    event.preventDefault()
    stops[event.shiftKey ? stops.length - 1 : 0]?.focus()
  }

  onBeforeUnmount(() => release?.())
  return { open, modal, show, hide, keydown }
}

/**
 * Let the browser's Back close what covers the page, as it does in an app.
 *
 * Opening adds an entry for the address already on screen. Closing it any
 * other way takes that entry out again, so Back never has to be pressed twice.
 * `close` may leave something open -- a note going back to its item -- which
 * then gets an entry of its own.
 */
export function useBackCloses(open: Readonly<Ref<boolean>>, close: () => unknown): void {
  let leaving = false
  const marked = () => Boolean((history.state as { pane?: boolean } | null)?.pane)
  // The router keeps its own place in the entry, so what is there is kept.
  const mark = () => {
    if (!marked()) history.pushState({ ...history.state, pane: true }, '')
  }

  async function popped(): Promise<void> {
    if (leaving) {
      leaving = false
      if (open.value) mark()
      return
    }
    if (!open.value || marked()) return
    await close()
    await nextTick()
    if (open.value) mark()
  }

  watch(open, (now) => {
    if (now) {
      if (!leaving) mark()
    } else if (marked() && !leaving) {
      leaving = true
      history.back()
    }
  }, { flush: 'post' })

  onMounted(() => {
    window.addEventListener('popstate', popped)
    if (open.value) mark()
    // An entry left behind by a page that was left with its pane open.
    else if (marked()) history.replaceState({ ...history.state, pane: false }, '')
  })
  onBeforeUnmount(() => window.removeEventListener('popstate', popped))
}
