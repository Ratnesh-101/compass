import React, { useEffect, useState } from 'react'
import { SchedulePreferencesCard } from '../calendar/SchedulePreferencesCard'
import { fetchSchedulingPreferences } from '../../api/calendarApi'

export const STUDY_HOURS_HINT =
  'These hours apply to the whole app (calendar planning and every rehearsal), not only this page. ' +
  'Compass plans one block of hours per day that ends by 23:59; hours past midnight are not supported yet.'

// Visible, editable study hours on the Rehearsal screen, saved through the shared scheduling preferences.
export default function RehearsalStudyHours({ preferencesUsed = null, refreshKey = 0, onSaved }) {
  const [prefs, setPrefs] = useState(preferencesUsed)

  useEffect(() => {
    let cancelled = false
    fetchSchedulingPreferences().then((res) => {
      if (!cancelled && res) setPrefs(res)
    })
    return () => {
      cancelled = true
    }
  }, [refreshKey])

  return (
    <section aria-label="Your study hours" className="rehearsal-study-hours" data-testid="rehearsal-study-hours">
      <SchedulePreferencesCard
        prefs={prefs || preferencesUsed}
        title="Your study hours"
        hint={STUDY_HOURS_HINT}
        savedMessage="Saved for the whole app. Rehearsals now use these hours."
        showFeatureList={false}
        onSaved={(next) => {
          setPrefs(next)
          onSaved?.(next)
        }}
      />
    </section>
  )
}
