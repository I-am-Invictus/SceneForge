import type { BatchSubject } from '../types/jobs'

// Mirrors backend/app/services/batch.py::build_effective_prompt exactly, so the
// review screen shows the same effective instructions the server stores on each
// job. Keep the two in lockstep.
const SUBJECT_CLAUSE: Partial<Record<BatchSubject, string>> = {
  male: 'The person in the scene must be male.',
  female: 'The person in the scene must be female.',
}

export function buildEffectivePrompt(
  basePrompt: string,
  universalInstructions: string,
  subject: BatchSubject,
): string {
  const parts: string[] = []
  const universal = (universalInstructions || '').trim()
  if (universal) parts.push(universal)
  const clause = SUBJECT_CLAUSE[subject]
  if (clause) parts.push(clause)
  // Mirror backend build_effective_prompt: normalize sentence boundaries (strip
  // trailing periods, rejoin with a single ". ") so no doubled periods appear.
  const universalText = parts
    .map((p) => p.replace(/[\s.]+$/, '').trim())
    .join('. ')
    .trim()

  const base = (basePrompt || '').trim().replace(/[\s.]+$/, '').trim()
  if (base && universalText) return `${base}. ${universalText}`
  return base || universalText
}
