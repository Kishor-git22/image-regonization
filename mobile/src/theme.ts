import { Platform, StyleSheet } from 'react-native';

/**
 * Gallery light: a warm wall, charcoal text, serif titles like a museum wall label, and one
 * deep accent. The camera chrome is charcoal so the live view stays the brightest thing on
 * screen.
 */
export const colors = {
  wall: '#F4F0E8',
  surface: '#FFFFFF',
  ink: '#1D1B18',
  muted: '#6E685F',
  line: '#E3DCD0',
  accent: '#7B2D26',
  accentPressed: '#5E211C',
  onAccent: '#FFFFFF',
  chrome: '#161513',
  onChrome: '#F4F0E8',
  onChromeMuted: '#A9A397',
  error: '#A3322A',
  errorSoft: '#F7E4E1',
  success: '#2F6B3F',
  // Kept for screens and tests that still refer to the older names.
  background: '#F4F0E8',
  text: '#1D1B18',
  border: '#E3DCD0',
};

export const fonts = {
  serif: Platform.select({ ios: 'Georgia', android: 'serif', default: 'serif' }),
};

export const space = { xs: 4, sm: 8, md: 12, lg: 16, xl: 24, xxl: 32 };
export const radius = { sm: 8, md: 12, lg: 20, pill: 999 };

/** Content gets no wider than this, in dp: wider than any phone held upright, so only tablets notice. */
export const CONTENT_MAX = 640;
const column = { width: '100%', maxWidth: CONTENT_MAX, alignSelf: 'center' } as const;

export const styles = StyleSheet.create({
  /** The full width on a phone, a centred column on a tablet. */
  column,
  screen: { flex: 1, backgroundColor: colors.wall },
  content: { ...column, padding: space.xl, paddingBottom: space.xxl, gap: space.lg },
  eyebrow: { fontSize: 12, letterSpacing: 1.4, textTransform: 'uppercase', color: colors.muted, fontWeight: '600' },
  title: { fontFamily: fonts.serif, fontSize: 28, lineHeight: 34, color: colors.ink },
  heading: { fontFamily: fonts.serif, fontSize: 22, lineHeight: 28, color: colors.ink },
  body: { fontSize: 16, lineHeight: 23, color: colors.ink },
  muted: { fontSize: 14, lineHeight: 20, color: colors.muted },
  error: { fontSize: 15, lineHeight: 21, color: colors.error },
  link: { color: colors.accent, fontSize: 16, fontWeight: '600', paddingVertical: space.sm },
  // Older shared names, used by the button component.
  button: {
    backgroundColor: colors.accent,
    borderRadius: radius.pill,
    paddingVertical: 15,
    paddingHorizontal: space.xl,
    alignItems: 'center',
  },
  buttonText: { color: colors.onAccent, fontSize: 17, fontWeight: '600' },
});
