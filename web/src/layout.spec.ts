import { mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { defineComponent, h, nextTick, ref, useTemplateRef } from 'vue'

import { isolate, useBackCloses, useDrawer, type Drawer } from './layout'

let page: HTMLElement
beforeEach(() => {
  page = document.createElement('main')
  document.body.append(page)
})
afterEach(() => page.remove())

const inert = (selector: string) => document.querySelector(selector)!.hasAttribute('inert')

describe('isolate', () => {
  it('shuts what is around an element, at every level, and gives it back', () => {
    page.innerHTML = '<header></header><div id="view"><nav></nav><section></section><div data-scrim></div></div>'
    const undo = isolate(document.querySelector('nav')!)
    expect([inert('header'), inert('section')]).toEqual([true, true])
    expect([inert('nav'), inert('#view'), inert('[data-scrim]')]).toEqual([false, false, false])
    undo()
    expect(document.querySelectorAll('[inert]')).toHaveLength(0)
  })

  it('leaves alone what something else had shut already', () => {
    page.innerHTML = '<nav></nav><section inert></section>'
    isolate(document.querySelector('nav')!)()
    expect(inert('section')).toBe(true)
  })
})

describe('useDrawer', () => {
  function drawer(): Drawer {
    let made!: Drawer
    mount(defineComponent({
      setup() {
        made = useDrawer(useTemplateRef<HTMLElement>('pane'))
        return () => [
          h('button', { id: 'opener' }),
          h('nav', { ref: 'pane', onKeydown: made.keydown }, [h('button', { id: 'first' }), h('button', { id: 'last' })]),
        ]
      },
    }), { attachTo: page })
    document.querySelector<HTMLElement>('#opener')!.focus()
    return made
  }
  const press = (key: string, shiftKey = false) =>
    document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key, shiftKey, bubbles: true, cancelable: true }))

  it('takes the focus, keeps Tab going round, and gives the focus back on Escape', async () => {
    const made = drawer()
    await made.show()
    expect(document.activeElement!.id).toBe('first')
    expect(inert('#opener')).toBe(true)
    press('Tab', true)
    expect(document.activeElement!.id).toBe('last')
    press('Tab')
    expect(document.activeElement!.id).toBe('first')
    press('Escape')
    expect(made.open.value).toBe(false)
    expect(inert('#opener')).toBe(false)
    expect(document.activeElement!.id).toBe('opener')
  })

  it('opens under something being carried without taking the page away', async () => {
    const made = drawer()
    await made.show({ modal: false })
    expect([made.open.value, made.modal.value]).toEqual([true, false])
    expect(inert('#opener')).toBe(false)
    expect(document.activeElement!.id).toBe('opener')
  })
})

describe('useBackCloses', () => {
  const settled = () => new Promise((done) => setTimeout(done, 20))
  const pane = () => Boolean((history.state as { pane?: boolean } | null)?.pane)

  it('closes the pane on Back, and takes its entry out when closed otherwise', async () => {
    const open = ref(false)
    let closed = 0
    const wrapper = mount(defineComponent({
      setup() {
        useBackCloses(open, () => {
          closed += 1
          open.value = false
        })
        return () => null
      },
    }))
    open.value = true
    await nextTick()
    expect(pane()).toBe(true)
    history.back()
    await settled()
    expect([closed, open.value, pane()]).toEqual([1, false, false])

    open.value = true
    await nextTick()
    expect(pane()).toBe(true)
    open.value = false
    await settled()
    expect([closed, pane()]).toEqual([1, false])
    wrapper.unmount()
  })
})
