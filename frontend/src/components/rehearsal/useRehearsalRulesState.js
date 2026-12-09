import { useState, useCallback } from 'react'
import { DEFAULT_REHEARSAL_CONSTRAINTS } from '../../utils/rehearsal'
import {
  mergeServerConstraints,
  removeRuleChipFromConstraints,
  stripChipFragmentFromRulesText,
} from '../../utils/rehearsalDirector'

export function useRehearsalRulesState() {
  const [constraints, setConstraints] = useState(DEFAULT_REHEARSAL_CONSTRAINTS)
  const [optionsData, setOptionsData] = useState(null)
  const [optionsLoading, setOptionsLoading] = useState(false)
  const [optionsError, setOptionsError] = useState(null)
  const [optionsStale, setOptionsStale] = useState(false)

  const [rulesText, setRulesText] = useState('')
  const [activeChips, setActiveChips] = useState([])
  const [unparsedFragments, setUnparsedFragments] = useState([])
  const [question, setQuestion] = useState(null)
  const [questionCandidates, setQuestionCandidates] = useState([])
  const [questionFragment, setQuestionFragment] = useState(null)
  const [hoursProposal, setHoursProposal] = useState(null)

  const resetOptions = useCallback(() => {
    setOptionsData(null)
    setOptionsError(null)
    setOptionsStale(false)
  }, [])

  const resetParsedRules = useCallback(() => {
    setActiveChips([])
    setUnparsedFragments([])
    setQuestion(null)
    setQuestionCandidates([])
    setQuestionFragment(null)
    setHoursProposal(null)
  }, [])

  const applyServerOptionsResult = useCallback((result) => {
    setOptionsData(result)
    setOptionsStale(false)
    if (result?.constraints) {
      setConstraints((prev) => mergeServerConstraints(result.constraints, prev))
    }
    setActiveChips(Array.isArray(result?.chips) ? result.chips : [])
    setUnparsedFragments(Array.isArray(result?.unparsed_fragments) ? result.unparsed_fragments : [])
    setQuestion(result?.question || null)
    setQuestionCandidates(Array.isArray(result?.question_candidates) ? result.question_candidates : [])
    setQuestionFragment(result?.question_fragment || null)
    setHoursProposal(result?.hours_proposal || null)
  }, [])

  const handleChangeConstraints = useCallback((next) => {
    setConstraints(next)
    setOptionsStale(true)
  }, [])

  const handleChangeRulesText = useCallback((nextText) => {
    setRulesText(nextText)
    setOptionsStale(true)
  }, [])

  const handleRemoveChip = useCallback((chip) => {
    setConstraints((prev) => removeRuleChipFromConstraints(chip, prev))
    setRulesText((prev) => stripChipFragmentFromRulesText(prev, chip))
    setActiveChips((prev) => prev.filter((c) => c.id !== chip.id))
    setOptionsStale(true)
  }, [])

  const handleSelectQuestionCandidate = useCallback((candidate) => {
    const tid = Number(candidate.task_id)
    setConstraints((prev) => {
      const existing = Array.isArray(prev.protectedTaskIds) ? prev.protectedTaskIds : []
      return existing.includes(tid) ? prev : { ...prev, protectedTaskIds: [...existing, tid] }
    })
    setActiveChips((prev) => {
      const chipId = `protected_task:${tid}`
      if (prev.some((c) => c.id === chipId)) return prev
      return [...prev, { id: chipId, kind: 'protected_task', label: `Don't move "${candidate.title}"`, value: tid, task_id: tid }]
    })
    if (questionFragment) {
      setRulesText((prev) => stripChipFragmentFromRulesText(prev, { fragment: questionFragment }))
    }
    setQuestion(null)
    setQuestionCandidates([])
    setQuestionFragment(null)
    setOptionsStale(true)
  }, [questionFragment])

  // Confirmed or declined: either way the sentence is handled, so remove it from the rules text.
  const dismissHoursProposal = useCallback(() => {
    const fragments = String(hoursProposal?.fragment || '').split('; ').filter(Boolean)
    if (fragments.length > 0) {
      setRulesText((prev) => fragments.reduce((txt, fragment) => stripChipFragmentFromRulesText(txt, { fragment }), prev))
    }
    setHoursProposal(null)
  }, [hoursProposal])

  const handleDismissQuestion = useCallback(() => {
    if (questionFragment) {
      setRulesText((prev) => stripChipFragmentFromRulesText(prev, { fragment: questionFragment }))
    }
    setQuestion(null)
    setQuestionCandidates([])
    setQuestionFragment(null)
  }, [questionFragment])

  return {
    constraints,
    optionsData,
    optionsLoading,
    setOptionsLoading,
    optionsError,
    setOptionsError,
    optionsStale,
    rulesText,
    activeChips,
    unparsedFragments,
    question,
    questionCandidates,
    hoursProposal,
    dismissHoursProposal,
    resetOptions,
    resetParsedRules,
    applyServerOptionsResult,
    handleChangeConstraints,
    handleChangeRulesText,
    handleRemoveChip,
    handleSelectQuestionCandidate,
    handleDismissQuestion,
  }
}
