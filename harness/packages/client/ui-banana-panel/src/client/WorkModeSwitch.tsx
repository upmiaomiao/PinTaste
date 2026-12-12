/** op219: the two PinTaste modes, chosen in the middle of the Work header (ChatGPT-style).
 * Saves through the existing per-conversation preference (task_mode create | relayout); never sends a message.
 * Locked once the conversation is bound to a project. Mirrors lib/client.js (patch_banana_219.py). */
import { useState } from 'react'
import type { InjectFace, PropsLocale, PropsRuntime } from '@deepseek-ai/dsh-client-ui-slots'
import type {} from '@deepseek-ai/dsh-client-ui-conversation/client'
import { isGenerationWorkSession } from './generation-settings.ts'
import type { PreferencesSnapshot } from './presentation-preferences.ts'
import type { HostObservable } from '@deepseek-ai/dsh-client-store'

export interface WorkModeSwitchInjected {
  hooks: { preferences: HostObservable<PreferencesSnapshot> }
  chooseTask(mode: 'create' | 'relayout'): Promise<void>
}
type Props = PropsRuntime<'conversation.work.mode'> & PropsLocale<'bananaPanel'> & InjectFace<WorkModeSwitchInjected> & { onRequestWorkspace?: () => void }

export function WorkModeSwitch({ sessionId, useSessions, usePreferences, chooseTask, onRequestWorkspace, t }: Props) {
  const work = useSessions(state => sessionId === undefined || isGenerationWorkSession(state.byId[sessionId]))
  const mode = usePreferences(s => s.boundTaskMode ?? s.taskMode)
  const bound = usePreferences(s => s.boundTaskMode !== null)
  const status = usePreferences(s => s.status)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  if (!work) return null
  const pick = (next: 'create' | 'relayout') => {
    if (next === mode || busy) return
    if (sessionId === undefined) { onRequestWorkspace?.(); return }
    setBusy(true); setFailed(false)
    chooseTask(next).catch(() => setFailed(true)).finally(() => setBusy(false))
  }
  const locked = bound || busy || status === 'saving'
  const option = (value: 'create' | 'relayout', label: string) => <button key={value} type="button" role="radio"
    aria-checked={mode === value} disabled={locked && mode !== value}
    title={bound && mode !== value ? t('workMode.locked') : undefined} onClick={() => pick(value)}>{label}</button>
  return <div className="wuyuModeSwitch" role="radiogroup" aria-label={t('workMode.label')} data-mode={mode}
    data-failed={failed ? '' : undefined} title={failed ? t('workMode.failed') : undefined}>
    {option('create', t('workMode.create'))}{option('relayout', t('workMode.relayout'))}
  </div>
}
