import { StyleSheet } from 'react-native';

export const colors = {
  background: '#ffffff',
  text: '#111111',
  muted: '#666666',
  border: '#cccccc',
  accent: '#1d4ed8',
  error: '#b91c1c',
};

export const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.background, padding: 24, paddingTop: 64 },
  title: { fontSize: 26, fontWeight: '700', color: colors.text, marginBottom: 8 },
  body: { fontSize: 16, lineHeight: 22, color: colors.text },
  muted: { fontSize: 14, lineHeight: 20, color: colors.muted },
  error: { fontSize: 15, color: colors.error, marginTop: 12 },
  button: {
    backgroundColor: colors.accent,
    borderRadius: 10,
    paddingVertical: 14,
    alignItems: 'center',
    marginTop: 20,
  },
  buttonText: { color: '#ffffff', fontSize: 17, fontWeight: '600' },
  link: { color: colors.accent, fontSize: 16, paddingVertical: 10 },
});
