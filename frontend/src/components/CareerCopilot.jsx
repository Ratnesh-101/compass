import React, { useState, useEffect, useCallback } from 'react'
import InternshipRadar from './InternshipRadar'
import ApplicationCenter from './career/ApplicationCenter'
import DarkModeToggle from './DarkModeToggle'
import RadarProfileModal from './radar/RadarProfileModal'
import CareerStartPanel from './career/CareerStartPanel'
import JobLinkInput from './career/JobLinkInput'
import CandidateDetailsGate from './career/CandidateDetailsGate'
import { fetchRadarProfile } from '../api/radarApi'
import { fetchMasterResume } from '../api/careerApi'
import { hasSavedProfile, hasSavedResume } from '../utils/careerUiHelpers'
import { SAVED_RESUME_MESSAGE } from '../utils/careerFlowText'
import { parseCareerLocation, buildCareerUrl } from '../utils/careerRouting'

const toUrlSub = (key) => (key === 'resumes' ? 'resume' : key)
const fromUrlSub = (sub) => (sub === 'resume' ? 'resumes' : sub)
import { ResumeFocusContext } from './career/resumeFocusContext.js'

const ResumeStudio = React.lazy(() => import('./career/ResumeStudio'))
const ApplicationWorkspaceModal = React.lazy(() => import('./career/ApplicationWorkspaceModal'))

export default function CareerCopilot({ isDarkMode, onToggleDarkMode }) {
  // 'radar' | 'resumes' | 'applications'. The URL says 'resume' for 'resumes'.
  const [activeSubTab, setActiveSubTabState] = useState(() => fromUrlSub(parseCareerLocation(window.location.search).sub))
  const setActiveSubTab = useCallback((key) => {
    setActiveSubTabState(key)
    const target = buildCareerUrl('career', toUrlSub(key))
    if (window.location.pathname + window.location.search !== target) {
      window.history.pushState({ tab: 'career', domain: 'all' }, '', target)
    }
  }, [])

  // Browser Back/Forward switches the sub-tab.
  useEffect(() => {
    const onPop = () => {
      const loc = parseCareerLocation(window.location.search)
      if (loc.tab === 'career') setActiveSubTabState(fromUrlSub(loc.sub))
    }
    window.addEventListener('popstate', onPop)
    return () => window.removeEventListener('popstate', onPop)
  }, [])
  const [profileRefreshTrigger, setProfileRefreshTrigger] = useState(0)
  const [notification, setNotification] = useState(null)
  const [isProfileModalOpen, setIsProfileModalOpen] = useState(false)
  // null while unknown, so the "Upload your resume to begin" panel never flashes for a returning user
  const [hasProfile, setHasProfile] = useState(null)
  const [hasResume, setHasResume] = useState(false)
  const [linkedApp, setLinkedApp] = useState(null)

  // Every callback below is memoized: they are passed to InternshipRadar, and a new function on every
  // render used to restart its refresh effect (the reload storm after a profile save).
  const [resumeFocus, setResumeFocus] = useState({ section: null, nonce: 0 })
  const handleNavigateToResumeStudio = useCallback((section) => {
    // Callers may pass a section key ('education', 'projects', 'experience', 'links'); anything else is ignored.
    const key = typeof section === 'string' ? section : null
    setResumeFocus((prev) => ({ section: key, nonce: prev.nonce + 1 }))
    setActiveSubTab('resumes')
  }, [setActiveSubTab])

  const handleNavigateToApplications = useCallback(() => {
    setActiveSubTab('applications')
  }, [setActiveSubTab])

  const handleNavigateToRadar = useCallback(() => {
    setActiveSubTab('radar')
  }, [setActiveSubTab])

  const handleOpenProfileModal = useCallback(() => setIsProfileModalOpen(true), [])
  const handleCloseProfileModal = useCallback(() => setIsProfileModalOpen(false), [])

  // The modal saves via the radar profile API and closes itself; reload the radar profile and stat cards.
  const handleProfileUpdated = useCallback(() => {
    setProfileRefreshTrigger(prev => prev + 1)
  }, [])

  // One profile read per change (first load and each save), not one per render.
  useEffect(() => {
    let alive = true
    fetchRadarProfile()
      .then(profile => {
        if (alive) setHasProfile(hasSavedProfile(profile))
      })
      .catch(() => {
        if (alive) setHasProfile(true) // unknown: do not push a returning user back to the start screen
      })
    // Same effect, same trigger: a saved resume also enables "Prepare my top 3 matches" when its
    // degree or graduation year could not be read into the academic profile.
    fetchMasterResume()
      .then(master => {
        if (alive) setHasResume(hasSavedResume(master))
      })
      .catch(() => {
        if (alive) setHasResume(false)
      })
    return () => {
      alive = false
    }
  }, [profileRefreshTrigger])

  const showSaved = useCallback(message => {
    setNotification({ type: 'success', message })
    setTimeout(() => {
      setNotification(prev => (prev?.type === 'success' && prev.message === message ? null : prev))
    }, 4000)
  }, [])

  const handleResumeSaved = useCallback(() => {
    showSaved(SAVED_RESUME_MESSAGE)
    setProfileRefreshTrigger(prev => prev + 1)
  }, [showSaved])

  const handleRefreshComplete = useCallback(() => {
    setNotification({
      type: 'success',
      message: '✓ Profile saved! Internship matches have been updated.',
    })
    // Auto-dismiss after 4 seconds
    setTimeout(() => {
      setNotification(prev => (prev?.type === 'success' ? null : prev))
    }, 4000)
  }, [])

  const handleRefreshError = useCallback(() => {
    setNotification({
      type: 'warning',
      message: 'Profile saved, but could not refresh internship recommendations.',
      canRetry: true,
      onRetry: () => {
        setNotification({
          type: 'info',
          message: 'Retrying internship recommendations refresh…',
        })
        setProfileRefreshTrigger(prev => prev + 1)
      },
    })
  }, [])

  const SUB_TABS = [
    { key: 'radar', label: 'Internship Radar', desc: 'Verified discovery & eligibility' },
    { key: 'resumes', label: 'My resume', desc: 'Your resume, tailored for each job' },
    { key: 'applications', label: 'Application Center', desc: 'Where each application stands' },
  ]

  return (
    <div
      id="career-copilot-container"
      style={{
        flex: 1,
        display: 'flex',
        flexDirection: 'column',
        minHeight: 0,
        height: '100%',
        overflowY: 'auto',
        background: 'var(--bg-app)',
        boxSizing: 'border-box',
      }}
    >
      {/* Top Banner Navigation */}
      <div
        style={{
          background: 'var(--bg-card)',
          borderBottom: '1px solid var(--border)',
          padding: '16px 24px',
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          flexWrap: 'wrap',
          gap: '12px',
          flexShrink: 0,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
          <div
            style={{
              width: '38px',
              height: '38px',
              borderRadius: '6px',
              background: 'var(--bg-card-soft)',
              border: '1px solid var(--border)',
              color: 'var(--text-primary)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              flexShrink: 0,
            }}
          >
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <circle cx="12" cy="12" r="10" />
              <circle cx="12" cy="12" r="6" />
              <circle cx="12" cy="12" r="2" />
            </svg>
          </div>
          <div>
            <h1 style={{ margin: 0, fontSize: '26px', fontWeight: '600', color: 'var(--text-primary)', letterSpacing: '-0.3px', lineHeight: 1.2 }}>
              Career Copilot
            </h1>
            <p style={{ margin: 0, fontSize: '13px', color: 'var(--text-muted)', lineHeight: 1.4 }}>
              Autonomous discovery, truthful resume tailoring, and authorized application management.
            </p>
          </div>
        </div>

        {/* Action Controls & Dark Mode Toggle */}
        <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
          <button
            type="button"
            className="btn-secondary"
            onClick={handleOpenProfileModal}
            title="Edit your candidate profile (year of study, graduation year, skills)"
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: '8px',
            }}
          >
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z" />
              <circle cx="12" cy="12" r="3" />
            </svg>
            <span>Candidate Profile</span>
          </button>
          <DarkModeToggle
            isDarkMode={Boolean(isDarkMode)}
            onToggleDarkMode={onToggleDarkMode}
            id="career-theme-toggle"
          />
        </div>
      </div>

      {/* Success / Feedback Notification Banner */}
      {notification && (
        <div
          role="status"
          aria-live="polite"
          id="career-copilot-notification"
          style={{
            margin: '12px 24px 0 24px',
            padding: '10px 16px',
            borderRadius: '6px',
            fontSize: '13px',
            fontWeight: 500,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: '12px',
            flexShrink: 0,
            background:
              notification.type === 'warning'
                ? 'var(--bg-card-soft)'
                : notification.type === 'success'
                ? 'var(--bg-card-soft)'
                : 'var(--bg-card-soft)',
            color: 'var(--text-primary)',
            border: '1px solid var(--border)',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            <span>
              {notification.type === 'warning' ? '⚠️' : notification.type === 'success' ? '✓' : '🔄'}
            </span>
            <span>{notification.message}</span>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            {notification.canRetry && (
              <button
                type="button"
                onClick={notification.onRetry}
                style={{
                  background: 'var(--bg-card)',
                  border: '1px solid var(--border)',
                  color: 'inherit',
                  padding: '4px 10px',
                  borderRadius: '6px',
                  fontSize: '12px',
                  fontWeight: 600,
                  cursor: 'pointer',
                }}
              >
                Retry
              </button>
            )}
            <button
              type="button"
              onClick={() => setNotification(null)}
              style={{
                background: 'transparent',
                border: 'none',
                color: 'inherit',
                fontSize: '16px',
                cursor: 'pointer',
                padding: '0 4px',
                lineHeight: 1,
              }}
              aria-label="Dismiss notification"
            >
              ×
            </button>
          </div>
        </div>
      )}

      {/* Sub-Tabs Switcher */}
      <nav
        id="career-subtabs-nav"
        className="career-subtab-nav"
        aria-label="Career Copilot Navigation"
      >
        <div className="career-subtab-tray" role="tablist">
          {SUB_TABS.map((tab) => {
            const isActive = activeSubTab === tab.key
            return (
              <button
                key={tab.key}
                role="tab"
                id={`career-subtab-${tab.key}`}
                aria-selected={isActive}
                type="button"
                onClick={() => setActiveSubTab(tab.key)}
                className={`career-subtab-btn ${isActive ? 'active' : ''}`}
                style={{
                  minHeight: '44px',
                  borderRadius: '6px',
                }}
              >
                {tab.key === 'radar' && (
                  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                    <circle cx="12" cy="12" r="10" />
                    <path d="M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20" />
                    <path d="M2 12h20" />
                  </svg>
                )}
                {tab.key === 'resumes' && (
                  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                    <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                    <polyline points="14 2 14 8 20 8" />
                    <line x1="16" y1="13" x2="8" y2="13" />
                    <line x1="16" y1="17" x2="8" y2="17" />
                    <polyline points="10 9 9 9 8 9" />
                  </svg>
                )}
                {tab.key === 'applications' && (
                  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                    <rect width="20" height="14" x="2" y="7" rx="2" ry="2" />
                    <path d="M16 21V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v16" />
                  </svg>
                )}
                <span>{tab.label}</span>
              </button>
            )
          })}
        </div>
      </nav>

      {/* Main Tab Area */}
      <div style={{ flex: 1, minHeight: 0, padding: activeSubTab === 'radar' ? '0' : '20px 24px' }}>
        {activeSubTab === 'radar' && (
          <>
            {/* First step: with no profile yet, "Upload your resume to begin" comes before anything else. */}
            <div style={{ width: '100%', maxWidth: '1280px', margin: '0 auto', padding: '16px 20px 0 20px', boxSizing: 'border-box' }}>
              {hasProfile === false && <CareerStartPanel onResumeSaved={handleResumeSaved} />}
              <JobLinkInput onPrepared={app => setLinkedApp(app)} />
            </div>
            <InternshipRadar
              refreshTrigger={profileRefreshTrigger}
              hasResume={hasResume}
              onRefreshComplete={handleRefreshComplete}
              onRefreshError={handleRefreshError}
              onNavigateToResumeStudio={handleNavigateToResumeStudio}
              onNavigateToApplications={handleNavigateToApplications}
              onOpenProfile={handleOpenProfileModal}
            />
          </>
        )}
        {activeSubTab === 'resumes' && (
          <React.Suspense fallback={<div style={{ padding: '32px', textAlign: 'center', color: 'var(--text-secondary)' }}>Loading My resume…</div>}>
            <ResumeFocusContext.Provider value={resumeFocus}>
              <ResumeStudio onSaved={handleResumeSaved} />
            </ResumeFocusContext.Provider>
          </React.Suspense>
        )}
        {activeSubTab === 'applications' && (
          <ApplicationCenter onNavigateToResumeStudio={handleNavigateToResumeStudio} onNavigateToRadar={handleNavigateToRadar} />
        )}
      </div>

      {isProfileModalOpen && (
        <CandidateDetailsGate onClose={handleCloseProfileModal} onSaved={showSaved}>
          <RadarProfileModal
            isOpen
            onClose={handleCloseProfileModal}
            onProfileUpdated={handleProfileUpdated}
          />
        </CandidateDetailsGate>
      )}

      {/* The application prepared from a pasted job link opens ready to review. */}
      {linkedApp?.opportunity && (
        <React.Suspense fallback={null}>
          <ApplicationWorkspaceModal
            key={linkedApp.opportunity.id}
            opportunity={linkedApp.opportunity}
            onClose={() => setLinkedApp(null)}
            onNavigateToResumeStudio={handleNavigateToResumeStudio}
          />
        </React.Suspense>
      )}
    </div>
  )
}
