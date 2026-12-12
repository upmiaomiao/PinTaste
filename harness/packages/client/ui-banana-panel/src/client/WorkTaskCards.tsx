/** Recommended work prompts only edit the unsent draft. Requirements remain conversation-owned. */
import { useRef } from 'react'
import type { PropsLocale, PropsRuntime } from '@deepseek-ai/dsh-client-ui-slots'
import type {} from '@deepseek-ai/dsh-client-ui-conversation/client'
import { isGenerationWorkSession } from './generation-settings.ts'
import css from './WorkTaskCards.module.css'
import { WorkOnboarding } from './WorkOnboarding.tsx'

type Props = PropsRuntime<'conversation.hero.suggestions'> & PropsLocale<'bananaPanel'> & { usePreferences: (select: (s: { boundTaskMode: string | null; taskMode: string }) => boolean) => boolean }
const TASKS = ['deck', 'pages', 'figure'] as const
const ICON_PATHS = {
  deck: 'M3 4h18v12H3ZM8 20h8M12 16v4M7 8h10M7 12h6',
  pages: 'M7 3h12v14H7ZM4 7v14h12M10 8h6M10 12h4',
  figure: 'M2 9h5v6H2Zm8 0h5v6h-5Zm8 0h5v6h-5ZM7 12h3m-2-2 2 2-2 2M15 12h3m-2-2 2 2-2 2',
} as const

/**
 * Render optional tasks without submitting or changing attachments.
 * @param props - optional Session input, availability and localized task copy.
 * @returns the three starting buttons for the empty work composer, or null for other presets.
 */
export function WorkTaskCards({ sessionId, useSessions, useInput, inputActions, disabled, onRequestWorkspace, usePreferences, t }: Props) {
  const work = useSessions(state => sessionId === undefined || isGenerationWorkSession(state.byId[sessionId]))
  // op219: the header switch decides which start the empty page shows.
  const relayout = usePreferences(s => (s.boundTaskMode ?? s.taskMode) === 'relayout')
  const input = useInput(state => state)
  const root = useRef<HTMLElement>(null)
  if (!work) return null
  const editing = input !== undefined && input.phase !== 'plain'
  const available = !disabled && inputActions !== undefined && input !== undefined && !editing
  const choose = (prompt: string) => {
    if (!available) { if (!editing) onRequestWorkspace?.(); return }
    const draft = input.draft
    inputActions.setDraft(draft ? draft + '\n\n' + prompt : prompt)
    root.current?.closest('[data-composer-seat]')?.querySelector<HTMLElement>(
      '[role="textbox"][contenteditable="true"]:not([aria-disabled="true"]),textarea:not(:disabled)',
    )?.focus({ preventScroll: true })
  }
  return <section ref={root} className={css.root} aria-label={t('workTasks.label')}>
    <p className={css.hint}>{t(relayout ? 'workMode.editHint' : 'current.startHint')}</p>
    {/* op201: first-run questionnaire + guide; English when the locale's own label is English. */}
    <WorkOnboarding en={t('workTasks.label') !== '从一个工作任务开始'} onStart={() => choose(t('workTasks.deck.prompt'))} />
    {relayout ? <WorkEditStart choose={choose} available={available} editing={editing} onRequestWorkspace={onRequestWorkspace} t={t} /> : <div className={css.grid}>{TASKS.map((task, index) => <button type="button" key={task}
      className={css.card} disabled={!available && (editing || onRequestWorkspace === undefined)}
      onClick={() => choose(t(`workTasks.${task}.prompt`))}>
      <span className={css.icon} data-tone={index} aria-hidden="true"><svg width="24" height="24" viewBox="0 0 24 24" fill="none"><path d={ICON_PATHS[task]} stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" /></svg></span>
      <strong>{t(`workTasks.${task}.title`)}</strong><span className={css.description}>{t(`workTasks.${task}.description`)}</span>
    </button>)}</div>}
  </section>
}

/** op219: edit mode replaces the three create cards with what to upload and what happens (style in lib/client.js). */
function WorkEditStart({ choose, available, editing, onRequestWorkspace, t }: { choose(prompt: string): void; available: boolean; editing: boolean; onRequestWorkspace?: () => void; t: Props['t'] }) {
  return <div className="wuyuEditStart">
    <strong>{t('workMode.editTitle')}</strong>
    <ol><li>{t('workMode.editStep1')}</li><li>{t('workMode.editStep2')}</li><li>{t('workMode.editStep3')}</li></ol>
    <p>{t('workMode.editLimits')}</p>
    <button type="button" disabled={!available && (editing || onRequestWorkspace === undefined)} onClick={() => choose(t('workMode.editPrompt'))}>{t('workMode.editStart')}</button>
  </div>
}
