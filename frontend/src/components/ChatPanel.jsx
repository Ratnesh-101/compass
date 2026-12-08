import React, { useState, useEffect, useRef, useCallback } from 'react'
import useRevealHold from '../hooks/useRevealHold'
import { mergeContinuation, buildAssistantMessage } from '../utils/chatMessages'
import {
  streamQueryFromAssistant,
  fetchConversations,
  fetchConversationMessages,
  fetchMemoryOverview,
  fetchMigrationStatus,
  fetchProfileFacts,
  deleteProfileFact,
  deleteAllProfileFacts,
  fetchParkedThoughts,
  resolveParkedThought,
  fetchChatRecap,
  getCurrentUserId,
} from '../api/client'
import { makeRequestId, failureMessage } from '../utils/chatRequest'
import { shouldAutoResend } from '../utils/autoResend'
import { parseSlashCommand } from '../api/specialistRegistry'
import { isSampleWeekMessage, SAMPLE_WEEK_DISPLAY_TEXT } from '../utils/tourSample'
import ChatHistoryDrawer from './chat/ChatHistoryDrawer'
import ShareModal from './ShareModal'
import ChatChatMessageList from './chat/ChatMessageList'
import ChatInputBar from './chat/ChatInputBar'
import ChatContextBar from './chat/ChatContextBar'
import ChatHeaderToolbar from './chat/ChatHeaderToolbar'
import ParkedThoughtsShelf from './chat/ParkedThoughtsShelf'
import ProfileFactsShelf from './chat/ProfileFactsShelf'

const CONNECT_ERROR = "That took too long and the connection dropped. Your question is saved. Try again?"

export default function ChatPanel({
  messages, setMessages, conversationId, setConversationId, isTyping, onChatComplete,
  tasks = [], backendStatus = '', initialPrompt = null, onClearInitialPrompt = null,
  onOpenMigration = null,
}) {
  const [input, setInput] = useState('')
  const [activeSpecialist, setActiveSpecialist] = useState(null)
  const [streamingText, setStreamingText] = useState('')
  const [isStreaming, setIsStreaming] = useState(false)
  const [continuingMessageId, setContinuingMessageId] = useState(null)
  const [showContext, setShowContext] = useState(false)
  const [showHistoryDrawer, setShowHistoryDrawer] = useState(false)
  const [pastConversations, setPastConversations] = useState([])
  const [pastPlans, setPastPlans] = useState([])
  const [_memoryOverview, setMemoryOverview] = useState(null)
  const [profileFacts, setProfileFacts] = useState({})
  const [parkedThoughts, setParkedThoughts] = useState([])
  const [showParkedShelf, setShowParkedShelf] = useState(false)
  const [loadingHistory, setLoadingHistory] = useState(false)
  const [guestMigrationCount, setGuestMigrationCount] = useState(0)
  const [toast, setToast] = useState(null)
  const toastTimerRef = useRef(null)
  const [sharingConv, setSharingConv] = useState(null)
  const [tone, setTone] = useState(() => {
    try {
      return localStorage.getItem('compass_chat_tone') || 'balanced'
    } catch {
      return 'balanced'
    }
  })
  const [memoryActive, setMemoryActive] = useState(() => {
    try {
      const stored = localStorage.getItem('compass_memory_active')
      return stored !== 'false'
    } catch {
      return true
    }
  })

  const handleToggleMemoryActive = () => {
    setMemoryActive((prev) => {
      const next = !prev
      try {
        localStorage.setItem('compass_memory_active', String(next))
      } catch {
        /* ignore storage access error */
      }
      return next
    })
  }
  const [convMode, setConvMode] = useState(null)
  const [streamingThought, setStreamingThought] = useState('')
  const [streamingStatus, setStreamingStatus] = useState(null)

  const handleToneChange = (newTone) => {
    setTone(newTone)
    try {
      localStorage.setItem('compass_chat_tone', newTone)
    } catch {
      /* ignore storage access error */
    }
  }

  const handleResolveParked = async (thoughtId) => {
    try {
      const ok = await resolveParkedThought(thoughtId)
      if (ok) {
        setParkedThoughts((prev) => prev.filter((p) => p.id !== thoughtId))
        if (showToast) showToast('Parked thought resolved!')
      }
    } catch (e) {
      console.warn('Failed to resolve parked thought:', e)
    }
  }

  const messagesEndRef = useRef(null)
  const streamTimerRef = useRef(null)
  const isSendingRef = useRef(false)
  const activeAbortControllerRef = useRef(null)
  const activeRequestIdRef = useRef(0)
  const { streamDone, holdFinal, flushPendingFinal, cancelRevealHold } = useRevealHold(activeRequestIdRef)
  const autoReopenedRef = useRef(false)
  const convIdRef = useRef(conversationId); convIdRef.current = conversationId
  const initPromptRef = useRef(initialPrompt); initPromptRef.current = initialPrompt
  const reopenMostRecentRef = useRef(null)

  // Load past conversations and memory overview on mount & drawer open
  const loadHistoryData = useCallback(async (isInitialMount = false) => {
    setLoadingHistory(true)
    try {
      const [convs, mem, facts, parked] = await Promise.all([
        fetchConversations(50, true),
        fetchMemoryOverview(),
        fetchProfileFacts(),
        fetchParkedThoughts(),
      ])
      if (convs) {
        const sorted = [...convs].sort((a, b) => {
          if (Boolean(a.is_pinned) !== Boolean(b.is_pinned)) return a.is_pinned ? -1 : 1
          return new Date(b.last_active_at) - new Date(a.last_active_at)
        })
        setPastConversations(sorted)
        // N-022: Automatically reopen the most recent conversation after page refresh
        if (isInitialMount && !autoReopenedRef.current && !convIdRef.current && sorted.length > 0 && (!initPromptRef.current || !initPromptRef.current.trim())) {
          autoReopenedRef.current = true
          reopenMostRecentRef.current?.(sorted)
        }
      }
      if (mem) {
        setMemoryOverview(mem)
        if (mem.recent_plans) setPastPlans(mem.recent_plans)
      }
      if (facts && typeof facts === 'object') {
        setProfileFacts(facts)
      }
      if (Array.isArray(parked)) {
        setParkedThoughts(parked)
      }
      const uid = getCurrentUserId()
      if (uid && uid.includes('@')) {
        const mig = await fetchMigrationStatus()
        if (mig && mig.has_guest_data && mig.guest_conversations_count > 0) {
          setGuestMigrationCount(mig.guest_conversations_count)
        } else {
          setGuestMigrationCount(0)
        }
      }
    } catch (e) {
      console.warn('Error loading history data:', e)
    } finally {
      setLoadingHistory(false)
    }
  }, [])

  useEffect(() => {
    loadHistoryData(true)
  }, [loadHistoryData])

  useEffect(() => {
    if (showHistoryDrawer) {
      loadHistoryData()
    }
  }, [showHistoryDrawer, loadHistoryData])

  const scrollToBottom = () => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }

  useEffect(() => {
    scrollToBottom()
  }, [messages, streamingText, isTyping])

  useEffect(() => {
    return () => {
      if (activeAbortControllerRef.current) {
        activeAbortControllerRef.current.abort()
      }
      if (streamTimerRef.current) {
        clearInterval(streamTimerRef.current)
      }
      if (toastTimerRef.current) {
        clearTimeout(toastTimerRef.current)
      }
    }
  }, [])

  const clearStreamTimer = () => {
    if (streamTimerRef.current) {
      clearInterval(streamTimerRef.current)
      streamTimerRef.current = null
    }
  }

  const handleRecap = async () => {
    if (isStreaming || isTyping || isSendingRef.current) return
    if (!conversationId || messages.length === 0) {
      setMessages(prev => [...prev, { role: 'assistant', text: "This conversation is empty right now, there are no messages to recap." }])
      return
    }
    setMessages(prev => [...prev, { role: 'user', text: "Recap where I left off" }])
    setIsStreaming(true)
    setStreamingText('Generating recap of decisions, open questions, and next steps…')
    try {
      const data = await fetchChatRecap(conversationId)
      setIsStreaming(false); setStreamingText('')
      setMessages(prev => [...prev, { role: 'assistant', text: data?.recap || "Unable to generate recap right now." }])
    } catch (err) {
      console.warn('Recap error:', err)
      setIsStreaming(false); setStreamingText('')
      setMessages(prev => [...prev, { role: 'assistant', text: "Unable to generate recap right now." }])
    }
  }

  const handleSelectMode = (selectedMode, label) => {
    setConvMode(selectedMode)
    handleSend(label, selectedMode)
  }

  const handleSend = async (textToSend, overrideMode = null, explicitSpecialistId = null, isRetry = false, extraMeta = {}) => {
    let text = ''
    let targetMessageId = extraMeta?.targetMessageId || null
    let targetMessageContent = extraMeta?.targetMessageContent || null
    let continueMessageId = extraMeta?.continueMessageId || extraMeta?.continue_message_id || null

    let displayText = extraMeta?.displayText || null

    if (textToSend && typeof textToSend === 'object') {
      text = (textToSend.text || '').trim()
      displayText = textToSend.displayText || displayText
      targetMessageId = textToSend.targetMessageId || targetMessageId
      targetMessageContent = textToSend.targetMessageContent || targetMessageContent
      continueMessageId = textToSend.continue_message_id || textToSend.continueMessageId || continueMessageId
    } else {
      text = (textToSend || input).trim()
    }
    if (!text || isStreaming || isTyping || isSendingRef.current) return

    if (text.toLowerCase() === 'recap where i left off') {
      return handleRecap()
    }

    const activeMode = overrideMode !== null ? overrideMode : convMode
    // A fully typed "/research Compare X and Y" (sent without picking from the menu) must still reach the specialist.
    const typedSlash = !explicitSpecialistId && !activeSpecialist ? parseSlashCommand(text) : null
    if (typedSlash) text = typedSlash.text
    const effectiveSpecialist = activeSpecialist || (typedSlash ? typedSlash.specialist : null)
    const specialistIdToUse = explicitSpecialistId || (effectiveSpecialist ? effectiveSpecialist.id : null)

    // Abort previous in-flight stream if active
    if (activeAbortControllerRef.current) {
      activeAbortControllerRef.current.abort()
    }
    const abortController = new AbortController()
    activeAbortControllerRef.current = abortController
    const requestId = ++activeRequestIdRef.current
    // One id per user send, reused by Retry, so the server never repeats a change it already saved.
    const clientRequestId = extraMeta?.requestId || makeRequestId()

    isSendingRef.current = true
    setInput('')
    setActiveSpecialist(null)
    if (continueMessageId) setContinuingMessageId(continueMessageId)

    const specPrefix = effectiveSpecialist
      ? `[${effectiveSpecialist.icon === 'compass' ? effectiveSpecialist.name : `${effectiveSpecialist.icon} ${effectiveSpecialist.name}`}] `
      : ''
    const userMsgText = `${specPrefix}${text}`

    if (!isRetry && !continueMessageId) {
      setMessages(prev => [...prev, displayText
        ? { role: 'user', text: userMsgText, displayText: `${specPrefix}${displayText}` }
        : { role: 'user', text: userMsgText }])
    }
    setIsStreaming(true)
    setStreamingText('')
    setStreamingThought('')
    setStreamingStatus({ stage: 'thinking', label: 'Understanding your request…' })

    let receivedTokens = ''
    let receivedThought = ''
    let doneSeen = false
    let pendingActionSeen = false
    let gotFirstEvent = false
    // Render free tier: the first request after idle can take up to a minute. Say so instead of looking frozen.
    const wakingHintTimer = setTimeout(() => {
      if (gotFirstEvent || doneSeen || requestId !== activeRequestIdRef.current) return
      setStreamingStatus({ stage: 'thinking', label: 'Still connecting. The server may be waking up, which can take up to a minute.' })
    }, 12000)

    try {
      await streamQueryFromAssistant(text, conversationId, {
        tone,
        mode: activeMode,
        specialistId: specialistIdToUse,
        targetMessageId,
        targetMessageContent,
        continueMessageId,
        signal: abortController.signal,
        requestId: clientRequestId,
        onStatus: (statusEvt) => {
          if (requestId !== activeRequestIdRef.current) return
          gotFirstEvent = true
          clearTimeout(wakingHintTimer)
          setStreamingStatus(statusEvt)
          messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
        },
        onThought: (thoughtChunk) => {
          if (requestId !== activeRequestIdRef.current) return
          receivedThought = receivedThought ? (receivedThought + '\n' + thoughtChunk) : thoughtChunk
          setStreamingThought(receivedThought)
          messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
        },
        onToken: (token, full) => {
          if (requestId !== activeRequestIdRef.current) return
          receivedTokens = full
          setStreamingText(full)
          messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
        },
        onComplete: async (doneData) => {
          if (requestId !== activeRequestIdRef.current) return
          const finalText = (doneData?.response || receivedTokens || '').trim()
          doneSeen = true
          pendingActionSeen = Boolean(doneData?.data?.pending_action)
          setStreamingStatus(null)
          // Swap the streaming bubble for the finished message (immediately, or once the eased-in text caught up).
          const finish = () => {
            setIsStreaming(false)
            setStreamingText('')
            setStreamingThought('')
            isSendingRef.current = false
            if (continueMessageId) {
              setContinuingMessageId(null)
              const addedText = (doneData?.response || receivedTokens || '').trim()
              setMessages(prev => mergeContinuation(prev, continueMessageId, addedText, doneData))
            } else if (finalText) {
              setMessages(prev => [...prev, buildAssistantMessage(finalText, receivedThought, doneData)])
            }
            messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
          }
          // Keep the conversation id and the parent refresh outside the hold so a quick switch cannot lose them.
          // A completed stream with an empty reply is a normal outcome: never re-send the prompt
          if (doneData?.conversation_id && setConversationId) {
            setConversationId(doneData.conversation_id)
          }
          if (onChatComplete) {
            onChatComplete()
          }
          if (receivedTokens && finalText) {
            holdFinal(requestId, finish)
          } else {
            finish()
          }
        },
        onError: async (err) => {
          if (requestId !== activeRequestIdRef.current) return
          if (err?.name === 'AbortError' || abortController.signal.aborted) {
            setIsStreaming(false)
            setStreamingText('')
            setStreamingThought('')
            setContinuingMessageId(null)
            isSendingRef.current = false
            return
          }
          // N-011: Retry once automatically on transient stream interruption
          if (shouldAutoResend({ autoRetried: extraMeta?.autoRetried, committed: err?.committed, doneSeen, pendingActionSeen })) {
            isSendingRef.current = false
            setContinuingMessageId(null)
            return handleSend(textToSend, overrideMode, explicitSpecialistId, true, {
              ...extraMeta,
              autoRetried: true,
              requestId: clientRequestId,
              targetMessageId,
              targetMessageContent,
              continueMessageId,
            })
          }
          console.warn('[SSE Stream Error]', err)
          setIsStreaming(false)
          setStreamingText('')
          setStreamingThought('')
          setStreamingStatus(null)
          setContinuingMessageId(null)
          isSendingRef.current = false
          const partialText = (err?.partialResponse || receivedTokens || '').trim()
          setMessages(prev => [...prev, failureMessage({
            err, partialText, prompt: text, specialistId: specialistIdToUse, requestId: clientRequestId,
            thought: receivedThought, fallbackError: CONNECT_ERROR,
          })])
          if (err?.committed && onChatComplete) onChatComplete()
        }
      })
    } catch (err) {
      if (requestId !== activeRequestIdRef.current) return
      if (err?.name === 'AbortError' || abortController.signal.aborted) {
        setIsStreaming(false)
        setStreamingText('')
        setStreamingThought('')
        setContinuingMessageId(null)
        isSendingRef.current = false
        return
      }
      // N-011: Retry once automatically on transient stream interruption
      if (shouldAutoResend({ autoRetried: extraMeta?.autoRetried, committed: err?.committed, doneSeen, pendingActionSeen })) {
        isSendingRef.current = false
        setContinuingMessageId(null)
        return handleSend(textToSend, overrideMode, explicitSpecialistId, true, {
          ...extraMeta,
          autoRetried: true,
          requestId: clientRequestId,
          targetMessageId,
          targetMessageContent,
          continueMessageId,
        })
      }
      console.warn('[SSE Stream Failed]', err)
      setIsStreaming(false)
      setStreamingText('')
      setStreamingThought('')
      setContinuingMessageId(null)
      isSendingRef.current = false
      const partialText = (err?.partialResponse || receivedTokens || '').trim()
      setMessages(prev => [...prev, failureMessage({
        err, partialText, prompt: text, specialistId: specialistIdToUse, requestId: clientRequestId,
        thought: receivedThought, fallbackError: CONNECT_ERROR,
      })])
      if (err?.committed && onChatComplete) onChatComplete()
    } finally {
      clearTimeout(wakingHintTimer)
    }
  }

  const handleContinueResponse = (msg) => {
    // A message that has just finished streaming has no database id yet (it is saved in the background).
    // 'last' tells the server to continue the newest assistant message of this conversation.
    const targetId = msg?.id || 'last'
    handleSend({
      text: "Continue response",
      continue_message_id: targetId,
      continueMessageId: targetId,
    })
  }

  const handleRetry = (msgIndex, retryPrompt, retrySpecialistId = null, retryRequestId = null) => {
    setMessages(prev => prev.filter((_, idx) => idx !== msgIndex))
    handleSend(retryPrompt, null, retrySpecialistId, true, { requestId: retryRequestId })
  }

  const handleSendRef = useRef(handleSend)
  useEffect(() => {
    handleSendRef.current = handleSend
  })

  useEffect(() => {
    if (initialPrompt && initialPrompt.trim()) {
      const promptToRun = initialPrompt.trim()
      if (onClearInitialPrompt) onClearInitialPrompt()
      handleSendRef.current(isSampleWeekMessage(promptToRun)
        ? { text: promptToRun, displayText: SAMPLE_WEEK_DISPLAY_TEXT }
        : promptToRun)
    }
  }, [initialPrompt, onClearInitialPrompt])

  const handleNewChat = () => {
    activeRequestIdRef.current += 1
    if (activeAbortControllerRef.current) {
      activeAbortControllerRef.current.abort()
      activeAbortControllerRef.current = null
    }
    clearStreamTimer()
    cancelRevealHold()
    setIsStreaming(false); setStreamingText(''); setStreamingThought(''); setStreamingStatus(null); isSendingRef.current = false; setConvMode(null)
    setMessages([{ role: 'assistant', text: "New conversation started! How can I help you plan today?" }])
    if (setConversationId) setConversationId(null)
    setShowHistoryDrawer(false)
  }

  const handleSelectPastChat = async (pastConvId) => {
    activeRequestIdRef.current += 1
    const loadRequestId = activeRequestIdRef.current
    if (activeAbortControllerRef.current) {
      activeAbortControllerRef.current.abort()
      activeAbortControllerRef.current = null
    }
    clearStreamTimer()
    cancelRevealHold()
    setIsStreaming(false); setStreamingText(''); setStreamingThought(''); setStreamingStatus(null); isSendingRef.current = false; setConvMode(null)
    try {
      if (setConversationId) setConversationId(pastConvId)
      const msgs = await fetchConversationMessages(pastConvId)
      // A newer send, new chat or other selection superseded this load: drop the stale result.
      if (loadRequestId !== activeRequestIdRef.current) return
      if (msgs && msgs.length > 0) {
        setMessages(msgs)
      } else {
        setMessages([
          { role: 'assistant', text: 'Resumed conversation. All memory from previous sessions is loaded. What would you like to discuss next?' }
        ])
      }
      setShowHistoryDrawer(false)
    } catch (e) {
      console.warn('Failed to load past conversation:', e)
    }
  }

  const showToast = (msg) => {
    if (toastTimerRef.current) {
      clearTimeout(toastTimerRef.current)
    }
    setToast(msg)
    toastTimerRef.current = setTimeout(() => setToast(null), 2500)
  }
  const handleDeleteFact = async (k) => {
    if (await deleteProfileFact(k)) {
      setProfileFacts(prev => { const n = { ...prev }; delete n[k]; return n })
      showToast(`Forgotten: ${k}`)
    }
  }
  const handleForgetAllFacts = async () => {
    if (await deleteAllProfileFacts()) { setProfileFacts({}); showToast('All personal facts forgotten') }
  }
  reopenMostRecentRef.current = (sorted) => handleSelectPastChat(sorted[0].id)

  const handleSelectPastPlan = (plan) => {
    setMessages(prev => [
      ...prev,
      {
        role: 'assistant',
        text: `📋 **Loaded Past Plan: "${plan.goal}"**\n- **Status:** ${plan.status.toUpperCase()}\n- **Executed on:** ${new Date(plan.created_at).toLocaleString()}\n\nI have this plan in active context. Would you like me to adjust deadlines, reschedule items, or check for conflicts?`
      }
    ])
    setShowHistoryDrawer(false)
  }

  const handleShareChat = (conv) => {
    setSharingConv(conv)
  }

  const isInputDisabled = isStreaming || isTyping
  const isOnline = backendStatus.toLowerCase().includes('neon') ||
    backendStatus.toLowerCase().includes('live') ||
    backendStatus.toLowerCase().includes('connected') ||
    backendStatus.toLowerCase().includes('ready')
  const overdueCount = tasks.filter(t => (t.countdown || '').toLowerCase().includes('overdue')).length

  return (
    <div style={{ display: 'flex', flexDirection: 'column', flex: 1, height: '100%', minWidth: 0, background: 'var(--bg-app)', position: 'relative' }}>
      <ChatHeaderToolbar
        showHistoryDrawer={showHistoryDrawer}
        setShowHistoryDrawer={setShowHistoryDrawer}
        pastConversations={pastConversations}
        isOnline={isOnline}
        memoryActive={memoryActive}
        onToggleMemoryActive={handleToggleMemoryActive}
        tone={tone}
        handleToneChange={handleToneChange}
        showParkedShelf={showParkedShelf}
        setShowParkedShelf={setShowParkedShelf}
        parkedThoughts={parkedThoughts}
        showContext={showContext}
        setShowContext={setShowContext}
        handleRecap={handleRecap}
        handleNewChat={handleNewChat}
        isInputDisabled={isInputDisabled}
        tasks={tasks}
      />

      {/* Main Body: History Drawer + Chat View */}
      <div style={{ display: 'flex', flex: 1, minHeight: 0, overflow: 'hidden' }}>
        <ChatHistoryDrawer
          isOpen={showHistoryDrawer}
          onClose={() => setShowHistoryDrawer(false)}
          pastConversations={pastConversations}
          setPastConversations={setPastConversations}
          pastPlans={pastPlans}
          loadingHistory={loadingHistory}
          conversationId={conversationId}
          guestMigrationCount={guestMigrationCount}
          onOpenMigration={onOpenMigration}
          onSelectPastChat={handleSelectPastChat}
          onNewChat={handleNewChat}
          onSelectPastPlan={handleSelectPastPlan}
          onShareChat={handleShareChat}
          onCheckScheduleClashes={() => handleSend('Check for any schedule conflicts between my upcoming deadlines and past discussions')}
          showToast={showToast}
          tasks={tasks}
        />

        {/* Main Chat Feed & Input */}
        <div style={{ flex: 1, display: 'flex', flexDirection: 'column', minWidth: 0, height: '100%', overflow: 'hidden' }}>
          {showContext && (
            <ChatContextBar
              overdueCount={overdueCount}
              taskCount={tasks.length}
              isOnline={isOnline}
              backendStatus={backendStatus}
            />
          )}

          {/* Collapsible Parked Thoughts Shelf */}
          {showParkedShelf && (
            <ParkedThoughtsShelf
              parkedThoughts={parkedThoughts}
              onResolveParked={handleResolveParked}
            />
          )}

          {/* Collapsible Profile Facts Shelf */}
          {showContext && (
            <ProfileFactsShelf
              facts={profileFacts}
              onDeleteFact={handleDeleteFact}
              onForgetAll={handleForgetAllFacts}
            />
          )}


          <ChatChatMessageList
            messages={messages}
            isStreaming={isStreaming}
            streamingText={streamingText}
            streamingThought={streamingThought}
            streamingStatus={streamingStatus}
            streamDone={streamDone}
            onRevealDone={flushPendingFinal}
            isTyping={isTyping}
            messagesEndRef={messagesEndRef}
            profileFacts={profileFacts}
            pastConversations={pastConversations}
            onSendMessage={handleSend}
            onSelectMode={handleSelectMode}
            onRetry={handleRetry}
            continuingMessageId={continuingMessageId}
            onContinueResponse={handleContinueResponse}
            tasks={tasks}
            userInput={input}
          />

          <ChatInputBar
            input={input}
            setInput={setInput}
            onSend={handleSend}
            isInputDisabled={isInputDisabled}
            isStreaming={isStreaming}
            activeSpecialist={activeSpecialist}
            setActiveSpecialist={setActiveSpecialist}
          />
        </div>
      </div>

      {/* Global Action Toast Notification */}
      {toast && (
        <div style={{
          position: 'fixed',
          bottom: '28px',
          left: '50%',
          transform: 'translateX(-50%)',
          background: '#1f2937',
          color: '#ffffff',
          border: '1px solid rgba(255, 255, 255, 0.18)',
          padding: '9px 18px',
          borderRadius: '10px',
          fontSize: '12.5px',
          fontWeight: '600',
          boxShadow: '0 8px 24px rgba(0, 0, 0, 0.45)',
          zIndex: 2000,
          display: 'flex',
          alignItems: 'center',
          gap: '8px',
          pointerEvents: 'none',
        }}>
          {toast}
        </div>
      )}

      {/* Share Link Modal */}
      <ShareModal
        isOpen={Boolean(sharingConv)}
        onClose={() => setSharingConv(null)}
        conversation={sharingConv}
        onConversationUpdated={(updatedConv) => {
          setSharingConv(updatedConv)
          setPastConversations(prev => prev.map(c => c.id === updatedConv.id ? updatedConv : c))
        }}
      />
    </div>
  )
}
