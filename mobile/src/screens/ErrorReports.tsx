import { useState } from 'react';
import { AccessibilityInfo, StyleSheet, Switch, Text, View } from 'react-native';

import { reportsAllowed } from '../errorReports';
import { DAILY_LIMIT, errorReportsBuiltIn, errorReportsOn, setErrorReports } from '../errors';
import { colors, radius, space, styles as shared } from '../theme';
import { Problem } from './HelpImprove';

/** Keep these the same as "Sent" and "Never sent" in docs/error-tracking.md, and "Anyone can see" the same
 * as the public issue that .github/scripts/error_issues.py writes. */
const POINTS = [
  { head: 'What it holds:', text: "the error and its time, where in the app's code it happened, the phone's model and system, and the app's version." },
  { head: 'Who gets it:', text: 'the owner of ArtLens, through GlitchTip, a service that collects error reports. GlitchTip sees the internet address the report comes from.' },
  { head: 'Anyone can see:', text: 'on GitHub, what type of error it was, that it came from the phone app, how often it happened and when. Nothing else from the report is copied there.' },
  { head: 'Never added:', text: "your photos, your key, your location or your name. The error's own text is cleaned automatically: keys, email addresses and IP addresses that the app recognises are taken out." },
  { head: 'How many:', text: `at most ${DAILY_LIMIT} a day.` },
];

const NOT_SAVED = 'Error reports are off, but only until ArtLens is closed: this phone could not save it. To try again, turn it on and off.';

/** In Settings: what error reports are, and a switch that turns them off (#405). Hidden in a build that can't send any. */
export function ErrorReports() {
  const [on, setOn] = useState(errorReportsOn);
  // Off now, but on in the saved choice: turning it off failed earlier, and that still needs saying.
  const [error, setError] = useState<string | null>(() => (!errorReportsOn() && reportsAllowed() ? NOT_SAVED : null));

  if (!errorReportsBuiltIn()) return null;

  function change(next: boolean) {
    let problem: string | null = null;
    try {
      setErrorReports(next);
      setOn(next);
    } catch {
      // Nothing is sent now, whichever way it was going. Show that, and say what is not certain.
      setOn(false);
      problem = next ? 'Could not turn error reports on. Try again.' : NOT_SAVED;
      AccessibilityInfo.announceForAccessibility(problem); // iOS has no live regions
    }
    setError(problem);
  }

  return (
    <View style={styles.card}>
      <View style={styles.row}>
        <Text style={styles.label}>Send error reports</Text>
        <Switch
          accessibilityLabel="Send error reports"
          value={on}
          onValueChange={change}
          trackColor={{ false: colors.muted, true: colors.accent }}
          ios_backgroundColor={colors.muted}
          thumbColor={colors.surface}
        />
      </View>
      <Problem text={error} />
      <Text style={shared.muted}>When something goes wrong in ArtLens, the app sends a short report, so we can fix it. Turn it off, and no reports are sent.</Text>
      {POINTS.map((point) => (
        <Text key={point.head} style={shared.muted}>
          <Text style={styles.strong}>{point.head}</Text> {point.text}
        </Text>
      ))}
    </View>
  );
}

const styles = StyleSheet.create({
  card: { gap: space.md, padding: space.lg, borderRadius: radius.md, borderWidth: 1, borderColor: colors.line, backgroundColor: colors.surface },
  row: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: space.md, minHeight: 44 },
  label: { flexShrink: 1, fontSize: 15, fontWeight: '600', color: colors.ink },
  strong: { fontWeight: '700', color: colors.ink },
});
