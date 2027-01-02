import Ionicons from '@expo/vector-icons/Ionicons';
import type { ComponentProps } from 'react';
import { ActivityIndicator, Pressable, StyleSheet, Text, View } from 'react-native';

import { colors, radius, space } from '../theme';

type IconName = ComponentProps<typeof Ionicons>['name'];

interface ButtonProps {
  label: string;
  onPress: () => void;
  variant?: 'primary' | 'secondary' | 'quiet';
  icon?: IconName;
  loading?: boolean;
  disabled?: boolean;
}

/** The app's one button: a filled pill, an outlined pill, or a quiet text action. */
export function Button({ label, onPress, variant = 'primary', icon, loading = false, disabled = false }: ButtonProps) {
  const tone = variant === 'primary' ? colors.onAccent : colors.accent;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityState={{ disabled: disabled || loading, busy: loading }}
      disabled={disabled || loading}
      onPress={onPress}
      style={({ pressed }) => [styles.base, styles[variant], pressed && styles[`${variant}Pressed`], (disabled || loading) && styles.dimmed]}
    >
      <View style={styles.row}>
        {loading ? <ActivityIndicator color={tone} /> : icon ? <Ionicons name={icon} size={18} color={tone} /> : null}
        <Text style={[styles.label, { color: tone }]}>{label}</Text>
      </View>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  base: { borderRadius: radius.pill, paddingVertical: 15, paddingHorizontal: space.xl, alignItems: 'center' },
  row: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
  label: { flexShrink: 1, fontSize: 17, fontWeight: '600', textAlign: 'center' },
  primary: { backgroundColor: colors.accent },
  primaryPressed: { backgroundColor: colors.accentPressed },
  secondary: { backgroundColor: colors.surface, borderWidth: 1.5, borderColor: colors.accent },
  secondaryPressed: { backgroundColor: colors.errorSoft },
  quiet: { backgroundColor: 'transparent', paddingVertical: space.sm },
  quietPressed: { opacity: 0.6 },
  dimmed: { opacity: 0.55 },
});
